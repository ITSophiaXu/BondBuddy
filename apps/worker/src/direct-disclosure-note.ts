type Finding = {
  id?:string; location?:string; display_location?:string; obligation_id?:string; covered_by_pending_id?:string;
  source?:string; source_display?:string; reason?:string; source_reason?:string; code?:string; action?:string;
  label?:string; key?:string; scope?:string; period?:string; old_period?:string; periods?:string[];
  required_periods?:string[]; missing_fields?:string[]; missing_periods?:string[]; field?:string; term?:string;
  disclosure?:string; error?:string; cover_period?:string; declared_period?:string; original_header?:string;
  delivered_header?:string; comparison?:unknown;
};
export type DirectCheck = {
  ok:boolean; checked:number; documentary_gap_count?:number; required_unresolved_count?:number;
  issues:{id?:string;code:string}[]; pending:Finding[]; source_issues:Finding[]; retained?:Finding[];
};

const guidance:Record<string,string> = {
  historical_component_conflict:'历史明细合计与构成汇总表余额不同，请核对两份资料的差额。',
  historical_share_conflict:'历史披露占比与同口径重算结果不同，请核对历史分子、分母和列示值。',
  current_field_unverified:'本期金额尚未核实，请核对该科目的本期报表或明细。',
  conflicting_current_sources:'本期来源列示的金额不同，请核对相应原表及调整记录。',
  same_period_ratio_inputs_unverified:'请核对该比例涉及的同期间、同口径金额。',
  growth_inputs_unverified:'请核对该项增幅涉及的本期与比较期金额。',
  section_entity_not_bound:'请核对本节所指主体及其本期报表中的对应指标。',
  issuer_scope_not_bound:'请核对本段所指法人和本期报表的合并或单体口径。',
  ratio_or_change_not_bound:'请核对该比例的分子分母或该变动的比较期及两端金额。',
  aging_collections_unverified:'请按账龄核对相应款项的回收记录。',
  counterparty_collections_unverified:'请按往来方核对相应款项的回收记录。',
  debtor_classification_unverified:'请核对所列欠款方的性质和归类依据。',
  source_row_schedule_not_reconciled:'来源中检索到这一候选行，仅凭主题无法确定它在此表是否应单列。比对时须区分原表与附注各自的分类和合计范围。',
  ratio_schedule_field_unverified:'请核对该指标的计算公式及本期各项取数。',
  historical_ebitda_components_unverified:'请核对历史折旧、摊销分项与所列 EBITDA 的计算关系。',
  current_note_member_period_unverified:'请核对该附注明细的实际所属期。',
  current_note_table_basis_unverified:'请核对该附注表的项目范围、计量口径与主表的对应关系。',
  receivable_note_period_unverified:'请核对应收款项明细适用的实际日期。',
  other_receivable_schedule_not_reconciled:'请核对其他应收款分类明细、相应日期与合计。',
  current_note_member_not_printed:'本期附注未能逐项确认此格，请核对相应明细。',
  project_opening_not_printed_in_current_note:'项目期初余额可查原稿，本期附注未列示该项比较数。可用项目期初明细交叉核对。',
  due_opening_printed_total_conflicts_with_statement:'附注所列期初合计与报表金额不同，请核对一年内到期项目的期初明细及合计。',
  bond_issue_term_differs_between_sources:'两份资料对债券发行期限的列示不同，请查核发行文件中的期限约定。',
  debt_component_period_unverified:'请核对构成该项债务的分项余额各自所属日期。',
  issuer_debt_perimeter_unverified:'请核对该项债务的归属主体、纳入范围及分项合计。',
  debt_tenor_subclass_not_verified:'请按该期限档核对到期明细与债务分类。',
  new_period_cell_disclosed_as_unverified:'请核对该格对应的本期数值和口径。',
  note_calendar_unverified:'请核对附注所定义的期末或本期与此次报告期的对应关系。',
  historical_measure_unverified:'历史列的计量口径尚未核实，请核对原表该列的定义。',
  noneditable_period_header:'原表期间表头包含合并或受限单元格，请核对其覆盖的各列。',
  reported_ratio_conflict:'来源中的比例与金额计算结果不一致，请核对计算口径。',
  original_schedule_controls_unverified:'原表的主体、口径或合计尚未勾稽，请核对对应明细及表头。',
  comparative_statement_difference:'比较期原稿列示与本期报表的比较数不同，请核对调整依据。',
  ranked_allowance_not_reconciled:'请核对前五名欠款方的坏账准备明细及合计。',
  ranked_allowance_control_disagreement:'前五名坏账准备与汇总记录不同，请核对其统计口径。',
  loan_contract_identity_unresolved:'请用合同编号、借款主体、贷款机构及余额确认对应合同。',
  loan_control_unreconciled:'逐笔借款合计尚未与控制总额勾稽，请核对该借款明细表。',
  loan_contract_insert_requires_review:'请核对来源所列合同与原借款表中的记录，确认是否需要增列。',
  loan_schedule_missing_or_ambiguous:'未能唯一确定对应借款明细表，请核对本期借款清单。',
  loan_contract_inventory_unverified:'请核对合同清单是否完整及其与借款科目总额的对应关系。',
  bank_creditor_perimeter_unverified:'请核对借款明细中的贷款机构是否属于银行债权人范围。',
  mixed_debt_scopes_in_paragraph:'本段涉及多个债务口径，请分别核对相应主体与范围。',
  debt_tenor_controls_unverified:'请核对期限分类表及各期限档的合计。',
  restricted_lease_scope_unverified:'请核对融资租赁款中受限项目的范围与金额。',
  debt_conflicting_verified_edit:'同一债务位置的来源支持不同结果，请核对计量口径。',
  generic_debt_value_superseded:'初步匹配的金额未用于确认此格，有息债务的纳入范围或分项日期须按该格的披露核对。',
  financial_pdf_page_needs_original_review:'此页未能提取可核对的财务表格，请查阅原页。',
  financial_evidence_not_identified:'这份材料未能识别出可用财务事实，请核对材料中的报表或明细。',
  equity_component_reconciliation_failed:'权益组成与权益合计尚未勾稽，请核对相关列。',
  equity_rollforward_net_assets_conflict:'权益变动表的净资产与报表不同，请核对期初和期末。',
  equity_rollforward_reported_value_conflict:'权益变动表与已列报权益金额不同，请核对相应期间和科目。',
  note_existing_target_conflicts:'原表已列本期数值，与附注存在差异，请核对两处列示。',
  note_existing_target_unverified:'原表已列本期数值，请核对仍缺乏附注明细对应的单元格。',
  project_period_columns_unverified:'请核对项目明细各列的期初、增减变动和期末所属期间。',
  note_schedule_caption_period_conflict:'表题与列头的期间不一致，请核对表内数据实际适用日期。',
  note_schedule_column_basis_unverified:'请核对附注明细表各列的科目及计量口径。',
  captioned_note_detail_unverified:'请核对附注明细与这张表所指项目的对应关系。',
  restricted_carrying_basis_unverified:'请核对受限资产账面余额与账面价值口径。',
  restricted_schedule_categories_or_reasons_changed:'受限项目类别或受限原因有变化，请逐项核对。',
  restricted_schedule_has_existing_obligation:'受限资产披露与同表其他更新重叠，请对照最终表列内容。',
  historical_operating_fee_evidence_conflict:'历史收费依据之间存在冲突，请核对对应年度的有效协议。',
  ambiguous_interim_report_source:'请核对本段所指中期报表、出具主体及审计或审阅状态。',
  interim_source_pointer_not_resolved:'请核对本段所引用中期报表来源说明的具体位置。',
  local_subsidy_applicability_not_established:'地方补助披露条件尚未确定，请核对项目适用性。',
  local_subsidy_disclosure_anchor_unidentified:'请核对地方补助说明在原稿中的适用章节。',
  other_income_analysis_anchor_unidentified:'请核对其他收益构成分析在原稿中的对应位置。',
  subsidy_risk_body_anchor_unidentified:'请核对补助风险说明在原稿中的对应段落。',
  conflicting_subsidy_exposure:'补助风险资料有差异，请核对主体、期间及补助金额。',
};
const loanFields:Record<string,string> = {
  term:'借款期限', start:'起始日', end:'到期日', gross:'借款余额', net:'期末净额',
  current:'一年内到期金额',lender:'贷款机构',
};
const reconciled:Record<string,string> = {
  non_issuer_or_pro_forma_statement:'此表涉及其他主体或备考口径，已从发行人本期主表取数中排除。',
  interest_bearing_principal_reconciled:'有息债务本金口径已勾稽。',
  bond_issue_term_reconciled:'债券发行期限已经核对一致。',
  note_existing_target_verified:'附注与原表已列本期数据核对一致。',
};

