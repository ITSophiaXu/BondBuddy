import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {access,copyFile,mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import test,{type TestContext} from 'node:test';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {inflateRawSync} from 'node:zlib';
import {Pool} from 'pg';
import {digest,type PrivateBlobs} from '@bondbuddy/api/data';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {DOCIR_CHAPTER_CONCURRENCY,DOCIR_CHAPTER_RESULT,DOCIR_DELIVERY_RESERVE_MS,DOCIR_MIN_ATTEMPT_MS,lockedProspectusEngine,
  prospectusEngine,runDocirChapters,type DocirDependencies} from './file-authoring-chapters.js';
import type {AuthoringRuntimeOptions,AuthoringTask} from './file-authoring-task-runtime.js';
import {FileAuthoringWorkspace} from './file-authoring-workspace.js';
import {fileAuthoringJournalOptions,type StageContext,type codexModelStage} from './run-pipeline.js';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
const python=process.env.BONDBUDDY_TEST_PYTHON??'python3';

test('[Phase 4] BB_PROSPECTUS_ENGINE is the only switch: whole by default, multi-chapter on request',()=>{
  assert.equal(prospectusEngine({}),'whole');
  assert.equal(prospectusEngine({BB_PROSPECTUS_ENGINE:''}),'whole');
  assert.equal(prospectusEngine({BB_PROSPECTUS_ENGINE:'whole'}),'whole');
  assert.equal(prospectusEngine({BB_PROSPECTUS_ENGINE:'multi-chapter',NODE_ENV:'production'}),'multi-chapter');
  for(const value of ['chapters','docir-chapters','MULTI-CHAPTER','multi_chapter',' whole'])
    assert.throws(()=>prospectusEngine({BB_PROSPECTUS_ENGINE:value}),/PROSPECTUS_ENGINE_CONFIG_INVALID/);
  // The Phase 3 test-only switch no longer selects anything.
  assert.equal(prospectusEngine({BB_TEST_DOCIR_CHAPTERS:'1',NODE_ENV:'test'}),'whole');
  assert.equal(DOCIR_CHAPTER_CONCURRENCY,4);
  assert.equal(DOCIR_DELIVERY_RESERVE_MS,1_200_000);
});

test('[Phase 4] the engine is locked per run before the first candidate and kept on resume',async()=>{
  const saved:{stage:string;value:Record<string,unknown>;completed?:boolean}[]=[];
  const checkpoint=(async(_p:unknown,_l:unknown,stage:string,value:Record<string,unknown>,completed?:boolean)=>{
    saved.push({stage,value,completed});}) as unknown as Parameters<typeof lockedProspectusEngine>[1];
  const context=(stages:Record<string,Record<string,unknown>>={},lease:Record<string,unknown>={})=>
    ({checkpoint:stages,lease:{checkpoint:lease},pool:null}) as unknown as StageContext;
  const fresh=context();
  assert.equal(await lockedProspectusEngine(fresh,checkpoint,{BB_PROSPECTUS_ENGINE:'multi-chapter'}),'multi-chapter');
  assert.deepEqual(saved,[{stage:'prospectus_engine',value:{engine:'multi-chapter'},completed:false}]);
  // Same run after a configuration change: the saved choice wins and nothing new is written.
  assert.equal(await lockedProspectusEngine(fresh,checkpoint,{BB_PROSPECTUS_ENGINE:'whole'}),'multi-chapter');
  assert.equal(await lockedProspectusEngine(fresh,checkpoint,{BB_PROSPECTUS_ENGINE:'bogus'}),'multi-chapter');
  assert.equal(saved.length,1);
  // A run that started whole-document authoring before the lock existed stays whole.
  assert.equal(await lockedProspectusEngine(context({file_authoring_v1_prompt:{snapshot_id:'s'}}),checkpoint,{BB_PROSPECTUS_ENGINE:'multi-chapter'}),'whole');
  assert.equal(await lockedProspectusEngine(context({},{file_authoring_recovery:{attempt_id:'a'}}),checkpoint,{BB_PROSPECTUS_ENGINE:'multi-chapter'}),'whole');
  // Whole needs no extra write: its prompt checkpoint is the lock.
  assert.equal(await lockedProspectusEngine(context(),checkpoint,{}),'whole');
  assert.equal(saved.length,1);
  await assert.rejects(lockedProspectusEngine(context({prospectus_engine:{engine:'other'}}),checkpoint,{}),/INPUT_REVISION_CONFLICT/);
  await assert.rejects(lockedProspectusEngine(context(),checkpoint,{BB_PROSPECTUS_ENGINE:'bogus'}),/PROSPECTUS_ENGINE_CONFIG_INVALID/);
});

test('only a recoverable file call records a capture deadline with its provider intent',()=>{
  const deadlineAt='2030-01-01T00:00:00.000Z',onFailure=async()=>{};
  // A chapter enforces its deadline in the runtime but cannot record a recovery capture.
  const part=fileAuthoringJournalOptions({logicalCallId:'docir-c00-a1',fileWorkspace:{deadlineAt}});
  assert.equal(part.fileAuthoringRecoveryCapture,false);
  assert.equal(part.fileAuthoringDeadlineAt,undefined);
  const whole=fileAuthoringJournalOptions({logicalCallId:'file-authoring-v1',fileWorkspace:{deadlineAt,onFailure}});
  assert.equal(whole.fileAuthoringRecoveryCapture,true);
  assert.equal(whole.fileAuthoringDeadlineAt?.(),deadlineAt);
  assert.equal(fileAuthoringJournalOptions({logicalCallId:'docir-c00-a1',fileWorkspace:{deadlineAt,onFailure}}).fileAuthoringDeadlineAt,undefined);
  assert.equal(fileAuthoringJournalOptions({logicalCallId:'review-v1'}).fileAuthoringRecoveryCapture,false);
});

async function fixture(t:TestContext){
  const root=await mkdtemp(join(tmpdir(),'bb-docir-chapters-'));
  const objects=new Map<string,Buffer>();
  const blobs:PrivateBlobs={
    put:async(k,b)=>{objects.set(k,b);},get:async k=>{const b=objects.get(k);assert.ok(b);return b;},
    getIfExists:async k=>objects.get(k)??null,getIfExistsBounded:async(k,max)=>{const b=objects.get(k);return b&&b.length<=max?b:null;},
    exists:async k=>objects.has(k),delete:async k=>{objects.delete(k);},
  };
  const ctx:StageContext={pool:new Pool(),blobs,signal:new AbortController().signal,checkpoint:{},values:new Map(),
    run:{id:'run',owner_user_id:'owner',project_id:'project',input_revision:1,input_hash:'a'.repeat(64),task_kind:'update'},
    lease:{owner:'owner',runId:'run',jobId:'job',token:'token',attempts:1,checkpoint:{}}};
  ctx.authoringWorkspace=new FileAuthoringWorkspace(ctx,{maxRuns:2,minimumFreeBytes:1024,headroomBytes:1024,staleMs:1800000});
  t.after(async()=>{await ctx.authoringWorkspace!.close();await ctx.pool.end();await rm(root,{recursive:true,force:true});});
  // A fictional three-section prospectus and its locked input (python/tests/docir_cases/synthetic_run.py).
  const source=join(root,'source');
  await promisify(execFile)(python,['-B','-m','docir_cases.synthetic_run',source],
    {cwd:repo,env:{...process.env,PYTHONPATH:`${join(repo,'python')}:${join(repo,'python/tests')}`}});
  const original=await readFile(join(source,'shared/materials/m0.docx'));
  const lockedInput=await readFile(join(source,'host/input.json'));
  let downloads=0;
  const whole:AuthoringTask<'codex-file-word-v1'>={
    id:'file-authoring-v1',scope:'whole',stageName:'model_generation',templateVersion:'fixture-v1',resultSchemaVersion:'codex-file-word-v1',
    directDocx:true,materialBytes:[original.length],tools:['read_material.py'],
    instructions:()=>({controlled:false,taskInstructions:'whole'}),
    prepareInputs:async(shared,host)=>{
      downloads++;
      await copyFile(join(source,'shared/materials/m0.docx'),join(shared,'materials/m0.docx'));
      await writeFile(join(host??shared,'input.json'),lockedInput);
      return {lockedInput,hashes:new Map([['materials/m0.docx',digest(original)]])};
    },
    outputs:[{name:'tracked.docx',mediaType:'application/octet-stream',required:true}],
    summarize:async()=>({summary:{}}),validate:(v):v is never=>false,
  };
  const progress:{stage:string;value:any;completed:boolean|undefined}[]=[];
  const checkpoint=(async(_pool:unknown,_lease:unknown,stage:string,value:Record<string,unknown>,completed?:boolean)=>{
    progress.push({stage,value,completed});}) as AuthoringRuntimeOptions['checkpoint'];
  const deps=(concurrency:number,remaining=24*3600_000):DocirDependencies=>({concurrency,remainingMs:async()=>remaining});
  return {ctx,objects,whole,original,config:loadCodexAdapterConfig({BB_CODEX_WORK_ROOT:root}),downloads:()=>downloads,checkpoint,progress,deps};
}

/** Fake chapter Agent: edits in output/docir like the POC Agent would, through the real runtime callbacks. */
function chapterModel(act:(ws:string,id:string,file:string)=>Promise<void>,calls:string[]):typeof codexModelStage{
  return options=>({name:options.name,run:async ctx=>{
    const fw=options.fileWorkspace!,id=options.logicalCallId;
    calls.push(id);
    const attempt=await fw.openAttempt!();
    try{
      await fw.prepare(attempt.cwd);
      const ws=join(attempt.cwd,'output','docir');
      const task=JSON.parse(await readFile(join(ws,'task.json'),'utf8')) as {chapter:{file:string}};
      assert.match(await readFile(join(attempt.cwd,'task.md'),'utf8'),/cd output\/docir/);
      await act(ws,id,task.chapter.file);
      const value=await fw.collect(attempt.cwd,{owner_user_id:'owner',project_id:'project',run_id:'run',job_id:'job',
        trace_id:'run',call_id:`call-${id}`,logical_call_id:id,attempt_no:1,model_id:'synthetic',model_config_version:'v1',prompt_snapshot_ref:id});
      return {kind:'done',value,checkpoint:{logical_call_id:id,prompt_snapshot_ref:id}};
    }finally{await attempt.release();}
  }});
}

async function report(ws:string,taskId:string,changed:boolean){
  await writeFile(join(ws,'out/report.json'),JSON.stringify({task_id:taskId,result:changed?'changed':'no_change',summary:'synthetic',
    no_change_reason:changed?null:'无需更新',pending:[]}));
}

function documentXml(docx:Buffer){
  // Minimal ZIP reader for word/document.xml (stored deflated by python-docx and the exporter).
  let i=docx.lastIndexOf(Buffer.from([0x50,0x4b,0x05,0x06]));
  const entries=docx.readUInt16LE(i+10);let p=docx.readUInt32LE(i+16);
  for(let n=0;n<entries;n++){
    const nameLength=docx.readUInt16LE(p+28),extra=docx.readUInt16LE(p+30),comment=docx.readUInt16LE(p+32);
    const name=docx.subarray(p+46,p+46+nameLength).toString(),local=docx.readUInt32LE(p+42);
    if(name==='word/document.xml'){
      const size=docx.readUInt32LE(p+20),method=docx.readUInt16LE(p+10);
      const start=local+30+docx.readUInt16LE(local+26)+docx.readUInt16LE(local+28);
      const data=docx.subarray(start,start+size);
      return (method===8?inflateRawSync(data):data).toString('utf8');
    }
    p+=46+nameLength+extra+comment;
  }
  throw Error('no document.xml');
}
const paragraphs=(xml:string,mode:'plain'|'reject')=>(xml.match(/<w:p[ >][\s\S]*?<\/w:p>/g)??[]).map(p=>
  (mode==='reject'?p.replace(/<w:ins\b[\s\S]*?<\/w:ins>/g,''):p).replace(/<w:delText[^>]*>/g,'<w:t>').replace(/<\/w:delText>/g,'</w:t>')
    .match(/<w:t(?: [^>]*)?>([^<]*)<\/w:t>/g)?.map(t=>t.replace(/<[^>]+>/g,'')).join('')??'');

const linux={skip:process.platform!=='linux'};
test('chapters run as part tasks; a rejected chapter retries with host errors; the host merges a direct candidate',linux,async t=>{
  const {ctx,objects,whole,original,config,downloads,checkpoint,deps}=await fixture(t);
  const calls:string[]=[];
  const model=chapterModel(async(ws,id,file)=>{
    const taskId=id.replace(/^docir-/,'').replace(/-a\d$/,'');
    // The ledger is the run's shared, read-only copy: named by the task card, never copied per attempt.
    const card=JSON.parse(await readFile(join(ws,'task.json'),'utf8')) as {data:{ledger:string;notes:string}};
    assert.deepEqual([card.data.ledger,card.data.notes],['../../data/docir/ledger.json','../../data/docir/notes.json']);
    await assert.rejects(access(join(ws,'data')));
    assert.ok(JSON.parse(await readFile(join(ws,card.data.ledger),'utf8')).facts);
    if(taskId!=='c03')return report(ws,taskId,false);
    const path=join(ws,file),md=await readFile(path,'utf8');
    if(id.endsWith('-a1')){
      // Drop a block marker: the host must reject it and hand the error to a second attempt.
      await writeFile(path,md.replace(/^<!-- b:p\d+ -->\n/m,''));
    }else{
      const task=JSON.parse(await readFile(join(ws,'task.json'),'utf8')) as {previous_errors?:unknown[]};
      assert.ok(task.previous_errors?.length,'retry sees the host errors');
      // The retry starts from the rejected draft, not the original: the Agent repairs its own work.
      const base=await readFile(join(ws,'base',file.split('/').pop()!),'utf8');
      assert.notEqual(md,base);
      assert.ok(md.split('<!-- b:').length<base.split('<!-- b:').length);
      await writeFile(path,base.replace('发行人成立于2001年。','发行人成立于2001年，主营业务未发生变化。'));
    }
    return report(ws,taskId,true);
  },calls);
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},(files,notes)=>({format_execution:'direct-docx-v1',authoring_summary:notes,
    effective_baseline_sha256:files['baseline.docx']?.sha256}),deps(1));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.deepEqual(calls,['docir-c00-a1','docir-c01-a1','docir-c02-a1','docir-c03-a1','docir-c03-a2']);
  // Planning and every chapter attempt share one preparation of the run workspace.
  assert.equal(downloads(),1);
  const value=outcome.value as {version:string;files:Record<string,{key:string;sha256:string}>;summary:Record<string,any>};
  assert.equal(value.version,'codex-file-word-v1');
  assert.equal(value.summary.authoring_engine,'docir-chapters-v1');
  assert.equal(value.summary.format_execution,'direct-docx-v1');
  assert.deepEqual(value.summary.docir.counts,{committed:1,no_change:3,failed:0});
  assert.deepEqual(Object.keys(value.files).sort(),['baseline.docx','input.json','tracked.docx']);
  assert.equal(value.files['baseline.docx'].sha256,digest(original));
  for(const ref of Object.values(value.files))assert.equal(digest(objects.get(ref.key)!),ref.sha256);
  const tracked=documentXml(objects.get(value.files['tracked.docx'].key)!);
  assert.match(tracked,/<w:ins /);
  assert.deepEqual(paragraphs(tracked,'reject'),paragraphs(documentXml(original),'plain'));
  assert.ok(paragraphs(tracked,'plain').some(p=>p.includes('主营业务未发生变化')));
  // Chapter results are not Word candidates.
  assert.ok([...objects.keys()].some(k=>k.endsWith('/chapter.md')));
  assert.equal(DOCIR_CHAPTER_RESULT,'docir-chapter-v1');
});

