import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {buildCodexArgs,loadCodexAdapterConfig,type CodexAdapterConfig} from './codex-adapter.js';
import {DEFAULT_CODEX_CONTEXT_CONFIG,resolveCodexContextProfile} from './codex-context-profiles.js';
import {CODEX_TASK_PROFILES,codexTaskInstructions,type CodexTaskProfile} from './codex-task-profiles.js';

const options={cwd:'/synthetic/cwd',schemaFile:null,ephemeral:true,resumeThreadId:null};
const modes={text:{},materials:{materialDataFile:'/synthetic/cwd/materials.json'},
  review:{reviewDataFile:'/synthetic/cwd/review.json',reviewTraceFile:'/synthetic/review-trace.json'},
  image:{imageFile:'/synthetic/input.png'},file:{fileAuthoring:true,fileCompletion:true,directDocx:true}};
const deepseek=loadCodexAdapterConfig({});
const copilot:CodexAdapterConfig={...deepseek,model_provider:'copilot_enterprise',model_id:'gpt-6-sol',
  base_url:'https://api.enterprise.githubcopilot.com',reasoning_effort:'max',
  credential:{kind:'command',path:'/usr/local/bin/bb-copilot-token',oauth_file:'/synthetic/oauth'}};

for(const role of Object.keys(modes) as CodexTaskProfile[]) test(`${role}: both providers share one role on initial and recovery calls`,()=>{
  for(const config of [deepseek,copilot])for(const recovery of [false,true]){
    const args=buildCodexArgs(config,{...options,...modes[role],fileRecovery:role==='file'&&recovery});
    const catalogs=args.filter(x=>x.startsWith('model_catalog_json='));
    assert.deepEqual(catalogs,[`model_catalog_json="/opt/bondbuddy/${CODEX_TASK_PROFILES[role][config===deepseek?'deepseek':'copilot']}"`]);
    assert.deepEqual(args.filter(x=>x.startsWith('instructions=')),['instructions='+JSON.stringify(CODEX_TASK_PROFILES[role].instructions)]);
    const expected=resolveCodexContextProfile(config.model_provider,config.model_id,role,config.context_config);
    assert.ok(args.includes(`model_context_window=${expected.context_window}`));
    assert.ok(args.includes(`model_auto_compact_token_limit=${expected.auto_compact_token_limit}`));
    if(role!=='file')assert.ok(args.includes('read-only'));
    if(role==='materials')assert.ok(args.includes('mcp_servers.bb_materials.required=true'));
    if(role==='review')assert.ok(args.includes('mcp_servers.bb_review.required=true'));
  }
});

test('all provider catalogs are built from the same authoritative task roles',async()=>{
  const generator=await import(new URL('../../../deploy/m1/scripts/build-task-model-catalogs.mjs',import.meta.url).href);
  const root=await mkdtemp(join(tmpdir(),'bb-task-catalogs-'));
  try{
    const source=fileURLToPath(new URL('../../../deploy/m1',import.meta.url));
    const names=await generator.buildTaskModelCatalogs(source,root,CODEX_TASK_PROFILES);
    assert.equal(names.length,10);
    for(const [taskRole,role] of Object.entries(CODEX_TASK_PROFILES)){
      const read=async(name:string)=>JSON.parse(await readFile(join(root,name),'utf8')).models[0];
      const ds=await read(role.deepseek),cp=await read(role.copilot);
      assert.equal(ds.base_instructions,role.instructions);assert.equal(cp.base_instructions,role.instructions);
      assert.equal(ds.model_messages,null);assert.equal(cp.model_messages,null);
      assert.equal(ds.slug,'deepseek-flash');assert.equal(cp.slug,'gpt-6-sol');
      for(const field of ['tool_mode','shell_type','input_modalities'])assert.deepEqual(ds[field],cp[field],field);
      for(const [provider,model] of [['deepseek',ds],['copilot_enterprise',cp]] as const){
        const expected=resolveCodexContextProfile(provider,model.slug,taskRole as CodexTaskProfile);
        for(const key of ['context_window','max_context_window','auto_compact_token_limit'] as const)assert.equal(model[key],expected[key]);
      }
      assert.equal(ds.apply_patch_tool_type,null,'provider wire capability is not copied blindly');
      assert.equal(ds.use_responses_lite,false);assert.equal(cp.use_responses_lite,false);assert.equal(cp.default_reasoning_level,'max');
      if(role!==CODEX_TASK_PROFILES.file)assert.equal(cp.apply_patch_tool_type,null,'non-file tasks cannot acquire patch tools');
      assert.doesNotMatch(ds.base_instructions,/You are a coding agent running in the Codex CLI|You have access to an `update_plan`/);
    }
  }finally{await rm(root,{recursive:true,force:true});}
});

test('research remains tool-bounded and mixed task modes are rejected',()=>{
  const args=buildCodexArgs({...deepseek,web_search:'live'},options);
  assert.ok(args.includes('instructions='+JSON.stringify(codexTaskInstructions('text',true))));
  for(const a of Object.keys(modes).filter(x=>x!=='text'))for(const b of Object.keys(modes).filter(x=>x!=='text'&&x!==a))
    assert.throws(()=>buildCodexArgs(deepseek,{...options,...modes[a as keyof typeof modes],...modes[b as keyof typeof modes]}),/MODEL_ADAPTER_CONFIG_INVALID/);
});

test('supplier/model/role windows can differ without changing shared business instructions',async()=>{
  const config={version:'synthetic-independent-v1',profiles:DEFAULT_CODEX_CONTEXT_CONFIG.profiles.map(p=>({...p,
    ...(p.model_provider==='deepseek'?{context_window:700000,max_context_window:800000}:{}),
    ...(p.model_provider==='deepseek'&&p.task_role==='review'?{auto_compact_token_limit:200000}:{}),
  }))};
  const generator=await import(new URL('../../../deploy/m1/scripts/build-task-model-catalogs.mjs',import.meta.url).href);
  const root=await mkdtemp(join(tmpdir(),'bb-context-independent-'));
  try{
    await generator.buildTaskModelCatalogs(fileURLToPath(new URL('../../../deploy/m1',import.meta.url)),root,CODEX_TASK_PROFILES,config);
    for(const [role,mode] of Object.entries(modes))for(const provider of [deepseek,copilot]){
      const expected=resolveCodexContextProfile(provider.model_provider,provider.model_id,role as CodexTaskProfile,config);
      const args=buildCodexArgs({...provider,context_config:config},{...options,...mode});
      assert.ok(args.includes(`model_context_window=${expected.context_window}`));
      assert.ok(args.includes(`model_auto_compact_token_limit=${expected.auto_compact_token_limit}`));
      const name=CODEX_TASK_PROFILES[role as CodexTaskProfile][provider===deepseek?'deepseek':'copilot'];
      const model=JSON.parse(await readFile(join(root,name),'utf8')).models[0];
      assert.equal(model.context_window,expected.context_window);assert.equal(model.max_context_window,expected.max_context_window);
      assert.equal(model.auto_compact_token_limit,expected.auto_compact_token_limit);
      assert.equal(model.base_instructions,CODEX_TASK_PROFILES[role as CodexTaskProfile].instructions);
    }
  }finally{await rm(root,{recursive:true,force:true});}
});
