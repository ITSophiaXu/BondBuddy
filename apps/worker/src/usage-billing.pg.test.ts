// Synthetic, real PostgreSQL ledger transactions. No model or production account.
import test from 'node:test';
import {createServer} from 'node:http';
import type {AddressInfo} from 'node:net';
import {CodexDurableJournal} from './durable-probe-journal.js';
import {saveSnapshotRef} from '@bondbuddy/api/observability';
import {claim,checkpointStage,recordFileAuthoringCaptureOutcome,recoverFileAuthoringPayload,action} from '@bondbuddy/api/queue';
import {runCodexProcess,DEFAULT_DISABLED_FEATURES,type CodexAdapterConfig} from './codex-adapter.js';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {PrivateBlobs} from '@bondbuddy/api/data';
import assert from 'node:assert/strict';
import {Pool} from 'pg';
import {INITIAL_FIXED_PRICES,USAGE_COST_SCALE as S,type UsageBillingSnapshot} from '@bondbuddy/contracts';
import {isolatedTestDatabase} from '../../api/dist/test-database.js';
import {grantCredits,publishPrices,creditBalanceExact} from '../../api/dist/billing.js';
import {transaction,uid,digest} from '@bondbuddy/api/data';
import {createUsageReservation,reserveUsageRequest,settleUsageRequest,reconcileUsageBilling,usageBillingSummary} from '@bondbuddy/api/usage-billing';
const db=await isolatedTestDatabase(undefined,'usage-integration');
let priceStamp=Date.now()-1000000;
const snapshot=(cap='1000',budget=cap):UsageBillingSnapshot=>({version:'synthetic-v1',multiplier_bps:'10000',cap_points:cap,budget_points:budget,platform_budget_units:String(1000n*S),rate:{version:'synthetic-rate',provider:'synthetic',model_id:'synthetic',currency:'CNY',effective_from:'2020-01-01T00:00:00Z',effective_until:'2100-01-01T00:00:00Z',verified_source_ref:'synthetic-not-an-official-price',calendar:{version:'synthetic-calendar',from:'2020-01-01',until:'2100-01-01',workdays:[]},peak_windows:[],off_peak:{input:'1',cached_input:'0.02',output:'4'},peak:{input:'2',cached_input:'0.04',output:'8'}}});
async function setup(pool:Pool,options:{owner?:string;points?:number;snapshot?:UsageBillingSnapshot;kind?:'update'|'generation'}={}){
 const owner=options.owner??uid(),project=uid(),run=uid(),quote=uid(),version=uid(),hash='b'.repeat(64),s=options.snapshot??snapshot();
 if(!options.owner){await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'usage_'+owner.replaceAll('-','').slice(0,20)]);await transaction(pool,c=>grantCredits(c,{owner,source:'existing_grant',key:uid(),points:options.points??1000,expiresAt:null,actor:'synthetic',reason:'Isolated test only'}));}
 await publishPrices(pool,{id:version,prices:INITIAL_FIXED_PRICES,effectiveAt:new Date(priceStamp++).toISOString(),actor:'synthetic',reason:'Isolated fixture'});
 await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'synthetic usage task',$3)",[project,owner,options.kind??'generation']);
 await pool.query("INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids) VALUES($1,1,$2,1,$3,'{}','[]','[]')",[project,owner,hash]);
 await pool.query("INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state) VALUES($1,$2,$3,1,$4,$1,$5,$4,'queued')",[run,owner,project,hash,options.kind??'generation']);
 await pool.query("INSERT INTO bb_credit_quotes(id,owner_user_id,project_id,input_revision,input_hash,price_version,task_type,points,reason) VALUES($1,$2,$3,1,$4,$5,'annual',1000,'synthetic source quote')",[quote,owner,project,hash,version]);
 const record={id:run,owner_user_id:owner};const reservation=await transaction(pool,c=>createUsageReservation(c,record,quote,s));
 return {owner,run,quote,reservation,s};
}
const withPool=(work:(pool:Pool)=>Promise<void>)=>async()=>{const p=new Pool({connectionString:db});try{await work(p);}finally{await p.end();}};

