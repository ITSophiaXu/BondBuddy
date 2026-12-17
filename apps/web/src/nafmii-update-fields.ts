import { NAFMII_PROJECT_STAGES, emptyNafmiiUpdate, nafmiiApproved, resolveNafmiiUpdate, nafmiiUpdateLabel, type UpdateDetails, type NafmiiUpdate } from '@bondbuddy/contracts';

type Draft = { market: string | null; update_details?: UpdateDetails };
export function nafmiiUpdateFields(value: Draft): string {
  const v = value.update_details?.nafmii_update ?? emptyNafmiiUpdate();
  return `<div class="update-grid" data-nafmii-update${value.market === 'nafmii' ? '' : ' hidden'}>
    <div class="update-field full"><label for="nafmii-project-stage">本次注册项目阶段</label><select data-telemetry-id="nafmii-update-fields.select-stage" id="nafmii-project-stage" aria-label="本次注册项目阶段" name="nafmii_project_stage"><option value="">请选择</option>${Object.entries(NAFMII_PROJECT_STAGES).map(([key,label]) => `<option value="${key}"${v.project_stage === key ? ' selected' : ''}>${label}</option>`).join('')}</select><p class="field-hint" data-nafmii-baseline></p></div>
    <div class="update-field full" data-nafmii-financial><label for="nafmii-financial-update">本次财务更新内容</label><select data-telemetry-id="nafmii-update-fields.select-financial" id="nafmii-financial-update" aria-label="本次财务更新内容" name="nafmii_financial_update"><option value="">请选择</option><option value="annual"${v.financial_update === 'annual' ? ' selected' : ''}>更新年度审计数据（可同时更新季报／中报）</option><option value="interim"${v.financial_update === 'interim' ? ' selected' : ''}>仅更新最新一期未经审计的季报／中报</option></select></div>
    <div class="update-field full" data-nafmii-confirm><label><input data-telemetry-id="nafmii-update-fields.input-baseline" type="checkbox" aria-label="确认最新基准稿及年度审计数据" name="nafmii_latest_baseline"${v.latest_baseline_confirmed ? ' checked' : ''}>已上传最新封卷稿或最新发行一期募集书，且基准稿已纳入应更新的最新年度审计数据</label></div>
    <p class="field-hint" role="status" aria-live="polite" data-nafmii-result></p></div>`;
}
export function readNafmiiUpdate(form: HTMLFormElement, prior?: NafmiiUpdate | null): NafmiiUpdate | null | undefined {
  const stage = form.querySelector<HTMLSelectElement>('[name="nafmii_project_stage"]');
  if (!stage) return prior;
  const financial = form.querySelector<HTMLSelectElement>('[name="nafmii_financial_update"]')!.value;
  if (!stage.value && !financial && !prior) return undefined;
  return { version: 'nafmii-update-v1', project_stage: stage.value as NafmiiUpdate['project_stage'] || null,
    financial_update: financial as NafmiiUpdate['financial_update'] || null,
    latest_baseline_confirmed: form.querySelector<HTMLInputElement>('[name="nafmii_latest_baseline"]')!.checked };
}
export function syncNafmiiUpdate(form: HTMLFormElement, value: Draft): void {
  const host = form.querySelector<HTMLElement>('[data-nafmii-update]'); if (!host) return;
  host.hidden = value.market !== 'nafmii';
  const v = value.update_details?.nafmii_update;
  const approved = nafmiiApproved(v?.project_stage ?? null);
  host.querySelector<HTMLElement>('[data-nafmii-financial]')!.hidden = !approved;
  host.querySelector<HTMLElement>('[data-nafmii-confirm]')!.hidden = !approved || v?.financial_update !== 'interim';
  host.querySelector<HTMLElement>('[data-nafmii-baseline]')!.textContent = v?.project_stage === 'approved_unissued'
    ? '请上传取得本次批文对应的封卷稿。' : v?.project_stage === 'approved_issued'
    ? '请上传本次注册项下最新发行一期的募集说明书。' : '申报、反馈及封卷阶段均属于尚未取得批文；请上传当前最新稿。';
  const result = resolveNafmiiUpdate(value.market, value.update_details);
  host.querySelector<HTMLElement>('[data-nafmii-result]')!.textContent = result.plan
    ? `本次采用：${nafmiiUpdateLabel(result.plan)}。${result.plan.reason}${result.plan.mode === 'chapter_eight' ? '原章节保留历史口径，新增第八章集中补充；重大事项按需同步披露。' : ''}` : result.message;
  host.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input,select').forEach(control => { control.disabled = host.hidden || (control.name === 'nafmii_financial_update' && !approved) || (control.name === 'nafmii_latest_baseline' && (!approved || v?.financial_update !== 'interim')); });
}
