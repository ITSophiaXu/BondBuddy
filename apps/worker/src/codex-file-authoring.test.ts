import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,mkdir,writeFile,readFile,readdir,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {runContainedModelCall,loadCodexAdapterConfig,CodexOutputValidationError,type ContainedCallInput} from './codex-adapter.js';
import {MemoryCodexJournal} from './codex-memory-journal.js';

async function setup(){
  const root=await mkdtemp(join(tmpdir(),'bb-native-files-test-'));
  let prepared=0,collected=0;
  const config={...loadCodexAdapterConfig({BB_CODEX_PATH:process.env.BB_CODEX_PATH}),command:[process.execPath,fileURLToPath(new URL('../test-fixtures/codex/fake-file-authoring.mjs',import.meta.url))],work_root:root,timeout_ms:20,authoring_timeout_ms:5000};
  const input:ContainedCallInput={owner_user_id:'synthetic-owner',project_id:'synthetic-project',job_id:'synthetic-job',run_id:'synthetic-run',trace_id:'synthetic-run',logical_call_id:'file-authoring-v1',prompt_snapshot_ref:'synthetic-prompt',prompt:'SCENARIO:file_done',output:{kind:'text'},result_schema_version:'synthetic-file-v1',
    fileWorkspace:{prepare:async cwd=>{prepared++;for(const dir of ['scratch','output'])await mkdir(join(cwd,dir));await writeFile(join(cwd,'input.json'),'{}');},
      collect:async cwd=>{collected++;return {file:await readFile(join(cwd,'output/fixture.txt'),'utf8')};}}};
  return {root,config,input,counts:()=>({prepared,collected})};
}
test('adapter releases borrowed business cwd but removes only its own process files on prepare failure',async()=>{
  const s=await setup();
  try{
    const cwd=await mkdtemp(join(s.root,'business-'));
    let released=0;
    const failure=new Error('synthetic preparation failure');
    const fileWorkspace={...s.input.fileWorkspace!,
      openAttempt:async()=>({cwd,dispose:async()=>{released++;}}),
      prepare:async(path:string)=>{
        assert.equal(path,cwd);
        assert.deepEqual(await readdir(path),[]);
        await writeFile(join(path,'owned-by-host'),'retained');
        throw failure;
      }};
    await assert.rejects(runContainedModelCall({...s.input,fileWorkspace},new MemoryCodexJournal(),s.config),e=>e===failure);
    assert.equal(released,1);
    assert.deepEqual(await readdir(cwd),['owned-by-host']);
    assert.equal((await readdir(s.root)).length,1);
    await assert.rejects(runContainedModelCall({...s.input,fileWorkspace},new MemoryCodexJournal(),s.config),/MODEL_ADAPTER_CONFIG_INVALID/);
    assert.equal(released,2);
  }finally{await rm(s.root,{recursive:true,force:true});}
});
test('direct file process records the direct limit, observes thresholds, and obeys earlier deadlines', {skip:process.platform!=='linux'}, async()=>{
  const s=await setup();
  try {
    const config={...s.config, direct_docx_budget_mode:'measure' as const};
    const input={...s.input,prompt:'SCENARIO:file_measured',fileWorkspace:{...s.input.fileWorkspace!,directDocx:true}};
    const journal=new MemoryCodexJournal();
    const initial=await runContainedModelCall(input,journal,config);
    assert.equal(initial.status,'completed');
    assert.equal(journal.executionConfigs[0].effective_timeout_ms,9_000_000);
    const usage=journal.runtimes[0].direct_docx_budget!;
    assert.equal(usage.time_limit_ms,9_000_000);
    assert.equal(usage.tool_calls,journal.runtimes[0].tool_attempts);
    assert.equal(usage.tool_calls,401);
    assert.equal(usage.tool_output_bytes,401*Buffer.byteLength('已完成'));
    assert.ok(usage.crossings.tool_calls_would_stop);
    const recovery=new MemoryCodexJournal();
    const deadlineAt=new Date(Date.now()+20_000).toISOString();
    const resumed=await runContainedModelCall({...input,remainingExecutionMs:async()=>40_000,
      fileWorkspace:{...input.fileWorkspace,recovery:true,deadlineAt}},recovery,config);
    assert.equal(resumed.status,'completed');
    assert.ok(recovery.executionConfigs[0].effective_timeout_ms>0 && recovery.executionConfigs[0].effective_timeout_ms<=20_000);
    assert.ok(recovery.runtimes[0].direct_docx_budget?.crossings.time_warning);
    assert.deepEqual(recovery.runtimes[0].adapter_version,journal.runtimes[0].adapter_version);
  } finally {await rm(s.root,{recursive:true,force:true});}
});
test('direct process uses the original clock when recovering a 90-minute workspace', {skip:process.platform!=='linux'}, async()=>{
  const s = await setup();
  try {
    const config = {...s.config,direct_docx_budget_mode:'measure' as const};
    // At minute 50 of a locked 90-minute window, the 63-minute warning is still in the future.
    const legacy = new MemoryCodexJournal();
    const workspace = {...s.input.fileWorkspace!, directDocx:true, recovery:true,
      deadlineAt:new Date(Date.now()+40*60_000).toISOString(),
      timeBudget:{limitMs:90*60_000,source:'legacy_capture' as const}};
    const restored = await runContainedModelCall({...s.input,remainingExecutionMs:async()=>100*60_000,
      fileWorkspace:workspace},legacy,config);
    assert.equal(restored.status,'completed');
    const restoredUsage = legacy.runtimes[0].direct_docx_budget!;
    assert.equal(restoredUsage.time_limit_ms,90*60_000);
    assert.ok('time_limit_source' in restoredUsage && restoredUsage.time_limit_source === 'legacy_capture');
    assert.equal(restoredUsage.crossings.time_warning,undefined);
  } finally {await rm(s.root,{recursive:true,force:true});}
});
test('file mode accepts prose, stores actual file result and replays without a second CLI', {skip:process.platform!=='linux'},async()=>{
  const s=await setup();try{
    const journal=new MemoryCodexJournal();const r=await runContainedModelCall(s.input,journal,s.config);
    assert.equal(r.status,'completed');assert.deepEqual(r.value,{file:'synthetic file'});
    assert.equal(r.attempts.length,1);assert.equal(r.attempts[0]!.adapter_version,'codex-file-authoring-1');
    assert.deepEqual(s.counts(),{prepared:1,collected:1});
    journal.prior={call_id:r.attempts[0]!.call_id,attempt_no:1,status:'completed',observed:true};
    journal.readCompleted=async()=>({value:r.value,result_sha256:r.attempts[0]!.result_sha256!});
    assert.equal((await runContainedModelCall(s.input,journal,s.config)).status,'reused');
    assert.deepEqual(s.counts(),{prepared:1,collected:1});
  }finally{await rm(s.root,{recursive:true,force:true});}
});
test('file mode cancellation kills the native command group and never collects or resends', {skip:process.platform!=='linux'},async()=>{
  const s=await setup();try{
    const abort=new AbortController(),journal=new MemoryCodexJournal();
    const r=await runContainedModelCall({...s.input,prompt:'SCENARIO:file_hang',signal:abort.signal,onEvent:e=>{if(e.type==='item.started')abort.abort();}},journal,s.config);
    assert.equal(r.status,'needs_reconcile');assert.equal(r.error_code,'MODEL_CANCELLED');assert.equal(r.attempts.length,1);
    assert.equal(r.attempts[0]!.usage.status,'unknown');assert.equal(s.counts().collected,0);
    journal.prior={call_id:r.attempts[0]!.call_id,attempt_no:1,status:'pending_reconcile',observed:true};
    assert.equal((await runContainedModelCall(s.input,journal,s.config)).status,'needs_reconcile');assert.equal(s.counts().prepared,1);
  }finally{await rm(s.root,{recursive:true,force:true});}
});
test('file mode validates actual output when a completed CLI has no final prose', {skip:process.platform!=='linux'},async()=>{
  const s=await setup();try{
    const result=await runContainedModelCall({...s.input,prompt:'SCENARIO:file_no_prose'},new MemoryCodexJournal(),s.config);
    assert.equal(result.status,'completed');assert.deepEqual(result.value,{file:'synthetic file'});
    assert.equal(result.attempts.length,1);assert.deepEqual(s.counts(),{prepared:1,collected:1});
  }finally{await rm(s.root,{recursive:true,force:true});}
});

test('known-invalid file output is a measured failure; storage errors still require reconciliation',{skip:process.platform!=='linux'},async()=>{
 const s=await setup();try{
  for(const [error,expected] of [[new CodexOutputValidationError('workpaper_source_coverage_incomplete'),'failed'],[new Error('synthetic_storage_error'),'needs_reconcile']] as const){
   const journal=new MemoryCodexJournal();
   const result=await runContainedModelCall({...s.input,fileWorkspace:{...s.input.fileWorkspace!,collect:async()=>{throw error;}}},journal,s.config);
   assert.equal(result.status,expected);assert.equal(result.attempts.length,1);
   assert.equal(result.attempts[0].usage.status,'measured');
   assert.equal(result.error_code,expected==='failed'?'MODEL_OUTPUT_SCHEMA_INVALID':'MODEL_RESULT_STORE_FAILED');
   assert.equal(result.value,null);
  }
 }finally{await rm(s.root,{recursive:true,force:true});}
});
