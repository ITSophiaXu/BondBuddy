import hashlib
import json
import unittest

from docx import Document
from test_direct_income_formulas import IncomeFormulas as _FormulaFixture
from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits


class RepeatedFlowMetrics(unittest.TestCase):
    def fixture(self, printed, *, history_header=None, customize=None, **kwargs):
        _FormulaFixture.sources(self, displayed=['20.00','10.00','20.00'], **kwargs)
        base=self.root/'base.docx'
        doc=Document(base)
        if history_header:
            doc.tables[-1].cell(0,2).text=history_header
        if customize:
            customize(doc.tables[-1])
        for text in printed:
            doc.add_paragraph(text)
        doc.save(base)
        manifest=self.root/'input.json'
        data=json.loads(manifest.read_bytes())
        fixed=dict(end='2036-12-31',scope='parent' if kwargs.get('parent') else 'consolidated')
        data['source_reporting_periods'].append(fixed)
        data['materials'][0]['source_information']['reporting_periods'].append(fixed)
        data['target']['details']['target_reporting_periods'].append(fixed)
        data['baseline_sha256']=data['materials'][0]['sha256']=hashlib.sha256(base.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(data),encoding='utf8')
        files=prepare(self.root)
        self.files=files
        ops=json.loads((self.root/files['plan']).read_bytes())['operations']
        clean,marked=self.root/'clean.docx',self.root/'marked.docx'
        apply_protected_edits(base,marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(base,marked,clean,'QA',ops)['status'],'passed')
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        return [p.text for p in Document(clean).paragraphs],ops

    def test_exact_printed_returns_are_updated_once_with_the_same_formula(self):
        old=('最近一年及一期，发行人平均总资产收益率分别为7.00%及10.00%；'
             '加权平均净资产收益率分别为7.00%及20.00%。')
        expected=old.replace('及10.00%', '及13.33%').replace('及20.00%', '及24.00%')
        paragraphs,ops=self.fixture([old])
        self.assertIn(expected,paragraphs)
        exact=[o for o in ops if o['old']==old]
        self.assertEqual([o['kind'] for o in exact],['replace'])
        self.assertTrue(any('#xlsx/' in r for r in exact[0]['evidence']))

    def test_certain_current_money_is_not_reprinted_but_other_scope_keeps_its_original(self):
        actual='最近一年及一期，发行人净利润分别为1.80万元及2.20万元。'
        external=actual.replace('发行人','担保人')
        future=actual.replace('发行人','预计发行人')
        parent=actual.replace('发行人','发行人母公司')
        paragraphs,ops=self.fixture([actual,external,future,parent])
        self.assertIn(actual.replace('2.20万元','3.00万元'),paragraphs)
        self.assertEqual([o['kind'] for o in ops if o['old']==actual],['replace'])
        for text in (external,future,parent):
            self.assertIn(text,paragraphs)
            self.assertFalse(any(o['old']==text and o['kind']=='replace' for o in ops))

    def test_unreconciled_fixed_year_point_must_remain(self):
        text='最近一年及一期，发行人平均总资产收益率分别为87.00%及10.00%。'
        paragraphs,ops=self.fixture([text])
        self.assertIn(text,paragraphs)
        self.assertFalse(any(o['old']==text and o['kind']=='replace' for o in ops))

    def test_partial_coverage_keeps_the_other_return_and_its_fixed_history(self):
        first='平均总资产收益率分别为7.00%及10.00%'
        second='加权平均净资产收益率分别为87.00%及20.00%'
        old='最近一年及一期，发行人'+first+'；'+second+'。'
        paragraphs,ops=self.fixture([old])
        self.assertIn(old.replace('及10.00%','及13.33%'),paragraphs)
        inserts=[o['new'] for o in ops if o['old']==old and o['kind']=='insert_after']
        self.assertEqual(inserts,['2037年1-9月，合并口径加权平均净资产收益率为24.00%。'])

    def test_amount_and_share_keep_independent_denominator_identity(self):
        old=('最近一年及一期，发行人净利润分别为1.80万元及2.20万元，'
             '分别占同期营业收入的比例分别为10.00%及11.00%。')
        paragraphs,ops=self.fixture([old])
        self.assertIn(old.replace('及2.20万元','及3.00万元').replace('及11.00%','及15.00%'),paragraphs)
        self.assertEqual([o['kind'] for o in ops if o['old']==old],['replace'])

    def test_conflicting_definition_and_postposed_forecast_keep_the_original_field(self):
        old='最近一年及一期，发行人营业毛利率分别为33.33%及20.00%。'
        restricted='最近一年及一期，发行人平均总资产收益率分别为7.00%及10.00%，上述数据均为管理层预测数。'
        paragraphs,ops=self.fixture([old,restricted],conflict=True)
        for text in (old,restricted):
            self.assertIn(text,paragraphs)
            self.assertFalse(any(o['old']==text for o in ops))

    def test_only_a_flow_account_can_exclude_a_misclassified_cashflow_gap(self):
        from bondbuddy_file_authoring.direct_flow_reconciliation import generic_covered
        field=dict(label='投资活动产生的现金流量净额',topic='cashflow',unit='万元',scope='consolidated',
                   period='2037-09-30',printed='2.20',denominator=None,span=(0,4,'3.00'))
        gap=dict(label=field['label'],scope='consolidated',period='2037-09-30',precision_example='2.20',
                 display_unit='万元',period_kind='point',topic='摘要',reason='current_field_unverified')
        self.assertTrue(generic_covered(gap,'发行人本期现金流量净额2.20万元。',[field]))
        for other in ('期末现金及现金等价物余额','其他应收款'):
            self.assertFalse(generic_covered(dict(gap,label=other),other+'2.20万元。',[dict(field,label=other)]))
        self.assertFalse(generic_covered(dict(gap,scope='parent'),'发行人本期现金流量净额2.20万元。',[field]))
        self.assertFalse(generic_covered(gap,'流量2.20万元。另列期末余额2.20万元。',[field]))

    def test_each_profit_history_header_must_establish_the_same_issuer_actual_rate_and_period(self):
        old='最近一年及一期，发行人平均总资产收益率分别为7.00%及10.00%。'
        for header in ['2036年度（担保人预测）','2036年度（母公司）','2036年度（万元）','2036年度（基点）',
                       '2036年度（年化）','2036年度（2035年度）','2036年度（折算美元）']:
            with self.subTest(header=header):
                paragraphs,ops=self.fixture([old],history_header=header)
                self.assertIn(old,paragraphs)
                self.assertFalse(any(o['old']==old and o['kind']=='replace' for o in ops))

    def test_secondary_history_header_cannot_supply_another_subjects_rate(self):
        old='最近一年及一期，发行人平均总资产收益率分别为7.00%及10.00%。'
        def extra(table):
            layer=table.add_row()
            for cell,text in zip(layer.cells,['','发行人合并实际','担保人预测']):
                cell.text=text
            table.rows[0]._tr.addnext(layer._tr)
        paragraphs,ops=self.fixture([old],customize=extra)
        self.assertIn(old,paragraphs)
        self.assertFalse(any(o['old']==old and o['kind']=='replace' for o in ops))

    def test_existing_historical_amounts_conflicting_with_the_printed_rate_retain_original(self):
        # 2036 signed profit statement reports revenue 18 and costs 12, which implies 33.33%.
        old='最近一年及一期，发行人营业毛利率分别为7.00%及20.00%。'
        paragraphs,ops=self.fixture([old])
        self.assertIn(old,paragraphs)
        self.assertFalse(any(o['old']==old and o['kind']=='replace' for o in ops))

    def test_reordered_parent_issuer_rate_keeps_all_header_and_sample_witnesses(self):
        old='最近一年及一期，发行人母公司平均总资产收益率分别为7.00%及10.00%。'
        def exchange(table):
            for row in table.rows:
                a,b=row.cells[1:3]
                a.text,b.text=b.text,a.text
        paragraphs,ops=self.fixture([old],customize=exchange,parent=True)
        self.assertIn(old.replace('及10.00%','及13.33%'),paragraphs)
        op,=[o for o in ops if o['old']==old and o['kind']=='replace']
        for row,col in [(0,1),(0,2),(2,0),(2,1),(2,2)]:
            self.assertTrue(any(r.endswith(f'#docx/t/{self.table}/{row}/{col}') for r in op['evidence']))

    def test_physical_verifier_rebuilds_the_attestation_of_each_historical_column(self):
        old='最近一年及一期，发行人平均总资产收益率分别为7.00%及10.00%。'
        _,good=self.fixture([old])
        op,=[o for o in good if o['old']==old and o['kind']=='replace']
        ledger=json.loads((self.root/self.files['ledger']).read_bytes())
        trusted,=[v for v in ledger['obligations'] if v['id']==op['obligation_id']]
        _,plan=self.fixture([old],history_header='2036年度（担保人预测）')
        ledger_file=self.root/self.files['ledger']
        ledger=json.loads(ledger_file.read_bytes())
        ledger['obligations']=[v for v in ledger['obligations'] if v['id']!=op['obligation_id']]+[trusted]
        ledger_file.write_text(json.dumps(ledger),encoding='utf-8')
        plan_file=self.root/self.files['plan']
        payload=json.loads(plan_file.read_bytes())
        payload['operations']=[v for v in plan if v['obligation_id']!=op['obligation_id']]+[op]
        plan_file.write_text(json.dumps(payload),encoding='utf-8')
        tracked,clean=self.root/'forged-marked.docx',self.root/'forged-clean.docx'
        apply_protected_edits(self.root/'base.docx',tracked,clean,'QA',payload['operations'])
        self.assertFalse(verify(self.root,clean.name)['ok'])
