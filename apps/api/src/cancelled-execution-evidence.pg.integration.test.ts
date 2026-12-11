import {recordModelExecutionEvent} from './model-execution-events.js';
// Synthetic cancellation races on an isolated PostgreSQL clone. No supplier calls.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { test } from 'node:test';
import { Pool } from 'pg';
import { digest, type PrivateBlobs } from './data.js';
import { isolatedTestDatabase } from './test-database.js';
import { executionEvidenceLeaseHash } from './execution-evidence-lease.js';
import { recordCodexExecLog } from './exec-logs.js';
import { recordModelAttemptRuntime, type ProviderCallIntent, type ModelAttemptRuntime } from './provider-results.js';
import { recordPotentialCall, type Lease } from './queue.js';

const connection = await isolatedTestDatabase('BB_TEST_CANCEL_EVIDENCE_DATABASE_URL');
const runtime: ModelAttemptRuntime = { adapter:'codex_exec',adapter_version:'synthetic-cancel-v1',model_provider:'synthetic',
  model_config_version:'synthetic-cancel-v1',provider_request_id_status:'unknown',framework_thread_id:'synthetic-thread',
  started_at:'2026-12-11T00:00:00.000Z',duration_ms:1000,exit_code:null,exit_signal:'SIGTERM',finish_reason:'interrupted',
  error_code:'MODEL_CANCELLED',tool_attempts:1,pricing_status:'unknown' };

