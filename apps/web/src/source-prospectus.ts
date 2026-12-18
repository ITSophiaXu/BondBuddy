import { MARKET_LABELS, MARKET_OFFERINGS, MARKETS, OFFERING_LABELS, reportingWindow, sourceProspectusMissingFields, sourceUpdateScopeMessage, type SourceProspectus, type SourceUpdateTarget, type TargetReportingPeriod } from '@bondbuddy/contracts';
import type { Dto } from './api.js';
import { esc } from './ui.js';
import { cutoffSelection, quarterCutoff, QUARTER_ENDS } from './reporting-cutoff.js';
import { renderPeriodHint, sourcePeriodHint } from './reporting-period-hints.js';

const option = (value: string, label: string, active: unknown) => `<option value="${esc(value)}"${value === active ? ' selected' : ''}>${esc(label)}</option>`;
const key = (m: Dto<'MaterialResponse'>) => `${m.material_id}/${m.material_version}/${m.sha256}`;
const selections = new Map<string, { signature: string; year: string; quarter: string }>();
export const clearSourceSelections = () => selections.clear();
export const sourcePeriodSummary = (periods: readonly TargetReportingPeriod[] = []) => periods.length
  ? `原稿报告期：${periods.map(p => p.period_kind === 'annual' && p.end?.endsWith('12-31') && p.start === `${p.end.slice(0,4)}-01-01` ? `${p.end.slice(0, 4)}年` : `${p.start ?? '?'} 至 ${p.end ?? '?'}`).join('、')}`
  : '请选择原稿最新报告期的年份和期末。';