function location(f:Finding):string {
  const xlsx=/^.+#xlsx\/([^/]+)\/([A-Z]+[0-9]+)$/.exec(f.source??'');
  let workbook='';
  if(xlsx){
    let sheet=xlsx[1];
    try{sheet=decodeURIComponent(sheet);}catch{/* Older receipts can contain an unescaped percent sign. */}
    workbook='财务工作簿“'+sheet+'” '+xlsx[2];
  }
  const pos=/^docx\/(p|table|t)\/(\d+)(?:\/(\d+)\/(\d+))?$/.exec(f.location??'');
  const original=pos?'原稿第'+(Number(pos[2])+1)+'个正文位置'+
    (pos[3]?'，表内第'+(Number(pos[3])+1)+'行第'+(Number(pos[4])+1)+'格':''):'';
  return [f.display_location||original,f.source_display||workbook].filter(Boolean).join('，来源为');
}

function reasonText(f:Finding):string {
  const code=f.source_reason??f.reason??f.code??f.action??'';
  if(code==='financial_source_formula_error'){
    return '来源单元格的公式返回'+(f.error?' '+f.error:'错误')+'，请核对该格公式及引用数据。';
  }
  if(code==='historic_column_without_verified_mapping'){
    const old=f.original_header, current=f.delivered_header;
    const columns=old&&current&&old!==current?'原表头“'+old+'”，交付稿表头“'+current+'”。':
      old?'原表头该格列示“'+old+'”。':'';
    return columns+'初步匹配未能确认整列可统一换期。各项的实际所属期请参照交付稿对应明细和原始资料。';
  }
  if(code==='loan_note_period_definition_conflicts_with_cover'){
    const periods=[f.declared_period&&'附注“期末”为 '+f.declared_period,f.cover_period&&'封面报告日为 '+f.cover_period];
    const dates=periods.filter(Boolean).join('，');
    return '借款附注的期间定义与封面日期不同。'+(dates?dates+'。':'')+'请按逐笔资料核对余额所属期。';
  }
  if(code==='loan_field_not_disclosed'){
    const field=loanFields[f.field??''];
    return field?'借款资料未列明'+field+'，请核对相应合同或借款明细中的'+field+'。':
      '借款资料与此处所列信息尚未对应，请核对该条合同记录。';
  }
  return reconciled[code]??guidance[code]??'';
}