test('original execution may finalize cancelled diagnostics without reviving the task', {skip:!connection}, async t => {
  const pool = new Pool({connectionString:connection});
  async function fixture(bound=true) {
    const owner=randomUUID(),project=randomUUID(),run=randomUUID(),job=randomUUID(),token=randomUUID(),call=randomUUID();
    await pool.query("INSERT INTO bb_projects(id,owner_user_id,name,kind) VALUES($1,$2,'synthetic cancellation','update')",[project,owner]);
    await pool.query(`INSERT INTO bb_input_revisions(project_id,revision,owner_user_id,draft_revision,input_hash,manifest,material_versions,requirement_message_ids)
      VALUES($1,1,$2,1,$3,'{}','[]','[]')`,[project,owner,'a'.repeat(64)]);
    await pool.query(`INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,task_kind,request_hash,state)
      VALUES($1,$2,$3,1,$4,$1,'update',$4,'running')`,[run,owner,project,'a'.repeat(64)]);
    await pool.query(`INSERT INTO bb_jobs(id,owner_user_id,run_id,job_type,subtype,state,lease_token,lease_until,attempts)
      VALUES($1,$2,$3,'update','synthetic','running',$4,now()+interval '60 seconds',1)`,[job,owner,run,token]);
    await pool.query(`INSERT INTO bb_model_call_attempts(id,owner_user_id,job_id,logical_call_id,attempt_no,status,model_id,evidence_lease_sha256,evidence_job_attempt)
      VALUES($1,$2,$3,'synthetic-call',1,'pending_reconcile','synthetic',$4,$5)`,[call,owner,job,bound?executionEvidenceLeaseHash(token):null,bound?1:null]);
    const lease:Lease={owner,jobId:job,runId:run,token,attempts:1,checkpoint:{}};
    const intent:ProviderCallIntent={owner_user_id:owner,project_id:project,run_id:run,job_id:job,trace_id:run,
      logical_call_id:'synthetic-call',call_id:call,attempt_no:1,model_id:'synthetic',model_config_version:'synthetic-cancel-v1',prompt_snapshot_ref:'synthetic-prompt'};
    const objects=new Map<string,Buffer>();
    const blobs:PrivateBlobs={async put(k,b){objects.set(k,Buffer.from(b));},async get(k){const b=objects.get(k);if(!b)throw Error('missing');return Buffer.from(b);},
      async getIfExists(k){return objects.get(k)??null;},async getIfExistsBounded(k,max){const b=objects.get(k);return b&&b.length<=max?b:null;},
      async exists(k){return objects.has(k);},async delete(k){objects.delete(k);}};
    return {lease,intent,blobs,objects};
  }
  async function cancel(f:Awaited<ReturnType<typeof fixture>>) {
    const c=await pool.connect();
    try { await c.query('BEGIN');await c.query("UPDATE bb_runs SET state='cancelled',updated_at=now() WHERE id=$1",[f.lease.runId]);
      await c.query("UPDATE bb_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=now() WHERE id=$1",[f.lease.jobId]);await c.query('COMMIT');
    } catch(e) {await c.query('ROLLBACK');throw e;} finally {c.release();}
  }
  const bytes=Buffer.from('[stdout]\n{"type":"item.completed","item":{"type":"command_execution","exit_code":1}}\n');
  const save=(f:Awaited<ReturnType<typeof fixture>>,l=f.lease,i=f.intent)=>recordCodexExecLog(pool,f.blobs,l,i,bytes,{truncated:false});
  try {
    await t.test('intent creation binds actual lease provenance before a call',async()=>{
      const f=await fixture();
      const id=await recordPotentialCall(pool,f.lease,'synthetic-new',1,{modelId:'synthetic'});
      const row=(await pool.query('SELECT evidence_lease_sha256,evidence_job_attempt FROM bb_model_call_attempts WHERE id=$1',[id])).rows[0];
      assert.equal(row.evidence_lease_sha256.trim(),executionEvidenceLeaseHash(f.lease.token));assert.equal(row.evidence_job_attempt,1);
    });
    await t.test('cancellation before close retains immutable log and interrupted runtime only',async()=>{
      const f=await fixture();await cancel(f);
      assert.equal((await save(f)).sha256,digest(bytes));
      const event={event_seq:1,observed_at:new Date().toISOString(),event_type:'item.completed' as const,item_id:'command-1',preceding_request_seq:1,
        payload:{item_type:'command_execution',command_summary:'cat',command_sha256:digest('cat input.json'),targets:['input.json'],exit_code:0,output_bytes:10}};
      await recordModelExecutionEvent(pool,f.lease,f.intent,event);await recordModelExecutionEvent(pool,f.lease,f.intent,event);
      await recordModelExecutionEvent(pool,f.lease,f.intent,{...event,event_seq:2,payload:{targets:['scratch/财务映射.json'],paths:['scratch/财务映射.json']}});
      assert.equal((await pool.query('SELECT count(*)::int n FROM bb_model_execution_events WHERE attempt_id=$1',[f.intent.call_id])).rows[0].n,2);
      await assert.rejects(recordModelExecutionEvent(pool,f.lease,f.intent,{...event,payload:{command:'private script'}}));
      for(const payload of [{targets:['private material body']},{stage:'private text'},{output_bytes:-1},{trace_complete:'yes'},{error_codes:['private text']}])
        await assert.rejects(recordModelExecutionEvent(pool,f.lease,f.intent,{...event,payload}));
      await assert.rejects(recordModelExecutionEvent(pool,f.lease,f.intent,{...event,payload:{...event.payload,exit_code:1}}),{code:'IDEMPOTENCY_CONFLICT'});
      await assert.rejects(recordModelExecutionEvent(pool,{...f.lease,token:randomUUID()},f.intent,{...event,event_seq:2}),{code:'CAPABILITY_NOT_READY'});

      assert.equal((await recordModelAttemptRuntime(pool,f.lease,f.intent,runtime)).idempotent,false);
      assert.equal((await save(f)).idempotent,true);
      assert.equal((await recordModelAttemptRuntime(pool,f.lease,f.intent,runtime)).idempotent,true);
      await assert.rejects(recordModelAttemptRuntime(pool,f.lease,f.intent,{...runtime,exit_signal:'SIGKILL'}),{code:'IDEMPOTENCY_CONFLICT'});
      await assert.rejects(recordCodexExecLog(pool,f.blobs,f.lease,f.intent,Buffer.from('replacement'),{truncated:false}),{code:'IDEMPOTENCY_CONFLICT'});
      const row=(await pool.query(`SELECT r.state AS run_state,j.state AS job_state,j.lease_token,a.status,
        (SELECT count(*)::int FROM bb_provider_call_observations WHERE attempt_id=a.id) observations,
        (SELECT count(*)::int FROM bb_provider_result_refs WHERE attempt_id=a.id) results
        FROM bb_runs r JOIN bb_jobs j ON j.run_id=r.id JOIN bb_model_call_attempts a ON a.job_id=j.id WHERE a.id=$1`,[f.intent.call_id])).rows[0];
      assert.deepEqual(row,{run_state:'cancelled',job_state:'cancelled',lease_token:null,status:'pending_reconcile',observations:0,results:0});
      await assert.rejects(recordPotentialCall(pool,f.lease,'late-call',1),{code:'ALREADY_TERMINAL'});
    });
    await t.test('cancellation while Blob upload is in flight still retains the log reference',async()=>{
      const f=await fixture(),put=f.blobs.put.bind(f.blobs);f.blobs.put=async(k,b,type)=>{await put(k,b,type);await cancel(f);};
      assert.equal((await save(f)).idempotent,false);
    });
    await t.test('concurrent conflicting uploads cannot overwrite the winning log bytes',async()=>{
      const f=await fixture();await cancel(f);
      let uploads=0,release!:()=>void;const both=new Promise<void>(resolve=>{release=resolve;});
      const put=f.blobs.put.bind(f.blobs);f.blobs.put=async(k,b,type)=>{await put(k,b,type);if(++uploads===2)release();await both;};
      const results=await Promise.allSettled([save(f),recordCodexExecLog(pool,f.blobs,f.lease,f.intent,Buffer.from('other evidence'),{truncated:false})]);
      assert.equal(results.filter(x=>x.status==='fulfilled').length,1);
      const row=(await pool.query('SELECT object_key,sha256 FROM bb_codex_exec_logs WHERE attempt_id=$1',[f.intent.call_id])).rows[0];
      assert.equal(digest(await f.blobs.get(row.object_key)),row.sha256.trim());
      const failed=results.find(x=>x.status==='rejected') as PromiseRejectedResult;assert.equal(failed.reason.code,'IDEMPOTENCY_CONFLICT');
    });
    await t.test('wrong token/owner/project/job/attempt and an older execution cannot write after cancellation',async()=>{
      const f=await fixture();await cancel(f);
      await assert.rejects(save(f,{...f.lease,token:randomUUID()}),{code:'CAPABILITY_NOT_READY'});
      await assert.rejects(save(f,{...f.lease,owner:randomUUID()}),{code:'NOT_FOUND'});
      await assert.rejects(save(f,f.lease,{...f.intent,project_id:randomUUID()}),{code:'NOT_FOUND'});
      await assert.rejects(save(f,f.lease,{...f.intent,job_id:randomUUID()}),{code:'NOT_FOUND'});
      await assert.rejects(save(f,f.lease,{...f.intent,call_id:randomUUID()}),{code:'NOT_FOUND'});
      await assert.rejects(save(f,f.lease,{...f.intent,attempt_no:2}),{code:'NOT_FOUND'});
      await pool.query('UPDATE bb_jobs SET attempts=2 WHERE id=$1',[f.lease.jobId]);
      await assert.rejects(save(f),{code:'CAPABILITY_NOT_READY'});assert.equal(f.objects.size,0);
    });
    await t.test('unbound history, expired grace, other terminal states and success runtime fail closed',async()=>{
      const legacy=await fixture(false);await cancel(legacy);await assert.rejects(save(legacy),{code:'CAPABILITY_NOT_READY'});
      const old=await fixture();await cancel(old);await pool.query("UPDATE bb_jobs SET updated_at=now()-interval '11 minutes' WHERE id=$1",[old.lease.jobId]);await assert.rejects(save(old),{code:'CAPABILITY_NOT_READY'});
      const f=await fixture();await cancel(f);await assert.rejects(recordModelAttemptRuntime(pool,f.lease,f.intent,{...runtime,error_code:null}),{code:'CAPABILITY_NOT_READY'});
      for(const state of ['failed','rejected']){
        await pool.query('UPDATE bb_runs SET state=$2 WHERE id=$1',[f.lease.runId,state]);await assert.rejects(save(f),{code:'CAPABILITY_NOT_READY'});
      }
    });
  } finally {await pool.end();}
});
