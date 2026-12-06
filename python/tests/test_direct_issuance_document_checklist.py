import hashlib
import json
import unittest

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
import test_direct_narrative_closure as fixtures


TERMS='核对本期决议、挂牌条件确认意见、发行条款。'
FUNDS='私募用途按约定执行，披露内部决策权限、程序及风控。'
CREDIT='有增信核对合同、担保主体、范围、期限和履行方式。'
HISTORY=('一、本次债券核准情况','发行人本次发行公司债券，已经发行人董事会审议通过，并经发行人股东会决议同意。',
         '关于本次债券发行，证券交易所已出具挂牌转让无异议函。',
         '本期债券由担保人提供连带责任保证，担保人已出具担保函。',
         '本期债券募集资金按照股东批复的用途使用。',
         '发行人将来如申请另外发行债券，可另行申请交易所出具挂牌条件确认意见。')
BOND='合成紫云实业有限公司2030年非公开发行公司债券（第一期）'


class IssuanceDocumentChecklist(unittest.TestCase):
    setUp=fixtures.NarrativeClosure.setUp
    job=fixtures.NarrativeClosure.job
    material=fixtures.NarrativeClosure.material
    issuer=fixtures.NarrativeClosure.issuer
    statement=staticmethod(fixtures.NarrativeClosure.statement)

    def checklist(self,paragraphs=HISTORY,rules='\n'.join((TERMS,FUNDS,CREDIT)),extra=None):
        source='截至2030年6月末，合并短期借款为7万元。债权人有权提前要求偿付。'
        self.job([*paragraphs,source],[self.statement([['短期借款',7,11]])])
        (self.root/'rule.md').write_bytes(rules.encode())
        self.data['knowledge']=[dict(local_path='rule.md',sha256=hashlib.sha256(rules.encode()).hexdigest())]
        extras=extra if isinstance(extra,list) else [extra] if extra else []
        for i,(role,text) in enumerate(extras):
            doc=Document()
            doc.add_paragraph(text)
            name='attachment.docx' if i==0 else f'attachment-{i}.docx'
            doc.save(self.root/name)
            self.data['materials'].append(self.material(name,role))
        self.data['target'].update(market='sse',offering='private')
        (self.root/'input.json').write_text(json.dumps(self.data),encoding='utf-8')
        paths=prepare(self.root)
        plan=json.loads((self.root/paths['plan']).read_bytes())['operations']
        ledger=json.loads((self.root/paths['ledger']).read_bytes())['obligations']
        checks=[o for o in ledger if o['kind']=='issuance_document_check']
        tracked,clean=self.root/'revision.docx',self.root/'clean.docx'
        apply_protected_edits(self.root/'baseline.docx',tracked,clean,'QA',plan)
        self.assertEqual(verify_protected_edits(self.root/'baseline.docx',tracked,clean,'QA',plan)['status'],'passed')
        result=verify(self.root,clean)
        self.assertTrue(result['ok'],result['issues'])
        self.assertTrue(all(p in [x.text for x in Document(clean).paragraphs] for p in [*paragraphs,source]))
        self.assertFalse(any(op['obligation_id'] in {o['id'] for o in checks} for op in plan))
        return {o['row_label']:o for o in checks},{p['id']:p for p in result['pending']}

    def test_explicit_cited_documents_become_specific_delivery_questions_for_a_financial_update(self):
        checks,pending=self.checklist()
        self.assertEqual(set(checks),{'发行决议','用途批复','担保函','挂牌条件确认'})
        for key,term in [('发行决议','股东'),('用途批复','募集资金用途'),('担保函','保证范围'),('挂牌条件确认','无异议')]:
            o=checks[key]
            row=pending[o['id']]
            self.assertEqual(row['location'],o['location'])
            self.assertIn(term,row['disclosure'])
            self.assertTrue(any(ref.startswith('baseline.docx#docx/p/') for ref in o['evidence']))
            self.assertTrue(any('rule.md' in ref for ref in o['evidence']))
        self.assertEqual(len({o['location'] for o in checks.values()}),4)

    def test_historical_other_transactions_future_conditions_and_unadmitted_rules_remain_outside(self):
        old=('上期其他债券的发行曾经股东会决议同意。','子公司的股东会决议同意增资。',
             '本次债券尚未取得交易所出具的无异议函。','若以后发债，担保人将出具担保函。',
             '公司股东批复了上一年度利润分配方案。','本期债券材料记载，发行人股东会决议同意上年度利润分配。',
             '本期债券材料记载，保证人为关联企业贷款出具担保函。','本次发行材料提及证券交易所为其他项目出具无异议函。')
        self.assertFalse(self.checklist(old)[0])
        self.assertFalse(self.checklist(rules='更新本期财务数据。')[0])
        self.assertFalse(self.checklist(rules='本产品不适用：'+TERMS+'\n无需'+CREDIT)[0])

    def test_possible_primary_attachment_cannot_be_described_as_absent_while_other_sources_still_need_review(self):
        checks,pending=self.checklist(extra=('guarantee','担保函。仅适用于另一项融资，由其他公司签署。'))
        self.assertEqual(set(checks),{'发行决议','用途批复','担保函','挂牌条件确认'})
        question=pending[checks['担保函']['id']]['disclosure']
        self.assertIn('适用',question)
        self.assertNotIn('未提供',question)

    def test_signed_current_confirmation_identifies_one_instrument_and_clears_only_its_question(self):
        source=('本期债券全称为《'+BOND+'》。',*HISTORY)
        records=(
            ('发行决议','resolutions','发行人股东会决议已批准《'+BOND+'》的发行事项和额度，决议有效期覆盖本期发行。'),
            ('用途批复','fundUse','发行人股东会决议已批准《'+BOND+'》的募集资金用途及使用计划，批复效力覆盖本期发行。'),
            ('担保函','guarantee','保证人合成蓝海担保有限公司已出具担保函，对《'+BOND+'》明确保证范围、保证期限及履行方式，'
                                '担保函有效期覆盖本期发行。'),
            ('挂牌条件确认','legal','上海证券交易所已出具挂牌转让无异议函，载明《'+BOND+'》的挂牌条件及额度，意见有效期覆盖本期发行。'),
        )
        for label,role,instrument in records:
            with self.subTest(label=label):
                checks,pending=self.checklist(source,extra=(role,instrument))
                self.assertEqual(set(checks),{'发行决议','用途批复','担保函','挂牌条件确认'})
                resolved=checks[label]
                self.assertNotIn(resolved['id'],pending)
                self.assertIn('attachment.docx#docx/p/0',resolved['evidence'])
                self.assertTrue(all(o['id'] in pending for key,o in checks.items() if key!=label))

    def test_suggested_expired_qualified_or_different_issue_confirmation_does_not_clear_a_question(self):
        source=('本期债券全称为《'+BOND+'》。',*HISTORY)
        for issue,verb,status in [(BOND,'已批准','决议有效期未覆盖本期发行'),(BOND,'拟批准','决议有效期覆盖本期发行'),
                                  (BOND,'已批准','决议已失效'),(BOND.replace('紫云','碧空'),'已批准','决议有效期覆盖本期发行')]:
            with self.subTest(verb=verb,status=status,issue=issue):
                line='发行人股东会决议'+verb+'《'+issue+'》的发行事项和额度，'+status+'。'
                checks,pending=self.checklist(source,extra=('resolutions',line))
                self.assertIn(checks['发行决议']['id'],pending)

    def test_title_in_another_statement_cannot_supply_the_approved_transaction_or_current_validity(self):
        source=('本期债券全称为《'+BOND+'》。',*HISTORY)
        old=BOND.replace('2030','2029')
        for line in (
            '发行人股东会决议已批准《'+old+'》的发行事项和额度，有效期覆盖本期发行。《'+BOND+'》仅列于对照目录，未纳入上述股东决议。',
            '发行人股东会决议已批准《'+old+'》的发行事项和额度，将《'+BOND+'》列作比较，有效期覆盖本期发行。',
            '发行人股东会决议已批准《'+BOND+'》的发行事项和额度。《'+old+'》的有效期覆盖本期发行。',
            '发行人股东会决议已批准另一项目的发行事项和额度，对照《'+BOND+'》，决议有效期覆盖本期发行。',
            '发行人股东会决议已批准《'+BOND+'》的发行事项和额度，决议有效期覆盖本期发行。补充决定撤销了该决议。',
        ):
            with self.subTest(line=line):
                checks,pending=self.checklist(source,extra=('resolutions',line))
                self.assertIn(checks['发行决议']['id'],pending)

    def test_named_historical_guarantor_and_exchange_must_match_the_actual_current_signer(self):
        source=('本期债券全称为《'+BOND+'》。',HISTORY[0],HISTORY[1],
                '关于本次债券发行，上海证券交易所已出具挂牌转让无异议函。',
                '本期债券由合成甲方担保有限公司提供连带责任保证，该保证人已出具担保函。',HISTORY[4])
        for label,role,original,other,text in (
            ('担保函','guarantee','合成甲方担保有限公司','合成乙方担保有限公司',
             '保证人{}已出具担保函，对《'+BOND+'》明确保证范围、保证期限及履行方式，担保函有效期覆盖本期发行。'),
            ('挂牌条件确认','legal','上海证券交易所','深圳证券交易所',
             '{}已出具挂牌转让无异议函，载明《'+BOND+'》的挂牌条件及额度，意见有效期覆盖本期发行。'),
        ):
            for signer in (original,other):
                with self.subTest(label=label,signer=signer):
                    checks,pending=self.checklist(source,extra=(role,text.format(signer)))
                    self.assertEqual(checks[label]['id'] in pending,signer!=original)

    def test_shareholder_decision_cannot_borrow_another_body_or_an_explicitly_revoked_approval(self):
        source=('本期债券全称为《'+BOND+'》。',*HISTORY)
        current='发行人股东会决议已批准《'+BOND+'》的发行事项和额度，决议有效期覆盖本期发行。'
        withdrawals=[('resolutions',current),('legal','关于《'+BOND+'》，本期发行适用的股东会决议已撤销。')]
        for extras in (withdrawals,list(reversed(withdrawals)),[('resolutions',current.replace('股东会','董事会'))],
                       [('resolutions',current.replace('股东会','股东大会'))],
                       [('resolutions',current.replace(BOND,'合成债券（第一期）'))]):
            with self.subTest(extras=extras):
                checks,pending=self.checklist(source,extra=extras)
                self.assertIn(checks['发行决议']['id'],pending)
