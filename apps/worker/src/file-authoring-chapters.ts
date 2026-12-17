/**
 * [Phase 3/4, 4/4] Multi-chapter authoring on the shared task runtime.
 *
 * DocIR (python/bondbuddy_docir) splits the base prospectus into chapters, extracts the financial
 * ledger and plans the report periods. Each chapter is then one `part` task on the Phase 2 runtime:
 * the Agent edits its chapter in a POC-style workspace under the attempt's output/docir/, the host
 * checks the returned chapter against its own copies and retries with the errors (at most 3 attempts,
 * each a new logical call), and finally merges the chapters into a tracked Word file.
 *
 * The merged candidate has the same shape as a whole-document direct candidate, so `word_delivery`
 * renders, checks, repairs and delivers it unchanged.
 *
 * Phase 4: `BB_PROSPECTUS_ENGINE=multi-chapter` selects this engine (default `whole`). The mode is
 * locked in the run checkpoint before the first candidate, so a resumed run keeps it whatever the
 * configuration says later. Up to DOCIR_CHAPTER_CONCURRENCY chapters run at once; each attempt is a
 * deterministic logical call, so a resumed run replays finished chapters from the call journal
 * instead of calling the model again. A chapter whose call fails (timeout, broken turn, invalid
 * output) only loses that attempt; after the last attempt it keeps its original text. One run-wide
 * time budget covers all chapters: no attempt starts unless the job's remaining execution time
 * leaves DOCIR_DELIVERY_RESERVE_MS for the merge and word_delivery, and no attempt runs into it.
 */
import {execFile} from 'node:child_process';
import {chmod,copyFile,mkdir,readFile,writeFile} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {digest} from '@bondbuddy/api/data';
import {FILE_AUTHORING_CHAPTER_DISPOSITIONS} from '@bondbuddy/contracts';
import {checkpointStage,remainingRunExecutionMs} from '@bondbuddy/api/queue';
import {readFormatFile,type FormatFileRef} from './file-authoring-format.js';
import {authoringPrefix,type AuthoringOutput,type AuthoringTaskResult} from './file-authoring-task-output.js';
import {authoringWorkRoot,executeAuthoringTask,type AuthoringRuntimeOptions,type AuthoringTask} from './file-authoring-task-runtime.js';
import {loadCodexAdapterConfig} from './codex-adapter.js';
import type {PreparedInputs} from './file-authoring-workspace.js';
import {readAuthoringFile} from './file-authoring-repair.js';
import type {StageContext,StageOutcome} from './run-pipeline.js';

const repo=resolve(fileURLToPath(import.meta.url),'../../../..');
const MiB=1024*1024;
const DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
/** Result version of one chapter task (not a Word candidate). */
export const DOCIR_CHAPTER_RESULT='docir-chapter-v1';
/** POC policy: first attempt plus two retries with the host's errors. */
export const DOCIR_MAX_ATTEMPTS=3;
const CHAPTER_MAX=16*MiB, REPORT_MAX=MiB;

type ChapterResult=AuthoringTaskResult<typeof DOCIR_CHAPTER_RESULT>;
type ChapterPlan={task_id:string;chapter_key:string;title:string;file:string;char_count:number};
type Prepared={version:'docir-prepare-v1';chapters:number;facts:number;warnings:string[];tasks:ChapterPlan[];
  report_period:string;base_report_period:string;period_mapping:unknown[]};
type Check={task_id:string;status:'committed'|'no_change'|'failed';errors:{rule:string;block_id:string|null;message:string}[];
  report:{pending?:unknown[]}|null};
type Assembled={counts:Record<string,number>;consistency:unknown[];pending:{kind:string;description:string;chapter_key?:string|null}[];
  export:{revisions:number;fallbacks:number;skipped:string[]}};

/** Model failures that only cost the chapter this attempt; anything else ends the run as before. */
const CHAPTER_FAILURES=new Set(['MODEL_TIMEOUT','MODEL_TURN_FAILED','MODEL_OUTPUT_SCHEMA_INVALID','MODEL_STREAM_BROKEN',
  'MODEL_PROCESS_EXIT_NONZERO','MODEL_OUTPUT_TOO_LARGE','MODEL_PROVIDER_OUTPUT_LIMIT','MODEL_CONTEXT_ROTATION_REQUIRED',
  'MODEL_TOOL_ATTEMPT_BLOCKED','MODEL_PROVIDER_PAYLOAD_TOO_LARGE']);
