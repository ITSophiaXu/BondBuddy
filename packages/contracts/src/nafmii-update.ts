import { Type, type Static } from '@sinclair/typebox';

export const NAFMII_PROJECT_STAGES = { application: '申报稿', feedback: '反馈稿', sealing: '封卷稿', filing: '发行备案稿' } as const;
export const NAFMII_STAGE_NOTES = {
 application:'尚未申报，包括用于公司立项、质控、内核的稿件。请上传当前最新申报稿。',
 feedback:'已提交申报，正在反馈意见过程中。请上传当前最新反馈稿。',
 sealing:'已过会，提交封卷，仍属于尚未取得批文。请上传当前最新封卷稿。',
 filing:'已取得批文，预备提交发行备案。全文更新使用最近一年审计报告对应的最新更新稿；简易更新时，尚未发行的使用本次批文对应封卷稿，已发行过的使用本次注册项下最新发行一期募集说明书。'
} as const;
export const NAFMII_EXTERNAL_CHECKS = {registry:'工商登记信息',governance:'董监高变动公告',litigation:'涉诉及被执行信息',agencies:'中介机构注册地址、法定代表人等'} as const;
const text=(maxLength=1000)=>Type.Union([Type.String({maxLength}),Type.Null()]);
const bool=()=>Type.Union([Type.Boolean(),Type.Null()]);
const LegacyNafmiiUpdateSchema=Type.Object({version:Type.Literal('nafmii-update-v1'),
 project_stage:Type.Union([...['application','feedback','sealing','approved_unissued','approved_issued'].map(v=>Type.Literal(v as 'application'|'feedback'|'sealing'|'approved_unissued'|'approved_issued')),Type.Null()]),
 financial_update:Type.Union([Type.Literal('annual'),Type.Literal('interim'),Type.Null()]),latest_baseline_confirmed:Type.Boolean()
},{additionalProperties:false});
export const CurrentNafmiiUpdateSchema=Type.Object({version:Type.Literal('nafmii-update-v2'),
 project_stage:Type.Union([...Object.keys(NAFMII_PROJECT_STAGES).map(v=>Type.Literal(v as keyof typeof NAFMII_PROJECT_STAGES)),Type.Null()]),
 update_mode:Type.Union([Type.Literal('full'),Type.Literal('chapter_eight'),Type.Null()]),latest_baseline_confirmed:Type.Boolean(),
 plan:Type.Object({is_innovative:bool(),innovation_type:text(),has_guarantee:bool(),guarantor_name:text(),guarantor_audit_confirmed:Type.Boolean(),is_staged:bool(),tranche_details:text(6000)},{additionalProperties:false}),
 agencies:Type.Object({lead_underwriter:text(),joint_underwriters:text(),bookrunner:text(),ongoing_manager:text(),law_firm:text()},{additionalProperties:false}),
 external_checks:Type.Array(Type.Union(Object.keys(NAFMII_EXTERNAL_CHECKS).map(v=>Type.Literal(v as keyof typeof NAFMII_EXTERNAL_CHECKS))),{maxItems:4,uniqueItems:true})
},{additionalProperties:false,description:'Manual project inputs. No parser or verified-fact assertion is implied.'});
export const NafmiiUpdateSchema=Type.Union([LegacyNafmiiUpdateSchema,CurrentNafmiiUpdateSchema]);
export type NafmiiUpdate=Static<typeof NafmiiUpdateSchema>;
export type CurrentNafmiiUpdate=Static<typeof CurrentNafmiiUpdateSchema>;
export type NafmiiUpdatePlan={version:NafmiiUpdate['version'];mode:'full'|'chapter_eight';project_stage:NonNullable<NafmiiUpdate['project_stage']>;financial_update:'annual'|'interim'|null;reason:string};
export const emptyNafmiiUpdate=():CurrentNafmiiUpdate=>({version:'nafmii-update-v2',project_stage:null,update_mode:null,latest_baseline_confirmed:false,
 plan:{is_innovative:null,innovation_type:null,has_guarantee:null,guarantor_name:null,guarantor_audit_confirmed:false,is_staged:null,tranche_details:null},
 agencies:{lead_underwriter:null,joint_underwriters:null,bookrunner:null,ongoing_manager:null,law_firm:null},external_checks:[]});
