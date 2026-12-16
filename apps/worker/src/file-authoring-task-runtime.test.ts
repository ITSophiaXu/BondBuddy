import assert from 'node:assert/strict';
import {mkdtemp,readFile,readdir,realpath,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test,{type TestContext} from 'node:test';
import {Pool} from 'pg';
import {setTimeout as delay} from 'node:timers/promises';
import {digest,type PrivateBlobs} from '@bondbuddy/api/data';
import {emptyUpdateDetails} from '@bondbuddy/contracts';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import type {WordQualityReport} from './file-authoring-quality.js';
import {fileAuthoringStage,validFileResult} from './file-authoring-stage.js';
import {dispatchAuthoringTasks,executeAuthoringTask,type AuthoringTask,type AuthoringTaskResult} from './file-authoring-task-runtime.js';
import {FileAuthoringWorkspace} from './file-authoring-workspace.js';
import type {StageContext,codexModelStage} from './run-pipeline.js';
import type {UnifiedInput} from './unified-input.js';

async function fixture(t:TestContext){
  const root=await mkdtemp(join(tmpdir(),'bb-task-runtime-'));
  const objects=new Map<string,Buffer>(),controller=new AbortController();
  const blobs:PrivateBlobs={
    put:async(k,b)=>{objects.set(k,b);},get:async k=>{const b=objects.get(k);assert.ok(b);return b;},
    getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async(k,max)=>{const b=objects.get(k);return b&&b.length<=max?b:null;},
    exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);},
  };
  const ctx:StageContext={pool:new Pool(),blobs,signal:controller.signal,checkpoint:{},values:new Map(),
    run:{id:'run',owner_user_id:'owner',project_id:'project',input_revision:1,input_hash:'a'.repeat(64),task_kind:'update'},
    lease:{owner:'owner',runId:'run',jobId:'job',token:'token',attempts:1,checkpoint:{}}};
  ctx.authoringWorkspace=new FileAuthoringWorkspace(ctx,{maxRuns:2,minimumFreeBytes:1024,headroomBytes:1024,staleMs:1800000});
  t.after(async()=>{await ctx.authoringWorkspace!.close();await ctx.pool.end();await rm(root,{recursive:true,force:true});});
  const config=loadCodexAdapterConfig({BB_CODEX_WORK_ROOT:root});
  return {ctx,objects,controller,config};
}

function part(id:string):AuthoringTask<'synthetic-v1'>{
  return {
    id,scope:'part',stageName:`stage_${id}`,templateVersion:'fixture-v1',resultSchemaVersion:'synthetic-v1',
    materialBytes:[9],tools:['read_material.py'],
    instructions:()=>({controlled:false,taskInstructions:`Synthetic task ${id}`}),
    prepareInputs:async shared=>{
      await writeFile(join(shared,'materials/m0.txt'),'synthetic',{flag:'wx'});
      return {lockedInput:Buffer.from('{}'),hashes:new Map([['materials/m0.txt',digest('synthetic')]])};
    },
    outputs:[{name:'result.txt',mediaType:'text/plain',required:true,maxBytes:128}],
    summarize:async({missing})=>({summary:{id,missing},...(missing.length?{error:'SYNTHETIC_MISSING'}:{})}),
    validate:(v):v is AuthoringTaskResult<'synthetic-v1'>=>!!v&&typeof v==='object'&&'summary' in v
      &&!!v.summary&&typeof v.summary==='object'&&'id' in v.summary&&v.summary.id===id,
  };
}

function syntheticModel(run:(cwd:string,id:string,prompt:string)=>Promise<void>):typeof codexModelStage{
  return options=>({name:options.name,run:async ctx=>{
    const ws=options.fileWorkspace!;
    const prompt=await options.buildPrompt(ctx);
    const attempt=await ws.openAttempt!();
    const id=options.logicalCallId;
    try{
      await ws.prepare(attempt.cwd);
      await run(attempt.cwd,id,prompt);
      const value=await ws.collect(attempt.cwd,{owner_user_id:'owner',project_id:'project',run_id:'run',job_id:'job',
        trace_id:'run',call_id:`call-${id}`,logical_call_id:id,attempt_no:1,model_id:'synthetic',model_config_version:'v1',prompt_snapshot_ref:id});
      assert.ok(options.validate(value));
      return {kind:'done',value,checkpoint:{logical_call_id:id,prompt_snapshot_ref:id}};
    }finally{await attempt.release();}
  }});
}

const linux={skip:process.platform!=='linux'};
const policy={beforeStart:async()=>undefined,retry:async()=>undefined};

