import hashlib
import json
import unittest

from docx import Document

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection


RULE = '风险和重大事项依据更新后的事实回写，校验金额、单位、期间、机构、条款、引用和目录的一致性。'
FEE = '政府建设项目资金占用费'
YEARS = '2029年度和2030年度'
REVENUE = YEARS + '，发行人分别实现' + FEE + '12.00万元和18.00万元。'
PARTY = '北湾市财政局'
PAYMENT = '报告期内，' + PARTY + '对于占用的发行人部分资金每年按照一定的比例支付'
RISK = '如若未来资金占用费回款不及时，可能对发行人产生不利影响。发行人存在资金占用费回款风险。'
TERMS = PAYMENT.replace('一定', '6.00%') + '资金占用费。' + REVENUE
POLICY = FEE + '在符合收入确认条件时确认“其他业务收入”，同时在会计处理时增加“应收账款”，待收入到账时，借记“货币资金”，贷记“应收账款”。'
CALC = ('2029年和2030年，发行人' + FEE + '涉及项目金额分别为200.00万元和300.00万元，'
        '按6%计，实现' + FEE + '收入分别为12.00万元和18.00万元。')


class OperatingFeeHistory(unittest.TestCase):
    def job(self, *, terms=TERMS, calculation=CALC, policy=POLICY, second=REVENUE,
            rule=RULE, extra=(), first_section='一、与发行人相关的重大事项', later=None):
        from test_direct_income_schedules import IncomeSchedules
        setup = IncomeSchedules()
        setup.setUp()
        self.addCleanup(setup.doCleanups)
        setup.build()
        root = setup.root
        path = root/'base.docx'
        base = Document(path)
        base.add_paragraph(first_section)
        base.add_paragraph('3、' + PAYMENT + '。' + REVENUE + RISK)
        base.add_paragraph('第一节 风险提示及说明')
        base.add_paragraph('二、发行人的相关风险')
        base.add_paragraph('1、资金占用费收入回款风险')
        base.add_paragraph(PAYMENT + '资金占用费。' + second + RISK)
        base.add_paragraph('第四节 发行人基本情况')
        base.add_paragraph('（一）发行人主营业务情况')
        base.add_paragraph('1）' + FEE)
        for line in (terms, policy, calculation, *extra):
            base.add_paragraph(line)
        base.save(path)
        if later:
            path = root/'note.docx'
            note = Document(path)
            note.add_paragraph(later)
            note.save(path)
        data = json.loads((root/'input.json').read_bytes())
        data['target']['market'] = 'sse'
        (root/'rule.md').write_text(rule, encoding='utf-8')
        digest = lambda p: hashlib.sha256((root/p).read_bytes()).hexdigest()
        data['knowledge'] = [dict(path='knowledge/sse-private.md',local_path='rule.md',sha256=digest('rule.md'))]
        data['baseline_sha256'] = digest('base.docx')
        for m in data['materials']:
            m['sha256'] = digest(m['path'])
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        result = ob.prepare(root)
        items = json.loads((root/result['ledger']).read_bytes())['obligations']
        ops = json.loads((root/result['plan']).read_bytes())['operations']
        return root, [item for item in items if item['kind'] == 'operating_fee_history'], ops

    def test_both_risk_sites_state_the_historical_basis_and_keep_receipts_separate(self):
        root, items, ops = self.job()
        self.assertEqual(len(items), 2)
        self.assertEqual(len({item['location'] for item in items}), 2)
        for item in items:
            for term in ('2029年度', '2030年度', '6.00%', '确认', '其他业务收入', '实际回款'):
                self.assertIn(term,item['expected'])
            self.assertNotIn('2031',item['expected'])
            self.assertNotIn('已收到',item['expected'])
            self.assertGreaterEqual(sum(ref.startswith('base.docx#docx/p/') for ref in item['evidence']),4)
        direct_protection.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])

    def test_wrong_counterparty_period_amount_basis_or_status_cannot_supply_history(self):
        for kwargs in (
                {'terms': TERMS.replace(PARTY,'南湾市财政局')},
                {'terms': TERMS.replace('2030年度','2031年度')},
                {'calculation': CALC.replace('200.00万元','230.00万元')},
                {'policy': POLICY.replace('其他业务收入','营业外收入')},
                {'extra': ['上述资金占用费计费口径已经撤回。']},
                {'later': TERMS.replace('6.00%', '2.75%')},
                {'later': f'{PARTY}对发行人2029年度{FEE}的历史计费比例已撤回。'},
                {'rule':'风险和重大事项的回写规则不适用于本项目。'}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.job(**kwargs)[1],[])

    def test_each_local_anchor_must_independently_match(self):
        self.assertEqual(len(self.job(second=REVENUE.replace('18.00万元','19.00万元'))[1]),1)
        self.assertEqual(len(self.job(first_section='一、与担保人相关的重大事项')[1]),1)
        self.assertEqual(len(self.job(later=TERMS.replace('2029年度和2030年度','2032年度和2033年度').replace('6.00%','4.25%'))[1]),2)
