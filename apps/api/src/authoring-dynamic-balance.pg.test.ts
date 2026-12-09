import { uploadSyntheticReference } from './test-authoring-source.js';
import assert from 'node:assert/strict';
import test from 'node:test';
import {randomUUID} from 'node:crypto';
import {Pool} from 'pg';
import {INITIAL_FIXED_PRICES,emptyUpdateDetails} from '@bondbuddy/contracts';
import {createServer} from './server.js';
import {isolatedTestDatabase} from './test-database.js';
import {debitAuthoringCredits} from './authoring-credit-debit.js';
import {creditBalance,grantCredits,publishPrices} from './billing.js';
import {auditCredits,correctSettlement} from './billing-ops.js';
import {claim,renew,resumePausedRun,checkpointStage,pauseAtCheckpoint,recordAuthoringActivity,finish,promoteWordArtifact} from './queue.js';
import {digest,transaction,type PrivateBlobs} from './data.js';
import {makeSyntheticDocxFixture} from './docx-fixtures.js';
import {accruedAuthoringPoints,measuredActiveMs} from './authoring-progress.js';

test('authoring meter: monotonic, capped, lease bounded and independent of page time',()=>{
  assert.equal(accruedAuthoringPoints(48900,0,0),0);
  let previous=0;
  for(const ms of [1,1000,10000,60000,1800000,86400000,1e12]){
    const n=accruedAuthoringPoints(48900,ms,2500);assert.ok(n>=previous&&n<=Math.floor(48900*.95));previous=n;
  }
  assert.equal(measuredActiveMs({active_ms:1200,clock_at:'2026-01-01T00:00:00Z',lease_until:'2026-01-01T00:00:30Z'},new Date('2026-01-02T00:00:00Z')),31200);
  assert.equal(measuredActiveMs({active_ms:1200,clock_at:'2026-01-01T00:00:00Z',lease_until:null},new Date('2026-01-02T00:00:00Z')),1200);
});