/**
 * Failures whose usage may be unknown: the API settles each with an unknown-usage disposition, at most
 * FILE_AUTHORING_CHAPTER_DISPOSITIONS.perChapter per chapter, so the plan stops retrying that chapter first.
 */
const UNKNOWN_USAGE_FAILURES=new Set(['MODEL_TIMEOUT','MODEL_TURN_FAILED','MODEL_STREAM_BROKEN','MODEL_PROCESS_EXIT_NONZERO',
  'MODEL_OUTPUT_TOO_LARGE','MODEL_PROVIDER_OUTPUT_LIMIT','MODEL_CONTEXT_ROTATION_REQUIRED','MODEL_PROVIDER_PAYLOAD_TOO_LARGE']);
/** One reply exceeded the provider's output cap: the retry works in small saved steps (like whole documents). */
const OUTPUT_LIMIT_FAILURES=new Set(['MODEL_OUTPUT_TOO_LARGE','MODEL_PROVIDER_OUTPUT_LIMIT']);
/** The session's context grew past the request cap: the retry rereads less (more, smaller steps would make it worse). */
const CONTEXT_FAILURES=new Set(['MODEL_PROVIDER_PAYLOAD_TOO_LARGE','MODEL_CONTEXT_ROTATION_REQUIRED']);
const failureReason=(code:string)=>OUTPUT_LIMIT_FAILURES.has(code)?'模型单次输出超出上限'
  :CONTEXT_FAILURES.has(code)?'模型会话上下文超出上限':code==='MODEL_TIMEOUT'?'模型调用超时':'模型调用中断';
const retryHint=(code:string)=>OUTPUT_LIMIT_FAILURES.has(code)
  ?'。上一次在单次工具调用中输出过多：本次每步只改一个小节或一小批块，改完即保存，不要一次重写整章。'
  :CONTEXT_FAILURES.has(code)?'。上一次会话上下文过大被中断：本次不要反复读取整章、台账或附注全文，用工具按需检索后直接修改并保存。':'';
/** Shortest attempt worth starting; a smaller budget keeps the chapter's original text. */
export const DOCIR_MIN_ATTEMPT_MS=5*60_000;

/** Chapters in flight at once within one run. */
export const DOCIR_CHAPTER_CONCURRENCY=4;
/** Execution time kept for the merge and word_delivery (render, checks, repairs). */
export const DOCIR_DELIVERY_RESERVE_MS=20*60_000;

export type ProspectusEngine='whole'|'multi-chapter';
const ENGINE_STAGE='prospectus_engine';

/** The only switch: BB_PROSPECTUS_ENGINE=whole (default) or multi-chapter. Anything else is a configuration error. */
export function prospectusEngine(env:NodeJS.ProcessEnv=process.env):ProspectusEngine{
  const value=env.BB_PROSPECTUS_ENGINE??'';
  if(value===''||value==='whole')return 'whole';
  if(value==='multi-chapter')return value;
  throw Error('PROSPECTUS_ENGINE_CONFIG_INVALID');
}

/**
 * The engine of this run's first candidate. `multi-chapter` is locked in the run checkpoint before any
 * chapter starts; `whole` is locked by the whole-document prompt checkpoint (file_authoring_v1_prompt),
 * which is pinned before its first model call. A resumed run keeps either choice; neither a
 * configuration change nor a failed chapter switches the mode.
 */
export async function lockedProspectusEngine(ctx:StageContext,checkpoint:typeof checkpointStage=checkpointStage,
  env:NodeJS.ProcessEnv=process.env):Promise<ProspectusEngine>{
  const saved=ctx.checkpoint[ENGINE_STAGE]?.engine;
  if(saved!==undefined){
    if(saved==='whole'||saved==='multi-chapter')return saved;
    throw Error('INPUT_REVISION_CONFLICT');
  }
  const startedWhole=Object.keys(ctx.checkpoint).some(k=>k.startsWith('file_authoring_v1'))
    ||ctx.lease.checkpoint.file_authoring_recovery!==undefined;
  const engine=startedWhole?'whole':prospectusEngine(env);
  if(engine==='whole')return engine;
  await checkpoint(ctx.pool,ctx.lease,ENGINE_STAGE,{engine},false);
  ctx.checkpoint[ENGINE_STAGE]={engine};
  return engine;
}