test('a chapter that keeps failing host checks keeps the original text and is reported',linux,async t=>{
  const {ctx,objects,whole,original,config,checkpoint,deps}=await fixture(t);
  const calls:string[]=[];
  const model=chapterModel(async(ws,id,file)=>{
    const taskId=id.replace(/^docir-/,'').replace(/-a\d$/,'');
    if(taskId==='c02')await writeFile(join(ws,file),'没有块标记的正文\n');
    return report(ws,taskId,taskId==='c02');
  },calls);
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},(_files,notes)=>({authoring_summary:notes}),deps(1));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.equal(calls.filter(c=>c.startsWith('docir-c02-')).length,3);
  const value=outcome.value as {files:Record<string,{key:string}>;summary:Record<string,any>};
  assert.deepEqual(value.summary.docir.failed_chapters,['c02']);
  assert.match(value.summary.authoring_summary[0],/未通过宿主校验 1（c02，保留原文）/);
  const tracked=documentXml(objects.get(value.files['tracked.docx'].key)!);
  assert.deepEqual(paragraphs(tracked,'plain'),paragraphs(documentXml(original),'plain'));
});

test('a paused chapter stops the plan without a merged candidate',linux,async t=>{
  const {ctx,objects,whole,config,checkpoint,deps}=await fixture(t);
  const calls:string[]=[];
  const model:typeof codexModelStage=options=>({name:options.name,run:async()=>{calls.push(options.logicalCallId);
    return options.logicalCallId==='docir-c01-a1'?{kind:'stopped'}:{kind:'stopped'};}});
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},()=>({}),deps(1));
  assert.equal(outcome.kind,'stopped');
  assert.deepEqual(calls,['docir-c00-a1']);
  assert.ok(![...objects.keys()].some(k=>k.includes('/docir-merge/')));
});