test('real PostgreSQL + local HTTP + native fake CLI records request usage and refunds platform-interrupted task',{skip:!db},withPool(async pool=>{
 const s=snapshot();s.request_limits={context_tokens:1000,output_tokens:32,verified_source_ref:'synthetic',prepay_cost_units:String(S)};
 const h=await setup(pool,{snapshot:s}),objects=new Map<string,Buffer>();
 const blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,b);},get:async k=>objects.get(k)!,getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async k=>objects.get(k)??null,exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);}};
 const project=(await pool.query('SELECT project_id FROM bb_runs WHERE id=$1',[h.run])).rows[0].project_id;
 await pool.query("INSERT INTO bb_jobs(id,owner_user_id,run_id,job_type,subtype,state,stage) VALUES($1,$2,$3,'generation','synthetic','queued','queued')",[uid(),h.owner,h.run]);
 const lease=await claim(pool,60);assert.ok(lease);assert.equal(lease.runId,h.run);
 const key=`users/${h.owner}/projects/${project}/snapshots/${h.run}`,prompt=Buffer.from('REQUESTS:2');await blobs.put(key,prompt,'text/plain');
 const ref=await saveSnapshotRef(pool,{owner:h.owner,projectId:project,runId:h.run,kind:'model_request',version:1,objectKey:key,sha256:digest(prompt),redactionVersion:'synthetic_redaction_v1',inputRevision:1,inputHash:'b'.repeat(64),blobs});
 let calls=0;const upstream=createServer(async(req,res)=>{calls++;let body='';for await(const b of req)body+=b;assert.equal(JSON.parse(body).max_output_tokens,32);res.setHeader('content-type','application/json');res.end(JSON.stringify({usage:{input_tokens:100,input_tokens_details:{cached_tokens:80},output_tokens:10}}));});
 await new Promise<void>(resolve=>upstream.listen(0,'127.0.0.1',resolve));const root=await mkdtemp(join(tmpdir(),'usage-pg-'));
 const config:CodexAdapterConfig={command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/usage-codex.mjs',import.meta.url))],model_id:'synthetic',model_provider:'synthetic',base_url:'http://127.0.0.1:'+(upstream.address() as AddressInfo).port,wire_api:'responses',model_config_version:'synthetic',reasoning_effort:null,credential:{kind:'env',name:'BB_SYNTHETIC_UNUSED'},work_root:root,timeout_ms:10000,kill_grace_ms:100,max_output_bytes:100000,max_schema_reasks:0,disabled_features:DEFAULT_DISABLED_FEATURES,path_env:process.env.PATH??''};
 try{
  const journal=new CodexDurableJournal({pool,blobs,lease,modelProvider:'synthetic',validateResult:()=>true});
  const intent={owner_user_id:h.owner,project_id:project,run_id:h.run,job_id:lease.jobId,trace_id:h.run,logical_call_id:'synthetic-answer',prompt_snapshot_ref:ref,model_id:'synthetic',model_config_version:'synthetic',call_id:uid(),attempt_no:1};
  await journal.recordIntent(intent);
  const result=await runCodexProcess(config,{prompt:prompt.toString(),cwd:root,home:root,codexHome:root,schemaFile:null,ephemeral:true,resumeThreadId:null,usageBilling:await journal.gatewayUsagePolicy(intent),onGatewayRecord:r=>journal.recordGatewayRequest(intent,r)});
  assert.equal(result.turn_completed,true);assert.equal(calls,2);
  const receipt=await usageBillingSummary(pool,h.owner,h.run);assert.equal(receipt?.charged_points,'1');assert.equal(receipt?.reserved_points,'0');
  assert.equal(await usageBillingSummary(pool,'other-owner',h.run),null);
  assert.equal((await pool.query('SELECT count(*)::int n FROM bb_model_http_request_usage WHERE run_id=$1 AND dispatched_at IS NOT NULL',[h.run])).rows[0].n,2);
  await pool.query("UPDATE bb_runs SET state='cancelled' WHERE id=$1",[h.run]);await reconcileUsageBilling(pool,h.owner,h.run);
  assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.refunded_points,'1');assert.equal((await creditBalanceExact(pool,h.owner)).available,1000n);
 }finally{await new Promise<void>(resolve=>upstream.close(()=>resolve()));await rm(root,{recursive:true,force:true});}
}));

