// [Phase 4/4] Chapter calls share one job: their outcomes are settled per call, never by pausing or failing
// the job, within the unknown-usage disposition limits of the whole-document automatic retries.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Pool } from 'pg';
import { createServer } from '@bondbuddy/api';
import { digest,uid,type PrivateBlobs } from '@bondbuddy/api/data';
import { saveSnapshotRef } from '@bondbuddy/api/observability';
import { uploadSyntheticAudit, uploadSyntheticReference } from '@bondbuddy/api/test-authoring-source';
import { emptyUpdateDetails,reportingWindow,FILE_AUTHORING_CHAPTER_DISPOSITIONS } from '@bondbuddy/contracts';
import { claim as claimRun,recordPotentialCall } from '@bondbuddy/api/queue';
import { recordWorkerHeartbeat } from '@bondbuddy/api/trial-guard';
import { recordModelAttemptRuntime,recordProviderCallObservation,type ProviderCallObservation } from '@bondbuddy/api/provider-results';
import { isolatedTestDatabase } from './test-database.js';

const configured=!!process.env.BB_TEST_DATABASE_URL;
const authoringKinds=['update','update_direct'] as const;

test('chapter call outcomes are settled per call within the unknown-usage limits; whole documents still pause',
  {skip:!configured,timeout:600000},async t=>{
  const connection=await isolatedTestDatabase(undefined,'file-authoring-chapter-calls');
  const pool=new Pool({connectionString:connection}),owner=`chapter-${uid()}`,objects=new Map<string,Buffer>();
  t.after(()=>pool.end());
  const blobs:PrivateBlobs={put:async(k,b)=>{objects.set(k,b);},get:async k=>objects.get(k)!,getIfExists:async k=>objects.get(k)??null,
    getIfExistsBounded:async k=>objects.get(k)??null,exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);}};
  const app=createServer({pool,blobs,allowedOrigin:'http://bondbuddy.test',principal:async()=>({userId:owner,csrfVerified:true}),enableSyntheticQueue:true});
  const send=(method:string,url:string,payload?:unknown)=>app.inject({method:method as any,url,headers:{origin:'http://bondbuddy.test'},payload:payload as any});
  await pool.query('INSERT INTO bb_users(id,username) VALUES($1,$2)',[owner,'chapter_'+uid().slice(0,8)]);
  process.env.BB_DIRECT_DOCX_WORKER_GROUP='synthetic-chapters';
  process.env.BB_DIRECT_DOCX_HEARTBEAT_MAX_AGE_SECONDS='300';
  await recordWorkerHeartbeat(pool,{workerId:'synthetic-chapters_worker',startedAt:new Date(),kinds:['run'],runKinds:authoringKinds,concurrency:1});

  async function startRun(){
    const p=await send('POST','/api/v1/projects',{name:'Synthetic chapters',kind:'update',issuer_name:'合成企业',market:'sse',offering:'private',
      update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1',target_reporting_periods:reportingWindow('sse','private','2025-12-31')}});
    assert.equal(p.statusCode,201,p.body);
    const project=p.json().project_id,audit=await uploadSyntheticAudit(app,project),materials=await uploadSyntheticReference(app,project);
    const current=await send('GET',`/api/v1/projects/${project}`);
    const aligned=await app.inject({method:'PATCH',url:`/api/v1/projects/${project}`,headers:{origin:'http://bondbuddy.test','if-match':String(current.json().draft_revision)},
      payload:{update_details:{...current.json().update_details,source_prospectuses:current.json().update_details.source_prospectuses.map((source:object)=>({...source,
        issuer_name:'合成企业',relation:'same_issuer',update_confirmation:{same_offering:true,target_issuer_name:'合成企业',target_market:'sse',target_offering:'private'}}))}}});
    assert.equal(aligned.statusCode,200,aligned.body);
    const input=await send('POST',`/api/v1/projects/${project}/input-revisions`,{...materials,draft_revision:aligned.json().draft_revision,material_versions:[...materials.material_versions,audit]});
    assert.equal(input.statusCode,201,input.body);
    const started=await send('POST','/api/v1/runs/execute',{execution_request_id:uid(),project_id:project,input_revision:1,input_hash:input.json().input_hash,
      task_kind:'update',input_manifest_ref:'synthetic',storage_origin:'cloud',workspace_id:'synthetic'});
    assert.equal(started.statusCode,202,started.body);
    const lease=await claimRun(pool,300,{runKinds:authoringKinds});assert.ok(lease);assert.equal(lease.runId,started.json().run_id);
    const job=(await pool.query('SELECT job_type FROM bb_jobs WHERE id=$1',[lease.jobId])).rows[0];
    assert.equal(job.job_type,'update_direct');
    return {lease,project};
  }
  type Lease=NonNullable<Awaited<ReturnType<typeof claimRun>>>;
  let snapshotVersion=0;
  async function observe(lease:Lease,project:string,logical:string,error:string,outcome:'pending_reconcile'|'failed'){
    const content=Buffer.from('synthetic chapter prompt'),objectKey=`users/${owner}/projects/${project}/snapshots/${uid()}`;
    await blobs.put(objectKey,content,'text/plain');
    const prompt=await saveSnapshotRef(pool,{owner,projectId:project,runId:lease.runId,kind:'model_request',version:++snapshotVersion,objectKey,sha256:digest(content),redactionVersion:'synthetic_v1',blobs});
    const attempt=await recordPotentialCall(pool,lease,logical,1,{modelId:'synthetic',promptSnapshotId:prompt});
    const intent={owner_user_id:owner,project_id:project,run_id:lease.runId,trace_id:lease.runId,job_id:lease.jobId,
      logical_call_id:logical,attempt_no:1,call_id:attempt,model_id:'synthetic',model_config_version:'synthetic-v1',prompt_snapshot_ref:prompt};
    const finish=error==='MODEL_PROVIDER_OUTPUT_LIMIT'?'max_output_tokens':'turn_failed';
    await recordModelAttemptRuntime(pool,lease,intent,{adapter:'codex_exec',adapter_version:'codex-file-authoring-2',model_provider:'deepseek',
      model_config_version:'synthetic-v1',provider_request_id_status:'unknown',framework_thread_id:null,started_at:new Date().toISOString(),
      duration_ms:1000,exit_code:1,exit_signal:null,finish_reason:finish,error_code:error,tool_attempts:3,pricing_status:'unknown'});
    const observation:ProviderCallObservation={...intent,provider_request_id:null,finish_reason:finish,outcome,
      usage:{status:'unknown',input_tokens:null,output_tokens:null,cached_input_tokens:null,reasoning_tokens:null,total_tokens:null},
      error_code:error,result_ref:null,result_sha256:null,result_schema_version:null,result_byte_size:null};
    await recordProviderCallObservation(pool,blobs,observation,()=>true,{lease,source:'provider'});
    return attempt;
  }
  const state=async(lease:Lease)=>{
    const row=(await pool.query('SELECT state,stage,lease_token,checkpoint FROM bb_jobs WHERE id=$1',[lease.jobId])).rows[0];
    return {...row,running:row.state==='running'&&row.lease_token===lease.token};
  };
  const attemptStatus=async(id:string)=>(await pool.query('SELECT status FROM bb_model_call_attempts WHERE id=$1',[id])).rows[0].status;
  // Unknown-usage attempts that still need reconciliation (the queue's predicate for this case).
  const pendingReconciliation=async(lease:Lease)=>Number((await pool.query(`SELECT count(*) FROM bb_model_call_attempts a JOIN bb_jobs j ON j.id=a.job_id
    WHERE a.job_id=$1 AND (a.status='pending_reconcile'
      OR (a.status='failed' AND NOT (COALESCE(j.checkpoint->'operator_reconciliations','{}'::jsonb) ? a.id::text)))`,[lease.jobId])).rows[0].count);

  // 1. Output limit on one chapter while others are in flight: the job keeps its lease; the call is disposed.
  const run=await startRun();
  const c11=await observe(run.lease,run.project,'docir-c11-a1','MODEL_PROVIDER_OUTPUT_LIMIT','pending_reconcile');
  let job=await state(run.lease);
  assert.ok(job.running,'a chapter output limit never pauses the job (siblings keep running)');
  assert.equal(await attemptStatus(c11),'failed');
  assert.deepEqual({...job.checkpoint.operator_reconciliations[c11]},{actor:'worker_file_authoring_chapter',reason_code:'file_authoring_chapter_auto_retry',
    attempt_id:c11,logical_call_id:'docir-c11-a1',decision:'retry_unknown_usage',recovery_state:'running',error_code:'MODEL_PROVIDER_OUTPUT_LIMIT'});
  assert.equal(job.checkpoint.deferred_provider_calls[c11].status,'failed');
  assert.equal(await pendingReconciliation(run.lease),0,'a disposed chapter call never blocks finish or Word promotion');

  // 2. A failed chapter call with unknown usage is disposed too; the job keeps running.
  const c05=await observe(run.lease,run.project,'docir-c05-a1','MODEL_TURN_FAILED','failed');
  job=await state(run.lease);
  assert.ok(job.running);
  assert.equal(job.checkpoint.operator_reconciliations[c05].reason_code,'file_authoring_chapter_auto_retry');

  // 3. The same chapter gets at most perChapter dispositions; the next unknown outcome fails the run.
  assert.equal(FILE_AUTHORING_CHAPTER_DISPOSITIONS.perChapter,2);
  await observe(run.lease,run.project,'docir-c11-a2','MODEL_TIMEOUT','pending_reconcile');
  assert.ok((await state(run.lease)).running);
  await observe(run.lease,run.project,'docir-c11-a3','MODEL_PROVIDER_OUTPUT_LIMIT','pending_reconcile');
  job=await state(run.lease);
  assert.equal(job.state,'failed');
  const exhausted=(await pool.query("SELECT payload FROM bb_run_events WHERE run_id=$1 AND payload->>'reason'='file_authoring_chapter_retries_exhausted'",[run.lease.runId])).rows;
  assert.equal(exhausted.length,1);

  // 4. Per run: perRun dispositions across chapters, the next fails the run.
  const second=await startRun();
  for(let n=0;n<FILE_AUTHORING_CHAPTER_DISPOSITIONS.perRun;n++){
    await observe(second.lease,second.project,`docir-c0${n}-a1`,'MODEL_PROVIDER_OUTPUT_LIMIT','pending_reconcile');
    assert.ok((await state(second.lease)).running,`disposition ${n+1} keeps the run`);
  }
  await observe(second.lease,second.project,'docir-c09-a1','MODEL_PROVIDER_OUTPUT_LIMIT','pending_reconcile');
  assert.equal((await state(second.lease)).state,'failed');

  // 5. A whole-document call keeps the single-call contract: unknown usage pauses the job for reconciliation.
  const whole=await startRun();
  await observe(whole.lease,whole.project,'file-authoring-v1','MODEL_STREAM_BROKEN','pending_reconcile');
  job=await state(whole.lease);
  assert.equal(job.state,'paused');assert.equal(job.stage,'provider_reconcile');
});
