"""Reproduce the difference between updating a dated assertion and appending a new fact."""
import json
import unittest

from docx import Document

import test_direct_narrative_aggregate as fixtures
from bondbuddy_file_authoring.direct_obligations import FinalLocations, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from bondbuddy_file_authoring.direct_protection_plan import _field_binding


class PointDisclosures(unittest.TestCase):
    issuer = fixtures.AggregateNarrative.issuer
    job = fixtures.AggregateNarrative.job
    summed = fixtures.AggregateNarrative.summed

    def test_individual_dated_component_shares_change_in_place_and_only_the_proved_summary_retires(self):
        fixed='发行人承诺按原合同偿付。'
        intro='发行人流动资产主要为货币资金、应收账款和其他应收款。'
        dated='截至2037年3月末，上述三项资产占期末流动资产的比例分别为10.00%、15.00%和20.00%。'
        text=intro+dated+fixed
        self.job(text)
        loc=self.location
        expected=intro+dated.replace('3月末','8月末').replace('10.00%、15.00%和20.00%','16.00%、20.00%和10.00%')+fixed
        edits=[o for o in self.plan['operations'] if o['location']==loc]
        self.assertEqual([o['new'] for o in edits if o['kind']=='replace'],[expected])
        self.assertFalse(any('16.00%' in o['new'] for o in edits if o['kind']=='insert_after'))
        proof,=[o for o in self.items if o.get('point_disclosure')]
        for cell in ('B4','B5','B6','B7'):
            self.assertTrue(any(ref.endswith('/'+cell) for ref in proof['evidence']))
        from bondbuddy_file_authoring.direct_protection import verify_protected_edits
        origin,tracked,clean=(self.root/n for n in ('source.docx','tracked.docx','clean.docx'))
        apply_protected_edits(origin,tracked,clean,'QA',self.plan['operations'])
        self.assertEqual(verify_protected_edits(origin,tracked,clean,'QA',self.plan['operations'])['status'],'passed')
        self.assertIn(expected,[p.text for p in Document(clean).paragraphs])
        self.assertTrue(verify(self.root,clean)['ok'])

    def test_in_place_balance_retires_only_the_same_supplement(self):
        cash='截至2037年3月末，发行人货币资金余额为2.00万元。'
        other='截至2037年3月末，发行人合并存货为1万元。'
        self.job(cash+other,cash='40000.12')
        ops=[o for o in self.plan['operations'] if o['location']==self.location]
        self.assertIn('4.00万元',next(o['new'] for o in ops if o['kind']=='replace'))
        additions=''.join(o['new'] for o in ops if o['kind']=='insert_after')
        self.assertNotIn('货币资金',additions)
        self.assertIn('存货',additions)
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan['operations'])
        self.assertFalse(any(i.get('location')==self.location for i in verify(self.root,'clean.docx')['issues']))

    def test_scenario_and_contract_shares_stay_at_their_printed_dated_values(self):
        body=fixtures.AggregateNarrative.listed.replace('，截至','。截至')
        forecast='下列数据均为预计数。'
        assumption='下列各项仅在项目获批的假设下适用。'
        quoted='本期有效合同原文如下：“第一条。'+body+'”第二条。'
        negated='前述数据不代表发行人实际合并财务报表。'
        actual='上述情景举例结束，发行人实际合并资产负债表列示。'
        new=body.replace('3月末','8月末').replace('10.00%、15.00%和20.00%','16.00%、20.00%和10.00%')
        for before,after in [(forecast+body,forecast+body),(assumption+body,assumption+body),
                             (quoted,quoted),(forecast+negated+body,forecast+negated+body),
                             (forecast+body+actual+body,forecast+body+actual+new),
                             (quoted+body,quoted+new)]:
            with self.subTest(before=before):
                self.job(before)
                ops=[o for o in self.plan['operations'] if o['location']==self.location]
                self.assertEqual([o['new'] for o in ops if o['kind']=='replace'],[after] if before!=after else [])
                self.assertFalse(any('16.00%' in o['new'] for o in ops if o['kind']=='insert_after'))
                origin,tracked,clean=(self.root/n for n in ('source.docx','tracked.docx','clean.docx'))
                apply_protected_edits(origin,tracked,clean,'QA',self.plan['operations'])
                self.assertIn(after,[p.text for p in Document(clean).paragraphs])
                self.assertTrue(verify(self.root,clean)['ok'])

    def test_scope_and_explicit_return_to_actuals_cross_word_paragraphs(self):
        body=fixtures.AggregateNarrative.listed.replace('，截至','。截至')
        new=body.replace('3月末','8月末').replace('10.00%、15.00%和20.00%','16.00%、20.00%和10.00%')
        opened='本期有效合同原文如下：“第一条。'
        closed='”以上为合同原文。'
        forecast='下列各项仅在项目获批的假设下适用。'
        actual='上述情景举例结束，发行人实际合并资产负债表列示。'
        for prefix,suffix,expected in [([opened],[closed],body),([opened,closed],[],new),
                ([forecast],[],body),(['经项目组说明，'+forecast],[],body),
                (['经项目组说明，以下数据均为预计数。'],[],body),([forecast,actual],[],new),
                ([forecast,'“发行人实际合并财务报表列示”引自预算示例。'],[],body),
                ([forecast,'以上并非发行人实际合并资产负债表列示。'],[],body)]:
            with self.subTest(prefix=prefix):
                self.job(body,prefix=prefix,suffix=suffix)
                ops=[o for o in self.plan['operations'] if o['location']==self.location]
                self.assertEqual([o['new'] for o in ops if o['kind']=='replace'],[new] if expected==new else [])
                self.assertFalse(any('16.00%' in o['new'] for o in ops if o['kind']=='insert_after'))
                origin,tracked,clean=(self.root/n for n in ('source.docx','tracked.docx','clean.docx'))
                apply_protected_edits(origin,tracked,clean,'QA',self.plan['operations'])
                self.assertIn(expected,[p.text for p in Document(clean).paragraphs])
                self.assertTrue(verify(self.root,clean)['ok'])

    def test_isolated_unclosed_quote_cannot_cover_an_independent_statement_section(self):
        body=fixtures.AggregateNarrative.listed.replace('，截至','。截至')
        new=body.replace('3月末','8月末').replace('10.00%、15.00%和20.00%','16.00%、20.00%和10.00%')
        heading=(1,'财务状况与会计分析')
        orphan='历史资料提及“专项事项，其余情况另行说明。'
        legal='本期合同条款原文如下：“第一条。'
        for prefix,suffix,expected in [([orphan,'其他事项见“清单”。',heading],[],new),
                ([legal,heading],['”以上为合同条款。'],body),
                ([legal,heading],[],new)]:
            with self.subTest(prefix=prefix,suffix=suffix):
                self.job(body,prefix=prefix,suffix=suffix)
                writes=[o for o in self.plan['operations'] if o['location']==self.location]
                self.assertEqual([o['new'] for o in writes if o['kind']=='replace'],[new] if expected==new else [])
                self.assertFalse(any('16.00%' in o['new'] for o in writes if o['kind']=='insert_after'))
                origin,tracked,clean=(self.root/n for n in ('source.docx','tracked.docx','clean.docx'))
                apply_protected_edits(origin,tracked,clean,'QA',self.plan['operations'])
                self.assertIn(expected,[p.text for p in Document(clean).paragraphs])
                self.assertTrue(verify(self.root,clean)['ok'])

    def test_missing_plan_cannot_certify_an_unchanged_document(self):
        self.job(self.summed)
        path=self.root/self.paths['plan']
        path.write_text(json.dumps({**self.plan,'operations':[]}),encoding='utf-8')
        result=verify(self.root,'source.docx')
        self.assertFalse(result['ok'])
        self.assertTrue(any(i.get('location')==self.location for i in result['issues']))

    def test_exact_unit_precision_ratio_and_protected_sibling_survive(self):
        fixed = '发行人承诺本期债券存续期间不新增资金拆借。'
        history = '2035年末应收款回收情况仍待核实。'
        paragraph = self.summed.replace('4.00万元','4.00 万元')+history+fixed
        self.job(paragraph)
        loc = self.location
        replacements = [o for o in self.plan['operations'] if o['kind']=='replace' and o['location']==loc]
        self.assertEqual(len(replacements),1)
        new = paragraph.replace('3月末','8月末').replace('3.00万','5.00万').replace('4.00 万','2.50 万').replace('35.00%','30.00%')
        self.assertEqual(replacements[0]['new'],new)
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan['operations'])
        self.assertEqual(FinalLocations(self.root/'clean.docx',self.plan['operations']).read(loc),new)
        self.assertFalse(any(i.get('location')==loc for i in verify(self.root,'clean.docx')['issues']))
        # A colluding plan/ledger/result must not authorize one unrelated character change.
        bad=new.replace(fixed,'发行人不承担还款责任。')
        doc=Document(self.root/'clean.docx')
        next(p for p in doc.paragraphs if p.text==new).text=bad
        doc.save(self.root/'bad.docx')
        replacements[0]['new']=bad
        for item in self.ledger['obligations']:
            if item['id']==replacements[0]['obligation_id']:
                item['expected']=bad
        for key,data in [('ledger',self.ledger),('plan',self.plan)]:
            (self.root/self.paths[key]).write_text(json.dumps(data),encoding='utf-8')
        self.assertFalse(verify(self.root,'bad.docx')['ok'])

    def test_unreconciled_ratio_and_narrow_or_conditional_amounts_keep_original(self):
        for phrase in [self.summed.replace('35.00%','89.00%'),self.summed.replace('发行人应收','若发行人应收'),
                       '截至2037年3月末，发行人受限货币资金余额为2万元。',
                       '截至2037年3月末，发行人货币资金余额为2万元，其中24%已受限。']:
            with self.subTest(phrase=phrase):
                self.job(phrase)
                self.assertFalse(any(o['kind']=='replace' and o['location']==self.location for o in self.plan['operations']))

    def test_singular_requires_account_subject_period_and_prior_cell(self):
        good='截至2037年3月末，发行人货币资金余额为2.00 万元。'
        self.job(good+'若债务人延期付款，应按原约定处理。')
        projected=[o['new'] for o in self.plan['operations'] if o['kind']=='replace' and o['location']==self.location]
        self.assertEqual(projected,[good.replace('3月末','8月末').replace('2.00','4.00')+'若债务人延期付款，应按原约定处理。'])
        for paragraph,title in [(good.replace('2.00','2.01'),None),(good,'合成泊川有限公司'),(good.replace('发行人','担保人'),None)]:
            self.job(paragraph,title=title)
            self.assertFalse(any(o['kind']=='replace' and o['location']==self.location for o in self.plan['operations']))

    def test_old_period_qualification_cannot_redate_a_legal_obligation_or_change_prose(self):
        prefix='截至2037年3月末，发行人货币资金余额为2万元。'
        q='按截至2037年3月末的原披露，'
        for tail,bad in [('其中1万元质押。',q+'其中1万元解除质押。'),
                         ('其中1万元质押。',q.replace('3月','1月')+'其中1万元质押。'),
                         ('其中1万元依法不得质押。',q+'其中1万元依法不得质押。'),
                         ('发行人承诺保障偿债。',q+'发行人承诺保障偿债。')]:
            old=prefix+tail
            new=prefix.replace('3月','8月').replace('2万元','4万元')+bad
            node=Document().add_paragraph(old)._p
            op=dict(host_authorized=True,field_binding=dict(kind='historical_point_qualifiers',old=old,new=new))
            with self.subTest(tail=tail,bad=bad), self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                _field_binding(op,old,new,node)

    def test_following_review_stays_dated_and_contract_stays_exact(self):
        original='截至2037年3月末，发行人货币资金余额为2万元。'
        dependent='其中1万元质押。'
        fixed='发行人承诺按时偿还本息。'
        self.job(original+dependent+fixed)
        operation,=[o for o in self.plan['operations'] if o['kind']=='replace' and o['location']==self.location]
        self.assertEqual(operation['new'],original.replace('3月','8月').replace('2万元','4万元')+
                         '按截至2037年3月末的原披露，'+dependent+fixed)
        apply_protected_edits(self.root/'source.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan['operations'])
        self.assertFalse(any(i.get('location')==self.location for i in verify(self.root,'clean.docx')['issues']))
