import test from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import type {Pool} from 'pg';
import {INTEGRITY_PRICE,type IntegrityInput,type IntegrityRecord} from '@bondbuddy/contracts';
import type {PrivateBlobs} from '@bondbuddy/api/data';
import {inputManifestHash} from '@bondbuddy/api/production-rule-pin';
import type {StageContext} from './run-pipeline.js';
import type {BrowserCollection,IntegrityCollector} from './integrity-browser.js';
import {integrityModelStage,resolveIntegrityConcurrency} from './integrity-stage.js';

function deferred<T=void>(){
 let resolve!: (value:T)=>void;
 let reject!: (reason?:unknown)=>void;
 const promise=new Promise<T>((res,rej)=>{resolve=res;reject=rej;});
 return {promise,resolve,reject};
}

function makeHarness(siteIds:string[],preStored:IntegrityRecord[]=[]){
 const ownerId=randomUUID(),projectId=randomUUID(),runId=randomUUID(),jobId=randomUUID(),quoteId=randomUUID(),leaseToken=randomUUID();
 const subject={id:'sub-1',kind:'company' as const,name:'合成测试企业',identifier:'',role:'发行人',province:'广东',city:'深圳市'};
 const input:IntegrityInput={
  version:'integrity-round-v1',
  operation:'check',
  collector:'official-browser-v1',
  round_id:runId,
  project_name:'合成诚信项目',
  price_version:INTEGRITY_PRICE.version,
  points:INTEGRITY_PRICE.points,
  draft:{subjects:[subject],site_ids:siteIds,notes:'Synthetic test only'},
  records:[],
  evidence_ids:[],
 };
 const inputHash=inputManifestHash(input);
 const observations=new Map<string,{record:IntegrityRecord;sha256:string}>(
  preStored.map(record=>[record.site_id,{record,sha256:inputManifestHash(record)}]),
 );
 const batches=new Map<string,{payload:unknown;sha256:string}>();
 const blobStore=new Map<string,Buffer>();
 let persistedResult:{version:string;records:IntegrityRecord[]}|null=null;
 let persistedResultHash='';
 let activeObservationTx=0,maxConcurrentObservationTx=0;

 const query=async(sql:string,params:unknown[]=[])=>{
  const text=sql.replace(/\s+/g,' ').trim();
  if(text==='BEGIN'||text==='COMMIT'||text==='ROLLBACK')return {rows:[],rowCount:0};
  if(text.startsWith('SELECT input_hash,manifest FROM bb_input_revisions')){
   return {rows:[{input_hash:inputHash,manifest:input}],rowCount:1};
  }
  if(text.startsWith('SELECT i.*,j.subtype FROM bb_integrity_runs')){
   return {rows:[{input_hash:inputHash,manifest:input,subtype:'integrity_v1',round_id:runId,operation:'check'}],rowCount:1};
  }
  if(text.startsWith('SELECT q.*,c.state reservation_state')){
   return {rows:[{id:quoteId,points:INTEGRITY_PRICE.points,price_version:INTEGRITY_PRICE.version,reservation_state:'held',reservation_quote_id:quoteId,reservation_points:INTEGRITY_PRICE.points,billing_policy:'on_delivery',scope_quote_id:null}],rowCount:1};
  }
  if(text.startsWith('SELECT record,sha256 FROM bb_integrity_observations')){
   const rows=[...observations.entries()].sort(([a],[b])=>a.localeCompare(b)).map(([,v])=>v);
   return {rows,rowCount:rows.length};
  }
  if(text.startsWith('SELECT payload,sha256 FROM bb_integrity_browser_batches')){
   const siteId=String(params[3]);
   const row=batches.get(siteId);
   return {rows:row?[row]:[],rowCount:row?1:0};
  }
  if(text.startsWith('SELECT 1 FROM bb_runs r JOIN bb_jobs j')){
   return {rows:[{1:1}],rowCount:1};
  }
  if(text.startsWith('INSERT INTO bb_integrity_browser_batches')){
   const siteId=String(params[3]);
   if(batches.has(siteId))return {rows:[],rowCount:0};
   batches.set(siteId,{payload:params[4],sha256:String(params[5])});
   return {rows:[],rowCount:1};
  }
  if(text.startsWith('INSERT INTO bb_integrity_browser_captures')){
   return {rows:[],rowCount:1};
  }
  if(text.startsWith('INSERT INTO bb_integrity_observations')){
   activeObservationTx++;
   maxConcurrentObservationTx=Math.max(maxConcurrentObservationTx,activeObservationTx);
   await Promise.resolve();
   const siteId=String(params[3]);
   if(!observations.has(siteId)){
    observations.set(siteId,{record:params[4] as IntegrityRecord,sha256:String(params[5])});
   }
   activeObservationTx--;
   return {rows:[],rowCount:1};
  }
  if(text.startsWith('UPDATE bb_integrity_runs SET result=')){
   if(!persistedResult){
    persistedResult=params[2] as {version:string;records:IntegrityRecord[]};
    persistedResultHash=String(params[3]);
   }
   return {rows:[],rowCount:1};
  }
  if(text.startsWith('SELECT result_hash FROM bb_integrity_runs')){
   return {rows:[{result_hash:persistedResultHash}],rowCount:1};
  }
  throw Error(`Unexpected SQL in test harness: ${text}`);
 };

 const pool={
  query,
  connect:async()=>({query,release:()=>{}}),
 } as unknown as Pool;

 const blobs:PrivateBlobs={
  put:async(k,b)=>{blobStore.set(k,Buffer.from(b));},
  get:async k=>{const b=blobStore.get(k);if(!b)throw Error('missing blob '+k);return b;},
  getIfExists:async k=>blobStore.get(k)??null,
  getIfExistsBounded:async(k,max)=>{const b=blobStore.get(k);if(b&&b.length>max)throw Error('bounded');return b??null;},
  exists:async k=>blobStore.has(k),
  delete:async k=>{blobStore.delete(k);},
 };

 const abortController=new AbortController();
 const ctx={
  pool,
  blobs,
  lease:{jobId,token:leaseToken},
  run:{id:runId,owner_user_id:ownerId,project_id:projectId,task_kind:'generation',input_revision:1,input_hash:inputHash},
  signal:abortController.signal,
  checkpoint:{},
  values:new Map(),
 } as unknown as StageContext;

 return {
  ctx,
  subject,
  observations,
  get persistedResult(){return persistedResult;},
  get maxConcurrentObservationTx(){return maxConcurrentObservationTx;},
 };
}