const taskOf=(id:string)=>id.replace(/^docir-/,'').replace(/-a\d$/,'');

test('[Phase 4] chapters run concurrently up to the limit and merge like a sequential run',linux,async t=>{
  const {ctx,objects,whole,original,config,checkpoint,progress,deps}=await fixture(t);
  const calls:string[]=[];
  let active=0,peak=0;
  const model=chapterModel(async(ws,id,file)=>{
    active++;peak=Math.max(peak,active);
    try{
      // Barrier: hold until the limit is reached (workspace preparation time varies), at most 5 s.
      for(const until=Date.now()+5000;peak<3&&Date.now()<until;)await new Promise(resolve=>setTimeout(resolve,20));
      if(taskOf(id)==='c03'){
        const path=join(ws,file);
        await writeFile(path,(await readFile(path,'utf8')).replace('发行人成立于2001年。','发行人成立于2001年，主营业务未发生变化。'));
        return report(ws,'c03',true);
      }
      return report(ws,taskOf(id),false);
    }finally{active--;}
  },calls);
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},(_files,notes)=>({authoring_summary:notes}),deps(3));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.equal(peak,3);
  assert.deepEqual([...calls].sort(),['docir-c00-a1','docir-c01-a1','docir-c02-a1','docir-c03-a1']);
  const value=outcome.value as {files:Record<string,{key:string}>;summary:Record<string,any>};
  assert.equal(value.summary.docir.concurrency,3);
  assert.deepEqual(value.summary.docir.counts,{committed:1,no_change:3,failed:0});
  const tracked=documentXml(objects.get(value.files['tracked.docx'].key)!);
  assert.deepEqual(paragraphs(tracked,'reject'),paragraphs(documentXml(original),'plain'));
  assert.ok(paragraphs(tracked,'plain').some(p=>p.includes('主营业务未发生变化')));
  // Progress is a non-completing checkpoint and its last write holds every chapter.
  assert.ok(progress.length>=4&&progress.every(p=>p.stage==='docir_chapters'&&p.completed===false));
  assert.deepEqual(Object.keys(progress.at(-1)!.value.chapters).sort(),['c00','c01','c02','c03']);
});

