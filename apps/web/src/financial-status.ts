import {directFinancialStatusText,type DirectDocxChecks} from '@bondbuddy/contracts';
import {esc} from './ui.js';

export function financialStatusMarkup(check:DirectDocxChecks['financial_check']):string{
  return `<p${check.status==='passed'?'':' role="alert"'}>财务勾稽：${esc(directFinancialStatusText(check.status))}；已比较 ${check.compared} 项。</p>`;
}
