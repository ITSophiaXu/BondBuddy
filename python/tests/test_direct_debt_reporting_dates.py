import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from docx import Document

from bondbuddy_file_authoring.direct_obligations import Builder, Facts, prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from bondbuddy_file_authoring.direct_table_introductions import mixed_group, table_index
from test_direct_debt_assertions import grid, job
import test_direct_table_introductions as fixtures


class TableEvidence(unittest.TestCase):
    issuer = fixtures.TableIntroductions.issuer
    setUp = fixtures.TableIntroductions.setUp
    job = fixtures.TableIntroductions.job
    material = fixtures.TableIntroductions.material
    run_case = fixtures.TableIntroductions.run_case

    def test_one_verified_balance_does_not_date_an_unverified_second_balance(self):
        lead = '截至2030年6月末，发行人短期借款构成如下：'
        ops, loc = self.run_case(lead=lead, rows=[
            ('项目', '2030年6月末'), ('短期借款', '15.00'), ('长期借款', '71.00'), ('其他借款本金', '9.00')])
        self.assertTrue(any(op['new'] == '18.00' for op in ops))
        self.assertFalse(any(op['location'] == loc and op['new'] == lead.replace('6月', '9月') for op in ops))
        note, = [op for op in ops if op['location']==loc and op['kind']=='insert_after' and '其他借款本金' in op['new']]
        for token in ('2030-09-30','短期借款18.00万元','长期借款73.00万元','其他借款本金','历史比较'):
            self.assertIn(token, note['new'])
        unresolved,=[op for op in ops if op['old']=='9.00' and op['kind']=='replace']
        self.assertIn('2030-06-30',unresolved['new'])
        self.assertIn('9.00',unresolved['new'])
        paths = [self.root / p for p in ('baseline.docx','marked.docx','clean.docx')]
        apply_protected_edits(*paths,'QA',ops)
        report=verify(self.root,paths[-1])
        self.assertTrue(report['ok'],report['issues'])
        self.assertIn(note['new'],[p['disclosure'] for p in report['pending'] if p.get('disclosure')])

    def test_comparative_cell_cannot_promote_or_block_the_target_column(self):
        old,target='2030-06-30','2030-09-30'
        table=dict(index=2,rows=[['项目','2030年6月末','2029年末'],['短期借款','15.00','11.00']],
                   coords=[[0,1,2],[0,1,2]])
        blocks=[dict(index=0,text='截至2030年6月末，短期借款如下：'),
                dict(index=1,text='表2-3 短期借款明细'),table]
        for target_field,cmp_field,expected in [(False,True,None),(True,False,target),(True,True,target)]:
            with self.subTest(target_field=target_field,cmp_field=cmp_field):
                builder=Builder({'baseline_path':'old.docx','materials':[dict(path='book.xlsx')]},Facts([],self.issuer),[],{}, {})
                builder.facts.component_shares=SimpleNamespace(blocks={b['index']:b for b in blocks})
                refs=['book.xlsx#xlsx/合并/C7']
                builder.add('ready','period_header','docx/t/2/0/1','2030年6月末','axis',new='2030年9月末',refs=refs)
                if target_field:
                    builder.add('unchanged','table_cell','docx/t/2/1/1','15.00','bound',new='15.00',refs=refs,extra=dict(period=target))
                builder.add('ready','table_cell','docx/t/2/1/2','11.00','bound',new='12.00' if cmp_field else '比较期金额待核实',
                            refs=refs,extra=dict(period='2029-12-31',disclosed_gap=not cmp_field))
                entry=table_index(builder,blocks,old,target)[2]
                self.assertEqual(entry['date'],expected)
                self.assertEqual(entry['partial'],not target_field)
                self.assertNotIn('docx/t/2/1/2',entry['witnesses'])

    def test_group_dates_follow_each_occurrence_including_repeated_subjects(self):
        old, target = '2030-06-30', '2030-09-30'
        lead = dict(index=0, text='截至2030年6月末，发行人有息债务的债务类别如下：')
        for days in ((old, old), (target, target), (old, target), (old, None)):
            with self.subTest(days=days):
                builder=Builder({'baseline_path':'old.docx'},Facts([],self.issuer),[],{}, {})
                blocks=[lead]
                entries={}
                for n, day in enumerate(days, 1):
                    h=2*n-1
                    blocks.extend([dict(index=h, text=f'{n}、银行借款',heading_level=2),dict(index=h+1,rows=[])])
                    title=f'表2-{n} 银行借款明细'
                    entries[h+1]=dict(index=h+1,scope='consolidated',date=day,partial=day is None,
                                      title=title,subject='银行借款',refs=['source'],witnesses={})
                builder.facts.component_shares=SimpleNamespace(blocks={b['index']:b for b in blocks})
                mixed_group(builder,blocks,0,entries,old,target)
                if days==(old,old):
                    self.assertEqual(builder.operations,[])
                elif days==(target,target):
                    op,=builder.operations
                    self.assertEqual((op['kind'],op['new']),('replace',lead['text'].replace('6月','9月')))
                else:
                    op,=builder.operations
                    self.assertEqual(op['kind'],'insert_after')
                    if None in days:
                        self.assertEqual(op['new'],builder.obligations[0]['gap_summary'])
                    else:
                        self.assertFalse(builder.obligations[0].get('disclosed_gap'))
                    for token in ('表2-1','表2-2',old,target):
                        self.assertIn(token,op['new'])
                    self.assertEqual('待核实' in op['new'],None in days)


