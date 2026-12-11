import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {buildCodexArgs,loadCodexAdapterConfig,type CodexAdapterConfig} from './codex-adapter.js';
import {CODEX_TASK_PROFILES,codexTaskInstructions,type CodexTaskProfile} from './codex-task-profiles.js';
import {spawnSync} from 'node:child_process';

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
    const fileLimit = config === deepseek ? 256000 : 128000;
    const expectedLimit = role === 'file' ? fileLimit : 900000;
    assert.ok(args.includes(`model_auto_compact_token_limit=${expectedLimit}`));
    if(role!=='file')assert.ok(args.includes('read-only'));
    if(role==='materials')assert.ok(args.includes('mcp_servers.bb_materials.required=true'));
    if(role==='review')assert.ok(args.includes('mcp_servers.bb_review.required=true'));
  }
});

test('file authoring checkpoints intermediate scratch deliverables for both providers and instruction variants', () => {
  function instructions(config: CodexAdapterConfig, fileCompletion: boolean, directDocx: boolean): string[] {
    const args = buildCodexArgs({...config, direct_docx_fix_hooks: true}, {
      ...options, fileAuthoring: true, fileCompletion, directDocx,
    });
    function setting(key: string) {
      const arg = args.find(value => value.startsWith(key + '='));
      assert.ok(arg, key);
      return JSON.parse(arg.slice(key.length + 1));
    }
    const result = spawnSync(process.execPath, setting('mcp_servers.bb_continuation.args'), {
      input: JSON.stringify({jsonrpc: '2.0', id: 1, method: 'tools/list'}) + '\n',
      encoding: 'utf8',
    });
    assert.equal(result.status, 0, result.stderr);
    const tools: {name: string; description: string}[] = JSON.parse(result.stdout).result.tools;
    const checkpoint = tools.find(tool => tool.name === 'checkpoint');
    assert.ok(checkpoint);
    return [setting('developer_instructions'), checkpoint.description];
  }

  for (const config of [deepseek, copilot]) {
    for (const directDocx of [false, true]) {
      for (const text of instructions(config, true, directDocx)) {
        assert.match(text, /deliverables.*at the end/i);
        assert.match(text, /checkpoint after saving each intermediate result in scratch\//i);
        assert.match(text, /index, a mapping table or a part of an editing plan/i);
        assert.match(text, /saved file in evidence.*remaining scope in pending/i);
        assert.match(text, /save.*before.*compaction limit/i);
      }
    }
    for (const text of instructions(config, false, false)) {
      assert.doesNotMatch(text, /checkpoint after saving each intermediate result in scratch\//i);
    }
  }
});

test('shared workspaces and file jobs on other providers keep their 128k limit', () => {
  for (const config of [deepseek, copilot]) {
    const shared = buildCodexArgs(config, {...options, fileAuthoring: true});
    assert.ok(shared.includes('model_auto_compact_token_limit=128000'));
  }
  const args = buildCodexArgs({...deepseek, model_provider: 'synthetic'}, {...options, ...modes.file});
  assert.ok(args.includes('model_auto_compact_token_limit=128000'));
});

test('all provider catalogs are built from the same authoritative task roles',async()=>{
  const generator=await import(new URL('../../../deploy/m1/scripts/build-task-model-catalogs.mjs',import.meta.url).href);
  const root=await mkdtemp(join(tmpdir(),'bb-task-catalogs-'));
  try{
    const source=fileURLToPath(new URL('../../../deploy/m1',import.meta.url));
    const names=await generator.buildTaskModelCatalogs(source,root,CODEX_TASK_PROFILES);
    assert.equal(names.length,10);
    for(const role of Object.values(CODEX_TASK_PROFILES)){
      const read=async(name:string)=>JSON.parse(await readFile(join(root,name),'utf8')).models[0];
      const ds=await read(role.deepseek),cp=await read(role.copilot);
      assert.equal(ds.base_instructions,role.instructions);assert.equal(cp.base_instructions,role.instructions);
      assert.equal(ds.model_messages,null);assert.equal(cp.model_messages,null);
      assert.equal(ds.slug,'deepseek-flash');assert.equal(cp.slug,'gpt-6-sol');
      for(const field of ['tool_mode','shell_type','input_modalities','context_window','max_context_window','auto_compact_token_limit'])assert.deepEqual(ds[field],cp[field],field);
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
