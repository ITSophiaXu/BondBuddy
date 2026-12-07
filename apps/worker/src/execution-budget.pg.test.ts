import assert from 'node:assert/strict';
import {test} from 'node:test';
import {Pool} from 'pg';
import {createServer} from '@bondbuddy/api';
import {uid,type PrivateBlobs} from '@bondbuddy/api/data';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {claim,checkpointStage,pauseRun,recordPotentialCall,remainingRunExecutionMs,RUN_ACTIVE_EXECUTION_LIMIT_MS,resumePausedRun} from '@bondbuddy/api/queue';
import {uploadSyntheticAudit,uploadSyntheticReference} from '@bondbuddy/api/test-authoring-source';
import {runPipelineOnce,wordDeliveryStage,type RunStage} from './run-pipeline.js';
import {makeWorkerDocxFixture} from './docx-test-fixture.js';
import {isolatedTestDatabase} from './test-database.js';
import {WorkerRuntime} from './runtime.js';

const database=await isolatedTestDatabase(undefined,'execution-budget');

test('a busy direct slot leaves an ordinary update slot available', {skip:!database,timeout:30_000}, async()=>{
  const pool=new Pool({connectionString:database}), owner=uid(), origin='http://bondbuddy.test';
  const app=createServer({pool,allowedOrigin:origin,principal:async()=>({userId:owner,csrfVerified:true}),enableSyntheticQueue:true});
  const post=async(url:string,payload:object,status:number)=>{
    const r=await app.inject({method:'POST',url,headers:{origin},payload});
    assert.equal(r.statusCode,status,r.body);
    return r.json();
  };
  const submit=async(direct:boolean)=>{
    const {project_id}=await post('/api/v1/projects',{name:'Synthetic direct slot',kind:'update',issuer_name:null,market:null,offering:null},201);
    const {input_hash}=await post(`/api/v1/projects/${project_id}/input-revisions`,
      {draft_revision:1,material_versions:[],requirement_message_ids:[]},201);
    const {run_id}=await post('/api/v1/runs/execute',{execution_request_id:uid(),project_id,input_revision:1,input_hash,
      task_kind:'update',input_manifest_ref:'synthetic',storage_origin:'cloud',workspace_id:'synthetic'},202);
    if(direct) await pool.query("UPDATE bb_jobs SET job_type='update_direct' WHERE run_id=$1",[run_id]);
    return run_id as string;
  };
  let release!:()=>void;
  const held=new Promise<void>(resolve=>{release=resolve;});
  const entered=new Set<string>();
  const waitFor=async(id:string)=>{
    const end=Date.now()+10_000;
    while(!entered.has(id) && Date.now()<end) await new Promise(resolve=>setTimeout(resolve,25));
    assert.ok(entered.has(id),'slot should claim the submitted run');
  };
  let worker:WorkerRuntime|undefined;
  try {
    const busy=await submit(true), queued=await submit(true), ordinary=await submit(false);
    worker=new WorkerRuntime({pool,blobs:{} as PrivateBlobs,kinds:['run'],runKinds:['update','update_direct'],concurrency:2,
      directUpdateSlots:1,interactiveSlots:0,parseSlots:0,pollMs:25,drainMs:1000,runStages:[{name:'input_lock',run:async ctx=>{
        entered.add(ctx.run.id);
        if(ctx.run.id===busy) await held;
        return {kind:'pause',stage:'capability_not_ready',reason:'synthetic_slot_check'};
      }}]}).start();
    await Promise.all([waitFor(busy),waitFor(ordinary)]);
    assert.equal(entered.has(queued),false);
    release();
    await waitFor(queued);
  } finally {release();await worker?.stop();await app.close();await pool.end();}
});

