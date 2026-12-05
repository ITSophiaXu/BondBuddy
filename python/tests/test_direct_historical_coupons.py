"""Synthetic named historical coupon assertions through the ledger and both protected DOCX outputs."""
import hashlib
import json
import unittest
from decimal import Decimal
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from docx import Document

from bondbuddy_file_authoring.direct_bond_interest_disclosure import interest_rows
from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
from bondbuddy_file_authoring.direct_obligations import classify_locked_inputs, prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
import test_direct_note_disclosure_coverage as coverage_fixture
from test_direct_note_disclosure_coverage import BOND, PERFORMANCE
from test_direct_relationship_disclosures import ISSUER, grid


BLANK = '合成北港01'
ZERO = '合成北港02'
COUSIN = BLANK + '增信'
UNCLAIMED = '合成云岭01'
HISTORY = (f'截至本募集说明书签署日，“{UNCLAIMED}”已到期。'
           f'“{BOND}”、“{BLANK}”及“{ZERO}”尚未到期，在债券存续期内按时付息，不存在延迟支付本息的情况。')
TERM = '2029/5/1-2034/5/1'


class HistoricalCoupons(unittest.TestCase):
    def fixture(self, claim=HISTORY, register=None, owner=ISSUER, term=TERM, tail=None,
                omit_interest=(), omit_principals=(), duplicate_owner=None):
        base = coverage_fixture.Coverage()
        self.addCleanup(base.doCleanups)
        root, _, _ = base.job()
        doc = Document(root/'base.docx')
        anchor = next(p for p in doc.paragraphs if p.text == PERFORMANCE)
        anchor.text = claim
        if tail:
            anchor._p.addnext(doc.add_paragraph(tail)._p)
        table = next(t for t in doc.tables if t.cell(0, 0).text == '债券名称')
        for name in (BLANK, ZERO, COUSIN, UNCLAIMED):
            row = (name, owner if name == BLANK else ISSUER, term if name == BLANK else TERM,
                   '50', '3', '已到期' if name == UNCLAIMED else '尚未到期')
            for cell, value in zip(table.add_row().cells, row):
                cell.text = value
        if duplicate_owner:
            title=next(p for p in doc.paragraphs if p.text.startswith('表6-1 '))
            title.text=title.text.replace('发行人已发行','发行人及其子公司已发行')
            for cell, value in zip(table.add_row().cells,(BLANK,duplicate_owner,TERM,'50','3','尚未到期')):
                cell.text=value
        doc.save(root/'base.docx')
        note = Document(root/'notes.docx')
        principals = next(t for t in note.tables if t.cell(0, 0).text == '债券名称')
        interest = next(t for t in note.tables if t.cell(0, 1).text == '年初应付利息')
        for table in (principals, interest):
            table._tbl.remove(table.rows[-1]._tr)
        for name, paid in ((BLANK, ''), (ZERO, '0'), (COUSIN, ''), (UNCLAIMED, '')):
            for table, row in ((principals, (name, '500000', '2029-5-1', TERM, '500000', '499000')),
                               (interest, (name, '', '392', paid, '392'))):
                for cell, value in zip(table.add_row().cells, row):
                    cell.text = value
        for table, row in ((principals, ('合计', '2500000', '', '', '2500000', '2495000')),
                           (interest, ('合计', '2000', '6568', '2500', '6068'))):
            for cell, value in zip(table.add_row().cells, row):
                cell.text = value
        for table, omitted, columns in ((principals, omit_principals, (1,4,5)),(interest, omit_interest, (1,2,3,4))):
            if omitted:
                for row in table.rows[1:-1]:
                    if row.cells[0].text in omitted:
                        table._tbl.remove(row._tr)
                for c in columns:
                    values=[row.cells[c].text for row in table.rows[1:-1] if row.cells[c].text]
                    table.rows[-1].cells[c].text=str(sum(map(Decimal, values))) if values else ''
        if register:
            note.add_paragraph('七、其他补充披露')
            note.add_paragraph(ISSUER + '2030年1-9月债券付息台账（覆盖全部到期应付及实际划款）')
            grid(note, [('债券名称','合同付息日','实际划款日','应付利息（元）','实付利息（元）','发行主体'),
                        (register.get('name', ZERO), register.get('coupon', '2030年5月1日'), '',
                         register.get('due', '0'), '0', register.get('issuer', ISSUER))])
            if register.get('withdraw'):
                note.add_paragraph('上述债券付息台账已撤回，须重新核对。')
        note.save(root/'notes.docx')
        manifest = json.loads((root/'input.json').read_bytes())
        for item in manifest['materials']:
            item['sha256'] = hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
        manifest['baseline_sha256'] = manifest['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(manifest),encoding='utf-8')
        bundle = prepare(root)
        ops = json.loads((root/bundle['plan']).read_bytes())['operations']
        items = [i for i in json.loads((root/bundle['ledger']).read_bytes())['obligations']
                 if i['reason'] == 'bond_interest_settlement']
        return root, ops, items

    def test_group_assertion_keeps_original_and_each_payment_state_in_body_and_public_summary(self):
        root, ops, items = self.fixture()
        item, = items
        text = item['expected']
        self.assertIn('原募集说明书签署日', text)
        self.assertIn('2030-09-30', text)
        for token in (BOND, '2,500.00元', f'“{BLANK}”', '应计利息392.00元', '实付', '空白',
                      f'“{ZERO}”', '0.00元', '合同付息日', '是否按期', '待核实', '合计2,500.00元'):
            self.assertIn(token, text)
        self.assertNotIn(COUSIN, text)
        self.assertNotIn(UNCLAIMED, text)
        self.assertIn('期后', text)
        clean, marked = root/'clean.docx', root/'marked.docx'
        apply_protected_edits(root/'base.docx', marked, clean, 'QA', ops)
        self.assertEqual(verify_protected_edits(root/'base.docx', marked, clean, 'QA', ops)['status'], 'passed')
        lines = [p.text for p in Document(clean).paragraphs]
        self.assertEqual(lines[lines.index(HISTORY)+1], text)
        with ZipFile(marked) as z:
            xml = ET.fromstring(z.read('word/document.xml'))
        ns = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
        self.assertIn(text, ''.join(n.text or '' for n in xml.findall('.//w:ins//w:t', ns)))
        check = verify(root, clean)
        self.assertTrue(check['ok'], check['issues'])
        self.assertEqual([x['disclosure'] for x in check['pending'] if x.get('reason') == item['reason']], [text])

    def test_financing_disclosure_keeps_its_paid_only_roster_and_column_total(self):
        root, _, _ = self.fixture()
        builder, *_ = classify_locked_inputs(root,json.loads((root/'input.json').read_bytes()))
        paid, printed, total, refs = interest_rows(builder.facts.component_shares,'2030-09-30')
        self.assertEqual(paid, {BOND:(Decimal('2500'),Decimal('500000'),TERM)})
        self.assertEqual(printed, {BOND:Decimal('2500')})
        self.assertEqual(total, Decimal('2500'))
        self.assertTrue(any(ref.startswith('notes.docx#docx/t/') for ref in refs))

    def test_missing_rows_keep_named_history_current_and_subsequent_checks(self):
        names=(BOND, BLANK, ZERO)
        for interest, principals, affected, others in (
                ((BLANK,), (BLANK,), (BLANK,), (BOND,ZERO)),
                ((BLANK,), (), (BLANK,), (BOND,ZERO)),
                ((), (BOND,), (BOND,), (BLANK,ZERO)),
                (names, names, names, ()),
                (names+(COUSIN,UNCLAIMED), names+(COUSIN,UNCLAIMED), names, ())):
            with self.subTest(interest=interest, principals=principals):
                root, ops, items=self.fixture(omit_interest=interest,omit_principals=principals)
                self.assertEqual(len(items),1)
                text=items[0]['expected']
                for name in affected:
                    phrase=next((s for s in text.replace('；','。').split('。')
                                 if f'“{name}”' in s and '未见' in s),'')
                    self.assertTrue(phrase,name)
                    if name in interest and name in principals:
                        self.assertIn('发行明细与利息明细均未见',phrase)
                    elif name in interest:
                        self.assertIn('利息明细未见',phrase)
                    else:
                        self.assertIn('同名利息行的归属待核实',phrase)
                    for unsupported in ('已付0','实付0','实付栏为空白','已按期','未付息','尚未到期'):
                        self.assertNotIn(unsupported,phrase)
                    self.assertNotIn(f'“{name}”2,500.00元',text)
                    for marker in ('截至2030-09-30的到期应付金额','报告期后付息情况'):
                        sentence=next(s for s in text.split('。') if marker in s)
                        self.assertIn(f'“{name}”',sentence)
                if BOND in others:
                    self.assertIn(f'“{BOND}”2,500.00元',text)
                if ZERO in others:
                    self.assertIn(f'“{ZERO}”本期应计利息392.00元，实付栏列示0.00元',text)
                self.assertIn('原募集说明书签署日',text)
                self.assertNotIn(COUSIN,text)
                if set(interest)!=set(principals):
                    builder,*_=classify_locked_inputs(root,json.loads((root/'input.json').read_bytes()))
                    with self.assertRaises(AmbiguousNote):
                        interest_rows(builder.facts.component_shares,'2030-09-30')
                apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                self.assertEqual(verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)['status'],'passed')
                paragraphs=[p.text for p in Document(root/'clean.docx').paragraphs]
                self.assertEqual(paragraphs[paragraphs.index(HISTORY)+1],text)
                checked=verify(root,root/'clean.docx')
                self.assertTrue(checked['ok'],checked['issues'])
                self.assertIn(text,[p.get('disclosure') for p in checked['pending']])

    def test_missing_note_rows_do_not_extend_another_issuers_or_withdrawn_judgment(self):
        for options in ({'owner':'合成其他发行人有限公司'},
                        {'claim':f'合成其他发行人有限公司的“{BLANK}”按期付息。'},
                        {'term':'期限待定'}, {'tail':f'前述“{BLANK}”的按时付息说明已撤回。'},
                        {'claim':f'截至本募集说明书签署日，“{ZERO}”按期付息。'}):
            with self.subTest(options=options):
                _,_,items=self.fixture(omit_interest=(BLANK,),omit_principals=(BLANK,),**options)
                self.assertNotIn(f'“{BLANK}”',''.join(i['expected'] for i in items))
        _,_,items=self.fixture(claim=f'截至本募集说明书签署日，“{UNCLAIMED}”已到期，本息按期兑付完毕。',
                               omit_interest=(UNCLAIMED,),omit_principals=(UNCLAIMED,))
        self.assertNotIn(f'“{UNCLAIMED}”',''.join(i['expected'] for i in items))

    def test_same_name_in_two_group_issuers_needs_identity_before_any_payment_attribution(self):
        affiliate='合成北港产业有限公司'
        _,_,items=self.fixture(duplicate_owner=affiliate,omit_principals=(BLANK,),omit_interest=(BLANK,))
        text=items[0]['expected']
        self.assertIn(f'“{BLANK}”在附注发行明细与利息明细均未见对应行',text)
        self.assertIn('原稿同名券的发行主体与合同对应关系待核实',text)
        self.assertIn(BLANK,next(s for s in text.split('。') if '报告期后付息情况' in s))
        _,_,items=self.fixture(claim=f'{ISSUER}的“{BLANK}”按期付息。',duplicate_owner=affiliate,
                               omit_principals=(BLANK,),omit_interest=(BLANK,))
        self.assertIn(f'“{BLANK}”在附注发行明细与利息明细均未见对应行',items[0]['expected'])
        self.assertNotIn('原稿同名券的发行主体与合同对应关系待核实',items[0]['expected'])

    def test_named_scopes_do_not_expand_to_similar_foreign_withdrawn_or_unrelated_rows(self):
        cases = [
            (f'截至本募集说明书签署日，“{COUSIN}”按期付息。', ISSUER, TERM, None, {COUSIN}),
            (f'截至本募集说明书签署日，{BLANK}及{ZERO}尚未到期，均按时付息。', ISSUER, TERM, None, {BLANK, ZERO}),
            (f'截至本募集说明书签署日，合成别家控股有限公司的“{BLANK}”按期付息。', ISSUER, TERM, None, set()),
            (HISTORY, '合成其他发行人有限公司', TERM, None, {ZERO}),
            (HISTORY, ISSUER, '2027/5/1-2031/5/1', None, {ZERO}),
            (HISTORY, ISSUER, TERM, f'前述“{BLANK}”的按时付息说明已撤回。', {ZERO}),
            (HISTORY, ISSUER, TERM, f'前述“{COUSIN}”的按时付息说明已撤回。', {BLANK, ZERO}),
            (HISTORY, ISSUER, TERM, f'“{BLANK}”的发行公告已撤回。', {BLANK, ZERO}),
            (HISTORY, ISSUER, TERM, '上述按时付息判断已撤回。', set()),
        ]
        for claim, owner, term, tail, expected in cases:
            with self.subTest(claim=claim, owner=owner, term=term, tail=tail):
                _, _, items = self.fixture(claim, owner=owner, term=term, tail=tail)
                text = ' '.join(x['expected'] for x in items)
                self.assertEqual({name for name in (BLANK, ZERO, COUSIN, UNCLAIMED)
                                  if f'“{name}”' in text}, expected)

    def test_absence_of_a_coupon_due_requires_an_active_complete_named_register(self):
        for register, no_due in (({},False), ({'due':'0'},True), ({'due':'392'},False),
                                 ({'due':'0','withdraw':True}, False), ({'due':'0','name':COUSIN}, False),
                                 ({'due':'0','issuer':'合成其他发行人有限公司'}, False)):
            with self.subTest(register=register):
                _, _, items = self.fixture(register=register)
                text = items[0]['expected']
                self.assertEqual(f'“{ZERO}”本期无到期应付利息' in text, no_due)
                self.assertIn(f'“{BLANK}”', text)
                self.assertIn('空白', text)
                if register.get('due') == '392':
                    self.assertIn('应付392.00元、实付0.00元', text)
