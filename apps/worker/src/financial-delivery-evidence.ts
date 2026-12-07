import {createHash} from 'node:crypto';
import type {DirectFinancialCheck,FinancialDeliveryEvidence} from '@bondbuddy/contracts';

/** File availability is independent of the financial verdict and user acceptance. */
export function financialDeliveryEvidence(report:DirectFinancialCheck,tracked:Buffer,clean?:Buffer):FinancialDeliveryEvidence{
  const hash=(bytes:Buffer)=>createHash('sha256').update(bytes).digest('hex');
  const artifact=hash(tracked);
  const bound=report.artifact_sha256===artifact||Boolean(clean&&report.artifact_sha256===hash(clean));
  return {version:'financial-delivery-v1',file_availability:'available',financial_status:
    report.status==='passed'&&!bound?'not_checked':report.status,artifact_sha256:artifact,audit_bound:bound,user_acceptance:'not_recorded'};
}

export function financialIssueMessage(issue:DirectFinancialCheck['issues'][number]):string{
  const reason=issue.reason??issue.code;
  const explanation=/source.*(conflict|disagree)|independent_source/.test(reason)?'来源或财务口径需核对':
    /deriv|formula|delta/.test(reason)?'计算依据或比较口径需核对':
    /uncovered|unlocated|alignment/.test(reason)?'披露位置尚未完整核对':
    /missing/.test(reason)?'应更新内容尚未补齐':/wrong/.test(reason)?'数值或期间与依据不一致':'该位置尚未完成核对';
  return [issue.metric,issue.scope==='parent'?'母公司口径':issue.scope==='consolidated'?'合并口径':'主体口径待确认',
    issue.period==='unresolved'?'期间待确认':issue.period,explanation].filter(Boolean).join('；');
}