const emptyTarget: SourceUpdateTarget = { issuer_name: null, market: null, offering: null };
export const sourceRequiredMessage = (source?: SourceProspectus, target: SourceUpdateTarget = emptyTarget) => {
  const showTypeFields = sourceTypeInputVisible(source, target);
  const missing = sourceProspectusMissingFields(source && !showTypeFields ? completeConfirmedSourceType(source, target) : source);
  const scope = sourceUpdateScopeMessage(source, target);
  if (scope.startsWith('即将上线') || !showTypeFields && scope) return scope;
  if (!showTypeFields && (!target.market || !target.offering)) return '请先在项目信息中填写本次发行市场和品种，原稿将自动沿用。';
  return missing.length ? `请补齐${missing.join('、')}后继续。` : scope || '原稿信息已填写完整。';
};
function answers(source: SourceProspectus | undefined, target: SourceUpdateTarget) {
  const c = source?.update_confirmation;
  return {
    relation: c?.target_issuer_name === target.issuer_name ? source?.relation : source?.relation && source.relation !== 'same_issuer' ? source.relation : null,
    offering: c && c.target_market === target.market && c.target_offering === target.offering ? c.same_offering : null
  };
}
/** Fill omitted type declarations only after both confirmations for this target. */
export function completeConfirmedSourceType(source: SourceProspectus, target: SourceUpdateTarget): SourceProspectus {
  const answer = answers(source, target);
  if (answer.relation !== 'same_issuer' || answer.offering !== true || !target.market || !target.offering) return source;
  const market = source.market || target.market, offering = source.offering || target.offering;
  if (!(MARKET_OFFERINGS[market] as readonly string[]).includes(offering) || market === source.market && offering === source.offering) return source;
  return { ...source, market, offering };
}
function sourceTypeInputVisible(source: SourceProspectus | undefined, target: SourceUpdateTarget) {
  const answer = answers(source, target);
  return !!answer.relation && answer.relation !== 'same_issuer' || answer.offering === false;
}
export function sourceFields(material: Dto<'MaterialResponse'>, sources: readonly SourceProspectus[] = [], targetCutoff: string | null = null, target: SourceUpdateTarget = emptyTarget) {
  if (!['historical', 'reference'].includes(material.role)) return '';
  const source = sources.find(s => s.material_id === material.material_id && s.material_version === material.material_version && s.sha256 === material.sha256);
  const cutoff = source?.reporting_periods.map(p => p.end).filter((end): end is string => !!end).sort().at(-1) ?? null;
  const saved = cutoffSelection(cutoff), transient = selections.get(key(material));
  const selection = transient?.signature === JSON.stringify(source?.reporting_periods ?? []) ? transient : saved;
  const answer = answers(source, target);
  const hideTypeFields = !sourceTypeInputVisible(source, target);
  const choice = (field: string, value: string, label: string, checked: boolean) => `<label class="source-answer"><input data-telemetry-id="source-prospectus.input-001" type="radio" data-source-field="${field}" name="source-${field}-${esc(material.material_id)}" value="${value}"${checked ? ' checked' : ''}><span>${label}</span></label>`;
  return `<fieldset class="source-prospectus" data-source-material="${esc(material.material_id)}" data-source-material-version="${material.material_version}" data-source-sha256="${esc(material.sha256)}"><legend>原稿信息（上传后必填）</legend><div class="source-fields">
    <fieldset class="source-scope-question"><legend>是否与本次募集书为同一个企业？</legend><div class="source-answers" role="radiogroup" aria-label="是否同企业">${choice('relation','same_issuer','是，同企业',answer.relation === 'same_issuer')}${choice('relation','different_issuer','不是',!!answer.relation && answer.relation !== 'same_issuer')}</div></fieldset>
    <label data-source-type-field${hideTypeFields ? ' hidden' : ''}>原发行市场<select data-telemetry-id="source-prospectus.select-002" aria-label="原发行市场" data-source-field="market"${hideTypeFields ? '' : ' required'}><option value="">请选择</option>${MARKETS.map(key => option(key, MARKET_LABELS[key], source?.market)).join('')}</select></label>
    <label data-source-type-field${hideTypeFields ? ' hidden' : ''}>原品种<select data-telemetry-id="source-prospectus.select-003" aria-label="原品种" data-source-field="offering"${hideTypeFields ? '' : ' required'}><option value="">请选择</option>${(source?.market ? MARKET_OFFERINGS[source.market] : []).map(key => option(key, OFFERING_LABELS[key], source?.offering)).join('')}</select></label>
    </div><div class="source-coming-soon" data-source-issuer-soon role="status"${source?.relation && source.relation !== 'same_issuer' ? '' : ' hidden'}><strong>即将上线</strong><span>当前只支持同企业的募集书更新。</span></div>
    <fieldset class="source-scope-question source-offering-question"><legend>历史募集书和本次募集书，是否为同一品种？</legend><div class="source-answers" role="radiogroup" aria-label="是否同品种">${choice('same_offering','true','同品种，更新报告期',answer.offering === true)}${choice('same_offering','false','跨品种更新',answer.offering === false)}</div><div class="source-coming-soon" data-source-offering-soon role="status"${answer.offering === false || source?.offering && target.offering && source.offering !== target.offering ? '' : ' hidden'}><strong>即将上线</strong><span>当前只支持同品种、同企业的募集书报告期更新。</span></div></fieldset>
    <div class="source-period"><label>原稿最新报告期<select data-telemetry-id="source-prospectus.select-004" aria-label="原稿最新报告期年份" data-source-field="year">${saved.years.map(y => option(y, `${y} 年`, selection.year)).join('')}</select></label><div class="quarter-grid" role="radiogroup" aria-label="原稿最新报告期期末">${QUARTER_ENDS.map(([v,l]) => `<label class="quarter"><input data-telemetry-id="source-prospectus.input-005" type="radio" data-source-field="quarter" name="source-quarter-${esc(material.material_id)}" value="${v}"${selection.quarter === v ? ' checked' : ''}>${l}</label>`).join('')}</div><small data-source-period-summary>${esc(sourcePeriodSummary(source?.reporting_periods))}</small>${saved.legacy ? '<small>已保留原稿的实际报告期；选择新的期末后才会调整。</small>' : ''}</div>
    <div data-source-period-check role="status" aria-live="polite">${renderPeriodHint(sourcePeriodHint(material, sources, targetCutoff))}</div><div class="source-footer"><small>每份已上传的历史募集书都需填写以上信息，用于选择知识和计算积分；原稿与本次目标分开保存。</small><p data-source-required-message role="status">${esc(sourceRequiredMessage(source,target))}</p></div></fieldset>`;
}
export function syncSourceScope(element: HTMLElement, source: SourceProspectus, target: SourceUpdateTarget) {
  const answer = answers(source, target);
  const hideTypeFields = !sourceTypeInputVisible(source, target);
  element.querySelectorAll<HTMLElement>('[data-source-type-field]').forEach(el => { el.hidden = hideTypeFields; });
  element.querySelectorAll<HTMLSelectElement>('[data-source-type-field] select').forEach(el => { el.required = !hideTypeFields; });
  const market = element.querySelector<HTMLSelectElement>('[data-source-field="market"]')!;
  const offering = element.querySelector<HTMLSelectElement>('[data-source-field="offering"]')!;
  market.value = source.market ?? '';
  offering.innerHTML = `<option value="">请选择</option>${(source.market ? MARKET_OFFERINGS[source.market] : []).map(key => option(key, OFFERING_LABELS[key], source.offering)).join('')}`;
  element.querySelectorAll<HTMLInputElement>('[data-source-field="relation"]').forEach(el => { el.checked = el.value === 'same_issuer' ? answer.relation === 'same_issuer' : !!answer.relation && answer.relation !== 'same_issuer'; });
  element.querySelector<HTMLElement>('[data-source-issuer-soon]')!.hidden = !source.relation || source.relation === 'same_issuer';
  element.querySelector<HTMLElement>('[data-source-offering-soon]')!.hidden = !(answer.offering === false || source.offering && target.offering && source.offering !== target.offering);
  element.querySelectorAll<HTMLInputElement>('[data-source-field="same_offering"]').forEach(el => { el.checked = answer.offering != null && String(answer.offering) === el.value; });
  element.querySelector('[data-source-required-message]')!.textContent = sourceRequiredMessage(source,target);
}
export function readSourceFields(element: HTMLElement, material: Dto<'MaterialResponse'>, previous?: SourceProspectus, changedField?: string, target: SourceUpdateTarget = emptyTarget): SourceProspectus {
  const value = (name: string) => element.querySelector<HTMLInputElement | HTMLSelectElement>(`[data-source-field="${name}"]`)!.value.trim();
  const radio = (name: string) => element.querySelector<HTMLInputElement>(`[data-source-field="${name}"]:checked`)?.value;
  const market = value('market') as SourceProspectus['market'];
  const offering = value('offering') as SourceProspectus['offering'];
  const selectedOffering = market && offering && (MARKET_OFFERINGS[market] as readonly string[]).includes(offering) ? offering : null;
  const year = value('year'), quarter = element.querySelector<HTMLInputElement>('[data-source-field="quarter"]:checked')?.value ?? '';
  const cutoff = quarterCutoff(year, quarter);
  let periods = previous?.reporting_periods ?? [];
  // Only an explicit period/type edit changes the saved coverage; unrelated edits preserve evidence and scope.
  if (['year','quarter','market','offering'].includes(changedField ?? '') && cutoff) {
    periods = reportingWindow(market || null, selectedOffering, cutoff);
    if (!periods.length) periods = [{ start: `${year}-01-01`, end: cutoff, period_kind: quarter === '12-31' ? 'annual' : 'interim', scope: null, status: 'needs_confirmation', evidence_refs: [] }];
  }
  selections.set(key(material), { signature: JSON.stringify(periods), year, quarter });
  let relation = radio('relation') === 'different_issuer' && previous?.relation && !['same_issuer','different_issuer'].includes(previous.relation)
    ? previous.relation : radio('relation') as SourceProspectus['relation'] || null;
  if (changedField !== 'relation' && previous?.update_confirmation?.target_issuer_name !== target.issuer_name)
    relation = previous?.relation && previous.relation !== 'same_issuer' ? previous.relation : null;
  const typeStillCurrent = previous?.update_confirmation?.target_market === target.market && previous?.update_confirmation?.target_offering === target.offering;
  const sameOffering = changedField === 'same_offering' ? radio('same_offering') === 'true'
    : !typeStillCurrent || ['market','offering'].includes(changedField ?? '') && previous?.update_confirmation?.same_offering !== false ? null : previous?.update_confirmation?.same_offering ?? null;
  return completeConfirmedSourceType({ material_id: material.material_id, material_version: material.material_version, sha256: material.sha256,
    issuer_name: previous?.issuer_name ?? null, relation,
    market: market || null, offering: selectedOffering,
    reporting_periods: structuredClone(periods), status: 'user_asserted',
    update_confirmation: { same_offering: sameOffering,
      target_issuer_name: target.issuer_name, target_market: target.market, target_offering: target.offering } }, target);
}