/** Old drafts display the four documented stages, but do not invent a manual mode selection. */
export function editableNafmiiUpdate(value?:NafmiiUpdate|null):CurrentNafmiiUpdate {
 if(value?.version==='nafmii-update-v2')return value;
 return {...emptyNafmiiUpdate(),project_stage:value?.project_stage==='approved_unissued'||value?.project_stage==='approved_issued'?'filing':value?.project_stage??null};
}
export function nafmiiApproved(stage:NafmiiUpdate['project_stage']):boolean{return stage==='filing'||stage==='approved_unissued'||stage==='approved_issued';}
export function resolveNafmiiUpdate(market:string|null,details:{nafmii_update?:NafmiiUpdate|null;reporting_cutoff?:string|null}|null|undefined):{plan:NafmiiUpdatePlan|null;message:string}{
 if(market!=='nafmii')return {plan:null,message:''};
 const value=details?.nafmii_update;
 if(!value?.project_stage)return {plan:null,message:'请在项目信息中选择本次注册项目所处阶段。'};
 const finish=(mode:NafmiiUpdatePlan['mode'],reason:string)=>({plan:{version:value.version,mode,project_stage:value.project_stage!,financial_update:value.version==='nafmii-update-v1'?value.financial_update:null,reason},message:''});
 if(value.version==='nafmii-update-v1'){
  // Immutable v1 runs retain their exact prior meaning and reason text.
  if(!nafmiiApproved(value.project_stage))return finish('full','本次注册尚未取得批文，相关章节需全文更新。');
  if(!value.financial_update)return {plan:null,message:'请选择本次是否涉及更新年度审计数据。'};
  if(value.financial_update==='annual')return finish('full','本次涉及更新年度审计数据，相关章节需全文更新。');
 }else{
  if(!value.update_mode)return {plan:null,message:'请选择更新方式：全文更新或简易更新。'};
  if(value.update_mode==='full')return finish('full',value.project_stage==='filing'?'用户选择全文更新，将同步更新有材料支持的相关章节及财务口径。':'本次注册尚未取得批文，相关章节需全文更新。');
  if(value.project_stage!=='filing')return {plan:null,message:'简易更新仅适用于已取得批文的发行备案稿；当前阶段请选择全文更新。'};
 }
 if(details?.reporting_cutoff?.endsWith('-12-31'))return {plan:null,message:'目标报告期为年末。简易更新仅追加季报／中报；更新年度审计数据请选择全文更新。'};
 if(!value.latest_baseline_confirmed)return {plan:null,message:'请确认已上传最新封卷稿或最新发行一期募集书，且基准稿已纳入应更新的最新年度审计数据。'};
 return finish('chapter_eight','已取得批文，年度口径已更新，本次仅追加最新一期未经审计财务数据。');
}
export function currentNafmiiInputIssue(market:string|null,details:{nafmii_update?:NafmiiUpdate|null;reporting_cutoff?:string|null}|null|undefined):string{
 if(market!=='nafmii')return '';
 if(details?.nafmii_update?.version!=='nafmii-update-v2')return '请在项目信息中选择本次注册项目所处阶段及更新方式。';
 return resolveNafmiiUpdate(market,details).message;
}
export function nafmiiMaterialIssue(market:string|null,value:NafmiiUpdate|null|undefined,materials:readonly{role:string;state?:string;deleted_at?:unknown}[]):string{
 if(market!=='nafmii'||value?.version!=='nafmii-update-v2'||value.plan.has_guarantee!==true)return '';
 if(!value.plan.guarantor_name?.trim())return '有担保时，请填写担保人名称。';
 if(!materials.some(m=>m.role==='guarantorMaterials'&&!m.deleted_at&&(m.state===undefined||m.state==='persisted'))||!value.plan.guarantor_audit_confirmed)
  return '有担保时，须在“担保人财务、评级及资质材料”上传本报告期审计报告（含附注），并在对应材料下方确认。';
 return '';
}
export function nafmiiUpdateLabel(plan:NafmiiUpdatePlan|null|undefined):string{return plan?.mode==='chapter_eight'?'第八章简易更新':'全文更新';}
