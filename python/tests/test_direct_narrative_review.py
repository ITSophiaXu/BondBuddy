"""A working disclosure must distinguish a qualified query from a confirmed amount."""
import json
import unittest
from zipfile import ZipFile

from docx import Document

from bondbuddy_file_authoring.direct_obligations import verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
from bondbuddy_file_authoring.word_patch import q,xml
import test_direct_narrative_closure as fixtures


class NarrativeReview(unittest.TestCase):
    setUp = fixtures.NarrativeClosure.setUp
    material = fixtures.NarrativeClosure.material
    job = fixtures.NarrativeClosure.job
    issuer = fixtures.NarrativeClosure.issuer
    statement = staticmethod(fixtures.NarrativeClosure.statement)
    series_job = fixtures.NarrativeClosure.series_job
    write_and_verify = fixtures.NarrativeClosure.write_and_verify

    def test_company_heading_cannot_borrow_issuer_balances(self):
        comparison='截至2030年6月末，合并短期借款较上年末减少5万元，降幅20%。'
        rows=[['项目','2029年末','2030年6月末','2030年9月末'],['短期借款',25,20,30]]
        for intervening in ([], ['该公司主要业务如下。','以下为本公司经营概况。']):
            with self.subTest(intervening=intervening):
                self.job(['二、蓝天投资有限公司',*intervening,comparison],[('合并资产负债表',rows)])
                self.assertFalse(any(item.get('fact_bindings') for item in self.items))
                questions=[q for g in self.groups for q in g.get('business_questions',[])]
                self.assertTrue(any('蓝天投资有限公司' in q['subject'] for q in questions))
                self.assertFalse(any('增加5万元' in op['new'] for op in self.ops))

    def test_named_issuer_in_sentence_and_new_peer_heading_reset_company_context(self):
        rows=[['项目','2029年末','2030年6月末','2030年9月末'],['短期借款',25,20,30]]
        self.job(['二、蓝天投资有限公司','2030年6月末，发行人合并短期借款较上年末减少5万元，降幅10%。',
                  '三、发行人财务状况','截至2030年6月末，合并短期借款较上年末减少5万元，降幅20%。'],
                 [('合并资产负债表',rows)])
        questions=[q for g in self.groups for q in g.get('business_questions',[])]
        self.assertTrue(questions)
        self.assertTrue(all(q['subject']==self.issuer for q in questions))
        self.assertTrue(any('短期借款较上年末增幅为20%' in op['new'] for op in self.ops))

    def mixed(self,other_anchor=False):
        self.old = ('截至2030年6月末，合并短期借款为7万元，已质押债券为2万元，'
                    '占流动资产比例为4%。债权人有权提前要求偿付。')
        paragraphs=[self.old]
        if other_anchor:
            paragraphs.append('截至2030年6月末，合并长期借款余额为17万元。')
        self.job(paragraphs, [self.statement([['短期借款',7,11], ['流动资产合计',70,50],['长期借款',17,23]])])
        group, = (g for g in self.groups if g.get('unbound_fields'))
        self.assertIn('retain', group['allowed_actions'])
        return group

    def test_judgment_receives_the_dated_value_behind_a_canonical_denominator_reference(self):
        group=self.mixed()
        question,=group['business_questions']
        refs=set(question['evidence'])
        witnessed=[f for f in group['facts'] if f['key']=='流动资产合计' and f['source'] in refs]
        self.assertEqual([(f['period'],f['scope'],f['unit'],f['value']) for f in witnessed],
                         [('2030-09-30','consolidated','万元','50')])

    def test_staff_question_stays_in_delivery_and_supported_facts_and_legal_clause_reach_both_words(self):
        baseline=('截至2030年6月末，合并短期借款为7万元，已质押债券为2万元，'
                  '占流动资产比例为4%。债权人有权提前要求偿付。')
        self.job([baseline],[self.statement([['短期借款',7,11],['流动资产合计',70,50]])])
        group,=(g for g in self.groups if g.get('business_questions'))
        self.assertEqual(group['allowed_actions'],['retain','unresolved'])
        choice=dict(obligation_id=group['id'],action='retain',reason=group['suggested_retain'],evidence=group['evidence'])
        (self.root/'decisions.json').write_text(json.dumps({'decisions':[choice]}),encoding='utf-8')
        base,tracked,clean=(self.root/n for n in ('baseline.docx','marked.docx','clean.docx'))
        apply_protected_edits(base,tracked,clean,'QA',self.ops)
        self.assertEqual(verify_protected_edits(base,tracked,clean,'QA',self.ops)['status'],'passed')
        report=verify(self.root,clean,'decisions.json')
        self.assertTrue(report['ok'],report['issues'])
        question,=(r for r in report['pending'] if r['action']=='business_confirmation')
        self.assertEqual(question['location'],group['location'])
        for marker in ('2030-06-30','2030-09-30','已质押债券','流动资产'):
            self.assertIn(marker,question['disclosure'])
        for path in (tracked,clean):
            with ZipFile(path) as archive:
                body=xml(archive.read('word/document.xml')).find(q('body'))
                visible=[''.join(t.text or '' for t in p.iter(q('t'))) for p in body.findall(q('p'))]
            self.assertIn(baseline,visible)
            self.assertTrue(any('短期借款为11万元' in p for p in visible))
            self.assertFalse(any('待人工确认' in p for p in visible))

    def test_staff_question_uses_its_own_clause_and_preserves_a_flow_period(self):
        baseline=('截至2029年6月末，合并短期借款为7万元，已质押债券为2万元，占流动资产比例为4%。'
                  '截至2030年6月末，合并长期借款为17万元。债权人有权提前要求偿付。')
        period_axes=(['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30'])
        rows=[['项目','2029年6月末','2029年9月末','2030年6月末','2030年9月末'],
              ['短期借款',7,11,8,12],['流动资产合计',70,50,80,60],['长期借款',15,21,17,23]]
        self.job([baseline],[('合并资产负债表',rows)],periods=period_axes)
        group,=(g for g in self.groups if g.get('business_questions'))
        checked=self.render(group)
        question,=(r for r in checked['pending'] if r['label']=='流动资产' and r['action']=='business_confirmation')
        self.assertEqual(question['periods'],['2029-09-30'])
        self.assertIn('2029-06-30',question['disclosure'])
        self.assertNotIn('2030',question['disclosure'])
        self.assertIn(baseline,[p.text for p in Document(self.root/'result.docx').paragraphs])
        for marker in ('短期借款为11万元','长期借款为23万元'):
            self.assertTrue(any(marker in op['new'] for op in self.ops),marker)
        flow='2030年1-6月，合并营业收入为7万元。'
        self.job(['二、蓝天投资有限公司',flow],[('合并利润表',[['项目','2030年1-6月','2030年1-9月'],['营业收入',7,12]])])
        group,=(g for g in self.groups if g.get('business_questions'))
        checked=self.render(group)
        q,=(r for r in checked['pending'] if r['action']=='business_confirmation')
        self.assertIn('2030年1-6月',q['disclosure'])
        self.assertIn('2030年1-9月',q['disclosure'])
        self.assertNotIn('期末',q['disclosure'])

    def test_denominator_in_a_separate_verified_amount_does_not_change_the_question_period(self):
        axes=(['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30'])
        for later in ('流动资产合计','非流动资产合计'):
            with self.subTest(later=later):
                para=('截至2029年6月末，合并短期借款为7万元，已质押债券为2万元，占流动资产比例为4%。'
                      f'截至2030年6月末，合并{later}为20万元。')
                rows=[['项目','2029年6月末','2029年9月末','2030年6月末','2030年9月末'],
                      ['短期借款',7,11,8,12],['流动资产合计',70,50,20,21]]
                if later!='流动资产合计':
                    rows.append([later,15,17,20,21])
                self.job([para],[('合并资产负债表',rows)],periods=axes)
                group,=(g for g in self.groups if g.get('business_questions'))
                report=self.render(group)
                self.assertTrue(report['ok'],report['issues'])
                question,=(r for r in report['pending'] if r['action']=='business_confirmation')
                self.assertEqual(question['periods'],['2029-09-30'])
                self.assertNotIn('2030',question['disclosure'])
                self.assertTrue(any(later+'为21万元' in op['new'] for op in self.ops))

    def test_independent_reasons_for_the_same_label_survive_in_both_source_orders(self):
        share='截至2029年6月末，合并短期借款为7万元，已质押债券为2万元，占流动资产比例为4%。'
        restricted='截至2030年6月末，发行人受限流动资产为20万元。'
        axes=(['2029-06-30','2030-06-30'],['2029-09-30','2030-09-30'])
        rows=[['项目','2029年6月末','2029年9月末','2030年6月末','2030年9月末'],
              ['短期借款',7,11,8,12],['流动资产合计',70,50,80,60]]
        for text in (share+restricted,restricted+share):
            with self.subTest(first=text[:14]):
                self.job([text],[('合并资产负债表',rows)],periods=axes)
                group,=(g for g in self.groups if g.get('business_questions'))
                check=self.render(group)
                self.assertTrue(check['ok'],check['issues'])
                found={r['reason']:r for r in check['pending'] if r['action']=='business_confirmation' and r['label']=='流动资产'}
                self.assertEqual(set(found),{'ratio_or_change_not_bound','narrower_measure'})
                self.assertEqual(found['ratio_or_change_not_bound']['periods'],['2029-09-30'])
                self.assertEqual(found['narrower_measure']['periods'],['2030-09-30'])
                self.assertIn('质押债券',found['ratio_or_change_not_bound']['disclosure'])
                self.assertIn('受限流动资产',found['narrower_measure']['disclosure'])

    def render(self, group, notice=None, evidence=None):
        decision=dict(action='retain',obligation_id=group['id'],
                      reason=group['suggested_retain'] if notice is None else notice,
                      evidence=group['evidence'] if evidence is None else evidence)
        document = Document(self.root/'baseline.docx')
        original = list(document.paragraphs)
        for edit in reversed(self.ops):
            anchor = original[int(edit['location'].split('/')[-1])]
            anchor._p.addnext(document.add_paragraph(edit['new'])._p)
        document.save(self.root/'result.docx')
        (self.root/'decisions.json').write_text(json.dumps({'decisions':[decision]}),encoding='utf-8')
        return verify(self.root, 'result.docx', 'decisions.json')

    def test_scoped_judgment_preserves_history_and_updates_the_separately_proven_amount(self):
        group = self.mixed()
        self.assertIn('已质押债券',group['suggested_retain'])
        self.assertIn('流动资产',group['suggested_retain'])
        self.assertIn('2030',group['suggested_retain'])
        self.assertNotIn('22%',group['suggested_retain'])
        self.assertTrue(any('短期借款为11万元' in op['new'] for op in self.ops))
        checked = self.render(group)
        self.assertTrue(checked['ok'],checked)
        self.assertEqual(checked['documentary_gap_count'],0)
        self.assertFalse(checked['issues'])
        pending, = (r for r in checked['pending'] if r['action']=='business_confirmation')
        self.assertEqual(pending['label'],'流动资产')
        self.assertIn('已质押债券',pending['disclosure'])
        self.assertIn(self.old, [p.text for p in Document(self.root/'result.docx').paragraphs])
        self.assertFalse(self.render(group,notice='资料缺失，待核实。')['ok'])
        self.assertFalse(self.render(group,evidence=[group['evidence'][0]])['ok'])

    def test_self_consistent_forged_limitation_for_an_already_evidenced_field_is_rejected(self):
        group = self.mixed()
        def falsify(rows):
            for row in rows:
                if row['id'] == group['id']:
                    row.update(unbound_fields={'短期借款':'accounting_topic_not_bound'},
                               suggested_retain='2030年9月30日短期借款待核实。')
        for key in ('ledger','groups'):
            path = self.root/self.paths[key]
            value = json.loads(path.read_text(encoding='utf-8'))
            falsify(value['obligations' if key=='ledger' else 'groups'])
            path.write_text(json.dumps(value),encoding='utf-8')
        falsify([group])
        self.assertFalse(self.render(group)['ok'])

    def test_notice_cannot_downgrade_proven_sibling_even_with_an_edit_at_a_different_anchor(self):
        group=self.mixed(other_anchor=True)
        path=self.root/self.paths['ledger']
        ledger=json.loads(path.read_text(encoding='utf-8'))
        sibling,=(row for row in ledger['obligations']
                  if row['location']==group['location'] and row['status']=='ready')
        sibling.update(status='unchanged',expected=sibling['old'])
        self.ops=[op for op in self.ops if op['obligation_id']!=sibling['id']]
        self.assertTrue(any(op['location']!=group['location'] for op in self.ops))
        path.write_text(json.dumps(ledger),encoding='utf-8')
        (self.root/self.paths['plan']).write_text(json.dumps({'operations':self.ops}),encoding='utf-8')
        self.assertFalse(self.render(group)['ok'])

    def test_judgment_sees_proved_siblings_only_at_its_own_anchor(self):
        group=self.mixed(other_anchor=True)
        sibling,=(op for op in self.ops if op['location']==group['location'])
        context,=group['prepared_disclosures_at_anchor']
        self.assertEqual(context['obligation_id'],sibling['obligation_id'])
        self.assertEqual(context['text'],sibling['new'])
        self.assertIn('短期借款为11万元',context['text'])
        self.assertTrue(any('#xlsx/' in r for r in context['evidence']))
        self.assertNotIn('长期借款',context['text'])

    def test_series_historical_comparison_and_unsupported_current_claim_at_one_anchor(self):
        history='2029年末，发行人短期借款较2028年末增加14万元，增幅140%。'
        current='2030年6月末，发行人短期借款较上年度末减少5万元。'
        old=self.series_job(extra=history+current)
        group,=(group for group in self.groups if group.get('unbound_fields'))
        self.assertIn('短期借款',group['unbound_fields'])
        self.assertTrue(any(b.get('measure')=='share' and b['value']=='25'
                            for item in self.items for b in item.get('fact_bindings',[])))
        preserved=[p for item in self.items for p in item.get('excluded_fields',{}).values()
                   if isinstance(p,dict) and p.get('reason')=='unchanged_reporting_period_comparison']
        self.assertEqual([(p['period'],p['base_period']) for p in preserved],[('2029-12-31','2028-12-31')])
        self.assertFalse(self.write_and_verify()['ok'])
        self.assertTrue(self.render(group)['ok'])
        self.assertIn(old,[p.text for p in Document(self.root/'result.docx').paragraphs])
