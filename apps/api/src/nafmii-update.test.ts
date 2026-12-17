import assert from 'node:assert/strict';
import { test } from 'node:test';
import { emptyUpdateDetails, emptyNafmiiUpdate, type ProjectMessageSetPin } from '@bondbuddy/contracts';
import { lockUnifiedAuthoring, loadAuthoringKnowledge } from './unified-authoring.js';
import { digest } from './data.js';
const messages={version:0,content_sha256:'0'.repeat(64),members:[],message_ids:[]} as ProjectMessageSetPin;
const project = () => ({market:'nafmii' as const,offering:'mtn' as const,update_details:{...emptyUpdateDetails(),reporting_cutoff:'2026-09-30',nafmii_update:{...emptyNafmiiUpdate(),project_stage:'filing' as const,update_mode:'chapter_eight' as const,latest_baseline_confirmed:true}}});
test('new snapshots pin the manual decision and full content knowledge without any parser call',async()=>{
  const p=project(),pin=await lockUnifiedAuthoring(p,[],messages);
  assert.equal(pin.nafmii_update?.mode,'chapter_eight');
  const knowledge=pin.knowledge.find(k=>k.path==='knowledge/nafmii/update-20261217.md')!;
  assert.ok(knowledge);assert.equal(digest(knowledge.markdown),knowledge.sha256);
  for(const token of ['3.2 第八章四部分','三年一期','母公司现金流量表','上年同期','最新年度审计','不得捏造','PPN'])assert.ok(knowledge.markdown.includes(token),token);
  p.update_details.nafmii_update.latest_baseline_confirmed=false;
  assert.equal(pin.nafmii_update?.mode,'chapter_eight');
  await assert.rejects(()=>lockUnifiedAuthoring(p,[],messages),/请确认/);
});
test('missing manual context blocks new locking, never silently defaults to simple or full',async()=>{
  const p=project();p.update_details.nafmii_update.project_stage=null as never;
  await assert.rejects(()=>lockUnifiedAuthoring(p,[],messages),/项目所处阶段/);
});
test('update knowledge is scoped to association authoring and leaves review knowledge unchanged',async()=>{
  for(const offering of ['mtn','cp','scp','ppn','dfi'] as const){
    const k=await loadAuthoringKnowledge({market:'nafmii',offering});assert.ok(k.some(x=>x.path.endsWith('update-20261217.md')));
    const review=await loadAuthoringKnowledge({market:'nafmii',offering},'review');assert.equal(review.some(x=>x.path.endsWith('update-20261217.md')),false);
  }
  assert.equal((await loadAuthoringKnowledge({market:'sse',offering:'private'})).some(x=>x.path.endsWith('update-20261217.md')),false);
});

test('conditional guarantor audit must be selected and manually confirmed before locking',async()=>{
 const p=project();p.update_details.nafmii_update.plan.has_guarantee=true;p.update_details.nafmii_update.plan.guarantor_name='合成担保人';
 await assert.rejects(()=>lockUnifiedAuthoring(p,[],messages),/担保人本报告期审计报告|本报告期审计报告/);
 p.update_details.nafmii_update.plan.guarantor_audit_confirmed=true;
 const pin=await lockUnifiedAuthoring(p,[{material_id:'guarantor-audit',material_version:1,sha256:'c'.repeat(64),role:'guarantorMaterials'}],messages);
 assert.equal(pin.nafmii_update?.mode,'chapter_eight');
});