test('[Phase 4] a failed model call costs only that chapter attempt; a run-level failure ends the plan',linux,async t=>{
  const {ctx,objects,whole,config,checkpoint,deps}=await fixture(t);
  const calls:string[]=[];
  const good=chapterModel(async(ws,id)=>report(ws,taskOf(id),false),calls);
  const flaky:typeof codexModelStage=options=>options.logicalCallId==='docir-c01-a1'
    ?{name:options.name,run:async()=>{calls.push(options.logicalCallId);return {kind:'fail',code:'MODEL_TIMEOUT'};}}:good(options);
  const outcome=await runDocirChapters(ctx,whole,{model:flaky,config,checkpoint},()=>({}),deps(2));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.deepEqual(calls.filter(c=>c.startsWith('docir-c01-')),['docir-c01-a1','docir-c01-a2']);
  assert.deepEqual((outcome.value as any).summary.docir.attempts,{c00:1,c01:2,c02:1,c03:1});

  const fatalCalls:string[]=[];
  const fatal:typeof codexModelStage=options=>options.logicalCallId==='docir-c00-a1'
    ?{name:options.name,run:async()=>{fatalCalls.push(options.logicalCallId);return {kind:'fail',code:'INPUT_REVISION_CONFLICT'};}}
    :chapterModel(async(ws,id)=>report(ws,taskOf(id),false),fatalCalls)(options);
  const before=[...objects.keys()].filter(k=>k.includes('/docir-merge/')).length;
  const failed=await runDocirChapters(ctx,whole,{model:fatal,config,checkpoint},()=>({}),deps(1));
  assert.deepEqual(failed,{kind:'fail',code:'INPUT_REVISION_CONFLICT'});
  assert.deepEqual(fatalCalls,['docir-c00-a1']);
  assert.equal([...objects.keys()].filter(k=>k.includes('/docir-merge/')).length,before);
});

