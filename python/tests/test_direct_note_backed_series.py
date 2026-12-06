"""Use only evidenced current amounts when a past balance-sheet column was printed empty."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


class NoteBackedSeries(unittest.TestCase):
    def job(self,blank='',earliest='0.00',note_current='40000',duplicate=False,negative=False,total_label='长期待摊费用',share_link='分别为',
            closing_total=800000, tail='', reverse=False, before_table='', after_table=''):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=self.root=Path(area.name)
        issuer='合成寒川科技有限公司'
        base=Document()
        base.add_paragraph(issuer)
        base.add_paragraph('除明确说明外，本募集说明书的财务指标均为合并口径。')
        text=f'最近两年及一期末，发行人{total_label}分别为{earliest}万元、5.00万元和3.00万元，占期末非流动资产的比例{share_link}0.00%、10.00%和5.00%。'
        if reverse:
            text=text.replace(f'{earliest}万元、5.00万元和3.00万元',f'3.00万元、5.00万元和{earliest}万元')
            text=text.replace('0.00%、10.00%和5.00%','5.00%、10.00%和0.00%')
        self.paragraph=text+tail
        p=base.add_paragraph(self.paragraph)
        self.loc='docx/p/'+str(list(base.element.body).index(p._p))
        def table(doc,rows):
            t=doc.add_table(rows=0,cols=len(rows[0]))
            for row in rows:
                for cell,v in zip(t.add_row().cells,row):
                    cell.text=str(v)
            return list(doc.element.body).index(t._tbl)
        base.add_paragraph('发行人合并资产负债表')
        base.add_paragraph('单位：万元')
        self.h=table(base,[['项目','2034年6月末','2033年末','2032年末'],
                           [total_label,'3','5',blank],['非流动资产合计','60','50','30']])
        notes=Document()
        notes.add_paragraph(issuer+'2034年1-9月财务报表附注')
        notes.add_paragraph('一、合并财务报表项目附注')
        notes.add_paragraph('除特别说明外，金额单位为人民币元。')
        notes.add_paragraph('（一）'+total_label)
        if negative:
            notes.add_paragraph('本节期末指2034年6月30日。')
        if before_table:
            notes.add_paragraph(before_table)
        self.n=table(notes,[['项目','年初余额','本期增加','期末余额'],['甲类','20000','','10000'],
                            ['乙类','30000','','30000'],['合计','50000','',note_current]])
        if after_table:
            notes.add_paragraph(after_table)
        if duplicate:
            table(notes,[['项目','年初余额','本期增加','期末余额'],['甲类','50000','','50000'],['合计','50000','','50000']])
        book=Workbook(); ws=book.active;ws.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+issuer,'2034年9月末','单位：元'],['项目','期末余额','年初余额'],
                    [total_label,40000,50000],['非流动资产合计',closing_total,500000]]:
            ws.append(row)
        entries=[]
        for name,obj,role in [('base.docx',base,'historical'),('notes.docx',notes,'notes'),('amounts.xlsx',book,'financial')]:
            obj.save(root/name)
            entries.append(dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()))
        before=[dict(end=x) for x in ('2034-06-30','2033-12-31','2032-12-31')]
        entries[0]['source_information']=dict(relation='same_issuer',issuer_name=issuer,reporting_periods=before)
        d=dict(input_hash='5'*64,baseline_path='base.docx',baseline_sha256=entries[0]['sha256'],materials=entries,
               source_reporting_periods=before,knowledge=[],target=dict(issuer_name=issuer,details=dict(
               target_reporting_periods=[dict(end='2034-09-30'),*before[1:]])))
        (root/'input.json').write_text(json.dumps(d),encoding='utf-8')
        paths=self.paths=prepare(root)
        self.ledger=json.loads((root/paths['ledger']).read_bytes())
        self.plan=json.loads((root/paths['plan']).read_bytes())
        self.items=[o for o in self.ledger['obligations'] if o['location']==self.loc]
        self.proved=[o for o in self.items if any(b.get('series_proof',{}).get('unprinted_period') for b in o.get('fact_bindings',[]))]

    def test_parallel_share_values_may_omit_the_repeated_adverb(self):
        self.job(share_link='为')
        self.assertEqual(len(self.proved),1)
        amount_share=[b for b in self.proved[0]['fact_bindings'] if b.get('measure')=='share']
        self.assertEqual(len(amount_share),1)

    def test_signed_current_balance_and_share_roll_at_their_original_positions(self):
        for reverse in [False, True]:
            with self.subTest(reverse=reverse):
                tail='发行人应按原协议支付本息。'
                self.job(closing_total=640000,tail=tail,reverse=reverse)
                expected=self.paragraph.replace('3.00万元','4.00万元').replace('5.00%','6.25%')
                operations=self.plan['operations']
                self.assertEqual([o['new'] for o in operations if o['kind']=='replace' and o['location']==self.loc],[expected])
                base,tracked,clean=(self.root/name for name in ['base.docx','tracked.docx','clean.docx'])
                apply_protected_edits(base,tracked,clean,'Synthetic QA',operations)
                self.assertEqual(verify_protected_edits(base,tracked,clean,'Synthetic QA',operations)['status'],'passed')
                self.assertIn(expected,[p.text for p in Document(clean).paragraphs])
                self.assertIn(self.paragraph,[p.text for p in Document(base).paragraphs])
                checked=verify(self.root,'clean.docx')
                self.assertTrue(checked['ok'],checked['issues'])

    def test_unreconciled_history_or_conflicting_note_does_not_authorize_an_in_place_change(self):
        for options in [dict(blank='—'), dict(earliest='1.00'), dict(note_current='49000'),dict(negative=True)]:
            with self.subTest(options=options):
                self.job(**options)
                self.assertFalse(any(o['location']==self.loc and o['kind']=='replace' for o in self.plan['operations']))

    def test_independently_dated_contract_keeps_its_date_with_a_note_backed_pair(self):
        fixed='合同于2033年末签署。'
        self.job(share_link='为',closing_total=640000,tail=fixed)
        expected=self.paragraph.replace('3.00万元','4.00万元').replace('5.00%','6.25%')
        operations=self.plan['operations']
        self.assertEqual([o['new'] for o in operations if o['kind']=='replace' and o['location']==self.loc],[expected])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',operations)
        self.assertIn(expected,[p.text for p in Document(self.root/'clean.docx').paragraphs])
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_both_endpoints_need_the_scope_date_and_measure_of_the_actual_note_table(self):
        declarations=[
            ('after_table','注：本表仅列示母公司个别口径，不属于合并财务报表项目。',False),
            ('after_table','注：本表期末余额指2034年6月末，年初余额指2033年初。',False),
            ('before_table','本项目以下分类仅为预算测算，禁止据此认定报告期末余额。',False),
            ('before_table','本表金额仅为公允价值的评估测算，不是账面余额。',False),
            ('after_table','注：本表按合并口径列示，期末余额为2034年9月30日的账面余额。',True),
        ]
        for side,text,valid in declarations:
            with self.subTest(side=side,text=text):
                self.job(closing_total=640000,**{side:text})
                changes=[op for op in self.plan['operations'] if op['location']==self.loc and op['kind']=='replace']
                self.assertEqual(bool(self.proved),valid)
                self.assertEqual(bool(changes),valid)
                operations=list(self.plan['operations'])
                groups=json.loads((self.root/self.paths['groups']).read_bytes())['groups']
                self.assertEqual(len(groups),0 if valid else 1)
                decisions=[]
                for group in groups:
                    self.assertEqual(group['reason'],'narrative_business_binding_unverified')
                    self.assertEqual(group['allowed_actions'],['retain','unresolved'])
                    decisions.append(dict(obligation_id=group['id'],action='retain',reason=group['suggested_retain'],evidence=group['evidence']))
                choices=self.root/'review.json'
                choices.write_text(json.dumps(dict(operations=operations,decisions=decisions)),encoding='utf-8')
                apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',operations)
                self.assertEqual(verify_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',operations)['status'],'passed')
                checked=verify(self.root,'clean.docx',choices.name)
                self.assertTrue(checked['ok'],checked['issues'])
                if not valid:
                    texts=[p.text for p in Document(self.root/'clean.docx').paragraphs]
                    self.assertIn(self.paragraph,texts)
                    pending=[q for q in checked['pending'] if q['id']==groups[0]['id'] and q['action']=='business_confirmation']
                    self.assertTrue(pending)
                    for q in pending:
                        self.assertEqual(q['location'],self.loc)
                        self.assertIn('base.docx#'+self.loc,q['evidence'])
                        self.assertFalse(any(q['disclosure'] in t for t in texts))

    def test_only_latest_verified_amount_share_and_physical_witness_are_published(self):
        self.job()
        self.assertEqual(len(self.proved),1)
        o=self.proved[0]
        self.assertIn('5.00%',o['expected'])
        self.assertIn('4.00万元',o['expected'])
        self.assertNotIn('2032',o['expected'])
        self.assertIn(f'base.docx#docx/t/{self.h}/1/3',o['evidence'])
        self.assertIn(f'notes.docx#docx/t/{self.n}/3/3',o['evidence'])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan['operations'])
        self.assertFalse(any(i.get('id')==o['id'] for i in verify(self.root,'clean.docx')['issues']))
        op=next(v for v in self.plan['operations'] if v['obligation_id']==o['id'])
        op['evidence']=[v for v in op['evidence'] if v!=f'notes.docx#docx/t/{self.n}/3/3']
        (self.root/self.paths['plan']).write_text(json.dumps(self.plan),encoding='utf-8')
        self.assertTrue(any(i.get('id')==o['id'] for i in verify(self.root,'clean.docx')['issues']))

    def test_unknown_text_conflict_and_unreconciled_note_cannot_close_history(self):
        for kwargs in [dict(blank='待确认'),dict(earliest='1.00'),dict(note_current='49000'),dict(duplicate=True),dict(negative=True)]:
            with self.subTest(kwargs=kwargs):
                self.job(**kwargs)
                self.assertEqual(self.proved,[])
