import { Type, type Static } from '@sinclair/typebox';

export const NAFMII_PROJECT_STAGES = {
  application: '尚未取得批文：申报稿', feedback: '尚未取得批文：反馈稿', sealing: '尚未取得批文：封卷稿',
  approved_unissued: '已取得批文，尚未发行', approved_issued: '已取得批文，已发行过一期或多期'
} as const;
export const NafmiiUpdateSchema = Type.Object({
  version: Type.Literal('nafmii-update-v1'),
  project_stage: Type.Union([...Object.keys(NAFMII_PROJECT_STAGES).map(v => Type.Literal(v as keyof typeof NAFMII_PROJECT_STAGES)), Type.Null()]),
  financial_update: Type.Union([Type.Literal('annual'), Type.Literal('interim'), Type.Null()]),
  latest_baseline_confirmed: Type.Boolean()
}, { additionalProperties: false, description: 'Manual user declarations. No parsing, audit or regulatory approval is implied.' });
export type NafmiiUpdate = Static<typeof NafmiiUpdateSchema>;
export type NafmiiUpdatePlan = { version: 'nafmii-update-v1'; mode: 'full' | 'chapter_eight'; project_stage: NonNullable<NafmiiUpdate['project_stage']>; financial_update: NafmiiUpdate['financial_update']; reason: string };
export const emptyNafmiiUpdate = (): NafmiiUpdate => ({ version: 'nafmii-update-v1', project_stage: null, financial_update: null, latest_baseline_confirmed: false });
export function nafmiiApproved(stage: NafmiiUpdate['project_stage']): boolean {
  return stage === 'approved_unissued' || stage === 'approved_issued';
}
/** Pure shared decision, based only on manual fields; safe to run on every form change. */
export function resolveNafmiiUpdate(market: string | null, details: { nafmii_update?: NafmiiUpdate | null; reporting_cutoff?: string | null } | null | undefined): { plan: NafmiiUpdatePlan | null; message: string } {
  if (market !== 'nafmii') return { plan: null, message: '' };
  const value = details?.nafmii_update;
  if (!value?.project_stage) return { plan: null, message: '请在项目信息中选择本次注册项目所处阶段。' };
  const finish = (mode: NafmiiUpdatePlan['mode'], reason: string) => ({ plan: { version: 'nafmii-update-v1' as const, mode, project_stage: value.project_stage!, financial_update: value.financial_update, reason }, message: '' });
  if (!nafmiiApproved(value.project_stage)) return finish('full', '本次注册尚未取得批文，相关章节需全文更新。');
  if (!value.financial_update) return { plan: null, message: '请选择本次是否涉及更新年度审计数据。' };
  if (value.financial_update === 'annual') return finish('full', '本次涉及更新年度审计数据，相关章节需全文更新。');
  if (details?.reporting_cutoff?.endsWith('-12-31')) return { plan: null, message: '目标报告期为年末，与仅更新季报／中报不一致，请核对更新内容和报告期。' };
  if (!value.latest_baseline_confirmed) return { plan: null, message: '请确认已上传最新封卷稿或最新发行一期募集书，且基准稿已纳入应更新的最新年度审计数据。' };
  return finish('chapter_eight', '已取得批文，年度口径已更新，本次仅追加最新一期未经审计财务数据。');
}
export function nafmiiUpdateLabel(plan: NafmiiUpdatePlan | null | undefined): string {
  return plan?.mode === 'chapter_eight' ? '第八章简易更新' : '全文更新';
}
