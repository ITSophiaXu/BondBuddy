import copy,unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import q,paragraph_text,serialized
from bondbuddy_file_authoring.check import stories

AUTHOR='BondBuddy-regression'
def table(doc,title,rows):
 doc.add_paragraph(title);t=doc.add_table(rows=len(rows),cols=len(rows[0]))
 for r,vs in zip(t.rows,rows):
  for c,v in zip(r.cells,vs):c.text=str(v)
 return t

def plan(old,source,old_periods=('2024-12-31','2023-12-31'),new_periods=('2025-06-30','2024-12-31')):
 return f.build_plan({'baseline_path':'old','input_hash':'fixed','source_reporting_periods':[{'end':p}for p in old_periods],
  'target':{'issuer_name':'松岳能源有限公司','details':{'target_reporting_periods':[{'end':p}for p in new_periods]}}},
  [{'file':'old','blocks':f.layout_document(old._element.body)},{'file':'source','financial':True,'blocks':f.layout_document(source._element.body),'headers':''}])

def doc():
 d=Document();d.add_paragraph('松岳能源有限公司');return d

def assert_reject(test,original,current):
 test.assertEqual(stories({'word/document.xml':serialized(current)},False,AUTHOR),stories({'word/document.xml':serialized(original)},True))

class EvalFinancialRegressions(unittest.TestCase):
 def test_neutral_metrics_titles_do_not_inherit_parent_scope(self):
  for heading in ['财务数据及财务指标情况','财务状况分析','主要财务指标','财务数据与指标分析']:
   with self.subTest(heading=heading):
    d=doc();d.add_paragraph('第五节 财务信息');table(d,'母公司现金流量表 单位：元',[['项目','2025年6月末'],['净利润','5']]);t=table(d,heading,[['项目','2025年6月末'],['总资产','100'],['净利润','10']])
    last=f.layout_document(d._element.body)[-1];self.assertNotEqual(last['scope'],'parent');self.assertEqual(f.fields(last,default_scope='consolidated',default_unit='元')[0]['scope'],'consolidated')

 def test_income_notes_require_total_corroboration_and_keep_segments_separate(self):
  s=doc();s.add_paragraph('2025年1—6月')
  table(s,'合并利润表 单位：元',[['项目','2025年1—6月'],['一、营业收入','3000'],['营业成本','1800'],['净利润','100']])
  table(s,'母公司利润表 单位：元',[['项目','2025年1—6月'],['一、营业收入','1000'],['营业成本','700'],['净利润','50']])
  table(s,'营业收入及营业成本 单位：元',[['项目','本期数：收入','本期数：成本'],['制造业务','1000','500'],['贸易业务','2000','1300'],['合计','3000','1800']])
  facts,unresolved=f.source_facts([{'file':'source','financial':True,'headers':'','blocks':f.layout_document(s._element.body)}],{'target':{'issuer_name':'松岳能源有限公司'}})
  self.assertEqual(f.unique_fact(facts,('consolidated','2025-06-30','segment/制造/营业收入','2025-01-01'))['value'],'1000')
  self.assertIsNone(f.unique_fact(facts,('parent','2025-06-30','segment/制造/营业收入','2025-01-01')))
  margin=f.formula_fact(facts,('consolidated','2025-06-30','segment/制造/营业毛利率','2025-01-01'),[]);self.assertEqual(margin['value'],'50.0')

 def test_income_note_total_conflict_does_not_guess_a_scope(self):
  s=doc();s.add_paragraph('2025年1—6月');table(s,'合并利润表 单位：元',[['项目','2025年1—6月'],['一、营业收入','3000'],['营业成本','1800'],['净利润','100']])
  table(s,'营业收入与营业成本 单位：元',[['项目','本期数：收入','本期数：成本'],['制造业务','4000','500'],['合计','4000','500']])
  facts,issues=f.source_facts([{'file':'s','financial':True,'blocks':f.layout_document(s._element.body)}],{'target':{'issuer_name':'松岳能源有限公司'}})
  self.assertFalse(any(k[2].startswith('segment/')for k in facts));self.assertTrue(any('segment_scope_unresolved'in x for x in issues))

 def test_implicit_period_group_survives_repeated_historical_reference(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('最近两年及一期，发行人营业收入分别为10万元、20万元和30万元。2023年度营业收入为20万元，较上年增加10万元。')
  source=doc();table(source,'合并利润表 单位：万元',[['项目','2024年1—9月','2023年度','2022年度'],['一、营业收入','40','20','10'],['净利润','4','2','1']])
  locked=plan(old,source,('2022-12-31','2023-12-31','2024-06-30'),('2022-12-31','2023-12-31','2024-09-30'))
  ps=[p for p in locked['positions']if p['kind']=='prose'and p.get('implicit_periods')];self.assertEqual(len(ps),3);self.assertEqual([p['period']for p in ps],['2022-12-31','2023-12-31','2024-09-30']);self.assertEqual(ps[-1]['expected'],'400000');historical=next(p for p in locked['positions']if p['kind']=='prose'and p.get('old_literal')=='20万元'and not p.get('period_count'));self.assertEqual(historical['period'],'2023-12-31')
  baseline=copy.deepcopy(old._element);report=f.repair_document(old._element,locked,AUTHOR);self.assertIn('40万元',paragraph_text(old.paragraphs[2]._element));self.assertIn('增加10万元',paragraph_text(old.paragraphs[2]._element));assert_reject(self,baseline,old._element)

 def test_new_accounts_propagate_to_asset_analysis(self):
  old=doc();old.add_paragraph('第五节 财务信息');t=table(old,'表：发行人资产结构 单位：万元',[['项目','2024年末'],['货币资金','10'],['资产总计','100']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['货币资金','20'],['资产总计','200'],['使用权资产','5'],['开发支出','2'],['商誉','3'],['负债合计','50']])
  locked=plan(old,source,('2024-12-31',),('2025-06-30',));ps=[p for p in locked['positions']if p['action']=='insert'];self.assertEqual({p['account']for p in ps},{'使用权资产','开发支出','商誉'})
  baseline=copy.deepcopy(old._element);f.repair_document(old._element,locked,AUTHOR);self.assertIn('使用权资产',[r[0]['text']for r in f.table_layout(old._element.find(q('body')).find(q('tbl')))]);assert_reject(self,baseline,old._element)

 def test_partial_table_updates_keep_unknown_old_period(self):
  old=doc();old.add_paragraph('第五节 财务信息');t=table(old,'表：其他应付款情况 单位：万元',[['项目','2024年末'],['其他应付款','10'],['不可映射明细','7']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['其他应付款','20'],['资产总计','100']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));baseline=copy.deepcopy(old._element)
  report=f.repair_document(old._element,locked,AUTHOR);rows=f.table_layout(old._element.find(q('body')).find(q('tbl')));self.assertIn('2024年末',[c['text']for c in rows[0]]);self.assertIn('2025年6月末',[c['text']for c in rows[0]]);unknown=next(r for r in rows if r[0]['text']=='不可映射明细');self.assertIn('7',[c['text']for c in unknown]);self.assertTrue(any(c['text']==''for c in unknown[1:]));self.assertTrue(any(p['verdict']=='correct'and p['account']=='其他应付款'for p in report['positions']));assert_reject(self,baseline,old._element)

 def test_unknown_other_sentence_does_not_block_sourced_sentence(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('截至2024年末，发行人资产总计为10万元。2024年末，发行人其他经营性款项为7万元。');source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));baseline=copy.deepcopy(old._element)
  f.repair_document(old._element,locked,AUTHOR);text=paragraph_text(old.paragraphs[-1]._element);self.assertIn('20万元',text);self.assertIn('其他经营性款项为7万元',text);self.assertIn('2024年末，发行人其他',text);assert_reject(self,baseline,old._element)

 def test_field_cache_keeps_each_distinct_table_mapping(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'发行人合并资产负债表 单位：万元',[['项目','2024年末'],['资产总计','10']]);table(old,'发行人合并利润表 单位：万元',[['项目','2024年度'],['净利润','1']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);table(source,'合并利润表 单位：万元',[['项目','2025年1—6月'],['净利润','2']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));report=f.repair_document(old._element,locked,AUTHOR);self.assertEqual(report['wrong'],0);self.assertEqual(report['missing'],0);self.assertEqual(report['covered'],2)

 def test_totals_summary_does_not_expand_into_a_detailed_asset_table(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'发行人资产结构 单位：万元',[['项目','2024年末'],['流动资产合计','40'],['非流动资产合计','60'],['资产总计','100']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','200'],['使用权资产','5']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));self.assertFalse(any(p['action']=='insert'for p in locked['positions']))

 def test_preferred_statement_cannot_hide_a_conflicting_note(self):
  key=('consolidated','2025-06-30','营业外支出');facts={key:[{'value':'12300.00','priority':100,'quantum':'.01'},{'value':'12500.00','priority':50,'quantum':'.01'}]};self.assertIsNone(f.unique_fact(facts,key))

 def test_source_rounding_does_not_create_a_false_conflict(self):
  key=('consolidated','2025-06-30','资产总计');facts={key:[{'value':'1230044.55','priority':100,'quantum':'.01'},{'value':'1230000','priority':50,'quantum':'100'}]};self.assertEqual(f.unique_fact(facts,key)['value'],'1230044.55')

 def test_related_entity_alias_cannot_use_issuer_balances(self):
  old=doc();old.add_paragraph('释义');table(old,'释义',[['青岭公司','指青岭建设有限公司'],['发行人','指松岳能源有限公司']]);old.add_paragraph('第五节 财务信息');old.add_paragraph('截至2024年末，青岭公司资产总计为5万元。');source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));ps=[p for p in locked['positions']if p['kind']=='prose'];self.assertTrue(ps);self.assertTrue(all(p['expected']is None for p in ps));f.repair_document(old._element,locked,AUTHOR);self.assertIn('5万元',paragraph_text(old.paragraphs[-1]._element))

 def test_segment_margin_in_neutral_heading_uses_same_scope_as_revenue(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('母公司财务分析');old.add_paragraph('制造板块2024年1—6月营业收入为10万元，营业成本为8万元，毛利润为2万元，毛利率为20%。')
  source=doc();source.add_paragraph('2025年1—6月');table(source,'合并利润表 单位：万元',[['项目','2025年1—6月'],['一、营业收入','30'],['营业成本','18']]);table(source,'营业收入及营业成本 单位：万元',[['项目','本期：收入','本期：成本'],['制造业务','30','18'],['合计','30','18']])
  locked=plan(old,source,('2024-06-30',),('2025-06-30',));ps=[p for p in locked['positions']if p['kind']=='prose'];self.assertTrue(all(p['expected']is not None for p in ps));baseline=copy.deepcopy(old._element);report=f.repair_document(old._element,locked,AUTHOR);self.assertEqual(report['missing'],0);self.assertIn('40%',paragraph_text(old.paragraphs[-1]._element));assert_reject(self,baseline,old._element)

 def test_restricted_asset_note_is_not_a_conflicting_total(self):
  source=doc();source.add_paragraph('2025年6月末');table(source,'合并资产负债表 单位：元',[['项目','2025年6月末'],['货币资金','100']]);table(source,'所有权和使用权受到限制的资产 单位：元',[['项目','期末账面价值','受限原因'],['货币资金','20','保证金']])
  facts,issues=f.source_facts([{'file':'s','financial':True,'blocks':f.layout_document(source._element.body)}],{'target':{'issuer_name':'松岳能源有限公司'}});self.assertEqual(f.unique_fact(facts,('consolidated','2025-06-30','货币资金'))['value'],'100');self.assertTrue(any(k[2].endswith('货币资金')and k[2].startswith('restricted/')for k in facts))

 def test_unknown_component_does_not_block_known_series_in_same_sentence(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('最近两年及一期，发行人营业收入分别为10万元、20万元和30万元，其中主营业务收入分别为8万元、16万元和24万元。');source=doc();table(source,'合并利润表 单位：万元',[['项目','2025年1—9月','2024年度','2023年度'],['一、营业收入','40','20','10'],['净利润','4','2','1']]);locked=plan(old,source,('2023-12-31','2024-12-31','2025-06-30'),('2023-12-31','2024-12-31','2025-09-30'));baseline=copy.deepcopy(old._element)
  f.repair_document(old._element,locked,AUTHOR);text=paragraph_text(old._element.body[-2]);self.assertIn('40万元',text);self.assertIn('24万元',text);self.assertIn('2025年1—6月',text);self.assertIn('2025年1—9月',text);self.assertTrue(any(p['verdict']=='correct'and p['account']=='营业收入'and p['period']=='2025-09-30'for p in f.audit(locked,f.layout_document(old._element.body))['positions']));assert_reject(self,baseline,old._element)

 def test_stock_series_replaces_relative_suffix_and_still_matches_after_repair(self):
  old=doc();old.add_paragraph('第五节 财务信息')
  old.add_paragraph('最近两年及一期末，发行人负债总额分别为10万元、20万元和30万元。')
  source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末','2024年末','2023年末'],['负债合计','40','30','20']])
  locked=plan(old,source,('2022-12-31','2023-12-31','2024-09-30'),('2023-12-31','2024-12-31','2025-06-30'))
  report=f.repair_document(old._element,locked,AUTHOR)
  self.assertEqual(paragraph_text(old._element.body[-2]),'2023年末、2024年末、2025年6月末，发行人负债总额分别为20万元、30万元和40万元。')
  self.assertEqual(report['correct'],3)

 def test_retained_historical_series_and_updated_series_keep_distinct_dates(self):
  old=doc();old.add_paragraph('第五节 财务信息')
  old.add_paragraph('报告期各期末，发行人资产总计分别为10万元、20万元和30万元，负债合计分别为1万元、2万元和3万元。')
  source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末','2024年末','2023年末'],['资产总计','40','30','20']])
  locked=plan(old,source,('2022-12-31','2023-12-31','2024-09-30'),('2023-12-31','2024-12-31','2025-06-30'))
  baseline=copy.deepcopy(old._element)
  f.repair_document(old._element,locked,AUTHOR,baseline)
  text=paragraph_text(old._element.body[-2])
  self.assertIn('资产总计（2023年末、2024年末、2025年6月末）分别为20万元、30万元和40万元',text)
  self.assertIn('负债合计（2022年末、2023年末、2024年9月末）分别为1万元、2万元和3万元',text)
  self.assertFalse(f.repair_document(old._element,locked,AUTHOR,baseline)['corrected'])
  self.assertEqual(paragraph_text(old._element.body[-2]),text)
  assert_reject(self,baseline,old._element)

 def test_relative_amounts_with_unverified_ratios_do_not_gain_dates(self):
  for label,heading,window,dates,denominator in [
   ('合同负债','合并资产负债表','最近两年及一期末',['2025年6月末','2024年末','2023年末'],'流动负债'),
   ('销售费用','合并利润表','报告期内',['2025年1—6月','2024年度','2023年度'],'营业总成本')]:
   with self.subTest(label=label):
    old=doc();old.add_paragraph('第五节 财务信息')
    prefix=f'{window}，发行人{label}分别为'
    suffix=f'，占同期{denominator}的比例分别为'
    old.add_paragraph(prefix+'10万元、20万元和30万元'+suffix+'1%、2%和3%。')
    totals=[['资产总计','400','300','200']] if heading=='合并资产负债表' else [
     ['营业收入','400','300','200'],['净利润','4','3','2']]
    source=doc();table(source,heading+' 单位：万元',[['项目',*dates],[label,'40','30','20'],*totals])
    locked=plan(old,source,('2022-12-31','2023-12-31','2024-09-30'),('2023-12-31','2024-12-31','2025-06-30'))
    # The first percentage happens to match the baseline, but the series changed.
    expected=prefix+'20万元、30万元和40万元'+suffix+'1%、3%和4%。'
    old.paragraphs[-1].text=expected
    report=f.repair_document(old._element,locked,AUTHOR)
    self.assertEqual(paragraph_text(old._element.body[-2]),expected)
    self.assertFalse(report['corrected'])
    self.assertEqual(report['unresolved'],3)
    wrong=doc();wrong.add_paragraph('第五节 财务信息');wrong.add_paragraph(expected.replace('40万元','45万元'))
    before=copy.deepcopy(wrong._element)
    report=f.repair_document(wrong._element,locked,AUTHOR)
    self.assertEqual(paragraph_text(wrong._element.body[-2]),expected)
    self.assertEqual(len(report['corrected']),1)
    assert_reject(self,before,wrong._element)
    self.assertFalse(f.repair_document(wrong._element,locked,AUTHOR)['corrected'])

 def test_period_expense_formula_requires_original_amount_corroboration(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('2024年度发行人期间费用为10万元。');source=doc();table(source,'合并利润表 单位：万元',[['项目','2025年1—6月','2024年度'],['销售费用','2','1'],['管理费用','6','4'],['研发费用','2','0.5'],['财务费用','7','5']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));p=next(p for p in locked['positions']if p['kind']=='prose');self.assertEqual(p['expected'],'150000')
  old.paragraphs[-1].text='2024年度发行人期间费用为12万元。';locked=plan(old,source,('2024-12-31',),('2025-06-30',));p=next(p for p in locked['positions']if p['kind']=='prose');self.assertIsNone(p['expected'])

 def test_contiguous_expense_series_and_ratio_use_each_period_once(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('2022-2023年度及2024年1-6月，发行人期间费用为10万元、20万元和30万元，占营业收入比重分别为10%、20%和30%。')
  source=doc();table(source,'合并利润表 单位：万元',[['项目','2025年1—6月','2024年度','2023年度','2024年1—6月'],['营业收入','200','100','100','100'],['销售费用','10','5','5','5'],['管理费用','20','10','5','10'],['研发费用','3','2','2','2'],['财务费用','30','25','10','15']]);locked=plan(old,source,('2022-12-31','2023-12-31','2024-06-30'),('2023-12-31','2024-12-31','2025-06-30'));baseline=copy.deepcopy(old._element)
  report=f.repair_document(old._element,locked,AUTHOR);text=paragraph_text(old.paragraphs[-1]._element);self.assertIn('20万元、40万元和60万元',text);self.assertIn('20%和40%和30%',text.replace('、','和'));self.assertNotIn('3000%',text);assert_reject(self,baseline,old._element)

 def test_caption_period_rewrite_keeps_exact_table_identity(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'表6-3-2：近两年及一期发行人货币资金构成情况 单位：万元',[['项目','2024年末'],['货币资金','10']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['货币资金','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));baseline=copy.deepcopy(old._element);old.paragraphs[2].text='表6-3-2：2024年末货币资金明细';report=f.repair_document(old._element,locked,AUTHOR);self.assertEqual(report['missing'],0);self.assertEqual(report['uncovered'],0);self.assertEqual(report['correct'],1)

 def test_composition_caption_accepts_new_accounts_without_a_structure_keyword(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'表6-3-1：报告期内公司资产构成情况 单位：万元',[['项目','2024年末'],['货币资金','10'],['资产总计','100']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','200'],['货币资金','20'],['商誉','3']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));self.assertTrue(any(p['account']=='商誉'and p['action']=='insert'for p in locked['positions']))

 def test_account_composition_does_not_expand_to_whole_company(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'发行人固定资产构成情况 单位：万元',[['项目','2024年末'],['固定资产','10']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['固定资产','20'],['商誉','3'],['资产总计','100']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));self.assertFalse(any(p['action']=='insert'for p in locked['positions']))

 def test_payable_aging_total_and_current_liability_alias_are_whole_accounts(self):
  self.assertEqual(f.aggregate_account({'title':'发行人应付账款账龄结构'}),'应付账款');self.assertIsNone(f.aggregate_account({'title':'发行人应收账款账龄结构'}));self.assertEqual(f.aggregate_account({'title':'发行人一年到期的非流动负债构成'}),'一年内到期的非流动负债')

 def test_live_capital_risk_keeps_annual_snapshot_granularity(self):
  old=doc();old.add_paragraph('第二节 风险因素');old.add_paragraph('截至2022年末，发行人实收资本为5万元，注册资本尚未缴足。');source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2024年6月末','2023年末'],['实收资本','30','25'],['资产总计','100','90']]);locked=plan(old,source,('2022-12-31','2023-06-30'),('2022-12-31','2023-12-31','2024-06-30'));p=next(p for p in locked['positions']if p['kind']=='prose');self.assertEqual(p['period'],'2023-12-31');self.assertEqual(p['expected'],'250000');baseline=copy.deepcopy(old._element);f.repair_document(old._element,locked,AUTHOR);self.assertIn('截至2023年末',paragraph_text(old.paragraphs[-1]._element));self.assertIn('25万元',paragraph_text(old.paragraphs[-1]._element));assert_reject(self,baseline,old._element)

 def test_historical_capital_risk_is_not_blindly_rebased_to_latest_year(self):
  old=doc();old.add_paragraph('第二节 风险因素');old.add_paragraph('截至2010年末，发行人实收资本为5万元，注册资本尚未缴足。');source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2024年6月末','2023年末'],['实收资本','30','25'],['资产总计','100','90']]);locked=plan(old,source,('2022-12-31','2023-06-30'),('2023-12-31','2024-06-30'));p=next(p for p in locked['positions']if p['kind']=='prose');self.assertEqual(p['period'],'2010-12-31');self.assertIsNone(p['expected']);f.repair_document(old._element,locked,AUTHOR);self.assertIn('截至2010年末',paragraph_text(old.paragraphs[-1]._element));self.assertIn('5万元',paragraph_text(old.paragraphs[-1]._element))


 def test_parent_section_survives_neutral_metrics_caption(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('（二）母公司财务状况');t=table(old,'主要财务指标 单位：万元',[['项目','2024年末'],['资产总计','10']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','200']]);table(source,'母公司资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',))
  p=next(p for p in locked['positions']if p.get('account')=='资产总计');self.assertEqual(p['scope'],'parent');self.assertEqual(p['expected'],'200000')
  t.cell(0,1).text='2025年6月末';t.cell(1,1).text='20';before=serialized(old._element);report=f.repair_document(old._element,locked,AUTHOR);self.assertEqual(report['correct'],1);self.assertEqual(before,serialized(old._element))

 def test_peer_section_ends_parent_context(self):
  old=doc();old.add_paragraph('第五节 财务信息');old.add_paragraph('（二）母公司财务状况');table(old,'主要财务指标 单位：万元',[['项目','2024年末'],['资产总计','10']]);old.add_paragraph('（三）财务状况分析');table(old,'主要财务指标 单位：万元',[['项目','2024年末'],['资产总计','100']])
  blocks=[b for b in f.layout_document(old._element.body)if b['kind']=='t'];self.assertEqual(blocks[0]['scope'],'parent');self.assertNotEqual(blocks[1]['scope'],'parent')

 def test_weak_scope_plan_cannot_overwrite_source_matching_other_scope(self):
  old=doc();old.add_paragraph('第五节 财务信息');table(old,'母公司现金流量表 单位：万元',[['项目','2024年度'],['净利润','1']]);t=table(old,'表6-2-7：经营成果概览 单位：万元',[['项目','2024年末'],['资产总计','100']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','200']]);table(source,'母公司资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));spec=next(t for t in locked['tables']if '经营成果概览'in t['title']);self.assertEqual(spec['scope'],'parent')
  t.cell(0,1).text='2025年6月末';t.cell(1,1).text='200';before=serialized(old._element);report=f.repair_document(old._element,locked,AUTHOR);positions=[p for p in report['positions']if p.get('table')==spec['id']];self.assertEqual(before,serialized(old._element));self.assertTrue(all(p['verdict']=='unresolved'and p.get('reason')=='financial_scope_source_conflict'for p in positions));self.assertEqual(report['total'],len(locked['positions']));self.assertIn('financial_scope_source_conflict',f.summary(report)['unchecked'])

 def test_explicit_parent_caption_still_repairs_wrong_consolidated_value(self):
  old=doc();old.add_paragraph('第五节 财务信息');t=table(old,'母公司主要财务指标 单位：万元',[['项目','2024年末'],['资产总计','10']]);source=doc();table(source,'合并资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','200']]);table(source,'母公司资产负债表 单位：万元',[['项目','2025年6月末'],['资产总计','20']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));t.cell(0,1).text='2025年6月末';t.cell(1,1).text='200'
  report=f.repair_document(old._element,locked,AUTHOR);rows=f.table_layout(old._element.body.find(q('tbl')));self.assertEqual(rows[1][1]['text'],'20');self.assertEqual(report['correct'],1)

 def test_missing_interest_component_does_not_clear_independent_ebitda(self):
  old=doc();old.add_paragraph('第五节 财务信息');t=table(old,'发行人主要财务指标 单位：万元',[['项目','2024年度'],['EBITDA','10'],['EBITDA利息倍数','2']]);old.add_paragraph('EBITDA=利润总额+利息支出+折旧+无形资产摊销+长期待摊费用摊销；EBITDA利息保障倍数=EBITDA/(利息支出+资本化利息)。');source=doc();table(source,'合并利润表 单位：万元',[['项目','2025年1—6月'],['利润总额','20'],['利息支出','3'],['折旧','2'],['无形资产摊销','1'],['长期待摊费用摊销','1']]);locked=plan(old,source,('2024-12-31',),('2025-06-30',));baseline=copy.deepcopy(old._element)
  report=f.repair_document(old._element,locked,AUTHOR);self.assertTrue(any(p['account']=='EBITDA'and p['period']=='2025-06-30'and p['verdict']=='correct'for p in report['positions']));self.assertTrue(any(p['account']=='EBITDA利息保障倍数'and p['expected']is None for p in report['positions']));rows=f.table_layout(old._element.body.find(q('tbl')));self.assertIn('27',[c['text']for c in rows[1]]);self.assertIn('2',[c['text']for c in rows[2]]);assert_reject(self,baseline,old._element)

if __name__=='__main__':unittest.main()