/** The ledger and notes every chapter reads, under the run's shared/data/ (read-only to attempts). */
const SHARED_LEDGER='data/docir';
/** The same directory as seen from a chapter workspace (cwd/output/docir → cwd/data link → shared/data). */
const SHARED_LEDGER_FROM_WS='../../data/docir';

export type DocirDependencies={
  /** Remaining job execution time (default: the run's lease). */
  remainingMs?:()=>Promise<number>;
  /** Test seams for the fixed limits. */
  concurrency?:number;
  reserveMs?:number;
};
type ChapterState={status:'running'|'committed'|'no_change'|'failed'|'skipped';attempts:number};

/** One host command of bondbuddy_docir.host; stdout is its JSON result. */
async function docir<T>(args:string[],signal?:AbortSignal):Promise<T>{
  const {stdout}=await promisify(execFile)(process.env.BONDBUDDY_WORD_PYTHON??process.env.BONDBUDDY_TEST_PYTHON??'python3',
    ['-B','-s','-m','bondbuddy_docir.host',...args],
    {cwd:repo,env:{...process.env,PYTHONPATH:join(repo,'python'),PYTHONIOENCODING:'utf-8'},timeout:600000,maxBuffer:64*MiB,signal});
  return JSON.parse(stdout) as T;
}

/** A declared model file outside output/; missing or unsafe counts as a missing output. */
async function optionalFile(root:string,name:string,max:number){
  try { return await readFormatFile(root,name,max); }
  catch(error){
    if(error instanceof Error&&(error.message==='WORD_OUTPUT_UNSAFE'||'code' in error&&error.code==='ENOENT'))return undefined;
    throw error;
  }
}

function validChapter(value:unknown,ctx:StageContext):value is ChapterResult{
  const r=value as ChapterResult;
  const ref=(f?:FormatFileRef)=>!!f&&f.key.startsWith(authoringPrefix(ctx))&&!f.key.includes('..')&&/^[a-f0-9]{64}$/.test(f.sha256)
    &&Number.isSafeInteger(f.byte_size)&&f.byte_size>0;
  return !!r&&r.version===DOCIR_CHAPTER_RESULT&&r.input_hash===ctx.run.input_hash.trim()&&!!r.summary
    &&(r.error==='DOCIR_CHAPTER_OUTPUT_MISSING'||ref(r.files?.['chapter.md'])&&ref(r.files?.['report.json']));
}

/** The chapter Agent works in output/docir/ (POC layout); everything else in the attempt is read-only. */
function chapterInstructions(turn:string){
  return ['# 募集说明书分章更新（多章节模式）','',
    '本任务只更新一个章节。章节工作区在 `output/docir/`：先执行 `cd output/docir`，再按其中的 `AGENTS.md` 完成任务；'
    +'工作区内的工具命令（如 `python tools/doclint.py`）都在该目录下运行。',
    '只修改 `AGENTS.md` 允许修改的文件（本章 `doc/sections/` 文件与 `out/report.json`），不要修改其他章节或工作区以外的文件。'
    +'需要核对原件时，原始材料在 cwd 的 `materials/`（可用 `python read_material.py`）。宿主会在你结束后用自己的副本独立校验本章。',
    '','## 本轮指令','',turn].join('\n');
}

/**
 * Run the chapters of `whole` (a direct-docx Word task) and return a Word candidate built by the host.
 * `summarize` supplies the stage's direct-docx summary fields for the merged candidate.
 */