class RosterEvidence(unittest.TestCase):
    def run_rosters(self, definition, *, local_date=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        job(root)
        doc = Document(root/'old.docx')
        note = Document(root/'note0.docx')
        if definition:
            note.paragraphs[2].insert_paragraph_before(definition)
        # Two independent statement controls distinguish closing from opening at account level.
        for heading, closing, opening in [('（一）短期借款', '40', '10'), ('（二）长期借款', '26', '15')]:
            section = next(p for p in note.paragraphs if p.text == heading)
            section._p.addnext(grid(note, [['项目', '期末余额', '年初余额'],
                                           ['合计', closing, opening]])._tbl)
        if local_date:
            short=next(t for t in note.tables if t.cell(0,0).text=='借款单位')
            short._tbl.addprevious(note.add_paragraph(local_date)._p)
        captions = []
        for i, subject in enumerate(('长期借款', '银行贷款'), 1):
            title = f'表3-{i} 截至2034年4月末发行人{subject}明细'
            captions.append(title)
            doc.add_paragraph(title)
            doc.add_paragraph('单位：万元')
            rows = [['借款单位', '贷款单位', '借款余额', '借款期限']]
            if subject == '银行贷款':
                rows.append(['借方甲', '东屿银行', '20', '2034.1.1-2034.12.31'])
            rows.extend([['借方乙', '青河银行', '25', '2032.2.1-2038.2.1'],
                         ['合计', '', '45' if subject == '银行贷款' else '25', '']])
            grid(doc, rows)
        doc.save(root/'old.docx')
        note.save(root/'note0.docx')
        data = json.loads((root/'input.json').read_bytes())
        for m in data['materials']:
            m['sha256'] = hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
        data['baseline_sha256'] = data['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(data), encoding='utf8')
        plan = prepare(root)
        ops = json.loads((root/plan['plan']).read_bytes())['operations']
        paths = [root/n for n in ('old.docx', 'marked.docx', 'clean.docx')]
        apply_protected_edits(*paths, 'QA', ops)
        self.assertEqual(verify_protected_edits(*paths, 'QA', ops)['status'], 'passed')
        result = verify(root, paths[-1])
        self.assertTrue(result['ok'], result['issues'])
        return Document(paths[-1]), result['pending'], captions

    def test_mixed_balance_basis_is_disclosed_at_each_roster_and_in_the_pending_summary(self):
        doc, pending, captions = self.run_rosters('本合并资产负债表项目的“期末”指2034年6月31日。')
        paragraphs = [p.text for p in doc.paragraphs]
        for original in captions:
            with self.subTest(original=original):
                at = next(i for i, text in enumerate(paragraphs) if text.startswith(original[:4]))
                self.assertEqual(paragraphs[at], original)
                notes = paragraphs[at + 1:paragraphs.index('单位：万元', at + 1)]
                disclosures = [p.get('disclosure') for p in pending if p.get('disclosure') in notes]
                self.assertTrue(any('余额' in s and '待核实' in s and
                                    '2034-04-30' in s and '2034-09-30' in s for s in disclosures))
        self.assertEqual(doc.tables[-2].rows[1].cells[3].text, '2032.2.1-2038.2.1')
        self.assertEqual(doc.tables[-1].rows[1].cells[2].text, '40')

    def test_unambiguous_cutoff_preserves_reported_balances_and_contract_term_evidence(self):
        doc, pending, captions = self.run_rosters('本合并资产负债表项目的“期末”指2034年9月30日。')
        paragraphs = [p.text for p in doc.paragraphs]
        self.assertIn(captions[0].replace('4月末', '9月末'), paragraphs)
        self.assertIn(captions[1].replace('4月末', '9月末'), paragraphs)
        self.assertEqual(doc.tables[-2].rows[1].cells[2].text, '30')
        self.assertEqual(doc.tables[-1].rows[1].cells[2].text, '40')
        self.assertTrue(any('借方甲' in (v.get('disclosure') or '') for v in pending))

    def test_explicit_local_balance_date_only_resolves_the_table_it_governs(self):
        doc, pending, _ = self.run_rosters('本合并资产负债表项目的“期末”指2034年6月31日。',local_date='本表余额截至2034年9月30日。')
        notes=[p['disclosure'] for p in pending if p.get('reason')=='loan_roster_balance_period_unconfirmed']
        self.assertEqual(len(notes),2)
        bank=next(s for s in notes if '70万元' in s)
        self.assertIn('借方乙向青河银行',bank)
        self.assertNotIn('借方甲向东屿银行',bank)
        self.assertIn(bank,[p.text for p in doc.paragraphs])

    def test_date_on_collateral_is_not_a_balance_declaration(self):
        _,pending,_=self.run_rosters('本合并资产负债表项目的“期末”指2034年6月31日。',
                                     local_date='截至2034年9月30日，本表保证人未发生变更。')
        bank=next(p['disclosure'] for p in pending if p.get('reason')=='loan_roster_balance_period_unconfirmed'
                  and '70万元' in p['disclosure'])
        self.assertIn('表列各笔余额所属期仍待核实',bank)