function subject(f:Finding):string {
  const scope=f.scope==='parent'?'母公司口径':f.scope==='consolidated'?'合并口径':'';
  return [scope,...new Set([f.period,...f.periods??[],...f.required_periods??[]].filter(Boolean)),
    f.label||f.key,({short:'短期借款',long:'长期借款'} as Record<string,string>)[f.term??'']].filter(Boolean).join('，');
}

function row(f:Finding):string {
  const place=location(f), name=subject(f), explanation=reasonText(f);
  // A verified, field-bound disclosure can contain dates, exceptions or comparison
  // values that cannot be reconstructed from a reason code.
  if(f.disclosure){
    const detail=f.source_reason&&explanation&&!f.disclosure.includes(explanation)?f.disclosure+' '+explanation:f.disclosure;
    return [place,detail].filter(Boolean).join('。');
  }
  const missing=[...(f.missing_fields??[]),...(f.missing_periods??[])];
  const limitations=missing.length?'待核对'+missing.join('、')+'。':'';
  return [place,name,[explanation,limitations].filter(Boolean).join('')].filter(Boolean).join('。');
}

function sameFinding(p:Finding,s:Finding):boolean {
  if(!s.obligation_id||p.id!==s.obligation_id||p.reason!==s.reason)return false;
  if(!(s.label||s.field||s.disclosure&&s.disclosure===p.disclosure)||s.source!==p.source||s.key!==p.key)return false;
  return p.location===s.location && p.label===s.label && p.field===s.field && p.period===s.period &&
    p.scope===s.scope && JSON.stringify(p.missing_fields)===JSON.stringify(s.missing_fields) &&
    JSON.stringify(p.missing_periods)===JSON.stringify(s.missing_periods) &&
    JSON.stringify(p.comparison)===JSON.stringify(s.comparison) &&
    JSON.stringify(p.periods??[])===JSON.stringify(s.required_periods??[]);
}