export async function runDocirChapters(ctx:StageContext,whole:AuthoringTask<'codex-file-word-v1'>,options:AuthoringRuntimeOptions,
  summarize:(files:Record<string,FormatFileRef>,notes:string[])=>Record<string,unknown>,deps:DocirDependencies={}):Promise<StageOutcome>{
  const workspace=ctx.authoringWorkspace;
  if(!workspace)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
  {
    // Planning uses the run workspace itself (Phase 1): one download into shared/, the DocIR
    // preparation in host/docir, and the ledger and notes published once under shared/data/docir.
    const prepareWhole=whole.prepareInputs;
    const prepareInputs=async(shared:string,host:string|undefined,recovery:Parameters<typeof prepareWhole>[2]):Promise<PreparedInputs>=>{
      if(!host)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
      const inputs=await prepareWhole(shared,host,recovery);
      await docir(['prepare','--input',join(host,'input.json'),'--materials-root',shared,'--out',join(host,'docir'),'--run-id',ctx.run.id],ctx.signal);
      await mkdir(join(shared,SHARED_LEDGER),{mode:0o700});
      for(const name of ['ledger.json','notes.json']){
        const target=join(shared,SHARED_LEDGER,name);
        await copyFile(join(host,'docir','prep','data',name),target);
        await chmod(target,0o400);
        inputs.hashes.set(`${SHARED_LEDGER}/${name}`,digest(await readFile(target)));
      }
      return inputs;
    };
    whole={...whole,prepareInputs};
  }
  const config=options.config??loadCodexAdapterConfig();
  const {shared,host,inputs}=await workspace.ready(ctx,{base:authoringWorkRoot(config),materialBytes:whole.materialBytes,
    prepare:(s,h)=>whole.prepareInputs(s,h,null)});
  const out=join(host,'docir'),root=join(out,'run');
  {
    await mkdir(root,{recursive:true,mode:0o700});
    const locked=JSON.parse(inputs.lockedInput.toString('utf8')) as {baseline_path:string;revision_author:string};
    const prepared=JSON.parse(await readFile(join(out,'prepare.json'),'utf8')) as Prepared;
    if(prepared.version!=='docir-prepare-v1'||!prepared.tasks.length)throw Error('DOCIR_PREPARE_INVALID');
    const concurrency=deps.concurrency??DOCIR_CHAPTER_CONCURRENCY,reserveMs=deps.reserveMs??DOCIR_DELIVERY_RESERVE_MS;
    const remainingMs=deps.remainingMs??(()=>remainingRunExecutionMs(ctx.pool,ctx.lease));
    type Result={task_id:string;status:string;chapter:string|null;report:Check['report'];errors:Check['errors']};
    const results=new Map<string,Result>();
    const progress:Record<string,ChapterState>={};
    // Serialized so an older snapshot of the progress never lands after a newer one.
    let saving:Promise<void>=Promise.resolve();
    const saveProgress=()=>saving=saving.then(()=>(options.checkpoint??checkpointStage)(ctx.pool,ctx.lease,'docir_chapters',
      {version:'docir-progress-v1',chapters:structuredClone(progress)},false));
    let stopWith:Exclude<StageOutcome,{kind:'done'}>|undefined;
    const runChapter=async(plan:ChapterPlan)=>{
      let errors:Check['errors']=[],previous:string|undefined,accepted:Check|undefined,skipped=false,unknownUsage=0;
      let lastFailure:string|undefined;
      progress[plan.task_id]={status:'running',attempts:0};
      for(let attempt=1;attempt<=DOCIR_MAX_ATTEMPTS&&!accepted&&!stopWith;attempt++){
        // Run-wide budget: never start an attempt that would eat the merge and delivery reserve.
        const budget=await remainingMs()-reserveMs;
        if(budget<DOCIR_MIN_ATTEMPT_MS){skipped=true;break;}
        progress[plan.task_id].attempts=attempt;
        const dir=join(root,'results',`${plan.task_id}-a${attempt}`);
        await mkdir(dir,{recursive:true});
        const errorsFile=join(dir,'previous-errors.json');
        await writeFile(errorsFile,JSON.stringify(errors));
        const turn=await docir<{turn_input:string}>(['turn','--out',out,'--task',plan.task_id,'--attempt',String(attempt),'--errors',errorsFile],ctx.signal);
        const outputs:AuthoringOutput[]=[
          {name:'chapter.md',mediaType:'text/markdown',required:true,maxBytes:CHAPTER_MAX,
            fromHost:({cwd})=>optionalFile(join(cwd,'output','docir'),plan.file,CHAPTER_MAX)},
          {name:'report.json',mediaType:'application/json',required:true,maxBytes:REPORT_MAX,
            fromHost:({cwd})=>optionalFile(join(cwd,'output','docir','out'),'report.json',REPORT_MAX)}];
        const task:AuthoringTask<typeof DOCIR_CHAPTER_RESULT>={
          scope:'part',id:`docir-${plan.task_id}-a${attempt}`,stageName:`docir_${plan.task_id}_a${attempt}`.replaceAll('-','_'),
          templateVersion:'docir-chapter-v1',resultSchemaVersion:DOCIR_CHAPTER_RESULT,directDocx:false,timeLimitMs:budget,
          materialBytes:whole.materialBytes,prepareInputs:whole.prepareInputs,tools:['read_material.py'],
          instructions:()=>({controlled:false,taskInstructions:chapterInstructions(turn.turn_input)}),
          prepareAttempt:async cwd=>{
            await docir(['workspace','--out',out,'--task',plan.task_id,'--ws',join(cwd,'output','docir'),'--attempt',String(attempt),
              '--shared-data',SHARED_LEDGER_FROM_WS,
              '--errors',errorsFile,...(previous?['--previous',previous]:[])],ctx.signal);
          },
          outputs,
          summarize:async({missing})=>missing.length
            ?{summary:{chapter:plan.task_id,attempt,missing_files:missing},error:'DOCIR_CHAPTER_OUTPUT_MISSING'}
            :{summary:{chapter:plan.task_id,attempt}},
          validate:validChapter,
        };
        const outcome=await executeAuthoringTask(ctx,task,options);
        if(outcome.kind==='fail'&&CHAPTER_FAILURES.has(outcome.code)){
          // Only this attempt is lost (the API settled the call; siblings keep running). The next one starts
          // from the last rejected draft, if any; after an output-size failure it is told to work in small steps.
          lastFailure=`${failureReason(outcome.code)}（${outcome.code}）`;
          errors=[{rule:'A01',block_id:null,message:`上一次执行未完成：${lastFailure}，请重新完成本章`+retryHint(outcome.code)}];
          if(UNKNOWN_USAGE_FAILURES.has(outcome.code)&&++unknownUsage>=FILE_AUTHORING_CHAPTER_DISPOSITIONS.perChapter)break;
          continue;
        }
        // Pause, stop or a run-level failure: start nothing new; finished chapters replay on resume.
        if(outcome.kind!=='done'){stopWith??=outcome;break;}
        const value=outcome.value;
        if(value.error){
          errors=[{rule:'A00',block_id:null,message:'章节或 out/report.json 未写回工作区'}];
          continue;
        }
        const chapter=join(dir,'chapter.md'),report=join(dir,'report.json');
        await writeFile(chapter,await readAuthoringFile(ctx,value.files['chapter.md'],CHAPTER_MAX));
        await writeFile(report,await readAuthoringFile(ctx,value.files['report.json'],REPORT_MAX));
        const checked=await docir<Check>(['check','--out',out,'--task',plan.task_id,'--chapter',chapter,'--report',report],ctx.signal);
        if(checked.status==='failed'){errors=checked.errors;previous=chapter;continue;}
        accepted=checked;
        results.set(plan.task_id,{task_id:plan.task_id,status:checked.status,chapter,report:checked.report,errors:[]});
      }
      if(stopWith&&!accepted)return;
      if(!accepted)results.set(plan.task_id,{task_id:plan.task_id,status:'failed',chapter:null,report:null,
        errors:skipped?[{rule:'B00',block_id:null,message:'总时间预算不足，未执行，保留原文'}]
          :lastFailure&&!previous?[{rule:'A01',block_id:null,message:`${lastFailure}，保留原文`}]:errors.slice(0,20)});
      progress[plan.task_id].status=accepted?accepted.status as ChapterState['status']:skipped?'skipped':'failed';
      await saveProgress();
    };
    // A fixed pool of runners; once a chapter stops the plan, no runner takes another chapter.
    const queue=[...prepared.tasks];
    const runners=Array.from({length:Math.min(concurrency,queue.length)},async()=>{
      for(let plan=queue.shift();plan&&!stopWith;plan=queue.shift())await runChapter(plan);
    });
    const settled=await Promise.allSettled(runners);
    await saving;
    const rejected=settled.find((r):r is PromiseRejectedResult=>r.status==='rejected');
    if(rejected)throw rejected.reason;
    // Never publish a partial document.
    if(stopWith)return stopWith;
    const ordered=prepared.tasks.map(t=>results.get(t.task_id)!);
    const resultsFile=join(root,'results.json'),tracked=join(root,'tracked.docx');
    await writeFile(resultsFile,JSON.stringify(ordered));
    const assembled=await docir<Assembled>(['assemble','--out',out,'--results',resultsFile,'--tracked',tracked,
      '--author',locked.revision_author],ctx.signal);
    // Store the merged candidate exactly like a model candidate: private key, read back and verified.
    const files:Record<string,FormatFileRef>={};
    const store=async(name:string,bytes:Buffer,mediaType:string)=>{
      ctx.signal.throwIfAborted();
      const sha256=digest(bytes),key=`${authoringPrefix(ctx)}docir-merge/${sha256}/${name}`;
      await ctx.blobs.put(key,bytes,mediaType);
      const stored=await ctx.blobs.getIfExistsBounded(key,Math.max(bytes.length,1));
      if(!stored||stored.length!==bytes.length||digest(stored)!==sha256)throw Error('AUTHORING_OUTPUT_STORE_FAILED');
      files[name]={key,sha256,byte_size:bytes.length};
    };
    await store('tracked.docx',await readFile(tracked),DOCX);
    await store('baseline.docx',await readFormatFile(shared,locked.baseline_path),DOCX);
    await store('input.json',inputs.lockedInput,'application/json');
    if(inputs.financialPlan)await store('financial-plan.json',inputs.financialPlan,'application/json');
    const failed=ordered.filter(r=>r.status==='failed').map(r=>r.task_id);
    const skipped=Object.entries(progress).filter(([,p])=>p.status==='skipped').map(([id])=>id);
    const notes=[`分章执行：${prepared.tasks.length} 章，提交 ${assembled.counts.committed ?? 0}、无需修改 ${assembled.counts.no_change ?? 0}、`
      +`未通过宿主校验 ${failed.length}${failed.length?`（${failed.join('、')}，保留原文）`:''}`
      +`${skipped.length?`，其中因总时间预算不足未执行 ${skipped.length}（${skipped.join('、')}）`:''}；待确认 ${assembled.pending.length} 项，`
      +`全文一致性问题 ${assembled.consistency.length} 项。报告期 ${prepared.report_period}（原稿 ${prepared.base_report_period}）。`,
      // Every chapter that kept its original text says why.
      ...ordered.filter(r=>r.status==='failed').map(r=>{
        const title=prepared.tasks.find(t=>t.task_id===r.task_id)?.title??r.task_id;
        return `- [chapter_kept_original] ${r.task_id} ${title}：${(r.errors[0]?.message??'未通过宿主校验').slice(0,200)}`;
      }),
      ...assembled.pending.slice(0,60).map(p=>`- [${p.kind}] ${p.chapter_key??'全文'}：${p.description}`.slice(0,400))];
    return {kind:'done',value:{version:'codex-file-word-v1',input_hash:ctx.run.input_hash.trim(),files,
      summary:{...summarize(files,[notes.join('\n').slice(0,12000)]),authoring_engine:'docir-chapters-v1',
        docir:{chapters:prepared.tasks.length,counts:assembled.counts,failed_chapters:failed,skipped_chapters:skipped,
          failure_reasons:Object.fromEntries(ordered.filter(r=>r.status==='failed').map(r=>[r.task_id,(r.errors[0]?.message??'').slice(0,200)])),
          concurrency,attempts:Object.fromEntries(Object.entries(progress).map(([id,p])=>[id,p.attempts])),pending:assembled.pending.length,
          consistency_issues:assembled.consistency.length,revisions:assembled.export.revisions,
          fallbacks:assembled.export.fallbacks,warnings:prepared.warnings.slice(0,20)}}}};
  }
}
