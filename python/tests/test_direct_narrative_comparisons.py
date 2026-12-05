"""Reconcile a paragraph's actual previous-year comparisons from issuer statements."""
import json
import unittest

import test_direct_narrative_closure as narrative_tests


class NarrativeComparisons(unittest.TestCase):
    issuer = '合成红杉实业有限公司'
    setUp = narrative_tests.NarrativeClosure.setUp
    job = narrative_tests.NarrativeClosure.job
    material = narrative_tests.NarrativeClosure.material
    write_and_verify = narrative_tests.NarrativeClosure.write_and_verify

    def run_case(self, text, rows=None, other=(), periods=None):
        source = rows or [['项目','2029年末','2030年6月末','2030年9月末'],['短期借款',25,20,30]]
        self.job([text], [('合并资产负债表',source), *other], periods)
        return ''.join(op['new'] for op in self.ops)

    def test_comparison_recomputes_direction_and_cites_both_dates(self):
        text = '截至2030年6月末，发行人合并短期借款较上年度末减少5.00万元，降幅为20.00%。'
        output = self.run_case(text)
        self.assertIn('短期借款较上年末增加5.00万元', output)
        self.assertIn('较上年末增幅为20.00%', output)
        bindings = [b for i in self.items for b in i.get('fact_bindings',[]) if b.get('comparison')]
        self.assertEqual(len(bindings), 2)
        for b in bindings:
            self.assertTrue(all(b['operand_sources']))
            self.assertEqual(len(b['operand_sources']), 2)
            self.assertTrue(b['statement_refs'])
        self.assertTrue(self.write_and_verify()['ok'])

    def test_adjacent_change_belongs_to_the_immediately_preceding_amount(self):
        original = '截至2030年6月末，合并短期借款为20万元，较上年末减少5万元，降幅20.0%。'
        output = self.run_case(original)
        self.assertIn('短期借款较上年末增加5万元', output)
        self.assertIn('较上年末增幅为20.0%', output)
        self.assertTrue(self.write_and_verify()['ok'])
        different = original.replace('较上年末', '已质押债券为9万元，较上年末')
        output = self.run_case(different)
        self.assertNotIn('短期借款较上年末', output)

    def test_historical_claim_and_comparator_must_match(self):
        for claim in ('较上年度末减少17万元', '较2028年末减少5万元', '较上年度末增加5万元'):
            with self.subTest(claim=claim):
                output = self.run_case('截至2030年6月末，发行人合并短期借款'+claim+'。')
                self.assertNotIn('短期借款较上年末增加', output)

    def test_zero_new_comparator_still_supports_the_absolute_change(self):
        text = '截至2030年6月末，合并短期借款较上年末减少5.00万元，降幅20.00%。'
        rows = [['项目','2029年末','2030年6月末','2030年末','2031年9月末'],['短期借款',25,20,0,3]]
        output = self.run_case(text, rows, periods=(['2030-06-30'], ['2031-09-30']))
        self.assertIn('短期借款较上年末增加3.00万元', output)
        self.assertIn('分母为零', output)
        self.assertNotIn('20.00%', output)
        self.assertTrue(self.write_and_verify()['ok'])

    def test_parent_or_other_period_cannot_supply_a_missing_current_amount(self):
        text = '截至2030年6月末，发行人合并短期借款较上年末减少5.00万元。'
        rows = [['项目','2029年末','2030年6月末','2030年8月末'],['短期借款',25,20,99]]
        other = [('母公司资产负债表',[['项目','2030年9月末'],['短期借款',88]])]
        output = self.run_case(text, rows, other)
        self.assertNotIn('增加63.00万元', output)
        self.assertNotIn('增加74.00万元', output)
        self.assertIn('待核实', output)
        self.assertTrue(self.write_and_verify()['ok'])

    def test_change_needs_both_operand_references_when_read_back(self):
        self.run_case('截至2030年6月末，合并短期借款较上年末减少5.00万元。')
        op, = self.ops
        binding, = [b for i in self.items for b in i.get('fact_bindings',[]) if b.get('comparison')]
        denied=set(binding['operand_sources'][0])
        op['evidence']=[ref for ref in op['evidence'] if ref not in denied]
        (self.root/self.paths['plan']).write_text(json.dumps({'operations':self.ops}),encoding='utf-8')
        self.assertFalse(self.write_and_verify()['ok'])

    def test_conflicting_current_sheets_leave_the_amount_unverified(self):
        text='截至2030年6月末，发行人合并短期借款较上年末减少5.00万元。'
        other=[('另一工作表',[['合并资产负债表'],['项目','2030年9月末'],['短期借款',99]])]
        output=self.run_case(text,other=other)
        self.assertNotIn('增加74.00万元', output)
        self.assertNotIn('增加5.00万元', output)
        self.assertIn('待核实', output)
        self.assertTrue(self.write_and_verify()['ok'])

    def test_displayed_share_uses_financial_half_up_rounding(self):
        text='截至2030年6月末，合并短期借款为20万元，占流动资产比例为20.0%。'
        rows=[['项目','2030年6月末','2030年9月末'],['短期借款',20,25],['流动资产合计',100,80]]
        output=self.run_case(text,rows)
        self.assertIn('短期借款占流动资产比例为31.3%',output)
        self.assertTrue(self.write_and_verify()['ok'])

    def test_explicit_unchanged_years_preserve_only_the_verified_comparison(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        rows=[['项目','2028年末','2029年末','2030年6月末','2030年9月末'],['短期借款',20,25,20,30]]
        old='2029年末，发行人合并短期借款较去年末增加5万元，增幅25.0%。'
        current='2030年6月末，合并短期借款较上年度末减少5.00万元，降幅20.00%。'
        output=self.run_case(old+current,rows,periods=periods)
        history=[entry for item in self.items for entry in item.get('excluded_fields',{}).values()
                 if isinstance(entry,dict) and entry.get('reason')=='unchanged_reporting_period_comparison']
        self.assertEqual(len(history),1)
        self.assertEqual((history[0]['period'],history[0]['base_period']),('2029-12-31','2028-12-31'))
        self.assertTrue(history[0]['sources'])
        self.assertIn('较上年末增加5.00万元',output)
        self.assertIn('较上年末增幅为20.00%',output)
        self.assertTrue(self.write_and_verify()['ok'])
        self.run_case(old.replace('25.0%','99.0%')+current,rows,periods=periods)
        self.assertTrue(any(g.get('unbound_fields',{}).get('短期借款') for g in self.groups))

    def test_historical_evidence_survives_without_new_period_amount(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        rows=[['项目','2028年末','2029年末'],['短期借款',20,25]]
        old='2029年末，发行人合并短期借款较去年末增加5万元，增幅25.0%。2030年6月末，项目概况详见上文。'
        self.run_case(old,rows,periods=periods)
        i,=[row for row in self.items if row.get('excluded_fields')]
        evidence,=i['excluded_fields'].values()
        self.assertTrue(set(evidence['sources'])<=set(i['evidence']))
        self.assertEqual(self.ops,[])

    def test_calendar_year_mid_sentence_needs_explicit_comparator_and_reconciled_balances(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        rows=[['项目','2028年末','2029年末','2030年6月末','2030年9月末'],['短期借款',20,25,20,30]]
        current='2030年6月末，合并短期借款较年初减少5万元，下降20%。'
        for wording in ('2029年，发行人合并短期借款','2029年发行人合并短期借款'):
            historical=wording+'较2028年末增加5万元，增幅25%。'
            out=self.run_case(current+historical,rows,periods=periods)
            self.assertIn('较上年末增幅为20%',out)
            preserved=[p for i in self.items for p in i.get('excluded_fields',{}).values() if isinstance(p,dict)]
            self.assertEqual([p['period'] for p in preserved],['2029-12-31'])
            self.assertFalse(any(i.get('business_questions') for i in self.items))
            self.run_case(current+historical.replace('增幅25%','增幅88%'),rows,periods=periods)
            questions=[q for i in self.items for q in i.get('business_questions',[])]
            self.assertEqual([q['periods'] for q in questions],[['2029-12-31']])

    def test_change_amount_and_rate_need_one_common_scope(self):
        from bondbuddy_file_authoring.direct_obligations import prepare
        text='2030年6月末，短期借款较上年末减少5万元，降幅10%。'
        parent=[['项目','2029年末','2030年6月末','2030年9月末'],['短期借款',100,90,120]]
        self.run_case(text,other=[('母公司资产负债表',parent)])
        for records in [self.data['source_reporting_periods'],self.data['target']['details']['target_reporting_periods']]:
            records.extend([dict(r,scope='parent') for r in records])
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        paths=prepare(self.root)
        items=json.loads((self.root/paths['ledger']).read_bytes())['obligations']
        self.assertFalse(any(b.get('comparison') for i in items for b in i.get('fact_bindings',[])))
        self.assertTrue(any(i.get('unbound_fields',{}).get('短期借款') for i in items))

    def test_change_verbs_with_percentages_include_the_signed_relative_rate(self):
        falling='2030年6月末，合并短期借款较上年末'
        for wording in ('减少5万元，下降20%', '下降20%', '减少了20%', '降低20%', '降幅为20%'):
            with self.subTest(wording=wording):
                out=self.run_case(falling+wording+'。')
                self.assertIn('较上年末增幅为20%',out)
                self.assertTrue(self.write_and_verify()['ok'])
        growing=[['项目','2029年末','2030年6月末','2030年9月末'],['短期借款',25,30,20]]
        for wording in ('增加5万元，上升20%', '增长20%', '增加了20%', '上升20%'):
            with self.subTest(wording=wording):
                out=self.run_case(falling+wording+'。',growing)
                self.assertIn('较上年末降幅为20%',out)
                self.assertTrue(self.write_and_verify()['ok'])
        for level in ('下降20个百分点','下降为20%','下降至20%'):
            self.assertNotIn('较上年末增幅为',self.run_case(falling+level+'。'))

    def test_unreconciled_history_keeps_its_own_dates_and_measure(self):
        periods=(['2028-12-31','2029-12-31','2030-06-30'],['2028-12-31','2029-12-31','2030-09-30'])
        rows=[['项目','2028年末','2029年末','2030年6月末','2030年9月末'],['短期借款',20,25,20,30]]
        old='2029年末，发行人合并短期借款较上年末增加5万元，增幅99%。'
        another='2029年末，发行人合并短期借款较上年末增加77万元。'
        current='2030年6月末，合并短期借款较上年末减少5万元，降幅20%。'
        out=self.run_case(old+another+current,rows,periods=periods)
        self.assertIn('较上年末增幅为20%',out)
        reviews=[q for i in self.items for q in i.get('business_questions',[])]
        self.assertEqual(len(reviews),2)
        self.assertEqual({q['comparison']['unit'] for q in reviews},{'%','万元'})
        for q in reviews:
            self.assertEqual(q['periods'],['2029-12-31'])
            self.assertEqual(q['comparison']['base_period'],'2028-12-31')
            self.assertIn(q['comparison']['printed'],q['disclosure'])
            self.assertIn('2028-12-31',q['disclosure'])
            self.assertNotIn('2030-09-30',q['disclosure'])
            self.assertTrue(any('xlsx/' in r for r in q['evidence']))
        limits=json.loads((self.root/self.paths['ledger']).read_bytes())['source_issues']
        self.assertEqual([x['required_periods'] for x in limits if x.get('label')=='短期借款'],
                         [['2029-12-31'],['2029-12-31']])
        preserved=[p for i in self.items for p in i.get('excluded_fields',{}).values() if isinstance(p,dict)]
        self.assertEqual([c['unit'] for p in preserved for c in p['claims']],['万元'])
        from test_direct_narrative_review import NarrativeReview
        group,=(g for g in self.groups if g.get('business_questions'))
        checked=NarrativeReview.render(self,group)
        self.assertTrue(checked['ok'],checked)
        self.assertFalse(NarrativeReview.render(self,group,notice=group['suggested_retain'].replace('2029-12-31','2030-09-30'))['ok'])