test('[Phase 4] a chapter that keeps hitting the output limit keeps its original text with the reason; others finish',linux,async t=>{
  const {ctx,objects,whole,original,config,checkpoint,deps}=await fixture(t);
  const calls:string[]=[],retryErrors:string[]=[];
  const good=chapterModel(async(ws,id)=>{
    if(id==='docir-c02-a2')retryErrors.push(JSON.stringify(JSON.parse(await readFile(join(ws,'task.json'),'utf8')).previous_errors));
    return report(ws,taskOf(id),false);},calls);
  const model:typeof codexModelStage=options=>options.logicalCallId.startsWith('docir-c02-')
    ?{name:options.name,run:async c=>{
      // Let the workspace be built (so the retry's task card is visible), then fail like a provider output cap.
      if(options.logicalCallId==='docir-c02-a2')await good(options).run(c).catch(()=>undefined);
      else calls.push(options.logicalCallId);
      return {kind:'fail',code:'MODEL_PROVIDER_OUTPUT_LIMIT'};}}
    :good(options);
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},(_files,notes)=>({authoring_summary:notes}),deps(2));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  // Two unknown-usage failures per chapter at most (the API's per-chapter disposition limit): no third attempt.
  assert.deepEqual(calls.filter(c=>c.startsWith('docir-c02-')),['docir-c02-a1','docir-c02-a2']);
  assert.match(retryErrors[0]??'',/每步只改一个小节/);
  const value=outcome.value as {files:Record<string,{key:string}>;summary:Record<string,any>};
  assert.deepEqual(value.summary.docir.failed_chapters,['c02']);
  assert.match(value.summary.docir.failure_reasons.c02,/模型单次输出超出上限.*保留原文/);
  assert.match(value.summary.authoring_summary[0],/\[chapter_kept_original\] c02 .*：模型单次输出超出上限/);
  assert.deepEqual(value.summary.docir.counts,{committed:0,no_change:3,failed:1});
  assert.deepEqual(paragraphs(documentXml(objects.get(value.files['tracked.docx'].key)!),'plain'),paragraphs(documentXml(original),'plain'));
});

