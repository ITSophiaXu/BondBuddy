import assert from 'node:assert/strict';
import { test } from 'node:test';
import { emptyUpdateDetails, emptyNafmiiUpdate, resolveNafmiiUpdate, type UnifiedAuthoringInput, type CurrentNafmiiUpdate } from '@bondbuddy/contracts';
import { fileAuthoringStage } from './file-authoring-stage.js';
import { loadCodexAdapterConfig } from './codex-adapter.js';
import type { UnifiedInput } from './unified-input.js';
import type { StageContext } from './run-pipeline.js';
import { nafmiiUpdateInstructions } from './nafmii-update-instructions.js';
const fixture=()=>{
  const details={...emptyUpdateDetails(),reporting_cutoff:'2026-09-30',nafmii_update:{...emptyNafmiiUpdate(),project_stage:'filing' as const,update_mode:'chapter_eight' as CurrentNafmiiUpdate['update_mode'],latest_baseline_confirmed:true}};
  const authoring:UnifiedAuthoringInput={version:'unified_v1',source_prospectuses:[],requirements:[],knowledge:[],knowledge_status:'authoring_reference_not_compliance_approval',nafmii_update:resolveNafmiiUpdate('nafmii',details).plan!};
  return {market:'nafmii',update_details:details,authoring};
};
test('simple update explicitly restricts generic whole-document instructions and preserves historical interim',()=>{
  const text=nafmiiUpdateInstructions(fixture());
  for(const token of ['原章节','严禁删除或替换历史一期','重要提示','默认补充说明','PPN','不得写成无重大变化','修订版Word'])assert.ok(text.includes(token),token);
});
test('legacy inputs retain their original scope; mismatched policy pins cannot run',()=>{
  const m=fixture();delete m.authoring.nafmii_update;assert.equal(nafmiiUpdateInstructions(m),'');
  const changed=fixture();changed.authoring.nafmii_update!.mode='full';assert.throws(()=>nafmiiUpdateInstructions(changed),/INPUT_REVISION_CONFLICT/);
});
test('full mode and annual scope are derived from the exact same manual snapshot',()=>{
  const m=fixture();m.update_details.nafmii_update.update_mode='full';m.authoring.nafmii_update=resolveNafmiiUpdate('nafmii',m.update_details).plan!;
  assert.match(nafmiiUpdateInstructions(m),/全文更新：/);
});

test('JSONB property ordering does not invalidate a matching immutable decision',()=>{
 const m=fixture(),pin=m.authoring.nafmii_update!;m.authoring.nafmii_update=Object.fromEntries(Object.entries(pin).reverse()) as typeof pin;
 assert.match(nafmiiUpdateInstructions(m),/简易更新/);
});

test('actual direct Word generation prompt receives the pinned simple-update scope before any provider call',async()=>{
 const base=fixture(),pin={material_id:'synthetic-source',material_version:1,sha256:'b'.repeat(64),role:'historical'};
 base.authoring.format_policy={version:'direct-docx-v1',mode:'preserve_docx',template:{kind:'material',material_id:pin.material_id,material_version:1,sha256:pin.sha256},selection:'automatic'};
 base.authoring.direct_rule_list_version='direct-docx-rules-v2';
 const input={manifest:{...base,issuer_name:'合成发行人',offering:'mtn',materials:[pin]},requirements:[],materials:[{pin,filename:'合成原稿.docx',mediaType:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',objectKey:'synthetic',records:[]}]} as UnifiedInput;
 const ctx={run:{id:'synthetic-run',task_kind:'update',input_hash:'a'.repeat(64)},lease:{checkpoint:{}},checkpoint:{},signal:new AbortController().signal} as unknown as StageContext;
 let checked=false;
 const result=await fileAuthoringStage({load:async()=>input,config:loadCodexAdapterConfig({BB_CODEX_PATH:'codex'}),model:options=>({name:options.name,run:async c=>{
  const prompt=await options.buildPrompt(c);assert.match(prompt,/第八章简易更新/);assert.match(prompt,/严禁删除或替换历史一期/);assert.match(prompt,/默认补充说明/);checked=true;
  return {kind:'pause',stage:'awaiting_materials',reason:'authoring_issuer_materials_required'};
 }})}).run(ctx);
 assert.equal(checked,true);assert.equal(result.kind,'pause');
});
