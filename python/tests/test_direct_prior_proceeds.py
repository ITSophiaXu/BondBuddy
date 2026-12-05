import hashlib
import json
import unittest

from docx import Document

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
import test_direct_credit_disclosure_period as credit_fixture


RULE = '前次债券逐只更新实际使用、余额、专户及变更程序，历史文字不能证明最新使用进度。'
TITLE = '六、前次公司债券募集资金使用情况'
ISSUER = credit_fixture.ISSUER
OLD = f'{ISSUER}2034年非公开发行公司债券（第一期）'
OTHER = f'{ISSUER}2035年非公开发行公司债券（第一期）'


def original(name, day):
    return f'发行人于{day}发行{name}，发行规模为3.00亿元。截至目前，募集资金扣除发行费用后，用于偿还公司债券“旧债乙”的本金。与募集说明书中约定的用途保持一致。'


class PriorProceeds(unittest.TestCase):
    fixture = credit_fixture.CreditPeriod.job

    def job(self, sites, entries=(), rules=(RULE,), independent=()):
        root, _, _ = self.fixture(sites=(TITLE, *sites), entries=entries, rules=rules, role='other', independent=independent)
        bundle = prepare(root)
        ledger = json.loads((root / bundle['ledger']).read_bytes())['obligations']
        ops = json.loads((root / bundle['plan']).read_bytes())['operations']
        return root, {item['old']:item for item in ledger if item['kind'] == 'prior_bond_proceeds'}, ops

    def multi_issue(self, *, extra=False, withdrawn=False, proof=False):
        names = ('云岭短债甲', '云岭长债乙', '云岭另债丙')
        day = '2035年3月4日'
        history = original(OTHER, day)
        claim = (f'截至2035年9月30日，{ISSUER}的“{names[0]}”募集资金累计实际使用0.52亿元，'
                 '实际用于偿还银行借款，专项账户余额0.13亿元，用途未发生变更。')
        root, _, _ = self.fixture(sites=(TITLE,history),entries=(claim,) if proof else (),rules=(RULE,))
        draft = Document(root/'draft.docx')
        draft.add_heading('发行人报告期内债券偿还情况',level=2)
        draft.add_paragraph('表7-1 发行人已发行公司债券情况')
        draft.add_paragraph('单位：亿元')
        rows = [(names[0], '1.23','2037'), (names[1], '1.77','2039')]
        if extra:
            rows.append((names[2], '0.41','2040'))
        credit_fixture.grid(draft,[['债券名称','发行人','债券期限','发行规模','票面利率','截至本募集说明书签署日偿还情况'],
            *[[n,ISSUER,f'2035/3/4-{end}/3/4',size,'3.12','尚未到期'] for n,size,end in rows]])
        draft.save(root/'draft.docx')
        note = Document()
        for line in (ISSUER,'2035年1-9月财务报表附注','六、合并财务报表主要项目注释',
                     '本附注金额单位为人民币亿元。','（一）应付债券','应付债券的增减变动','单位：亿元'):
            note.add_paragraph(line)
        credit_fixture.grid(note,[['债券名称','面值','发行日期','债券期限','发行金额','年初余额（含一年内到期）'],
            *[[n,size,'2035-3-4',f'2035/3/4-{end}/3/4',size,''] for n,size,end in rows],
            ['合计','3.41' if extra else '3.00','','','3.41' if extra else '3.00','']])
        if withdrawn:
            note.add_paragraph('上表发行明细已撤回。')
        note.save(root/'notes.docx')
        manifest=json.loads((root/'input.json').read_bytes())
        manifest['materials'].append(dict(path='notes.docx',role='notes'))
        for material in manifest['materials']:
            material['sha256']=hashlib.sha256((root/material['path']).read_bytes()).hexdigest()
        manifest['baseline_sha256']=manifest['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(manifest),encoding='utf-8')
        bundle=prepare(root)
        items=json.loads((root/bundle['ledger']).read_bytes())['obligations']
        item,=[i for i in items if i['kind']=='prior_bond_proceeds']
        ops=json.loads((root/bundle['plan']).read_bytes())['operations']
        apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        checked=verify(root,root/'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        self.assertIn(item['expected'],[p.text for p in Document(root/'clean.docx').paragraphs])
        self.assertIn(item['expected'],[p.get('disclosure') for p in checked['pending']])
        return names,item

    def test_same_day_named_securities_disclose_allocation_limits_and_separate_evidence(self):
        (first,second,_),item=self.multi_issue(proof=True)
        body=item['expected']
        self.assertIn(first,body)
        self.assertIn(second,body)
        self.assertIn('分配',body)
        self.assertIn('0.52亿元',body.split(first)[-1].split(second)[0])
        self.assertNotIn('0.52亿元',body.split(second)[-1])
        self.assertIn('待核',body.split(second)[-1])
        self.assertTrue(any(ref.startswith('notes.docx#docx/t/') for ref in item['evidence']))

    def test_other_same_day_issuance_or_withdrawn_schedule_cannot_bind_subsets(self):
        for options in ({'extra':True},{'withdrawn':True}):
            with self.subTest(options=options):
                names,item=self.multi_issue(proof=True,**options)
                self.assertTrue(all(name not in item['expected'] for name in names))
                self.assertNotIn('0.52亿元',item['expected'])

    def test_historical_uses_are_retained_and_the_two_current_evidence_gaps_are_readable(self):
        first, second = original(OLD, '2034年2月1日'), original(OTHER, '2035年3月4日')
        root, items, ops = self.job([first, second])
        self.assertEqual(set(items), {first, second})
        rev, clean = root / 'marked.docx', root / 'clean.docx'
        apply_protected_edits(root / 'draft.docx', rev, clean, 'QA', ops)
        self.assertEqual(verify_protected_edits(root / 'draft.docx', rev, clean, 'QA', ops)['status'], 'passed')
        result = verify(root, clean)
        self.assertTrue(result['ok'], result['issues'])
        gaps = {row['id']:row.get('disclosure') for row in result['pending']}
        lines = [p.text for p in Document(clean).paragraphs]
        for line, bond in ((first, OLD), (second, OTHER)):
            item = items[line]
            body = lines[lines.index(line) + 1]
            self.assertEqual(body, gaps[item['id']])
            self.assertIn(bond.replace('（', '(').replace('）', ')'), body)
            for word in ('2035年9月30日', '实际使用', '专户', '余额', '变更', '待核'):
                self.assertIn(word, body)

    def test_current_verified_information_binds_the_named_issue_and_actual_scope(self):
        first, second = original(OLD, '2034年2月1日'), original(OTHER, '2035年3月4日')
        evidence = (f'截至2035年9月30日，{ISSUER}的“{OLD}”募集资金累计实际使用2.70亿元，'
                    '实际用于偿还银行借款，专项账户余额0.28亿元，用途未发生变更。')
        _, items, _ = self.job([first, second], entries=(evidence,))
        self.assertEqual(set(items), {first, second})
        self.assertFalse(items[first]['disclosed_gap'])
        for word in ('2.70亿元', '0.28亿元', '偿还银行借款', '用途未发生变更'):
            self.assertIn(word, items[first]['expected'])
        self.assertTrue(items[second]['disclosed_gap'])
        _, changed, _ = self.job([first], entries=(evidence, '上述募集资金使用说明已撤回。'))
        self.assertTrue(changed[first]['disclosed_gap'])

    def test_partial_and_conflicting_records_keep_the_verified_fields_and_identify_what_is_missing(self):
        first = original(OLD, '2034年2月1日')
        prefix = f'截至2035年9月30日，{ISSUER}的“{OLD}”募集资金'
        _, items, _ = self.job([first], entries=(prefix + '累计实际使用2.70亿元，实际用于偿还银行借款。',
                                                prefix + '累计实际使用2.60亿元。'))
        self.assertTrue(items[first]['disclosed_gap'])
        text = items[first]['gap_summary']
        for field in ('2.70亿元', '2.60亿元', '不一致', '偿还银行借款', '余额', '变更'):
            self.assertIn(field, text)

    def test_named_correction_in_another_attachment_withdraws_only_the_identified_evidence(self):
        source = original(OLD, '2034年2月1日')
        claim = (f'截至2035年9月30日，{ISSUER}的“{OLD}”募集资金累计实际使用2.70亿元，'
                 '实际用于偿还银行借款，专项账户余额0.28亿元，用途未发生变更。')
        notice = f'{ISSUER}明确撤回截至2035年9月30日的“{OLD}”募集资金使用说明，原说明不再有效。'
        title = '松云募集资金专项说明'
        caption = f'《{title}》'
        named = f'更正说明：截至2035年9月30日，{ISSUER}的“{OLD}”募集资金使用说明{caption}已经作废，另行更正。'
        for entries, independent in (((claim,), (notice,)), ((notice,), (claim,)), ((caption, claim), (named,))):
            with self.subTest(entries=entries):
                root, items, ops = self.job([source], entries=entries, independent=independent)
                item = items[source]
                self.assertTrue(item['disclosed_gap'])
                self.assertNotIn('2.70亿元', item['expected'])
                self.assertIn('撤', item['gap_summary'])
                self.assertTrue(any(r.startswith('confirmation.docx#') for r in item['evidence']))
                apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                pending = verify(root,root/'clean.docx')['pending']
                self.assertIn(item['gap_summary'], [p.get('disclosure') for p in pending])
        for unrelated in (notice.replace(OLD, OTHER), notice.replace('9月30日', '6月30日'),
                          notice.replace(ISSUER + '明确', '外部投资有限公司明确'),
                          '若上述募集资金使用说明已撤回，另行核对。', '上述募集资金使用说明并未撤回。'):
            with self.subTest(unrelated=unrelated):
                _, items, _ = self.job([source], entries=(claim, unrelated))
                self.assertFalse(items[source]['disclosed_gap'])
        _, items, _ = self.job([source], entries=(caption, claim), independent=(named, claim))
        self.assertFalse(items[source]['disclosed_gap'])
        self.assertIn('2.70亿元',items[source]['expected'])
        _, items, _ = self.job([source], entries=(claim,notice), independent=('《银行专户独立核查凭证》',claim))
        self.assertFalse(items[source]['disclosed_gap'])
        limited=named.replace('已经作废','中的专项账户余额已经作废')
        _, items, _ = self.job([source],entries=(caption,claim),independent=(limited,))
        self.assertTrue(items[source]['disclosed_gap'])
        self.assertIn('2.70亿元',items[source]['expected'])
        self.assertNotIn('0.28亿元',items[source]['expected'])

    def test_knowledge_and_actual_past_issue_are_required(self):
        first = original(OLD, '2034年2月1日')
        for sites, rules in (([first], ['本期发行后模拟使用最新财务基准。']),
                             (['例如，' + first, '本期债券募集资金拟用于偿还银行借款。'], [RULE]),
                             ([first], ['本品种不适用前次债券逐只更新实际使用、余额、专户及变更程序。'])):
            with self.subTest(sites=sites, rules=rules):
                self.assertEqual(self.job(sites, rules=rules)[1], {})

    def test_a_second_issuance_in_the_same_paragraph_cannot_supply_the_first_issues_use(self):
        source = (f'发行人于2034年2月1日发行{OLD}，发行规模为3.00亿元。'
                  + original(OTHER, '2035年3月4日'))
        root, _, _ = self.job([source])
        registered = json.loads((root / prepare(root)['ledger']).read_bytes())['obligations']
        names = [item['row_label'] for item in registered if item['kind']=='prior_bond_proceeds']
        self.assertEqual(names, [OTHER.replace('（', '(').replace('）', ')')])
