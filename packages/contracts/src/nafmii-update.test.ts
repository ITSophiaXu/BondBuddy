import assert from 'node:assert/strict';
import {test} from 'node:test';
import {Value} from '@sinclair/typebox/value';
import {emptyUpdateDetails,UpdateDetailsSchema} from './update-project.js';
import {NAFMII_PROJECT_STAGES,emptyNafmiiUpdate,editableNafmiiUpdate,currentNafmiiInputIssue,nafmiiMaterialIssue,resolveNafmiiUpdate,type CurrentNafmiiUpdate} from './nafmii-update.js';
const decision=(patch:Partial<CurrentNafmiiUpdate>,cutoff='2026-09-30')=>resolveNafmiiUpdate('nafmii',{reporting_cutoff:cutoff,nafmii_update:{...emptyNafmiiUpdate(),...patch}});
test('documented four stages require an explicit mode; pre-approval cannot use simple update',()=>{
 assert.deepEqual(Object.keys(NAFMII_PROJECT_STAGES),['application','feedback','sealing','filing']);
 for(const project_stage of ['application','feedback','sealing'] as const){
  assert.match(decision({project_stage}).message,/请选择更新方式/);
  assert.equal(decision({project_stage,update_mode:'full'}).plan?.mode,'full');
  assert.match(decision({project_stage,update_mode:'chapter_eight',latest_baseline_confirmed:true}).message,/发行备案稿/);
 }
});
test('filing can explicitly select full or simple with current annual baseline and a quarterly target',()=>{
 assert.equal(decision({project_stage:'filing',update_mode:'full'}).plan?.mode,'full');
 assert.equal(decision({project_stage:'filing',update_mode:'chapter_eight'}).plan,null);
 assert.equal(decision({project_stage:'filing',update_mode:'chapter_eight',latest_baseline_confirmed:true}).plan?.mode,'chapter_eight');
 assert.match(decision({project_stage:'filing',update_mode:'chapter_eight',latest_baseline_confirmed:true},'2026-12-31').message,/年末/);
});
test('guarantor audit is conditionally required by manual declaration and selected material role',()=>{
 const v=emptyNafmiiUpdate();assert.equal(nafmiiMaterialIssue('nafmii',v,[]),'');v.plan.has_guarantee=true;
 assert.match(nafmiiMaterialIssue('nafmii',v,[]),/担保人名称/);v.plan.guarantor_name='合成担保人';
 assert.match(nafmiiMaterialIssue('nafmii',v,[{role:'audit'}]),/本报告期审计报告/);
 v.plan.guarantor_audit_confirmed=true;assert.equal(nafmiiMaterialIssue('nafmii',v,[{role:'guarantorMaterials',state:'persisted'}]),'');
 assert.match(nafmiiMaterialIssue('nafmii',v,[{role:'guarantorMaterials',state:'persisted',deleted_at:'removed'}]),/本报告期审计报告/);
});
test('v1 snapshots retain the prior decision; displaying old drafts never invents a manual v2 selection',()=>{
 const legacy={version:'nafmii-update-v1' as const,project_stage:'approved_issued' as const,financial_update:'interim' as const,latest_baseline_confirmed:true};
 assert.equal(resolveNafmiiUpdate('nafmii',{nafmii_update:legacy}).plan?.mode,'chapter_eight');
 assert.equal(editableNafmiiUpdate(legacy).project_stage,'filing');assert.equal(editableNafmiiUpdate(legacy).update_mode,null);
 assert.match(currentNafmiiInputIssue('nafmii',{nafmii_update:legacy}),/更新方式/);
 assert.equal(Value.Check(UpdateDetailsSchema,{...emptyUpdateDetails(),nafmii_update:legacy}),true);
});
test('strict field schemas preserve optional legacy drafts and isolate exchange targets',()=>{
 assert.deepEqual(resolveNafmiiUpdate('sse',{}),{plan:null,message:''});assert.equal(Value.Check(UpdateDetailsSchema,emptyUpdateDetails()),true);
 const v=emptyNafmiiUpdate();assert.equal(Value.Check(UpdateDetailsSchema,{...emptyUpdateDetails(),nafmii_update:v}),true);
 assert.equal(Value.Check(UpdateDetailsSchema,{...emptyUpdateDetails(),nafmii_update:{...v,mode:'chapter_eight'}}),false);
 assert.equal(Value.Check(UpdateDetailsSchema,{...emptyUpdateDetails(),nafmii_update:{...v,project_stage:'approved_issued'}}),false);
});
