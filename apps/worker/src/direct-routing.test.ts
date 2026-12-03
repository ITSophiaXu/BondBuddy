import assert from 'node:assert/strict';
import test from 'node:test';
import {historicalWordDeliveryStage} from './historical-word-stage.js';
import {modelGenerationRouter} from './model-generation-router.js';
import {workerRuntimeOptionsFromEnv} from './runtime.js';
import type {StageContext} from './run-pipeline.js';

const locked={authoring_mode:'unified_v1',direct_authoring_version:'bounded-v1'};
const bounded={version:'codex-file-word-v1',summary:{direct_authoring_version:'bounded-v1',format_execution:'bounded-v1'}};
function context():StageContext {
  return {lease:{jobType:'update_direct_bounded',checkpoint:{direct_deadline_at:new Date(Date.now()+60_000).toISOString()}},
    checkpoint:{},run:{task_kind:'update'},values:new Map([['input_lock',locked]])} as unknown as StageContext;
}
const conflict={kind:'fail',code:'INPUT_REVISION_CONFLICT'};

test('bounded job routing rejects stale checkpoints and other delivery variants before any provider or writer',async()=>{
  let calls=0;
  const router=modelGenerationRouter({fileStage:{name:'model_generation',run:async()=>{calls++;return {kind:'done',value:bounded};}}});
  const legacy=context();legacy.checkpoint.unified_v3_paragraph={};
  assert.deepEqual(await router.run(legacy),conflict);
  const recovery=context();recovery.lease.checkpoint.word_pair_delivery_recovery={};
  assert.deepEqual(await router.run(recovery),conflict);
  const wrongKind=context();wrongKind.lease.jobType='update_direct';
  assert.deepEqual(await router.run(wrongKind),conflict);
  const historical=context();historical.values.set('input_lock',{authoring_mode:'unified_v1'});
  assert.deepEqual(await router.run(historical),conflict);
  const deadline=context();delete deadline.lease.checkpoint.direct_deadline_at;
  assert.deepEqual(await router.run(deadline),conflict);
  const expired=context();expired.lease.checkpoint.direct_deadline_at='2020-01-01T00:00:00Z';
  assert.deepEqual(await router.run(expired),{kind:'fail',code:'TASK_EXECUTION_TIME_LIMIT'});
  const oldInput=context();oldInput.checkpoint.input_lock={authoring_mode:'unified_v1'};
  assert.deepEqual(await router.run(oldInput),conflict);
  assert.equal(calls,0);
  assert.deepEqual(await router.run(context()),{kind:'done',value:bounded});
  const wrongResult=modelGenerationRouter({fileStage:{name:'model_generation',run:async()=>({kind:'done',value:{version:'unified-plan-v1'}})}});
  assert.deepEqual(await wrongResult.run(context()),conflict);
  const final=context();final.values.set('model_generation',{version:'unified-plan-v1'});
  assert.deepEqual(await historicalWordDeliveryStage().run(final),conflict);
});

test('new dedicated workers advertise both direct kinds; ordinary workers advertise neither',()=>{
  const options=(kinds:string)=>workerRuntimeOptionsFromEnv({} as never,{} as never,{BB_WORKER_RUN_KINDS:kinds,BB_WORKER_JOB_KINDS:'run'});
  assert.deepEqual(options('update_direct').runKinds,['update_direct','update_direct_bounded']);
  assert.deepEqual(options('update').runKinds,['update']);
});
