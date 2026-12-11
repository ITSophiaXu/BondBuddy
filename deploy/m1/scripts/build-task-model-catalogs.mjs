import {readFile, writeFile, mkdir} from 'node:fs/promises';
import {resolve, join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {resolveCodexContextProfile,loadCodexContextConfig} from '../../../apps/worker/dist/codex-context-profiles.js';

// Read every source before writing: an image build may use the same source/output directory.
export async function buildTaskModelCatalogs(catalogDir, outputDir, profiles, contextConfig) {
  const read = async name => JSON.parse(await readFile(join(catalogDir, name), 'utf8'));
  const provider = (await read('codex-deepseek-model-catalog.json')).models[0];
  const templates = new Map();
  for (const profile of Object.values(profiles)) if (!templates.has(profile.template))
    templates.set(profile.template, (await read(profile.template)).models[0]);
  const catalogs = new Map();
  const withContext = (model,provider,role) => {
    const c=resolveCodexContextProfile(provider,model.slug,role,contextConfig);
    return {...model,context_window:c.context_window,max_context_window:c.max_context_window,
      auto_compact_token_limit:c.auto_compact_token_limit,effective_context_window_percent:100};
  };
  for (const [role,profile] of Object.entries(profiles)) {
    const shared = {...structuredClone(templates.get(profile.template)), model_messages:null, base_instructions:profile.instructions,
      // Use the ordinary Responses tool declarations for every role. Responses Lite
      // and code-mode toolsets can otherwise hide registered MCP tools on one provider.
      use_responses_lite:false, tool_mode:'direct', node_repl_disabled:true, multi_agent_version:null};
    if (profile !== profiles.file) shared.apply_patch_tool_type=null;
    catalogs.set(profile.copilot, {models:[withContext(shared,'copilot_enterprise',role)]});
    // Keep supplier wire capabilities separate; task identity, tool mode, modalities,
    // business instructions come from the same role; context limits are supplier/model/role specific.
    const deepseek = {...shared};
    for (const key of ['slug','display_name','default_reasoning_level','supported_reasoning_levels',
      'supports_reasoning_summary_parameter','default_reasoning_summary','support_verbosity','default_verbosity',
      'apply_patch_tool_type','web_search_tool_type','supports_reasoning_effort_updates','use_responses_lite','multi_agent_version'])
      if (Object.hasOwn(provider,key)) deepseek[key]=structuredClone(provider[key]);
    catalogs.set(profile.deepseek,{models:[withContext(deepseek,'deepseek',role)]});
  }
  await mkdir(outputDir,{recursive:true});
  for (const [name,catalog] of catalogs) await writeFile(join(outputDir,name),JSON.stringify(catalog,null,2)+'\n',{mode:0o644});
  return [...catalogs.keys()];
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const [catalogDir, outputDir, profilesModule] = process.argv.slice(2);
  if (!catalogDir || !outputDir || !profilesModule) throw Error('catalog-dir output-dir compiled-profiles-module required');
  const {CODEX_TASK_PROFILES}=await import(pathToFileURL(resolve(profilesModule)).href);
  const files=await buildTaskModelCatalogs(resolve(catalogDir),resolve(outputDir),CODEX_TASK_PROFILES,loadCodexContextConfig(process.env.BB_CODEX_CONTEXT_CONFIG_JSON));
  process.stdout.write(JSON.stringify({generated_task_catalogs:files})+'\n');
}