function failedCollection(siteName:string):BrowserCollection{
 return {
  query:'合成测试企业',
  search_performed:false,
  outcome:'failed',
  scope:`${siteName}官网查询`,
  limitation:'Synthetic unit test only',
  reason:'Synthetic site completion',
  captures:[],
 };
}

test('resolveIntegrityConcurrency defaults to 4, parses env, clamps to 1..8, and honors override',()=>{
 assert.equal(resolveIntegrityConcurrency(undefined,{}),4);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:''}),4);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:'not-a-number'}),4);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:'0'}),1);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:'-3'}),1);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:'6'}),6);
 assert.equal(resolveIntegrityConcurrency(undefined,{BB_INTEGRITY_CONCURRENCY:'99'}),8);
 assert.equal(resolveIntegrityConcurrency(3,{BB_INTEGRITY_CONCURRENCY:'7'}),3);
 assert.equal(resolveIntegrityConcurrency(0,{BB_INTEGRITY_CONCURRENCY:'7'}),1);
 assert.equal(resolveIntegrityConcurrency(12,{BB_INTEGRITY_CONCURRENCY:'2'}),8);
});

test('concurrency: 3 runs 3 different-host sites concurrently (peak active === 3)',async()=>{
 const h=makeHarness(['gsxt','tax','emergency']);
 let active=0,peakActive=0;
 const allThreeStarted=deferred();

 const collector:IntegrityCollector=async site=>{
  active++;
  peakActive=Math.max(peakActive,active);
  if(active===3)allThreeStarted.resolve();
  await allThreeStarted.promise;
  active--;
  return failedCollection(site.name);
 };

 const outcome=await integrityModelStage({concurrency:3,collector}).run(h.ctx);
 assert.deepEqual(outcome,{kind:'fail',code:'INTEGRITY_SEARCH_UNAVAILABLE'});
 assert.equal(peakActive,3);
 assert.equal(h.persistedResult?.records.length,3);
 assert.equal(h.maxConcurrentObservationTx,1);
});