test('usage admission preserves an exact file checkpoint, pauses, and resumes the same reservation without recharging recovery',{skip:!db},withPool(async pool=>{
 const h=await setup(pool,{kind:'update'}),project=(await pool.query('SELECT project_id FROM bb_runs WHERE id=$1',[h.run])).rows[0].project_id,objects=new Map<string,Buffer>();
 const blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,b);},get:async k=>objects.get(k)!,getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async k=>objects.get(k)??null,exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);}};
 await pool.query("INSERT INTO bb_jobs(id,owner_user_id,run_id,job_type,subtype,state,stage) VALUES($1,$2,$3,'update','synthetic','queued','queued')",[uid(),h.owner,h.run]);
 const lease=await claim(pool,60);assert.ok(lease);const prompt=Buffer.from('synthetic file'),key=`users/${h.owner}/projects/${project}/snapshots/${h.run}`;await blobs.put(key,prompt,'text/plain');
 const ref=await saveSnapshotRef(pool,{owner:h.owner,projectId:project,runId:h.run,kind:'model_request',version:1,objectKey:key,sha256:digest(prompt),redactionVersion:'synthetic_redaction_v1',inputRevision:1,inputHash:'b'.repeat(64),blobs});
 const intent={owner_user_id:h.owner,project_id:project,run_id:h.run,job_id:lease.jobId,trace_id:h.run,logical_call_id:'file-authoring-v1',prompt_snapshot_ref:ref,model_id:'synthetic',model_config_version:'synthetic',call_id:uid(),attempt_no:1};
 const journal=new CodexDurableJournal({pool,blobs,lease,modelProvider:'synthetic',validateResult:()=>true,fileAuthoringRecoveryCapture:true});await journal.recordIntent(intent);
 const bytes=Buffer.from('{}'),sha=digest(bytes),path='input.json',savedKey=`owners/${h.owner}/projects/${project}/runs/${h.run}/file-authoring/recovery/${intent.call_id}/${sha}/${path}`;
 await blobs.put(savedKey,bytes,'application/json');await checkpointStage(pool,lease,'file_authoring_recovery',{version:'file-authoring-recovery-v1',input_hash:'b'.repeat(64),attempt_id:intent.call_id,logical_call_id:intent.logical_call_id,files:[{path,key:savedKey,sha256:sha,byte_size:2}]},false);
 await recordFileAuthoringCaptureOutcome(pool,lease,intent.call_id,intent.logical_call_id,{state:'saved',failure_code:null});
 await pool.query('UPDATE bb_jobs SET credit_pause_requested=true WHERE id=$1',[lease.jobId]);
 await journal.recordRuntime(intent,{adapter:'codex_exec',adapter_version:'codex-file-authoring-2',model_provider:'synthetic',model_config_version:'synthetic',provider_request_id_status:'unknown',framework_thread_id:null,started_at:new Date().toISOString(),duration_ms:1000,exit_code:null,exit_signal:'SIGTERM',finish_reason:'local_usage_admission',error_code:'MODEL_USAGE_ADMISSION_BLOCKED',tool_attempts:0,pricing_status:'unknown'});
 await journal.recordObservation({...intent,provider_request_id:null,outcome:'pending_reconcile',finish_reason:'local_usage_admission',usage:{status:'unknown',input_tokens:null,cached_input_tokens:null,output_tokens:null,reasoning_tokens:null,total_tokens:null},error_code:'MODEL_USAGE_ADMISSION_BLOCKED',result_ref:null,result_sha256:null,result_schema_version:null,result_byte_size:null});
 assert.equal(await recoverFileAuthoringPayload(pool,h.owner,h.run,lease.jobId),true);
 assert.equal((await pool.query('SELECT stage FROM bb_jobs WHERE id=$1',[lease.jobId])).rows[0].stage,'credits_exhausted');
 await action(pool,h.owner,h.run,'resume');const next=await claim(pool,60);assert.ok(next);assert.equal(next.runId,h.run);
 const state=(await pool.query('SELECT reservation_id FROM bb_runs WHERE id=$1',[h.run])).rows[0];assert.equal(state.reservation_id,h.reservation);assert.equal((await usageBillingSummary(pool,h.owner,h.run))?.charged_points,'0');
 await action(pool,h.owner,h.run,'cancel');await reconcileUsageBilling(pool,h.owner,h.run);
}));
