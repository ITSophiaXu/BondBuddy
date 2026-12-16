import { mkdir, writeFile, copyFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { digest,Problem } from '@bondbuddy/api/data';
import { beginRunStage, CHAPTER_DELIVERY_RESERVE_MS, remainingRunExecutionMs, type checkpointStage, type recordFileAuthoringCaptureOutcome } from '@bondbuddy/api/queue';
import { isFileAuthoringRecoveryCallId, type FileAuthoringCapture } from '@bondbuddy/contracts';
import { fileAuthoringTimeoutMs, loadCodexAdapterConfig, type ContainedCallInput } from './codex-adapter.js';
import { restoredDirectDocxTimeBudget, type DirectDocxTimeBudget } from './direct-docx-budget.js';
import { freezeFinancialPlanForRecovery } from './direct-financial-workspace.js';
import { AuthoringSourceUnreadable, readFormatFile, WORD_FILE_MAX } from './file-authoring-format.js';
import { buildFileAuthoringInstructions, type FileAuthoringInstructionSources } from './file-authoring-instructions.js';
import { authorizedFileAuthoringRecovery, fileAuthoringContextDeadline, fileAuthoringUsesSmallBatches,
  recoverFileAuthoringInput, recordFileAuthoringCaptureFailure, restoreFileAuthoringWork, saveFileAuthoringRecovery,
  type FileAuthoringRecovery } from './file-authoring-recovery.js';
import { collectAuthoringOutputs, type AuthoringOutput, type AuthoringTaskResult } from './file-authoring-task-output.js';
import { SHARED_BINDING_FILE, writeSharedBinding, type PreparedInputs } from './file-authoring-workspace.js';
import { codexModelStage, type StageContext, type StageOutcome } from './run-pipeline.js';

export type { AuthoringTaskResult } from './file-authoring-task-output.js';
export const authoringHelpers=resolve(fileURLToPath(import.meta.url),'../../../../python/bondbuddy_file_authoring');
const trustedTools=['read_material.py','word_patch.py','pdf_pages.py','direct_batch.py','financial_occurrences.py','workspace.py'] as const;
type Recovery=FileAuthoringRecovery|null;
type AttemptState={shared:string;inputs:PreparedInputs;originals:Map<string,string>;plan?:Buffer;link?:()=>Promise<void>};
type FileWorkspace=NonNullable<ContainedCallInput['fileWorkspace']>;

export type AuthoringTask<Version extends string = string> = {
  scope:'whole'|'repair'|'part';
  id:string;
  stageName:string;
  templateVersion:string;
  resultSchemaVersion:Version;
  directDocx?:boolean;
  materialBytes:(number|undefined)[];
  prepareInputs:(shared:string,host:string|undefined,recovery:Recovery)=>Promise<PreparedInputs>;
  verifyLockedInput?:(lockedInput:Buffer)=>Promise<void>;
  instructions:(recovery:Recovery,smallBatches:boolean)=>FileAuthoringInstructionSources;
  tools:readonly (typeof trustedTools[number])[];
  prepareAttempt?:(cwd:string,originals:Map<string,string>,recovery:Recovery,smallBatches:boolean)=>Promise<void>;
  standalonePlan?:(cwd:string,recovery:Recovery)=>Promise<Buffer|undefined>;
  outputs:readonly AuthoringOutput[];
  summarize:(candidate:Awaited<ReturnType<typeof collectAuthoringOutputs>> & {cwd:string;instructions:FileAuthoringInstructionSources})=>
    Promise<Pick<AuthoringTaskResult,'summary'|'error'>>;
  validate:(value:unknown,ctx:StageContext)=>value is AuthoringTaskResult<Version>;
};

export type AuthoringRuntimeOptions={
  model?:typeof codexModelStage;
  config?:ReturnType<typeof loadCodexAdapterConfig>;
  checkpoint?:typeof checkpointStage;
  capture?:typeof recordFileAuthoringCaptureOutcome;
  beginStage?:typeof beginRunStage;
};

function checkTask(task:AuthoringTask){
  const {id,stageName,scope,outputs}=task;
  if(!/^[a-zA-Z0-9_-]{1,128}$/.test(id)||!/^[a-zA-Z0-9_-]{1,128}$/.test(stageName)
    || (scope!=='part')!==isFileAuthoringRecoveryCallId(id) || (scope==='whole')!==(id==='file-authoring-v1')
    || task.tools.some(name=>!trustedTools.includes(name)) || !outputs.some(o=>o.required)
    || new Set(outputs.map(o=>o.name)).size!==outputs.length
    || outputs.some(o=>!/^[-\w]+(?:\.[-\w]+)+$/.test(o.name)||o.name==='diagnostic.json'
      || o.maxBytes!==undefined&&(!Number.isSafeInteger(o.maxBytes)||o.maxBytes<1||o.maxBytes>WORD_FILE_MAX)))
    throw Error('AUTHORING_TASK_INVALID');
}

type Halt = Extract<StageOutcome,{kind:'pause'|'fail'|'stopped'}>;
type TaskOutcome<V extends string> = Halt |
  (Extract<StageOutcome,{kind:'done'}> & {value:AuthoringTaskResult<V>});

/** The adapter owns attempt release, provider intents, usage and completed-call replay. */
export async function executeAuthoringTask<V extends string>(ctx:StageContext,task:AuthoringTask<V>,
  options:AuthoringRuntimeOptions={}):Promise<TaskOutcome<V>>{
  checkTask(task);
  ctx.signal.throwIfAborted();
  const workspace=ctx.authoringWorkspace;
  if(!workspace&&!options.model)throw Error('AUTHORING_WORKSPACE_UNAVAILABLE');
  workspace?.check(ctx);
  const {id:logicalCallId,directDocx:direct=false}=task;
  let savedRecovery:Recovery,deadlineAt:string|undefined;
  try {
    savedRecovery=authorizedFileAuthoringRecovery(ctx,logicalCallId);
    deadlineAt=savedRecovery?.deadline_at??fileAuthoringContextDeadline(ctx,logicalCallId);
  } catch(error){
    if(error instanceof Error&&error.message==='AUTHORING_RECOVERY_UNSAFE')return {kind:'fail',code:'INPUT_REVISION_CONFLICT'};
    throw error;
  }
  const smallBatches=fileAuthoringUsesSmallBatches(ctx,savedRecovery);
  const instructions=task.instructions(savedRecovery,smallBatches);
  const name=savedRecovery?`${task.stageName}_resume_${digest(savedRecovery.attempt_id).slice(0,12)}`:task.stageName;
  const config=options.config??loadCodexAdapterConfig();
  const workRoot=join(process.env.BB_PARSE_STAGING_DIR??config.work_root,'file-authoring');
  const checkDeadline=()=>{
    ctx.signal.throwIfAborted();
    // Lock the clock only after capacity is granted. Expiry must not prevent journal replay.
    if(deadlineAt===undefined&&!savedRecovery)deadlineAt=new Date(Date.now()+fileAuthoringTimeoutMs(config,direct)).toISOString();
    if(deadlineAt!==undefined&&Date.parse(deadlineAt)<=Date.now())throw Error('AUTHORING_CONTEXT_DEADLINE_EXCEEDED');
  };
  const timeBudget:DirectDocxTimeBudget|undefined = !direct ? undefined : deadlineAt
    ? restoredDirectDocxTimeBudget((ctx.lease.checkpoint.file_authoring_recovery_captures ?? {}) as Record<string,FileAuthoringCapture>,
      logicalCallId,deadlineAt,Date.now())
    : {limitMs:fileAuthoringTimeoutMs(config,true),source:'workspace'};
  const attempts=new Map<string,AttemptState>();
  const openAttempt=workspace?async()=>{
    checkDeadline();
    // Replays never open a workspace and are allowed even after the send budget.
    if(task.scope==='part'&&ctx.checkpoint.input_lock?.prospectus_engine==='multi-chapter'){
      const remaining=await remainingRunExecutionMs(ctx.pool,ctx.lease)-CHAPTER_DELIVERY_RESERVE_MS;
      if(remaining<=0)throw Error('AUTHORING_CONTEXT_DEADLINE_EXCEEDED');
      if(!deadlineAt)throw Error('INPUT_REVISION_CONFLICT');
      deadlineAt=new Date(Math.min(Date.parse(deadlineAt),Date.now()+remaining)).toISOString();
    }
    const attempt=await workspace.open(ctx,{base:workRoot,task:logicalCallId,materialBytes:task.materialBytes,
      prepare:(shared,host)=>task.prepareInputs(shared,host,savedRecovery)});
    attempts.set(attempt.cwd,{shared:attempt.shared,inputs:attempt.inputs,originals:new Map(),plan:attempt.inputs.financialPlan,link:attempt.link});
    return {cwd:attempt.cwd,shared:attempt.shared,release:async()=>{
      attempts.delete(attempt.cwd);
      await attempt.release();
    }};
  }:undefined;
  const stateFor=(cwd:string)=>{
    ctx.signal.throwIfAborted();
    workspace?.check(ctx);
    const state=attempts.get(cwd);
    if(!state)throw Error('INPUT_REVISION_CONFLICT');
    return state;
  };
  const prepare=async(cwd:string)=>{
    checkDeadline();
    // Flat attempts exist only for injected standalone adapters, never as a lease fallback.
    if(!workspace)attempts.set(cwd,{shared:cwd,inputs:await task.prepareInputs(cwd,undefined,savedRecovery),originals:new Map()});
    const state=stateFor(cwd);
    const {inputs:{lockedInput,hashes},originals}=state;
    for(const dir of ['scratch','output'])await mkdir(join(cwd,dir),{mode:0o700});
    if(workspace){
      await state.link!();
      await task.verifyLockedInput?.(lockedInput);
      if(savedRecovery&&!(await recoverFileAuthoringInput(ctx,savedRecovery,lockedInput)).equals(lockedInput))throw Error('INPUT_REVISION_CONFLICT');
      await writeFile(join(cwd,'input.json'),lockedInput,{mode:0o400,flag:'wx'});
      originals.set(SHARED_BINDING_FILE,digest(await writeSharedBinding(cwd,lockedInput,hashes)));
    }
    originals.set('input.json',digest(lockedInput));
    const writeInstruction=async(file:string,text:string)=>{
      await writeFile(join(cwd,file),text,{mode:0o400,flag:'wx'});
      originals.set(file,digest(text));
    };
    await writeInstruction('task.md',instructions.taskInstructions);
    if(instructions.controlled)await writeInstruction('fixed-edit.md',instructions.fixedEditInstructions!);
    for(const tool of task.tools)await copyFile(join(authoringHelpers,tool),join(cwd,tool));
    await task.prepareAttempt?.(cwd,originals,savedRecovery,smallBatches);
    if(savedRecovery)await restoreFileAuthoringWork(ctx,cwd,savedRecovery,!!workspace&&direct);
    if(!workspace)state.plan=await task.standalonePlan?.(cwd,savedRecovery);
    stateFor(cwd);
  };
  const verifyInputs=async(cwd:string)=>{
    const {shared,inputs,originals}=stateFor(cwd);
    for(const [path,hash] of inputs.hashes)if(digest(await readFormatFile(shared,path))!==hash)throw Error('INPUT_REVISION_CONFLICT');
    for(const [path,hash] of originals)if(digest(await readFormatFile(cwd,path))!==hash)throw Error('INPUT_REVISION_CONFLICT');
    return stateFor(cwd);
  };
  const validate=(value:unknown):value is AuthoringTaskResult<V>=>task.validate(value,ctx)
    &&value.version===task.resultSchemaVersion&&value.input_hash===ctx.run.input_hash.trim();
  const collect:FileWorkspace['collect']=async(cwd,intent,response)=>{
    const {shared,inputs:{lockedInput},plan}=await verifyInputs(cwd);
    const candidate=await collectAuthoringOutputs(ctx,{cwd,shared,lockedInput,plan},task.outputs,intent.call_id,response);
    const result:AuthoringTaskResult<V>={version:task.resultSchemaVersion,input_hash:ctx.run.input_hash.trim(),files:candidate.files,
      ...await task.summarize({...candidate,cwd,instructions})};
    stateFor(cwd);
    if(!validate(result)||candidate.missing.length&&!result.error)throw Error('AUTHORING_TASK_RESULT_INVALID');
    return result;
  };
  const onFailure:FileWorkspace['onFailure']=async(cwd,intent)=>{
    const progressStage=async(stage:string)=>{
      try { await (options.beginStage??beginRunStage)(ctx.pool,ctx.lease,stage); }
      catch(error) { console.warn(JSON.stringify({event:'file_authoring_recovery_stage_failed',run_id:ctx.run.id,stage,error_class:error instanceof Error?error.name:'unknown'})); }
    };
    try{
      await progressStage('recovery_capture');
      const {plan}=await verifyInputs(cwd);
      if(!workspace&&plan)await freezeFinancialPlanForRecovery(cwd,plan);
      await saveFileAuthoringRecovery(ctx,cwd,intent,{checkpoint:options.checkpoint,capture:options.capture,deadlineAt,
        sharedDirect:workspace&&direct?{financialPlan:plan}:undefined});
      await progressStage('recovery_finalize');
    }catch(error){
      const saved=ctx.checkpoint.file_authoring_recovery as {attempt_id?:string}|undefined;
      if(!ctx.signal.aborted&&saved?.attempt_id!==intent.call_id)await recordFileAuthoringCaptureFailure(ctx,intent,error,options.capture);
      throw error;
    }
  };
  try {
    const result=await (options.model??codexModelStage)({name,logicalCallId,
      config:{...config,model_gateway:'enforce',model_max_request_bytes:config.model_max_request_bytes??2*1024*1024,work_root:workRoot},
      buildPrompt:async()=>buildFileAuthoringInstructions(instructions),schema:{},validate,
      resultSchemaVersion:task.resultSchemaVersion,templateVersion:task.templateVersion,
      fileWorkspace:{openAttempt,directDocx:direct,timeBudget,completionCheck:task.scope!=='part',recovery:!!savedRecovery,
        get deadlineAt(){return deadlineAt;},prepare,collect,onFailure:task.scope==='part'?undefined:onFailure}}).run(ctx);
    if(result.kind==='deliver'||result.kind==='qa_deliver')throw Error('AUTHORING_TASK_RESULT_INVALID');
    if(result.kind!=='done')return result;
    ctx.signal.throwIfAborted();
    workspace?.check(ctx);
    if(!validate(result.value))return {kind:'fail',code:'INPUT_REVISION_CONFLICT'};
    return {...result,value:result.value};
  } catch(error){
    if(ctx.signal.aborted)throw error;
    if(error instanceof Error&&error.message==='AUTHORING_CONTEXT_DEADLINE_EXCEEDED')return {kind:'fail',code:'MODEL_TIMEOUT'};
    if(error instanceof AuthoringSourceUnreadable)return {kind:'fail',code:'MATERIAL_UNREADABLE'};
    if(savedRecovery&&error instanceof Error&&['AUTHORING_RECOVERY_UNSAFE','INPUT_REVISION_CONFLICT','WORD_OUTPUT_BLOB_MISMATCH'].includes(error.message))
      return {kind:'fail',code:'INPUT_REVISION_CONFLICT'};
    throw error;
  }
}

type ChapterPolicy<V extends string>={
  beforeStart:()=>Promise<Halt|undefined>;
  retry:(task:AuthoringTask<V>,outcome:TaskOutcome<V>)=>Promise<AuthoringTask<V>|undefined>;
};

/** Only a chapter plan may fan out. Keep results indexed by the original plan, never completion time. */
export async function dispatchAuthoringTasks<V extends string>(ctx:StageContext,tasks:readonly AuthoringTask<V>[],
  options:AuthoringRuntimeOptions={},chapters?:ChapterPolicy<V>){
  const ids=new Set(tasks.map(t=>t.id)),stages=new Set(tasks.map(t=>t.stageName));
  if(!tasks.length||ids.size!==tasks.length||stages.size!==tasks.length)
    throw Error('AUTHORING_TASK_INVALID');
  for(const task of tasks)checkTask(task);
  const results:{id:string;outcome:Extract<TaskOutcome<V>,{kind:'done'}>}[]=[];
  if(!chapters){
    for(const task of tasks){
      const outcome=await executeAuthoringTask(ctx,task,options);
      if(outcome.kind!=='done')return outcome;
      results.push({id:task.id,outcome});
    }
    return {kind:'done' as const,results};
  }
  if(tasks.some(t=>t.scope!=='part'))throw Error('AUTHORING_TASK_INVALID');
  let cursor=0,halt:Halt|undefined,stopping=false;
  const stop=(reason:Halt)=>{
    stopping=true;
    // An unresolved observation must be reconciled even if another part failed.
    if(!halt||reason.kind==='stopped'||(halt.kind!=='stopped'&&reason.kind==='pause'&&reason.stage==='provider_reconcile'))
      halt=reason;
  };
  const ready=async()=>{
    if(stopping)return false;
    ctx.signal.throwIfAborted();
    const blocked=await chapters.beforeStart();
    if(blocked)stop(blocked);
    return !stopping;
  };
  const lane=async()=>{
    try{
      while(cursor<tasks.length&&await ready()){
        if(stopping||cursor>=tasks.length)return;
        const index=cursor++,task=tasks[index];
        let result=await executeAuthoringTask(ctx,task,options);
        if(!stopping&&(result.kind==='fail'||(result.kind==='done'&&result.value.error))){
          const retry=await chapters.retry(task,result);
          if(retry&&await ready()&&!stopping){
            if(retry.scope!=='part'||ids.has(retry.id)||stages.has(retry.stageName))
              throw Error('AUTHORING_TASK_INVALID');
            ids.add(retry.id);
            stages.add(retry.stageName);
            result=await executeAuthoringTask(ctx,retry,options);
          }
        }
        if(result.kind!=='done')return stop(result);
        if(result.value.error)return stop({kind:'fail',code:'WORD_QUALITY_REJECTED',
          checkpoint:{chapter_id:task.id,chapter_error:result.value.summary.reason}});
        results[index]={id:task.id,outcome:result};
      }
    }catch(error){
      stopping=true;
      if(error instanceof Problem&&error.code==='CAPABILITY_NOT_READY'&&
        (error.message==='user_paused'||error.message==='credits_exhausted'))
        return stop({kind:'pause',stage:error.message,reason:error.message});
      throw error;
    }
  };
  const settled=await Promise.allSettled(Array.from({length:Math.min(tasks.length,4)},lane));
  ctx.signal.throwIfAborted();
  if(halt?.kind==='pause'&&halt.stage==='provider_reconcile')return halt;
  for(const item of settled)if(item.status==='rejected')throw item.reason;
  if(halt)return halt;
  if(cursor!==tasks.length||results.length!==tasks.length){
    throw Error('AUTHORING_TASK_RESULT_INVALID');
  }
  return {kind:'done' as const,results};
}
