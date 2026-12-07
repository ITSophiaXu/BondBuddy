import {directFinancialStatusText,type DirectDocxChecks} from '@bondbuddy/contracts';
import {esc} from './ui.js';

export function financialStatusMarkup(check:DirectDocxChecks['financial_check']):string{
  const labels:Record<string,string>={location_unresolved:'位置尚未定位',identity_unresolved:'事实身份不足',source_missing:'来源缺失',source_conflict:'来源冲突',
    dependency_missing:'计算依赖缺失',dependency_ambiguous:'计算依赖有歧义',calculation_pending:'派生计算待核',retained_constraint:'保留原有约束',
    retained_historical:'历史快照待核',independent_review_pending:'独立复核待核',evidence_unresolved:'证据不足'};
  const reasons=Object.entries(check.reason_counts??{}).filter(([,count])=>count>0);
  return `<p${check.status==='passed'?'':' role="alert"'}>财务勾稽：${esc(directFinancialStatusText(check.status))}；已比较 ${check.compared} 项。</p>`+
    (reasons.length?'<ul>'+reasons.map(([code,count])=>`<li>${esc(labels[code]??'证据待核')}：${count} 项</li>`).join('')+'</ul>':'');
}
