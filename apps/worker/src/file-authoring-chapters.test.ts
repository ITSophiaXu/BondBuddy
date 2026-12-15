import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {copyFile,mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import test,{type TestContext} from 'node:test';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {inflateRawSync} from 'node:zlib';
import {Pool} from 'pg';
import {digest,type PrivateBlobs} from '@bondbuddy/api/data';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import {DOCIR_CHAPTER_RESULT,docirChaptersEnabled,runDocirChapters} from './file-authoring-chapters.js';
import type {AuthoringTask} from './file-authoring-task-runtime.js';
import {FileAuthoringWorkspace} from './file-authoring-workspace.js';
import {fileAuthoringJournalOptions,type StageContext,type codexModelStage} from './run-pipeline.js';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
const python=process.env.BONDBUDDY_TEST_PYTHON??'python3';

test('the chapter engine is test-only and off by default',()=>{
  assert.equal(docirChaptersEnabled({}),false);
  assert.equal(docirChaptersEnabled({BB_TEST_DOCIR_CHAPTERS:'0'}),false);
  assert.equal(docirChaptersEnabled({BB_TEST_DOCIR_CHAPTERS:'1',NODE_ENV:'test'}),true);
  for(const env of [{BB_TEST_DOCIR_CHAPTERS:'1'},{BB_TEST_DOCIR_CHAPTERS:'1',NODE_ENV:'production'},{BB_TEST_DOCIR_CHAPTERS:'yes',NODE_ENV:'test'}])
    assert.throws(()=>docirChaptersEnabled(env),/AUTHORING_WORKSPACE_CONFIG_INVALID/);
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
  return {ctx,objects,whole,original,config:loadCodexAdapterConfig({BB_CODEX_WORK_ROOT:root}),downloads:()=>downloads};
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
  const {ctx,objects,whole,original,config,downloads}=await fixture(t);
  const calls:string[]=[];
  const model=chapterModel(async(ws,id,file)=>{
    const taskId=id.replace(/^docir-/,'').replace(/-a\d$/,'');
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
  const outcome=await runDocirChapters(ctx,whole,{model,config},(files,notes)=>({format_execution:'direct-docx-v1',authoring_summary:notes,
    effective_baseline_sha256:files['baseline.docx']?.sha256}));
  assert.equal(outcome.kind,'done');
  if(outcome.kind!=='done')return;
  assert.deepEqual(calls,['docir-c00-a1','docir-c01-a1','docir-c02-a1','docir-c03-a1','docir-c03-a2']);
  // One download for planning, one shared preparation for all chapter attempts.
  assert.equal(downloads(),2);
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
  const {ctx,objects,whole,original,config}=await fixture(t);
  const calls:string[]=[];
  const model=chapterModel(async(ws,id,file)=>{
    const taskId=id.replace(/^docir-/,'').replace(/-a\d$/,'');
    if(taskId==='c02')await writeFile(join(ws,file),'没有块标记的正文\n');
    return report(ws,taskId,taskId==='c02');
  },calls);
  const outcome=await runDocirChapters(ctx,whole,{model,config},(_files,notes)=>({authoring_summary:notes}));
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
  const {ctx,objects,whole,config}=await fixture(t);
  const calls:string[]=[];
  const model:typeof codexModelStage=options=>({name:options.name,run:async()=>{calls.push(options.logicalCallId);
    return options.logicalCallId==='docir-c01-a1'?{kind:'stopped'}:{kind:'stopped'};}});
  const outcome=await runDocirChapters(ctx,whole,{model,config},()=>({}));
  assert.equal(outcome.kind,'stopped');
  assert.deepEqual(calls,['docir-c00-a1']);
  assert.ok(![...objects.keys()].some(k=>k.includes('/docir-merge/')));
});