test('[Phase 4] a retry after an oversized context rereads less instead of taking smaller steps',linux,async t=>{
  const {ctx,whole,config,checkpoint,deps}=await fixture(t);
  const calls:string[]=[],retryErrors:string[]=[];
  const good=chapterModel(async(ws,id)=>{
    if(id==='docir-c01-a2')retryErrors.push(JSON.stringify(JSON.parse(await readFile(join(ws,'task.json'),'utf8')).previous_errors));
    return report(ws,taskOf(id),false);},calls);
  const model:typeof codexModelStage=options=>options.logicalCallId==='docir-c01-a1'
    ?{name:options.name,run:async()=>{calls.push(options.logicalCallId);return {kind:'fail',code:'MODEL_PROVIDER_PAYLOAD_TOO_LARGE'};}}:good(options);
  const outcome=await runDocirChapters(ctx,whole,{model,config,checkpoint},()=>({}),deps(2));
  assert.equal(outcome.kind,'done');
  assert.deepEqual(calls.filter(c=>c.startsWith('docir-c01-')),['docir-c01-a1','docir-c01-a2']);
  assert.match(retryErrors[0]??'',/会话上下文超出上限.*不要反复读取整章/);
  assert.doesNotMatch(retryErrors[0]??'',/每步只改一个小节/);
});