const connection=await isolatedTestDatabase(undefined,'authoring-dynamic-balance');
test('dynamic billing: one point starts, exhaustion pauses, topup resumes same checkpoint, no overdraft or duplicate settlement',{skip:!connection,timeout:120000},async()=>{
 const pool=new Pool({connectionString:connection}),owner='progress-'+randomUUID();let actor=owner;
 const files=new Map<string,Buffer>();
 const blobs:PrivateBlobs={put:async(k,b)=>{files.set(k,Buffer.from(b));},get:async k=>files.get(k)!,
   getIfExists:async k=>files.get(k)??null,getIfExistsBounded:async k=>files.get(k)??null,exists:async k=>files.has(k),delete:async k=>{files.delete(k);}};
 const app=createServer({pool,blobs,allowedOrigin:'http://bondbuddy.test',principal:async()=>({userId:actor,csrfVerified:true}),enableSyntheticQueue:true,enablePaidAuthoring:true});
 const send=(method:string,url:string,payload?:any,headers:Record<string,string>={})=>app.inject({method:method as any,url,payload,headers:{origin:'http://bondbuddy.test',...headers}});
 const ok=(r:any)=>{assert.ok(r.statusCode>=200&&r.statusCode<300,r.body);return r.json();};
 const create=async()=>{
   const p=ok(await send('POST','/api/v1/projects',{kind:'generation',name:'Synthetic progress',issuer_name:'Synthetic issuer',market:'sse',offering:'private',update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1',reporting_cutoff:'2026-09-30'}}));
   const b=Buffer.from('Synthetic issuer information'),d={byte_size:b.length,sha256:digest(b)};
   const u=ok(await send('POST','/api/v1/projects/'+p.project_id+'/materials/uploads',{...d,filename:'synthetic.txt',media_type:'text/plain',role:'audit'}));
   assert.equal((await send('PUT',u.upload_url,b,{'content-type':'application/octet-stream'})).statusCode,204);
   const m=ok(await send('POST','/api/v1/projects/'+p.project_id+'/materials/uploads/'+u.upload_id+'/complete',d));
   const reference=await uploadSyntheticReference(app,p.project_id);
   const i=ok(await send('POST','/api/v1/projects/'+p.project_id+'/input-revisions',{...reference,material_versions:[...reference.material_versions,{material_id:m.material_id,material_version:1}]}));
   const q=ok(await send('POST','/api/v1/projects/'+p.project_id+'/credit-quote',{input_revision:i.input_revision,input_hash:i.input_hash}));
   return await send('POST','/api/v1/runs/execute',{execution_request_id:randomUUID(),project_id:p.project_id,input_revision:i.input_revision,input_hash:i.input_hash,task_kind:'generation',input_manifest_ref:i.input_hash,storage_origin:'cloud',workspace_id:p.project_id,quote_id:q.quote.quote_id});
 };
 const charge=async(id:string)=>ok(await send('GET','/api/v1/runs/'+id+'/credit-charge'));
 const act=async(id:string,kind:string)=>send('POST','/api/v1/runs/'+id+'/'+kind,{reason:'synthetic-test'});
 const age=async(id:string)=>pool.query("UPDATE bb_authoring_progress SET clock_at=now()-interval '30 seconds',lease_until=now()+interval '30 seconds' WHERE run_id=$1",[id]);
 try{
   await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'synthetic_dynamic']);
   await publishPrices(pool,{id:'dynamic-test-v1',prices:{...INITIAL_FIXED_PRICES,new_authoring:10000},effectiveAt:'2020-01-01T00:00:00Z',actor:'test',reason:'synthetic'});
   const fund=(points:number,key:string=randomUUID())=>transaction(pool,c=>grantCredits(c,{owner,points,key,source:'purchase',expiresAt:null,actor:'test',reason:'synthetic'}));
   assert.equal((await create()).statusCode,402);
   assert.equal((await pool.query('SELECT count(*)::int n FROM bb_runs WHERE owner_user_id=$1',[owner])).rows[0].n,0);
   await fund(1);
   const r=ok(await create()),second=ok(await create());
   assert.deepEqual(await creditBalance(pool,owner),{available:1,frozen:0});
   const lease=await claim(pool),other=await claim(pool);assert.ok(lease);assert.ok(other);
   await age(r.run_id);await age(second.run_id);
   await Promise.all([renew(pool,lease),renew(pool,other)]);
   assert.deepEqual(await creditBalance(pool,owner),{available:0,frozen:0});
   const p=(await charge(r.run_id)).progress,p2=(await charge(second.run_id)).progress;
   assert.equal(BigInt(p.charged_points)+BigInt(p2.charged_points),1n);
   assert.equal(p.credit_exhausted,true);assert.equal(p2.credit_exhausted,true);
   await checkpointStage(pool,lease,'model_generation',{logical_call_id:'durable-synthetic-result'});
   assert.equal(await pauseAtCheckpoint(pool,lease),true);
   assert.equal(await pauseAtCheckpoint(pool,other),true);
   const before=(await charge(r.run_id)).progress;
   assert.equal(before.clock_running,false);
   assert.equal((await act(r.run_id,'resume')).statusCode,402);
   assert.equal(await resumePausedRun(pool,owner,r.run_id,'credits_recharged'),false);
   await pool.query("UPDATE bb_runs SET stage='awaiting_materials' WHERE id=$1",[r.run_id]);
   await pool.query("UPDATE bb_jobs SET stage='awaiting_materials' WHERE run_id=$1",[r.run_id]);
   assert.equal(await resumePausedRun(pool,owner,r.run_id,'materials_ready'),false);
   assert.equal((await pool.query('SELECT stage FROM bb_runs WHERE id=$1',[r.run_id])).rows[0].stage,'credits_exhausted');
   assert.deepEqual((await charge(r.run_id)).progress.charged_points,before.charged_points);
   actor='foreign';assert.equal((await act(r.run_id,'resume')).statusCode,404);actor=owner;
   ok(await act(second.run_id,'cancel'));
   await Promise.all([fund(7,'one-topup'),fund(7,'one-topup')]);
   assert.deepEqual(await creditBalance(pool,owner),{available:7,frozen:0});
   assert.equal(await resumePausedRun(pool,owner,r.run_id,'credits_recharged'),true);
   assert.equal((await creditBalance(pool,owner)).available,7,'requeue after payment cannot collect unfunded pre-pause excess');
   assert.equal(await resumePausedRun(pool,owner,r.run_id,'credits_recharged'),false);
   const resumed=await claim(pool);assert.ok(resumed);assert.equal(resumed.runId,r.run_id);
   assert.equal((resumed.checkpoint.stages as any).model_generation.logical_call_id,'durable-synthetic-result');
   await age(r.run_id);await renew(pool,resumed);assert.equal(await pauseAtCheckpoint(pool,resumed),true);
   assert.equal((await creditBalance(pool,owner)).available,0);
   const spent=(await charge(r.run_id)).progress.charged_points;
   assert.equal(BigInt(spent),BigInt(before.charged_points)+7n);
   await fund(20);ok(await act(r.run_id,'pause'));
   assert.equal(await resumePausedRun(pool,owner,r.run_id,'credits_recharged'),false,'manual pause prevents auto resume');
   ok(await act(r.run_id,'resume'));const saving=await claim(pool);assert.ok(saving);
   const revision=await promoteWordArtifact(pool,saving,makeSyntheticDocxFixture({text:'Synthetic revised'}),blobs,'generated_pair_v1');
   const incompleteBalance=await creditBalance(pool,owner);
   await assert.rejects(finish(pool,saving,'succeeded',{artifactId:revision.artifactId,artifactVersion:1,blobs}),{code:'DELIVERY_FAILED'});
   assert.deepEqual(await creditBalance(pool,owner),incompleteBalance,'incomplete delivery cannot collect the remaining price');
   const clean=await promoteWordArtifact(pool,saving,makeSyntheticDocxFixture({text:'Synthetic clean'}),blobs,'generated_pair_v1');
   await checkpointStage(pool,saving,'word_delivery_pair',{revision_artifact_id:revision.artifactId,clean_artifact_id:clean.artifactId});
   assert.equal((await finish(pool,saving,'succeeded',{artifactId:revision.artifactId,artifactVersion:1,blobs})).state,'paused');
   assert.equal((await creditBalance(pool,owner)).available,0);
   await fund(10000);assert.equal(await resumePausedRun(pool,owner,r.run_id,'credits_recharged'),true);
   const delivery=await claim(pool);assert.ok(delivery);
   assert.equal((delivery.checkpoint.stages as any).word_delivery_pair.clean_artifact_id,clean.artifactId);
   await finish(pool,delivery,'succeeded',{artifactId:revision.artifactId,artifactVersion:1,blobs});
   assert.equal((await charge(r.run_id)).progress.charged_points,'10000');
   assert.equal((await act(r.run_id,'cancel')).statusCode,409);
   const sum=(await pool.query("SELECT sum(points)::int n FROM bb_credit_events WHERE run_id=$1 AND kind='settle'",[r.run_id])).rows[0].n;
   assert.equal(sum,10000);
   assert.equal((await auditCredits(pool)).consistent,true);
   const balance=await creditBalance(pool,owner);
   await correctSettlement(pool,{runId:r.run_id,actor:'test',reason:'correction'});
   await correctSettlement(pool,{runId:r.run_id,actor:'test',reason:'correction'});
   assert.equal((await creditBalance(pool,owner)).available,balance.available+10000);
   const failure=ok(await create()),failureLease=await claim(pool);assert.ok(failureLease);
   const beforeFailure=(await creditBalance(pool,owner)).available;
   await age(failure.run_id);await renew(pool,failureLease);
   assert.ok((await creditBalance(pool,owner)).available<beforeFailure);
   await finish(pool,failureLease,'failed',{errorCode:'WORD_QUALITY_REJECTED'});
   assert.equal((await creditBalance(pool,owner)).available,beforeFailure);
   assert.equal((await charge(failure.run_id)).progress.charged_points,'0');
   assert.equal((await auditCredits(pool)).consistent,true);
   // Synthetic protected operator receipt; provider reuse authorization itself
   // is exercised by file-authoring.pg.test. A checkpoint flag alone is denied.
   const failed=(await pool.query('SELECT * FROM bb_runs WHERE id=$1',[failure.run_id])).rows[0];
   const receipt={actor:'synthetic-delivery-repair',attempt_id:'synthetic-completed-attempt',
     policy:'generated_pair_v1',failure_event_seq:String(failed.event_cursor)};
   await pool.query("UPDATE bb_jobs SET checkpoint=jsonb_set(checkpoint,'{word_pair_delivery_recovery}',$2::jsonb,true) WHERE run_id=$1",[failure.run_id,JSON.stringify(receipt)]);
   const debit=()=>transaction(pool,async c=>debitAuthoringCredits(c,(await c.query('SELECT * FROM bb_runs WHERE id=$1',[failure.run_id])).rows[0],Number.MAX_SAFE_INTEGER));
   assert.notEqual(await debit(),null,'a flag without the protected authorization cannot bypass settlement');
   const seq=BigInt(failed.event_cursor)+1n;
   await pool.query(`INSERT INTO bb_run_events(id,owner_user_id,run_id,seq,trace_id,type,state,stage,payload)
     VALUES($1,$2,$3,$4,$3,'run.state_changed','queued','queued',$5)`,[randomUUID(),owner,failure.run_id,seq.toString(),{reason:'word_pair_delivery_requeued',...receipt}]);
   await pool.query("UPDATE bb_runs SET state='queued',stage='queued',event_cursor=$2 WHERE id=$1",[failure.run_id,seq.toString()]);
   await pool.query("UPDATE bb_jobs SET state='queued',stage='queued',error_code=NULL WHERE run_id=$1",[failure.run_id]);
   const moneyBefore=await creditBalance(pool,owner);
   const eventsBefore=(await pool.query('SELECT count(*)::int n FROM bb_credit_events WHERE run_id=$1',[failure.run_id])).rows[0].n;
   assert.equal(await debit(),null);
   await pool.query("UPDATE bb_jobs SET checkpoint=jsonb_set(checkpoint,'{word_pair_delivery_recovery,actor}','\"wrong-actor\"'::jsonb) WHERE run_id=$1",[failure.run_id]);
   assert.notEqual(await debit(),null,'authorization must bind the same actor');
   await pool.query("UPDATE bb_jobs SET checkpoint=jsonb_set(checkpoint,'{word_pair_delivery_recovery}',$2::jsonb) WHERE run_id=$1",[failure.run_id,JSON.stringify(receipt)]);
   const recovered=await claim(pool);assert.ok(recovered);assert.equal(recovered.runId,failure.run_id);
   const recoveredRevision=await promoteWordArtifact(pool,recovered,makeSyntheticDocxFixture({text:'Synthetic recovered revision'}),blobs,'generated_pair_v1');
   const recoveredClean=await promoteWordArtifact(pool,recovered,makeSyntheticDocxFixture({text:'Synthetic recovered clean'}),blobs,'generated_pair_v1');
   await checkpointStage(pool,recovered,'word_delivery_pair',{revision_artifact_id:recoveredRevision.artifactId,clean_artifact_id:recoveredClean.artifactId});
   assert.equal((await finish(pool,recovered,'succeeded',{artifactId:recoveredRevision.artifactId,artifactVersion:1,blobs})).state,'succeeded');
   assert.deepEqual(await creditBalance(pool,owner),moneyBefore,'delivery recovery preserves the full prior refund');
   assert.equal((await pool.query('SELECT count(*)::int n FROM bb_credit_events WHERE run_id=$1',[failure.run_id])).rows[0].n,eventsBefore);
   assert.equal((await charge(failure.run_id)).progress.charged_points,'0');
   assert.equal((await auditCredits(pool)).consistent,true);
   await assert.rejects(finish(pool,recovered,'succeeded',{artifactId:recoveredRevision.artifactId,artifactVersion:1,blobs}),{code:'ALREADY_TERMINAL'});

 }finally{await app.close();await pool.end();}
});
