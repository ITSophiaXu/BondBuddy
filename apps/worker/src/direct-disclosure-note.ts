type Pending={id?:string;location?:string;action?:string;reason?:string;label?:string;period?:string;
  scope?:string;disclosure?:string;missing_fields?:string[];missing_periods?:string[]};
export type DirectCheck={ok:boolean;checked:number;documentary_gap_count?:number;required_unresolved_count?:number;
  issues:{id?:string;code:string}[];pending:Pending[];
  source_issues:{source?:string;location?:string;obligation_id?:string;reason?:string;code?:string}[]};

export function disclosureNote(checked:DirectCheck,decisions:Record<string,unknown>[],compared:number):string {
  const described=new Set(checked.pending.map(p=>p.id));
  const rows=checked.pending.map(p=>{
    const scope=p.scope==='consolidated'?'合并口径':p.scope==='parent'?'母公司口径':p.scope;
    const detail=p.disclosure??[p.period,scope,p.label,...(p.missing_fields??[]),...(p.missing_periods??[]),
      p.reason??p.action].filter(Boolean).join(' ');
    return [p.location,p.id,detail].filter(Boolean).join(' ');
  });
  for(const d of decisions)if(!described.has(String(d.obligation_id)))rows.push(String(d.obligation_id)+' '+String(d.reason));
  for(const s of checked.source_issues)if(!s.obligation_id||!described.has(s.obligation_id)){
    const detail=[s.source??s.location,s.reason??s.code].filter(Boolean).join(' ');
    if(detail)rows.push(detail);
  }
  const business=checked.pending.filter(p=>p.action==='business_confirmation').length;
  const gaps=checked.documentary_gap_count??checked.pending.filter(p=>p.action==='disclosed_source_gap').length;
  return `## 自查\n已检查清洁稿中的 ${checked.checked} 个业务位置，登记 ${gaps} 个材料缺口，另有 ${business} 项业务判断待确认。逐项状态见覆盖检查。主表勾稽完成 ${compared} 次。接受修订与清洁稿一致，拒绝本轮修订可还原原稿。\n\n## 待人工确认\n${[...new Set(rows)].map(p=>'- '+p).join('\n')||'核对范围内未登记待确认事项。'}\n`;
}

/** Publish and archive the same set of host-verified disclosures. */
export function directDeliveryNotes(checked:DirectCheck,decisions:Record<string,unknown>[],compared:number){
  const markdown=disclosureNote(checked,decisions,compared);
  return {markdown,authoring_summary:[markdown]};
}