test('120-minute execution budget excludes waiting, rejects new calls and permits completed delivery',
  {skip:!database,timeout:60000},async()=>{
    const pool=new Pool({connectionString:database});
    const stored=new Map<string,Buffer>();
    const blobs:PrivateBlobs={put:async(key,bytes)=>{stored.set(key,bytes);},get:async key=>stored.get(key)!,getIfExists:async key=>stored.get(key)??null,
      getIfExistsBounded:async key=>stored.get(key)??null,exists:async key=>stored.has(key),delete:async key=>{stored.delete(key);}};
    const owner=`budget-${uid()}`;
    const app=createServer({pool,blobs,allowedOrigin:'http://bondbuddy.test',principal:async()=>({userId:owner,csrfVerified:true}),enableSyntheticQueue:true});
    const send=(method:string,url:string,payload?:unknown)=>app.inject({method:method as any,url,headers:{origin:'http://bondbuddy.test'},payload:payload as any});
    try{
      const created=await send('POST','/api/v1/projects',{name:'Synthetic execution budget',kind:'update',issuer_name:'合成企业',market:'sse',offering:'private',update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1'}});
      assert.equal(created.statusCode,201,created.body);
      const project=created.json().project_id;
      const audit=await uploadSyntheticAudit(app,project);
      const material=await uploadSyntheticReference(app,project);
      const input=await send('POST',`/api/v1/projects/${project}/input-revisions`,{...material,material_versions:[...material.material_versions,audit]});
      assert.equal(input.statusCode,201,input.body);
      const started=await send('POST','/api/v1/runs/execute',{execution_request_id:uid(),project_id:project,input_revision:1,input_hash:input.json().input_hash,task_kind:'update',input_manifest_ref:'synthetic',storage_origin:'cloud',workspace_id:'synthetic'});
      assert.equal(started.statusCode,202,started.body);
      const runId=started.json().run_id;
      await pool.query("UPDATE bb_jobs SET created_at=now()-interval '2 hours' WHERE run_id=$1",[runId]);
      const first=await claim(pool);
      assert.equal(first?.runId,runId);
      assert.ok(await remainingRunExecutionMs(pool,first!)>119*60*1000);
      // Both workers have the same lease clock. Only direct jobs get the larger budget.
      await pool.query("UPDATE bb_jobs SET job_type='update_direct', active_execution_ms=$2 WHERE id=$1",
        [first!.jobId, 120 * 60_000]);
      const directRemaining = await remainingRunExecutionMs(pool, first!);
      assert.ok(directRemaining > 29 * 60_000 && directRemaining <= 30 * 60_000,
        `direct update should have 30 minutes remaining after 120 minutes, got ${directRemaining} ms`);
      await pool.query("UPDATE bb_jobs SET job_type='update', active_execution_ms=0 WHERE id=$1", [first!.jobId]);
      await pool.query('UPDATE bb_jobs SET active_started_at=now()-interval \'20 minutes\' WHERE id=$1',[first!.jobId]);
      const beforePause=await remainingRunExecutionMs(pool,first!);
      assert.ok(beforePause<=100*60*1000 && beforePause>99*60*1000);
      await pauseRun(pool,first!,'awaiting_materials','material_parse_pending');
      const paused=(await pool.query('SELECT active_execution_ms,active_started_at FROM bb_jobs WHERE id=$1',[first!.jobId])).rows[0];
      assert.equal(paused.active_started_at,null);
      await pool.query('UPDATE bb_jobs SET updated_at=now()-interval \'2 hours\' WHERE id=$1',[first!.jobId]);
      await resumePausedRun(pool,owner,runId,'materials_ready');
      await pool.query('UPDATE bb_jobs SET active_execution_ms=$2 WHERE id=$1',[first!.jobId,RUN_ACTIVE_EXECUTION_LIMIT_MS]);
      let modelStageStarted=false;
      const stage:RunStage={name:'model_generation',run:async ctx=>{
        modelStageStarted=true;
        await checkpointStage(ctx.pool,ctx.lease,'completed_model',{saved:true});
        await recordPotentialCall(ctx.pool,ctx.lease,'new-provider-call',1);
        return {kind:'fail',code:'DATA_UNAVAILABLE'};
      }};
      assert.equal(await runPipelineOnce({pool,blobs,stages:[stage]}),'failed');
      assert.equal(modelStageStarted,true);
      const final=(await pool.query('SELECT state,error_code,checkpoint FROM bb_jobs WHERE id=$1',[first!.jobId])).rows[0];
      assert.equal(final.state,'failed');
      assert.equal(final.error_code,'TASK_EXECUTION_TIME_LIMIT');
      assert.equal(final.checkpoint.stages.completed_model.saved,true);
      assert.equal((await pool.query('SELECT count(*)::int AS n FROM bb_model_call_attempts WHERE job_id=$1',[first!.jobId])).rows[0].n,0);

      const next=await send('POST','/api/v1/runs/execute',{execution_request_id:uid(),project_id:project,input_revision:1,input_hash:input.json().input_hash,task_kind:'update',input_manifest_ref:'synthetic',storage_origin:'cloud',workspace_id:'synthetic'});
      assert.equal(next.statusCode,202,next.body);
      const savedModel:RunStage={name:'model_generation',run:async()=>({kind:'done',checkpoint:{saved:true},value:{ready:true}})};
      const word=wordDeliveryStage(async()=>makeWorkerDocxFixture({externalLink:false}));
      const delivered=await runPipelineOnce({pool,blobs,stages:[savedModel,word],afterStage:async(name,lease)=>{
        if(name==='model_generation')await pool.query('UPDATE bb_jobs SET active_execution_ms=$2 WHERE id=$1',[lease.jobId,RUN_ACTIVE_EXECUTION_LIMIT_MS]);
      }});
      assert.equal(delivered,'succeeded','a saved model result must still reach Word delivery after the budget');
    }finally{await app.close();await pool.end();}
  });