export function disclosureNote(checked:DirectCheck,decisions:Record<string,unknown>[],compared:number):string {
  const pending=new Set(checked.pending.map(row).filter(Boolean));
  const verified=new Set<string>();
  const pendingIds=new Set(checked.pending.map(p=>p.id));
  for(const s of checked.source_issues){
    if((s.covered_by_pending_id&&pendingIds.has(s.covered_by_pending_id))||checked.pending.some(p=>sameFinding(p,s)))continue;
    const detail=row(s);
    if(detail)(reconciled[s.reason??s.code??'']?verified:pending).add(detail);
  }
  for(const d of decisions){
    if(d.action!=='unresolved'||!d.unbound_fields||typeof d.unbound_fields!=='object')continue;
    for(const [label,value] of Object.entries(d.unbound_fields)){
      for(const reason of Array.isArray(value)?value:[value]){
        if(typeof reason!=='string')continue;
        const described=[...checked.pending,...checked.source_issues].some(f=>
          (f.obligation_id??f.id)===d.obligation_id&&f.label===label&&f.reason===reason);
        if(!described)pending.add(row({label,reason}));
      }
    }
  }
  const business=checked.pending.filter(p=>p.action==='business_confirmation').length;
  const gaps=checked.documentary_gap_count??checked.pending.filter(p=>p.action==='disclosed_source_gap').length;
  const bullets=(rows:Set<string>)=>[...rows].map(text=>'- '+text).join('\n');
  const parts=['## 一轮自查','已核对 '+checked.checked+' 个业务位置，登记 '+gaps+' 个材料缺口，另有 '+business+
    ' 项业务判断待确认。主表勾稽完成 '+compared+' 次。拒绝本轮修订可还原原稿。'];
  const findings=new Set((checked.retained??[]).map(row).filter(Boolean).map(detail=>'已复核保留。'+detail));
  for(const detail of verified)findings.add(detail);
  if(findings.size)parts.push(bullets(findings));
  parts.push('## 待人工确认',bullets(pending)||'核对范围内未登记待确认事项。');
  return parts.join('\n\n')+'\n';
}

/** Publish and archive the same set of host-verified disclosures. */
export function directDeliveryNotes(checked:DirectCheck,decisions:Record<string,unknown>[],compared:number){
  const markdown=disclosureNote(checked,decisions,compared);
  return {markdown,authoring_summary:[markdown]};
}