test('[Phase 4] the run-wide budget keeps the delivery reserve and caps each chapter deadline',linux,async t=>{
  const {ctx,objects,whole,original,config,checkpoint,deps}=await fixture(t);
  // Not enough time for one attempt after the reserve: no model call, every chapter keeps its text.
  const none:string[]=[];
  const outcome=await runDocirChapters(ctx,whole,{model:chapterModel(async(ws,id)=>report(ws,taskOf(id),false),none),config,checkpoint},
    (_files,notes)=>({authoring_summary:notes}),deps(4,1_200_000+DOCIR_MIN_ATTEMPT_MS-1));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.deepEqual(none,[]);
  const value=outcome.value as {files:Record<string,{key:string}>;summary:Record<string,any>};
  assert.deepEqual(value.summary.docir.skipped_chapters,['c00','c01','c02','c03']);
  assert.match(value.summary.authoring_summary[0],/因总时间预算不足未执行 4/);
  assert.deepEqual(paragraphs(documentXml(objects.get(value.files['tracked.docx'].key)!),'plain'),paragraphs(documentXml(original),'plain'));

  // Ten minutes left after the reserve: each chapter deadline is at most ten minutes away.
  const deadlines:number[]=[];
  const capped:typeof codexModelStage=options=>{
    const inner=chapterModel(async(ws,id)=>{deadlines.push(Date.parse(options.fileWorkspace!.deadlineAt!)-Date.now());return report(ws,taskOf(id),false);},[])(options);
    return inner;
  };
  const done=await runDocirChapters(ctx,whole,{model:capped,config,checkpoint},()=>({}),deps(2,1_200_000+600_000));
  assert.equal(done.kind,'done');
  assert.equal(deadlines.length,4);
  assert.ok(deadlines.every(ms=>ms>0&&ms<=600_000),String(deadlines));
});

test('[Phase 4] a pause starts no new chapter; a resumed run replays finished chapters by call id',linux,async t=>{
  const {ctx,whole,config,checkpoint,progress,deps}=await fixture(t);
  // Stand-in for the call journal: a finished logical call returns its stored value without new work.
  const journal=new Map<string,unknown>();
  const fresh:string[]=[];
  let pauseC01=true;
  const model:typeof codexModelStage=options=>{
    const id=options.logicalCallId;
    if(journal.has(id))return {name:options.name,run:async()=>({kind:'done',value:journal.get(id),checkpoint:{logical_call_id:id,prompt_snapshot_ref:id}})};
    if(id==='docir-c01-a1'&&pauseC01)return {name:options.name,run:async()=>{fresh.push(id);
      await new Promise(resolve=>setTimeout(resolve,50));return {kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'};}};
    const inner=chapterModel(async(ws,call)=>{
      if(taskOf(call)==='c00')await new Promise(resolve=>setTimeout(resolve,300));
      return report(ws,taskOf(call),false);},fresh)(options);
    return {name:options.name,run:async c=>{const r=await inner.run(c);if(r.kind==='done')journal.set(id,r.value);return r;}};
  };
  const paused=await runDocirChapters(ctx,whole,{model,config,checkpoint},()=>({}),deps(2));
  assert.deepEqual(paused,{kind:'pause',stage:'provider_reconcile',reason:'provider_result_pending'});
  // c00 was already running and finishes; c02 and c03 never start.
  assert.deepEqual([...fresh].sort(),['docir-c00-a1','docir-c01-a1']);
  assert.equal(progress.at(-1)!.value.chapters.c00.status,'no_change');
  assert.ok(journal.has('docir-c00-a1'));

  pauseC01=false;fresh.length=0;
  const resumed=await runDocirChapters(ctx,whole,{model,config,checkpoint},()=>({}),deps(2));
  assert.equal(resumed.kind,'done');
  // The same call ids are planned again; only unfinished chapters do new work.
  assert.deepEqual([...fresh].sort(),['docir-c01-a1','docir-c02-a1','docir-c03-a1']);
});
