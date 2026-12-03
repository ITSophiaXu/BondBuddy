import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import test from 'node:test';
import { Pool } from 'pg';
import { transaction } from './data.js';
import { enqueue, expireBoundedDirectRuns } from './queue.js';
import { createServer } from './server.js';
import { isolatedTestDatabase } from './test-database.js';

test('the original wall deadline closes queued and unreconciled jobs exactly once', {skip:!process.env.BB_TEST_DATABASE_URL}, async()=>{
  const pool=new Pool({connectionString:await isolatedTestDatabase(undefined,'bounded-wall-deadline')});
  const owner=randomUUID(),origin='http://bondbuddy.test';
  const app=createServer({pool,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true}),enableSyntheticQueue:true});
  async function post(url:string,payload:Record<string,unknown>) {
    const response=await app.inject({method:'POST',url,headers:{origin},payload});
    assert.equal(response.statusCode,201,response.body);
    return response.json();
  }
  try {
    const {project_id}=await post('/api/v1/projects',{name:'Synthetic deadline',kind:'update',issuer_name:null,market:null,offering:null});
    const {input_hash}=await post(`/api/v1/projects/${project_id}/input-revisions`,{draft_revision:1,material_versions:[],requirement_message_ids:[]});
    async function seed(ageMinutes:number,kind:'update_direct'|'update_direct_bounded') {
      return transaction(pool,async client=>{
        const run=(await client.query(`INSERT INTO bb_runs(id,owner_user_id,project_id,input_revision,input_hash,execution_request_id,
          task_kind,request_hash,state,created_at) VALUES($1,$2,$3,1,$4,$5,'update',$4,'queued',clock_timestamp()-$6*interval '1 minute') RETURNING *`,
          [randomUUID(),owner,project_id,input_hash,randomUUID(),ageMinutes])).rows[0];
        await enqueue(client,run,'default',kind);
        return (await client.query('SELECT id,run_id FROM bb_jobs WHERE run_id=$1',[run.id])).rows[0];
      });
    }
    const queued=await seed(61,'update_direct_bounded'),paused=await seed(61,'update_direct_bounded');
    const recent=await seed(3,'update_direct_bounded'),legacy=await seed(90,'update_direct');
    await pool.query("UPDATE bb_jobs SET state='paused',stage='provider_reconcile' WHERE id=$1",[paused.id]);
    await pool.query("UPDATE bb_runs SET state='paused',stage='provider_reconcile' WHERE id=$1",[paused.run_id]);
    const attempt=randomUUID();
    await pool.query(`INSERT INTO bb_model_call_attempts(id,owner_user_id,job_id,logical_call_id,attempt_no,status)
      VALUES($1,$2,$3,'bounded-packet-0-v1',1,'pending_reconcile')`,[attempt,owner,paused.id]);
    const counts=await Promise.all([expireBoundedDirectRuns(pool),expireBoundedDirectRuns(pool)]);
    assert.equal(counts[0]+counts[1],2);
    assert.equal(await expireBoundedDirectRuns(pool),0);
    for(const job of [queued,paused]) {
      const {rows:[result]}=await pool.query(`SELECT r.state,j.error_code,r.artifact_id,(SELECT count(*)::int FROM bb_run_events e
        WHERE e.run_id=r.id AND e.state='failed') AS failures FROM bb_runs r JOIN bb_jobs j ON j.run_id=r.id WHERE j.id=$1`,[job.id]);
      assert.deepEqual(result,{state:'failed',error_code:'TASK_EXECUTION_TIME_LIMIT',artifact_id:null,failures:1});
    }
    assert.equal((await pool.query('SELECT status FROM bb_model_call_attempts WHERE id=$1',[attempt])).rows[0].status,'pending_reconcile');
    for(const job of [recent,legacy])assert.equal((await pool.query('SELECT state FROM bb_jobs WHERE id=$1',[job.id])).rows[0].state,'queued');
  } finally { await app.close(); await pool.end(); }
});