test('same-host mutual exclusion never dispatches two sites sharing www.samr.gov.cn concurrently',async()=>{
 const h=makeHarness(['samr','samr-penalties','tax']);
 const activeByHost=new Map<string,number>();
 const maxActiveByHost=new Map<string,number>();
 let samrFinished=false,samrPenaltiesStartedAfterSamr=false;
 const taxFinished=deferred();

 const collector:IntegrityCollector=async site=>{
  const host=new URL(site.links[0]!.url).hostname.toLowerCase();
  const nextActive=(activeByHost.get(host)??0)+1;
  activeByHost.set(host,nextActive);
  maxActiveByHost.set(host,Math.max(maxActiveByHost.get(host)??0,nextActive));

  if(site.id==='samr-penalties'){
   samrPenaltiesStartedAfterSamr=samrFinished;
  }
  if(site.id==='samr'){
   // Hold samr open until tax (different host) completes, proving tax runs concurrently while samr-penalties waits.
   await taxFinished.promise;
   samrFinished=true;
  }
  if(site.id==='tax'){
   taxFinished.resolve();
  }

  activeByHost.set(host,(activeByHost.get(host)??1)-1);
  return failedCollection(site.name);
 };

 const outcome=await integrityModelStage({concurrency:3,collector}).run(h.ctx);
 assert.deepEqual(outcome,{kind:'fail',code:'INTEGRITY_SEARCH_UNAVAILABLE'});
 assert.equal(maxActiveByHost.get('www.samr.gov.cn'),1);
 assert.equal(samrPenaltiesStartedAfterSamr,true);
 assert.deepEqual(h.persistedResult?.records.map(r=>r.site_id),['samr','samr-penalties','tax']);
});

test('final records preserve input.draft.site_ids order even when Site 3 finishes before Site 1 and skips pre-stored sites',async()=>{
 const preStored:IntegrityRecord={
  subject_id:'sub-1',
  site_id:'ndrc',
  site_name:'国家发展和改革委员会',
  urls:['https://www.ndrc.gov.cn/'],
  query:'合成测试企业',
  status:'query_failed',
  reason:'Pre-stored checkpoint record',
  checked_at:new Date().toISOString(),
  sources:[],
  search_performed:false,
 };
 const h=makeHarness(['gsxt','ndrc','tax','emergency'],[preStored]);
 const completionOrder:string[]=[];
 const emergencyDone=deferred(),taxDone=deferred();

 const collector:IntegrityCollector=async site=>{
  if(site.id==='ndrc')assert.fail('pre-stored site must be skipped');
  if(site.id==='tax')await emergencyDone.promise;
  if(site.id==='gsxt')await taxDone.promise;
  completionOrder.push(site.id);
  if(site.id==='emergency')emergencyDone.resolve();
  if(site.id==='tax')taxDone.resolve();
  return failedCollection(site.name);
 };

 const outcome=await integrityModelStage({concurrency:3,collector}).run(h.ctx);
 assert.deepEqual(outcome,{kind:'fail',code:'INTEGRITY_SEARCH_UNAVAILABLE'});
 assert.deepEqual(completionOrder,['emergency','tax','gsxt']);
 assert.deepEqual(h.persistedResult?.records.map(r=>r.site_id),['gsxt','ndrc','tax','emergency']);
});

test('pause outcome halts dispatching remaining queued sites while preserving in-flight completed observations',async()=>{
 const h=makeHarness(['gsxt','tax','emergency','ndrc']);
 const dispatched:string[]=[];
 const taxStarted=deferred(),pauseTriggered=deferred();

 const collector:IntegrityCollector=async site=>{
  dispatched.push(site.id);
  if(site.id==='gsxt'){
   return {
    query:'合成测试企业',
    search_performed:true,
    outcome:'results',
    scope:`${site.name}官网查询`,
    limitation:'Synthetic unit test only',
    reason:'Synthetic hits',
    captures:[{
     kind:'result',
     url:site.links[0]!.url,
     title:'Synthetic result',
     captured_at:new Date().toISOString(),
     page:1,
     text:'合成测试企业 查询结果 1 条',
     screenshot:Buffer.from([0x89,0x50,0x4e,0x47]),
    }],
   };
  }
  if(site.id==='tax'){
   taxStarted.resolve();
   // Finish tax only after gsxt's model call triggers pause, proving in-flight writes finish cleanly.
   await pauseTriggered.promise;
   return failedCollection(site.name);
  }
  assert.fail(`queued site ${site.id} should not be dispatched after pause`);
 };

 const model=(()=>({
  name:'synthetic_pause_model',
  replay:true,
  run:async()=>{
   await taxStarted.promise;
   pauseTriggered.resolve();
   return {kind:'pause' as const,stage:'user_paused',reason:'synthetic_pause'};
  },
 })) as any;

 const outcome=await integrityModelStage({concurrency:2,collector,model}).run(h.ctx);
 assert.deepEqual(outcome,{kind:'pause',stage:'user_paused',reason:'synthetic_pause'});
 assert.deepEqual(dispatched.sort(),['gsxt','tax']);
 assert.equal(h.observations.has('tax'),true,'in-flight site observation must be preserved');
 assert.equal(h.observations.has('emergency'),false);
 assert.equal(h.observations.has('ndrc'),false);
 assert.equal(h.maxConcurrentObservationTx,1);
});
