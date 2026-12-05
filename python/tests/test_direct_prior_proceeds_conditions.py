import unittest

from docx import Document

from bondbuddy_file_authoring.direct_obligations import verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
import test_direct_prior_proceeds as fixture


class PriorProceedsConditions(unittest.TestCase):
    def render(self,entries,independent=()):
        helper=fixture.PriorProceeds()
        self.addCleanup(helper.doCleanups)
        history=fixture.original(fixture.OLD,'2034年2月1日')
        root,items,ops=helper.job([history],entries=entries,independent=independent)
        original,marked,clean=(root/name for name in ('draft.docx','marked.docx','clean.docx'))
        apply_protected_edits(original,marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(original,marked,clean,'QA',ops)['status'],'passed')
        result=verify(root,clean)
        self.assertTrue(result['ok'],result['issues'])
        item=items[history]
        text=item['expected']
        self.assertIn(text,[p.text for p in Document(clean).paragraphs])
        pending=[p.get('disclosure') for p in result['pending'] if p['id']==item['id']]
        self.assertEqual(pending,[text] if item['disclosed_gap'] else [])
        return item

    def test_instruction_and_condition_do_not_confirm_use_or_zero_balance(self):
        prefix=f'截至2035年9月30日，{fixture.ISSUER}的“{fixture.OLD}”募集资金'
        fields='累计实际使用金额为100万元，实际用于偿还银行借款，专户未用余额为0元，用途未变更'
        for body in ('若按尚未划款的指令入账，'+fields,
                     '如将已审批待执行的指令入账，'+fields,
                     '按未执行的付款指令测算，'+fields,
                     fields+'，以上列示均以银行实际完成划转为前提',
                     fields+'。上述列示以款项实际到账为前提'):
            with self.subTest(body=body):
                item=self.render([prefix+body+'。'])
                self.assertTrue(item['disclosed_gap'],item['expected'])
                for phrase in ('实际使用进度','实际用途','专户未用余额','用途变更程序','待核实'):
                    self.assertIn(phrase,item['expected'])
                for phrase in ('100万元','实际用于偿还银行借款','余额为0元','用途未变更'):
                    self.assertNotIn(phrase,item['expected'])
                self.assertIn('附条件',item['expected'])
        actual=self.render([prefix+fields+'。'])
        self.assertFalse(actual['disclosed_gap'])
        self.assertIn('专户未用余额为0元',actual['expected'])

    def test_independent_paid_record_remains_authoritative(self):
        prefix=f'截至2035年9月30日，{fixture.ISSUER}的“{fixture.OLD}”募集资金'
        conditional=prefix+'若按尚未划款的指令入账，累计实际使用金额为100万元，实际用于偿还银行借款，专户未用余额为0元，用途未变更。'
        actual=prefix+'累计实际使用金额为65万元，实际用于购买生产设备，专户未用余额为35万元，用途未变更。'
        item=self.render([conditional],[actual])
        self.assertFalse(item['disclosed_gap'],item['expected'])
        for phrase in ('65万元','实际用于购买生产设备','35万元','用途未变更'):
            self.assertIn(phrase,item['expected'])
        self.assertNotIn('100万元',item['expected'])

    def test_published_amount_preceding_a_separate_conditional_sentence_is_retained(self):
        prefix=f'截至2035年9月30日，{fixture.ISSUER}的“{fixture.OLD}”募集资金'
        item=self.render([prefix+'累计实际使用金额为65万元。若后续划转获批，实际用于偿还银行借款，专户未用余额为0元。'])
        self.assertTrue(item['disclosed_gap'])
        self.assertIn('65万元',item['expected'])
        self.assertNotIn('余额为0元',item['expected'])
        self.assertNotIn('实际用于偿还银行借款',item['expected'])
