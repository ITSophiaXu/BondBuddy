// Runs the real worker error router and real queue metadata validation.
// Only job lifecycle persistence and performance tracing are replaced with spies.
import assert from 'node:assert/strict';
import {after,mock,test} from 'node:test';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve,join} from 'node:path';
const queue=await import('../apps/api/dist/queue.js');
const performance=await import('../apps/api/dist/performance-trace.js');
let activeLease,events=[];
mock.module('../apps/api/dist/queue.js',{namedExports:{...queue,
  claim:async()=>activeLease,renew:async()=>true,pauseAtCheckpoint:async()=>false,
  beginRunStage:async(_pool,_lease,stage)=>{events.push({operation:'begin',stage});},
  releaseLease:async(_pool,_lease,reason)=>{events.push({operation:'release',reason});},
  finish:async(_pool,_lease,state,details)=>{events.push({operation:'finish',state,details});return{state};},
}});
mock.module('../apps/api/dist/performance-trace.js',{namedExports:{...performance,
  withPerformanceTrace:async(_pool,_scope,fn)=>fn({end(){}}),
}});
const {runPipelineOnce}=await import('../apps/worker/dist/run-pipeline.js');
const observations=[];
for(const attempts of [1,3])test(`actual worker routes deadline validation on job attempt ${attempts}`,async()=>{
  events=[];
  activeLease={jobId:'synthetic-job',runId:'synthetic-run',owner:'synthetic-owner',token:'synthetic-token',checkpoint:{},attempts};
  const unexpected=[];
  const pool={query:async sql=>{
    assert.match(sql,/SELECT r.id,r.owner_user_id,r.project_id/);
    return{rows:[{id:activeLease.runId,owner_user_id:activeLease.owner,project_id:'synthetic-project',
      input_hash:'a'.repeat(64),task_kind:'update',channel:'production',created_at:new Date().toISOString()}]};
  }};
  const result=await runPipelineOnce({pool,blobs:{},maxAttempts:3,onUnexpectedError:e=>unexpected.push(e),
    stages:[{name:'word_delivery',run:ctx=>queue.recordPotentialCall(pool,ctx.lease,'file-authoring-direct-table-repair-v1',1,
      {fileAuthoringRecoveryCapture:false,fileAuthoringDeadlineAt:new Date(Date.now()+60_000).toISOString()})}]});
  assert.equal(unexpected[0].code,'VALIDATION_FAILED');assert.equal(unexpected[0].stage,'word_delivery');
  if(attempts===1){assert.equal(result,'retry');assert.ok(events.some(e=>e.operation==='release'));}
  else{assert.equal(result,'failed');assert.ok(events.some(e=>e.operation==='finish'&&e.details.errorCode==='DATA_UNAVAILABLE'));}
  const observation={attempts,result,events:structuredClone(events),unexpected};
  observations.push(observation);console.log(JSON.stringify(observation));
});
after(async()=>{
  const folder=resolve(import.meta.dirname,'../work/deadline-repro');await mkdir(folder,{recursive:true});
  await writeFile(join(folder,'worker-routing.json'),JSON.stringify({commit:'b46648c6972c2750fcccd56afe9df1de6d8a8147',
    actual:'queue validation error and runPipelineOnce exception routing',
    simulated:'job claim/renew/release/finish, run-row read, tracing persistence; injected stage raises the same real queue error',observations},null,2)+'\n');
});
