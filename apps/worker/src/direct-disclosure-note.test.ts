import assert from 'node:assert/strict';
import test from 'node:test';
import {directDeliveryNotes,disclosureNote} from './direct-disclosure-note.js';

test('downloaded and published notes keep checked facts and open items under the two required headings',()=>{
  const check={ok:true,checked:4,issues:[],documentary_gap_count:1,
    pending:[{id:'p',action:'disclosed_source_gap',display_location:'费用明细第2行',
      period:'2031-09-30',disclosure:'本期费用明细缺少分类金额。'}],
    retained:[{display_location:'风险说明第3段',disclosure:'原段的历史风险仍有依据。'}],
    source_issues:[
      {reason:'interest_bearing_principal_reconciled',display_location:'债务构成第4行'},
      {reason:'financial_source_formula_error',source_display:'合并利润表 D7',
        period:'2031-09-30',error:'#DIV/0!'},
    ]};
  const notes=directDeliveryNotes(check,[],3);
  assert.deepEqual(notes.authoring_summary,[notes.markdown]);
  assert.deepEqual(notes.markdown.match(/^## .+$/gm),['## 一轮自查','## 待人工确认']);
  const [verified,pending]=notes.markdown.split('## 待人工确认');
  for(const term of ['风险说明第3段','历史风险仍有依据','债务构成第4行','勾稽'])assert.ok(verified.includes(term),term);
  for(const term of ['费用明细第2行','本期费用明细缺少分类金额','合并利润表 D7','2031-09-30','#DIV/0!']){
    assert.ok(pending.includes(term),term);
    assert.ok(!verified.includes(term),term);
  }
  assert.doesNotMatch(notes.markdown,/清洁[版稿]|接受修订与|文件大小|哈希/);
  const empty=directDeliveryNotes({ok:true,checked:1,issues:[],pending:[],source_issues:[]},[],1);
  assert.deepEqual(empty.markdown.match(/^## .+$/gm),['## 一轮自查','## 待人工确认']);
  assert.match(empty.markdown,/未登记待确认事项/);
});

test('delivery note carries each qualified determination and each documentary gap separately',()=>{
  const pending=[
    {location:'docx/p/4',id:'ob-1',action:'business_confirmation',label:'质押债券',
      disclosure:'质押债券占比待核对质押明细和同期分母。'},
    {location:'docx/p/4',id:'ob-1',action:'business_confirmation',label:'受限存款',
      disclosure:'受限存款余额待核对受限明细。'},
    {location:'docx/p/7',id:'ob-2',action:'disclosed_source_gap',label:'净利润',period:'2030-09-30',
      reason:'current_field_unverified'},
  ];
  const note=disclosureNote({ok:true,checked:4,issues:[],documentary_gap_count:1,pending,source_issues:[]},[],14);
  for(const row of pending.slice(0,2))assert.equal(note.split(row.disclosure!).length,2);
  assert.match(note,/净利润/);
  assert.match(note,/2030-09-30/);
  assert.match(note,/1 个材料缺口/);
  assert.match(note,/2 项业务判断待确认/);
});

test('completed statement exclusions stay in the review while real missing data remains open',()=>{
  const excluded={reason:'non_issuer_or_pro_forma_statement',source_display:'备考报表 B1',period:'2030-09-30'};
  const missing={reason:'financial_source_formula_error',source_display:'发行人利润表 F6',error:'#REF!'};
  for(const issues of [[excluded],[excluded,missing]]){
    const result=directDeliveryNotes({ok:true,checked:4,issues:[],pending:[],source_issues:issues},[],1);
    const [review,open]=result.markdown.split('## 待人工确认');
    assert.match(review,/备考报表 B1/);
    assert.match(review,/2030-09-30/);
    assert.doesNotMatch(open,/备考报表 B1/);
    if(issues.length===1)assert.match(open,/未登记待确认事项/);
    else assert.match(open,/发行人利润表 F6.*#REF!/);
    assert.deepEqual(result.authoring_summary,[result.markdown]);
  }
});

test('downloadable artifacts publish the full verified note even when the last gap is far down the page',()=>{
  const pending=Array.from({length:500},(_,i)=>({id:'ob-'+i,location:'docx/p/'+i,
    action:'disclosed_source_gap',disclosure:'第'+i+'项期末明细与比较期资料的口径待核对。'}));
  const result=directDeliveryNotes({ok:true,checked:500,issues:[],pending,source_issues:[]},[],14);
  assert.ok(result.markdown.length>12000);
  const published=result.authoring_summary.join('\n\n');
  assert.ok(published.includes(pending.at(-1)!.disclosure));
  assert.equal(published,result.markdown);
});

test('separates a bad input formula, an unmapped historic column and reconciled debt principal',()=>{
  const issues=[
    {source:'materials/m0.xlsx#xlsx/%E6%A8%A1%E6%8B%9F/D7',reason:'financial_source_formula_error',
      key:'营业费用',scope:'parent',period:'2030-09-30',error:'#DIV/0!'},
    {location:'docx/t/37/0/1',reason:'historic_column_without_verified_mapping',display_location:'销售收入明细表第2列',
      original_header:'2029年末',delivered_header:'2030年9月末'},
    {location:'docx/t/28/2/1',reason:'interest_bearing_principal_reconciled',display_location:'债务构成表，银行借款本金'},
  ];
  const result=directDeliveryNotes({ok:true,checked:3,issues:[],pending:[],source_issues:issues},[],1);
  assert.equal(result.markdown,result.authoring_summary.join('\n\n'));
  assert.doesNotMatch(result.markdown,/materials\/|docx\/|_unverified|_error|_reconciled|_mapping/);
  const formula=result.markdown.split('\n').find(row=>row.includes('#DIV/0!'))!;
  for(const term of ['营业费用','母公司','2030-09-30','模拟','D7','公式'])assert.ok(formula.includes(term),term);
  const historic=result.markdown.split('\n').find(row=>row.includes('销售收入明细表'))!;
  assert.match(historic,/2029年末/);
  assert.match(historic,/2030年9月末/);
  const pending=result.markdown.split('## 待人工确认')[1].split('\n## ')[0];
  assert.doesNotMatch(pending,/银行借款本金/);
  assert.match(result.markdown,/银行借款本金.*勾稽/);
});

test('same location and obligation do not conceal another field or duplicate the same evidenced gap',()=>{
  const pending=[{id:'ob-X',location:'docx/t/12/3/1',reason:'loan_field_not_disclosed',field:'end',label:'甲合同',
    action:'disclosed_source_gap',disclosure:'甲合同的到期日请核对借款合同。'}];
  const issues=[
    {obligation_id:'ob-X',location:'docx/t/12/3/1',label:'甲合同',reason:'loan_field_not_disclosed',field:'end'},
    {obligation_id:'ob-X',location:'docx/t/12/3/1',label:'甲合同',reason:'loan_field_not_disclosed',field:'net'},
    {location:'docx/t/12/3/1',reason:'interest_bearing_principal_reconciled',display_location:'甲合同本金'},
  ];
  const note=disclosureNote({ok:true,checked:3,issues:[],pending,source_issues:issues},[],1);
  assert.equal((note.match(/到期日/g)??[]).length,1);
  assert.match(note,/甲合同.*(?:净额|扣除)/);
  assert.match(note,/甲合同本金.*勾稽/);
  assert.doesNotMatch(note,/ob-X|docx\/|loan_field_not_disclosed/);
});

test('carries the independently accepted retention reason outside pending business questions',()=>{
  const disclosure='核对本期补助和利润后，保留原段已披露的补助减少风险。';
  const check={ok:true,checked:3,issues:[],pending:[],source_issues:[],
    retained:[{id:'ob-retain',location:'docx/p/5',display_location:'风险因素第6段',disclosure}]};
  const note=disclosureNote(check,[{action:'retain',obligation_id:'ob-retain',reason:disclosure}],1);
  assert.equal(note.split(disclosure).length,2);
  assert.match(note,/已复核保留[\s\S]*风险因素第6段/);
  assert.doesNotMatch(note.split('## 待人工确认')[1],/补助/);
});

test('one unresolved measure can carry independent reasons alongside a previously described reason',()=>{
  const pending=[{id:'ob-X',label:'流动资产',reason:'issuer_scope_not_bound',
    action:'business_confirmation',disclosure:'请确认流动资产所指法人。'}];
  const note=disclosureNote({ok:true,checked:1,issues:[],pending,source_issues:[]},[
    {action:'unresolved',obligation_id:'ob-X',unbound_fields:{流动资产:['ratio_or_change_not_bound','issuer_scope_not_bound']}}
  ],1);
  assert.match(note,/流动资产所指法人/);
  assert.match(note,/分子分母/);
  assert.doesNotMatch(note,/本段所指法人/);
});
