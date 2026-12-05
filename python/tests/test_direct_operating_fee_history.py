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
            rule=RULE, extra=(), first_section='一、与发行人相关的重大事项', later=None, renames=(), first_risk=RISK):
        from test_direct_income_schedules import IncomeSchedules
        setup = IncomeSchedules()
        setup.setUp()
        self.addCleanup(setup.doCleanups)
        setup.build()
        root = setup.root
        path = root/'base.docx'
        base = Document(path)
        base.add_paragraph(first_section)
        base.add_paragraph('3、' + PAYMENT + '。' + REVENUE + first_risk)
        base.add_paragraph('第一节 风险提示及说明')
        base.add_paragraph('二、发行人的相关风险')
        base.add_paragraph('1、资金占用费收入回款风险')
        base.add_paragraph(PAYMENT + '资金占用费。' + second + RISK)
        base.add_paragraph('第四节 发行人基本情况')
        base.add_paragraph('（一）发行人主营业务情况')
        base.add_paragraph('1）' + FEE)
        for line in (terms, policy, calculation, *extra):
            base.add_paragraph(line)
        if renames:
            for p in base.paragraphs:
                body = p.text
                for before, after in renames:
                    body = body.replace(before,after)
                if body != p.text:
                    p.text = body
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

    def test_only_effective_mandates_authorize_writing(self):
        prohibition = '本项目严禁执行下述操作：' + RULE
        retired = '风险和重大事项依据更新后的事实回写这一旧版要求已废止。'
        example = '反例：' + RULE
        for rule in (prohibition,retired,example,RULE + '\n' + prohibition,prohibition + '\n' + RULE,
                     RULE.rstrip('。') + '；' + prohibition, RULE + '\n本项目不得回写风险和重大事项。'):
            with self.subTest(rule=rule):
                self.assertEqual(self.job(rule=rule)[1],[])
        self.assertEqual(len(self.job(rule=RULE + '\n' + example)[1]),2)

    def test_signed_single_year_change_cannot_validate_two_unchanged_annual_rates(self):
        names = ((FEE,'工程项目资金占用费'), (PARTY,'虚岚市财政局'), ('2029年','2027年'), ('2030年','2028年'))
        change = '虚岚市财政局与发行人已签署补充协议，2028年度工程项目资金占用费的计费比例由6.00%调整为5.00%。'
        self.assertEqual(self.job(later=change,renames=names)[1],[])
        self.assertEqual(self.job(extra=(change,),renames=names)[1],[])
        for later in (change + '本补充协议已由双方盖章。', '虚岚市财政局与发行人2028年度工程项目资金占用费的历史计费比例已撤回。'):
            with self.subTest(later=later):
                self.assertEqual(self.job(later=later,renames=names)[1],[])
        self.assertEqual(len(self.job(later=change + '本补充协议尚未生效。',renames=names)[1]),2)
        for before, after in (('2028年度','2032年度'),('虚岚市财政局','南岭市财政局'),
                              ('与发行人','与其他公司'),('工程项目资金占用费','工程项目管理费'),
                              ('已签署','拟签署'),('已签署','尚未签署'),('与发行人已签署','如与发行人签署'),
                              ('调整为','未调整为'),('5.00%','6.00%')):
            with self.subTest(change=(before,after)):
                self.assertEqual(len(self.job(later=change.replace(before,after),renames=names)[1]),2)

    def test_receipt_reclassification_and_withdrawals_follow_the_same_fee_and_parties(self):
        names = ((FEE,'工程项目资金占用费'), (PARTY,'虚岚市财政局'), ('2029年','2027年'), ('2030年','2028年'),
                 ('12.00万元','6.00万元'),('18.00万元','12.00万元'),('200.00万元','100万元'),('300.00万元','200万元'))
        cash = '虚岚市财政局与发行人核对确认，2027年度和2028年度工程项目资金占用费6.00万元和12.00万元均为当年实际收款，其他业务收入分别为8.00万元和15.00万元。'
        self.assertEqual(self.job(later=cash,renames=names)[1],[])
        self.assertEqual(self.job(extra=(cash,),renames=names)[1],[])
        self.assertEqual(self.job(later=cash + '双方已对账。',renames=names)[1],[])
        for kwargs in (
                {'later':'虚岚市财政局已撤回虚构云塔客运有限公司2028年度工程项目资金占用费的历史计费比例。'},
                {'later':'发行人另向虚岚市财政局支付2028年度工程项目资金占用费，其计费比例已撤回。'},
                {'extra':('发行人已撤回与虚构云塔客运有限公司无关本项费用的仓库租赁仲裁申请。',)},
                {'later':cash.replace('8.00万元和15.00万元','6.00万元和12.00万元')}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(len(self.job(renames=names,**kwargs)[1]),2)

    def test_income_wording_names_the_earned_amounts_and_owns_its_risk(self):
        cash = '上述两年，发行人实际收到政府建设项目资金占用费分别为4.00万元和9.00万元。'
        _, items, _ = self.job(first_risk=cash + RISK)
        self.assertEqual(len(items),2)
        for value in ('12.00万元','18.00万元'):
            self.assertIn(value,items[0]['expected'])
        other = '发行人已在当年收讫全部款项。虚构云塔客运有限公司目前存在资金占用费回款风险。'
        self.assertEqual(len(self.job(first_risk=other)[1]),1)

    def test_signed_historical_rate_is_bounded_by_report_and_effective_dates(self):
        from types import SimpleNamespace
        from decimal import Decimal
        from bondbuddy_file_authoring.direct_operating_fee_history import conflicts
        issuer = '虚构河川实业有限公司'
        party = '虚岚市财政局'
        name = '工程项目资金占用费'
        key = (party,name,'2027','2028',Decimal('60000'),Decimal('120000'))
        change = '虚岚市财政局与发行人已签署补充协议，2028年度工程项目资金占用费的计费比例由6.00%调整为5.00%。'
        for owner, stamp, qualification, expected in (
                (issuer,'2029年6月30日','',True),(issuer,'2029年9月30日','',True),
                (issuer,'2029年12月31日','',False),(issuer,'2027年12月31日','',False),
                ('虚构云塔客运有限公司','2029年9月30日','',False),
                (issuer,'2029年6月30日','本补充协议自2029年6月1日起生效。',True),
                (issuer,'2029年6月30日','本补充协议自2030年1月1日起生效。',False)):
            with self.subTest(owner=owner,stamp=stamp,qualification=qualification):
                lines = [owner,stamp,'财务报表附注','一、基本情况',change + qualification]
                blocks = [dict(index=i,text=s) for i,s in enumerate(lines)]
                sources = SimpleNamespace(issuer=issuer,notes=[('n.docx',blocks)])
                self.assertEqual(bool(conflicts(sources,key,'6.00','2029-09-30',[])),expected)
