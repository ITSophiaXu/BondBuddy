import assert from 'node:assert/strict';
import {test} from 'node:test';
import {DEFAULT_CODEX_CONTEXT_CONFIG,CONTEXT_TASK_ROLES,resolveCodexContextProfile,loadCodexContextConfig,validateCodexContextConfig} from './codex-context-profiles.js';
import {loadCodexAdapterConfig,runContainedModelCall,DEFAULT_DISABLED_FEATURES,type CodexAdapterConfig} from './codex-adapter.js';
import {MemoryCodexJournal} from './codex-memory-journal.js';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

test('DeepSeek uses 256K and Copilot preserves its original thresholds in every role',()=>{
  for(const role of CONTEXT_TASK_ROLES){
    const ds=resolveCodexContextProfile('deepseek','deepseek-flash',role);
    const cp=resolveCodexContextProfile('copilot_enterprise','gpt-6-sol',role);
    assert.equal(ds.auto_compact_token_limit,256000);
    assert.equal(cp.auto_compact_token_limit,role==='file'?128000:900000);
    assert.equal(ds.context_window,1000000);assert.equal(cp.context_window,1000000);
    assert.equal(ds.profile_source,'configured');assert.equal(cp.profile_source,'configured');
  }
});
test('configuration rejects duplicate, invalid, fractional, unsafe and missing tuple limits',()=>{
  const row=DEFAULT_CODEX_CONTEXT_CONFIG.profiles[0];
  for(const invalid of [0,-1,1.5,NaN,Infinity,'256000',Number.MAX_SAFE_INTEGER])
    assert.throws(()=>validateCodexContextConfig({version:'test',profiles:[{...row,auto_compact_token_limit:invalid}]}),/MODEL_ADAPTER_CONFIG_INVALID/);
  for(const patch of [{context_window:100000},{max_context_window:500000},{task_role:'unknown'},{model_provider:'unsafe / provider'}])
    assert.throws(()=>validateCodexContextConfig({version:'test',profiles:[{...row,...patch}]}),/MODEL_ADAPTER_CONFIG_INVALID/);
  assert.throws(()=>loadCodexContextConfig('{broken'),/MODEL_ADAPTER_CONFIG_INVALID/);
  assert.throws(()=>loadCodexContextConfig(''),/MODEL_ADAPTER_CONFIG_INVALID/);
  assert.throws(()=>validateCodexContextConfig({version:'test',profiles:[row,row]}),/MODEL_ADAPTER_CONFIG_INVALID/);
  assert.throws(()=>resolveCodexContextProfile('deepseek','deepseek-flash','file',{version:'test',profiles:[row]}),/MODEL_ADAPTER_CONFIG_INVALID/);
});
test('exact tuple selection and content fingerprint distinguish independently versioned limits',()=>{
  const config={version:'synthetic-context-v1',profiles:DEFAULT_CODEX_CONTEXT_CONFIG.profiles.map(p=>({...p}))};
  config.profiles.push({...config.profiles.find(p=>p.model_provider==='deepseek'&&p.task_role==='file')!,model_id:'synthetic-other-model',auto_compact_token_limit:240000});
  assert.equal(resolveCodexContextProfile('deepseek','synthetic-other-model','file',config).auto_compact_token_limit,240000);
  const original=resolveCodexContextProfile('deepseek','deepseek-flash','file',config);
  config.profiles.find(p=>p.model_provider==='deepseek'&&p.task_role==='file')!.auto_compact_token_limit=300000;
  const changed=resolveCodexContextProfile('deepseek','deepseek-flash','file',config);
  assert.equal(original.auto_compact_token_limit,256000);assert.equal(changed.auto_compact_token_limit,300000);
  assert.notEqual(changed.context_config_sha256,original.context_config_sha256);
  assert.equal(resolveCodexContextProfile('copilot_enterprise','gpt-6-sol','file',config).auto_compact_token_limit,128000);
  assert.equal(resolveCodexContextProfile('deepseek','deepseek-flash','review',config).auto_compact_token_limit,256000);
  assert.equal(resolveCodexContextProfile('deepseek','deepseek-flash','file',{...config,profiles:[...config.profiles].reverse()}).context_config_sha256,changed.context_config_sha256);
  assert.notEqual(resolveCodexContextProfile('deepseek','deepseek-flash','file',{...config,version:'synthetic-context-v2'}).context_config_sha256,changed.context_config_sha256);
  const compatibility=resolveCodexContextProfile('synthetic','custom-model','file');
  assert.equal(compatibility.profile_source,'legacy_compatibility');assert.equal(compatibility.auto_compact_token_limit,128000);
});
test('environment configuration is validated without changing the existing model version',()=>{
  const c=loadCodexAdapterConfig({BB_CODEX_CONFIG_VERSION:'existing-model-version',BB_CODEX_CONTEXT_CONFIG_JSON:JSON.stringify(DEFAULT_CODEX_CONTEXT_CONFIG)});
  assert.equal(c.model_config_version,'existing-model-version');assert.equal(c.context_config?.version,'codex-context-20261211-v1');
  assert.throws(()=>loadCodexAdapterConfig({BB_CODEX_CONTEXT_CONFIG_JSON:'{"version":"bad","profiles":[]}'}),/MODEL_ADAPTER_CONFIG_INVALID/);
});
test('before-spawn evidence records the selected tuple, including failed attempts',async()=>{
  const root=await mkdtemp(join(tmpdir(),'bb-context-evidence-'));
  const fake=fileURLToPath(new URL('../test-fixtures/codex/fake-codex.mjs',import.meta.url));
  const config:CodexAdapterConfig={...loadCodexAdapterConfig({}),command:[process.execPath,fake],timeout_ms:2000,
    kill_grace_ms:100,work_root:root,path_env:process.env.PATH??'/usr/bin:/bin',disabled_features:DEFAULT_DISABLED_FEATURES,max_schema_reasks:0};
  try{
    const journal=new MemoryCodexJournal();
    const result=await runContainedModelCall({owner_user_id:'synthetic-owner',project_id:'synthetic-project',job_id:'synthetic-job',run_id:'synthetic-run',trace_id:'synthetic-run',
      logical_call_id:'synthetic-context',prompt_snapshot_ref:'synthetic-prompt',prompt:'SCENARIO:invalid_json',result_schema_version:'synthetic-v1',
      output:{kind:'json',schema:{type:'object',properties:{ok:{type:'boolean'}},required:['ok'],additionalProperties:false},validate:()=>false}},journal,config);
    assert.equal(result.status,'failed');assert.equal(journal.executionConfigs.length,1);
    assert.deepEqual(journal.executionConfigs[0].context_config,resolveCodexContextProfile('deepseek','deepseek-flash','text'));
    assert.ok(journal.events.indexOf('config:1')<journal.events.indexOf('exec_log:1'));
  }finally{await rm(root,{recursive:true,force:true});}
});
