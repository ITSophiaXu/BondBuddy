import type {DirectFinancialReport} from './direct-financial-check.js';

export function financialDeliveryStatus(report:DirectFinancialReport):DirectFinancialReport['status']{
  if(report.status==='rolled_back')return 'rolled_back';
  const c=report.coverage;
  if(report.status==='mismatch'||c&&(c.missing+c.wrong)>0)return 'mismatch';
  if(report.status!=='passed'||!report.compared||report.issues.length||report.unchecked.length||
    c&&(!c.total||c.uncovered+c.unresolved>0||c.correct!==c.total))return 'not_checked';
  return 'passed';
}

/** Preserve every reported position; a summary must never replace findings. */
export function financialPendingReview(report:DirectFinancialReport,summary:string){
  if(report.status==='passed')return [];
  const findings=report.issues.map((issue,index)=>({record_id:'financial-position-'+(index+1),
    message:`${issue.code}；位置：${issue.position_id??'未定位'}；科目：${issue.metric??'待核'}；期间：${issue.period??'待核'}`+
      (issue.reason?`；原因：${issue.reason}`:'')}));
  return findings.length?findings:[{record_id:'financial-coverage',message:summary}];
}