test('chapter lanes run four at a time and return original order even when the first chapter finishes last',async t=>{
  const {ctx,config}=await fixture(t);
  const tasks=Array.from({length:9},(_,i)=>part(`p${i}`));
  let active=0,peak=0;
  const finished:string[]=[];
  const model:typeof codexModelStage=o=>({name:o.name,run:async()=>{
    peak=Math.max(peak,++active);
    const id=o.logicalCallId;
    await delay(id==='p0'?60:2);
    finished.push(id);active--;
    return {kind:'done',value:{version:'synthetic-v1',input_hash:ctx.run.input_hash,summary:{id},files:{}}};
  }});
  const result=await dispatchAuthoringTasks(ctx,tasks,{config,model},policy);
  assert.equal(result.kind,'done');
  assert.equal(peak,4);
  assert.notEqual(finished[0],'p0');
  assert.deepEqual(result.results.map(r=>r.outcome.value.summary.id),tasks.map(t=>t.id));
});

for(const stop of ['pause','fail','throw','abort'] as const)test(`chapter ${stop} stops new starts and drains the other lanes`,async t=>{
  const {ctx,config,controller}=await fixture(t);
  const tasks=Array.from({length:8},(_,i)=>part(`p${i}`));
  const started:string[]=[],drained:string[]=[];
  const model:typeof codexModelStage=o=>({name:o.name,run:async()=>{
    const id=o.logicalCallId;
    started.push(id);
    if(id==='p0'){
      await delay(1);
      if(stop==='throw')throw Error('SYNTHETIC_OUTAGE');
      if(stop==='abort')controller.abort();
      if(stop==='pause')return {kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'};
      return {kind:'fail',code:'MODEL_TIMEOUT'};
    }
    await delay(25);
    drained.push(id);
    return {kind:'done',value:{version:'synthetic-v1',input_hash:ctx.run.input_hash,summary:{id},files:{}}};
  }});
  const result=dispatchAuthoringTasks(ctx,tasks,{config,model},policy);
  if(stop==='throw')await assert.rejects(result,/SYNTHETIC_OUTAGE/);
  else if(stop==='abort')await assert.rejects(result,{name:'AbortError'});
  else assert.equal((await result).kind,stop);
  assert.deepEqual(started,['p0','p1','p2','p3']);
  assert.deepEqual(drained.sort(),['p1','p2','p3']);
});

test('task plan shares one fixed input but isolates prompts, writable paths, declared outputs and call keys',linux,async t=>{
  const {ctx,objects,config}=await fixture(t);
  const originals:string[]=[],attempts:string[]=[];
  const model=syntheticModel(async(cwd,id,prompt)=>{
    attempts.push(cwd);
    originals.push(await realpath(join(cwd,'materials/m0.txt')));
    assert.equal(await readFile(join(cwd,'task.md'),'utf8'),`Synthetic task ${id}`);
    assert.ok(prompt.includes(`Synthetic task ${id}`));
    assert.ok((await readdir(cwd)).includes('read_material.py'));
    assert.deepEqual(await readdir(join(cwd,'scratch')),[]);
    assert.deepEqual(await readdir(join(cwd,'output')),[]);
    await writeFile(join(cwd,'scratch/work.txt'),id);
    await writeFile(join(cwd,'output/result.txt'),id);
    await writeFile(join(cwd,'output/undeclared.txt'),'not an artifact');
  });
  const result=await dispatchAuthoringTasks(ctx,[part('first'),{...part('second'),prepareInputs:async()=>assert.fail('second download')}],{model,config});
  assert.equal(result.kind,'done');
  assert.equal(attempts.length,2);
  assert.notEqual(attempts[0],attempts[1]);
  assert.equal(originals[0],originals[1]);
  assert.equal(await readFile(originals[0],'utf8'),'synthetic');
  assert.equal(objects.size,2);
  for(const {id,outcome} of result.results){
    const ref=outcome.value.files['result.txt'];
    assert.ok(ref.key.endsWith(`/call-${id}/${digest(id)}/result.txt`));
    assert.equal(objects.get(ref.key)?.toString(),id);
    assert.equal(outcome.checkpoint?.logical_call_id,id);
  }
});

test('whole document and size repair retain their original IDs, immutable input and independent drafts',linux,async t=>{
  const {ctx,config,objects}=await fixture(t);
  const source=Buffer.from('synthetic baseline');
  const pin={material_id:'original',material_version:1,sha256:digest(source),role:'historical'};
  objects.set('source',source);
  const input:UnifiedInput={requirements:[],materials:[{pin,filename:'source.docx',objectKey:'source',records:[],
    mediaType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}],
    manifest:{issuer_name:'Synthetic',market:'sse',offering:'private',update_details:{...emptyUpdateDetails(),authoring_mode:'unified_v1'},
      materials:[pin],authoring:{version:'unified_v1',requirements:[],source_prospectuses:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval'}}};
  const calls:string[]=[];
  const model=syntheticModel(async(cwd,id,prompt)=>{
    calls.push(id);
    if(calls.length===2){
      assert.match(prompt,/quality-feedback\.json/);
      assert.equal(await readFile(join(cwd,'previous/tracked.docx'),'utf8'),calls[0]);
      assert.equal(await readFile(join(cwd,'output/tracked.docx'),'utf8'),calls[0]);
    }
    for(const file of ['tracked.docx','clean.docx'])await writeFile(join(cwd,'output',file),id);
  });
  const first=await fileAuthoringStage({config,model,load:async()=>input}).run(ctx);
  assert.equal(first.kind,'done');
  assert.ok(validFileResult(first.value,ctx));
  objects.delete('source');
  const report:WordQualityReport={version:'word-quality-v1',status:'failed',issues:[],metrics:{},limitations:[]};
  const bytes=Buffer.from(JSON.stringify(report)),key='owners/owner/projects/project/runs/run/file-authoring/quality/report.json';
  objects.set(key,bytes);
  const repaired=await fileAuthoringStage({config,model,load:async()=>assert.fail('second load'),
    repair:{round:1,previous:first.value,report,reportRef:{key,sha256:digest(bytes),byte_size:bytes.length}}}).run(ctx);
  assert.equal(repaired.kind,'done');
  assert.ok(validFileResult(repaired.value,ctx));
  assert.deepEqual(calls,['file-authoring-v1','file-authoring-size-repair-1']);
  assert.equal(first.value.files['input.json'].sha256,repaired.value.files['input.json'].sha256);
  assert.notEqual(first.value.files['tracked.docx'].sha256,repaired.value.files['tracked.docx'].sha256);
});

test('missing files retain a rejected candidate; corrupt readback cannot complete a task',linux,async t=>{
  const {ctx,objects,config}=await fixture(t);
  const result=await executeAuthoringTask(ctx,part('missing'),{config,model:syntheticModel(async()=>{})});
  assert.equal(result.kind,'done');
  assert.equal(result.value.error,'SYNTHETIC_MISSING');
  assert.deepEqual(result.value.summary.missing,['result.txt']);
  assert.ok(objects.has(result.value.files['diagnostic.json'].key));
  ctx.blobs.getIfExistsBounded=async()=>Buffer.from('bad');
  await assert.rejects(executeAuthoringTask(ctx,part('corrupt'),{config,model:syntheticModel(async cwd=>{
    await writeFile(join(cwd,'output/result.txt'),'new');
  })}),/AUTHORING_OUTPUT_STORE_FAILED/);
});

test('a lost lease or cancellation after generation prevents collection',linux,async t=>{
  const {ctx,objects,controller,config}=await fixture(t);
  const model=syntheticModel(async(cwd,id)=>{
    await writeFile(join(cwd,'output/result.txt'),id);
    if(id==='stale')ctx.lease.token='replaced';
    else controller.abort();
  });
  await assert.rejects(executeAuthoringTask(ctx,part('stale'),{config,model}),/INPUT_REVISION_CONFLICT/);
  ctx.lease.token='token';
  await assert.rejects(executeAuthoringTask(ctx,part('cancelled'),{config,model}),{name:'AbortError'});
  assert.equal(objects.size,0);
});

test('plans reject collisions before dispatch, stop on pause, reject foreign replay and respect cancellation',async t=>{
  const {ctx,controller,config}=await fixture(t);
  const calls:string[]=[];
  const paused={kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'} as const;
  const model:typeof codexModelStage=o=>({name:o.name,run:async()=>{calls.push(o.logicalCallId);return paused;}});
  const a=part('first'),b=part('second');
  for(const invalid of [{...b,id:a.id},{...b,stageName:a.stageName},{...b,outputs:[{...b.outputs[0],name:'../escape.txt'}]}])
    await assert.rejects(dispatchAuthoringTasks(ctx,[a,invalid],{config,model}),/AUTHORING_TASK_INVALID/);
  assert.deepEqual(calls,[]);
  assert.deepEqual(await dispatchAuthoringTasks(ctx,[a,b],{config,model}),paused);
  const failure={kind:'fail',code:'MODEL_TURN_FAILED'} as const;
  assert.deepEqual(await dispatchAuthoringTasks(ctx,[a,b],{config,model:o=>({name:o.name,run:async()=>{
    assert.equal(o.logicalCallId,a.id);
    return failure;
  }})}),failure);
  const other={version:'synthetic-v1',input_hash:'b'.repeat(64),summary:{id:a.id},files:{}};
  assert.deepEqual(await executeAuthoringTask(ctx,a,{config,model:o=>({name:o.name,run:async()=>({kind:'done',value:other})})}),
    {kind:'fail',code:'INPUT_REVISION_CONFLICT'});
  controller.abort();
  await assert.rejects(dispatchAuthoringTasks(ctx,[a,b],{config,model}),{name:'AbortError'});
  assert.deepEqual(calls,['first']);
});
