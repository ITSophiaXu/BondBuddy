import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch
from types import SimpleNamespace
from urllib.parse import unquote

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring import direct_obligations as ob
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_debt_assertions import grid, job


LEASE = '截至2034年4月末，发行人设备融资租赁余额为10.00万元，具体情况如下：'
BANK = '截至2034年4月末，发行人银行贷款余额为50.00万元。'
MATURITY = '从债务期限结构看，截至报告期末，公司于一年以内到期的债务为25.40万元，占有息债务总额的比例为25.00%。'
SHARE = '截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'


def rendered(root, definition, *, dated_bank=False, maturity=False, share=False, perimeter='formal', denominator=250):
    paths, _, _ = job(root, [SHARE] if share else [LEASE, BANK], perimeter=False if maturity else perimeter)
    if maturity:
        base = Document(root/'old.docx')
        base.add_paragraph('表1-3 截至2034年4月末发行人合并有息负债期限结构')
        base.add_paragraph('单位：万元')
        table = grid(base, [['项目','一年以内（含1年）','','2034年4月末',''], ['', '金额','占比','金额','占比'],
                            ['银行贷款','18.00','72.00','50.00','50.00'], ['融资租赁','7.00','28.00','10.00','10.00'],
                            ['合计','25.00','100.00','100.00','100.00']])
        for col in (1,3):
            title=table.cell(0,col).text
            table.cell(0,col).merge(table.cell(0,col+1)).text=title
        base.add_paragraph(MATURITY)
        base.save(root/'old.docx')
    note = Document(root/'note0.docx')
    declaration = note.add_paragraph('以下除另有指明者外，资产负债表项目“期末”指'+definition+'数据，金额单位为人民币万元。')
    note.paragraphs[2]._p.addnext(declaration._p)
    for heading, now, prior in [('（一）短期借款', '40', '10'), ('（二）长期借款', '26', '15')]:
        total = grid(note, [['项目', '期末余额', '年初余额'], ['保证借款', now, prior], ['合计', now, prior]])
        next(p for p in note.paragraphs if p.text==heading)._p.addnext(total._tbl)
    note.save(root/'note0.docx')
    if dated_bank or share:
        book = load_workbook(root/'quarter.xlsx')
        if dated_bank:
            book.active.append(['一年内到期的长期借款', 4, 3])
        if share:
            consolidated = book.active
            parent = book.copy_worksheet(consolidated)
            parent.title = parent['A1'] = '母公司资产负债表'
            row = next(c.row for c in consolidated['A'] if c.value=='负债合计')
            parent.cell(row,2).value = 125
            parent.append(['总负债',125,110])
            if denominator=='conflicting':
                consolidated.append(['负债合计',275,180])
            else:
                consolidated.cell(row,2).value = denominator
        book.save(root/'quarter.xlsx')
    packet = json.loads((root/'input.json').read_bytes())
    for item in packet['materials']:
        item['sha256'] = hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
    packet['baseline_sha256'] = packet['materials'][0]['sha256']
    (root/'input.json').write_text(json.dumps(packet), encoding='utf8')
    files = ob.prepare(root)
    ops = json.loads((root/files['plan']).read_bytes())['operations']
    apply_protected_edits(*paths, 'QA', ops)
    return paths, ops


class PhysicalDebtPeriods(unittest.TestCase):
    def test_exact_ratio_disposition_preserves_other_business_questions(self):
        from bondbuddy_file_authoring.direct_debt_disclosures import retire_ratio_questions
        p='docx/p/5'
        issuer='新安产业有限公司'
        end='2034-09-30'
        q=dict(reason='ratio_or_change_not_bound',subject=issuer,periods=[end],label='总负债',measure='发行人有息负债占总负债的比例')
        generic=dict(location=p,status='review',reason='narrative_business_binding_unverified',scope=None)
        records=[dict(generic,id='matched',business_questions=[q])]
        for attr,value in [('label','总资产'),('periods',['2034-06-30']),('subject','新安产业子公司'),
                           ('measure','发行人银行贷款占总负债的比例'),('scope','parent')]:
            records.append(dict(generic,id=attr,business_questions=[q,dict(q,**{attr:value})]))
        records.append(dict(generic,id='other_field',business_questions=[q],unbound_fields={'总负债':'ratio_or_change_not_bound','长期借款':'unbound'}))
        keep={v['id'] for v in records if v['id']!='matched'}
        b=SimpleNamespace(obligations=records[:],groups=records[:],
                          operations=[dict(obligation_id=v['id']) for v in records],limits=[dict(obligation_id=v['id']) for v in records])
        retire_ratio_questions(b,p,issuer,end,{('总负债','有息负债占总负债的比例')})
        for collection,key in ((b.obligations,'id'),(b.groups,'id'),(b.operations,'obligation_id'),(b.limits,'obligation_id')):
            self.assertEqual({v[key] for v in collection},keep)

    def test_partial_share_retires_only_after_its_own_primary_denominator_is_disclosed(self):
        for date,full,denominator,needs_amount in [('2034年6月31日',False,250,True),
                ('2034年9月30日',False,250,True),('2034年6月31日',False,None,False),
                ('2034年9月30日',False,0,False),('2034年6月31日',False,'conflicting',False),
                ('2034年9月30日','formal',250,False)]:
            with self.subTest(date=date,full=full,denominator=denominator), tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                paths,ops=rendered(root,date,share=True,perimeter=full,denominator=denominator)
                ledger=json.loads((root/ob.OUT/'ledger.json').read_bytes())['obligations']
                obligations=[o for o in ledger if o['location']=='docx/p/8']
                review=[o for o in obligations if o.get('business_questions')]
                if full:
                    self.assertIn('57.20%',ob.FinalLocations(paths[-1],ops).read('docx/p/8'))
                    self.assertFalse(review)
                    continue
                gap=next(o for o in obligations if o['kind']=='debt_scope_gap')
                self.assertEqual(ob.FinalLocations(paths[-1],ops).read('docx/p/8'),SHARE)
                self.assertEqual(bool(review),not needs_amount)
                if not needs_amount:
                    self.assertIn('分母亦待核实',gap['expected'])
                    continue
                self.assertIn('quarter.xlsx#xlsx/合并资产负债表/B9',[unquote(ref) for ref in gap['evidence']])
                self.assertFalse(any('母公司资产负债表' in unquote(ref) for ref in gap['evidence']))
                text=gap['expected']
                for term in ('合并资产负债表','负债合计','250.00万元','有息负债','占总负债的比例','待核实','完整有息债务明细及合计'):
                    self.assertIn(term,text)
                self.assertNotIn('125.00万元',text)
                verified=ob.verify(root,paths[-1])
                self.assertTrue(verified['ok'],verified['issues'])
                self.assertIn(text,[p.text for p in Document(paths[-1]).paragraphs])
                self.assertIn(text,[p.get('disclosure') for p in verified['pending']])

    def test_formula_uses_the_dated_primary_maturities_and_traces_the_separate_lease_component(self):
        from test_direct_metric_formula_reconciliation import FormulaReconciliation
        from test_direct_component_share import ISSUER
        for definition,unverified in [('2038年6月31日',True),('2038年9月30日',False)]:
            with self.subTest(definition=definition):
                original=FormulaReconciliation()
                self.addCleanup(original.doCleanups)
                root,_,annual_ratio=original.history()
                packet=json.loads((root/'input.json').read_bytes())
                base=Document(root/'base.docx')
                base.add_paragraph('表8-3 截至2038年6月末发行人有息负债构成情况')
                base.add_paragraph('单位：万元')
                table=grid(base,[['项目','2038年6月末',''],['','余额','占有息债务的比例'],
                                 ['银行贷款','13','43.33'],['公司债券','12','40'],['融资租赁','5','16.67'],['合计','30','100']])
                table.cell(0,1).merge(table.cell(0,2)).text='2038年6月末'
                base.save(root/'base.docx')
                path=next(root/m['path'] for m in packet['materials'] if m['path'].endswith('.xlsx'))
                book=load_workbook(path)
                sheet=book['合并资产负债表']
                for label,now,prior in [('短期借款',7,5),('一年内到期的非流动负债',14,10),('长期借款',8,6),
                                          ('应付债券',9,7),('长期应付款',7,4),('所有者权益合计',63,75)]:
                    sheet.append([label,now*10000,prior*10000])
                book.save(path)
                note=Document()
                note.add_paragraph(ISSUER+'2038年1-9月财务报表附注')
                note.add_paragraph('五、合并财务报表项目附注')
                note.add_paragraph('资产负债表项目“期末”指'+definition+'数据，金额单位为人民币万元。')
                for title,rows in [
                    ('（一）短期借款',[['借款单位','贷款单位','余额'],['借方甲','青江银行','7']]),
                    ('（二）长期借款',[['借款单位','贷款单位','借款余额','一年内到期的非流动负债','期末净额'],
                                 ['借方乙','雪河银行','11','3','8']]),
                    ('（三）一年内到期的非流动负债',[['项目','期末余额'],['一年内到期的长期借款','3'],
                                 ['一年内到期的应付债券','6'],['一年内到期的长期应付款-应付融资租赁款','4'],['应付利息','1'],['合计','14']]),
                    ('（四）应付债券',[['债券名称','一年内到期非流动负债','期末余额'],['青江公司债券','6','9']]),
                    ('（五）长期应付款',[['项目','期末余额'],['长期应付款','4'],['专项应付款','3']])]:
                    note.add_paragraph(title)
                    grid(note,rows)
                grid(note,[['项目','期末余额'],['青江公司融资租赁','4']])
                note.save(root/'debt-note.docx')
                packet['materials'].append(dict(path='debt-note.docx',role='notes'))
                for m in packet['materials']:
                    m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
                packet['baseline_sha256']=packet['materials'][0]['sha256']
                (root/'input.json').write_text(json.dumps(packet),encoding='utf8')
                reports=ob.prepare(root)
                ops=json.loads((root/reports['plan']).read_bytes())['operations']
                apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                read=ob.FinalLocations(root/'clean.docx',ops).read
                current_ratio=annual_ratio.removesuffix('/2')+'/1'
                self.assertEqual('未核实' in read(current_ratio.replace('/6/1','/3/1')),unverified)
                self.assertEqual('未核实' in read(current_ratio),unverified)
                if not unverified:
                    self.assertEqual(read(current_ratio.replace('/6/1','/3/1')),'42')
                    self.assertEqual(read(current_ratio),'40.00')
                result=ob.verify(root,root/'clean.docx')
                self.assertTrue(result['ok'],result['issues'])
                if unverified:
                    detail=next(p['disclosure'] for p in result['pending'] if p.get('disclosure') and '按表下公式' in p['disclosure'] and definition in p['disclosure'])
                    for shown in ('14.00万元','1.00万元','41.00万元','42.00万元','40.00%','4.00万元','2038-09-30','待核实'):
                        self.assertIn(shown,detail)
                    self.assertIn(detail,[p.text for p in Document(root/'clean.docx').paragraphs])

    def test_maturity_table_and_prose_keep_historical_disagreement_and_attach_period_to_subtotals(self):
        labels=('银行贷款','融资租赁','合计')
        def amounts(*values):
            return {k: Decimal(v)*10000 for k,v in zip(labels,values)}
        models=((amounts(50,10,100),amounts(70,23,143)),(amounts(18,7,25),amounts(44,3,67)))
        # Isolate maturity rendering from the separate contract-identity/tenor tests.
        with tempfile.TemporaryDirectory() as folder, patch('bondbuddy_file_authoring.direct_debt_tenor.values',return_value=models):
            root=Path(folder)
            paths,ops=rendered(root,'2034年6月31日',maturity=True)
            read=ob.FinalLocations(paths[-1],ops).read
            self.assertEqual(read('docx/p/13'),MATURITY)
            self.assertEqual(read('docx/t/12/2/1'),'本期未核实（原2034-04-30列示18.00）')
            self.assertEqual(read('docx/t/12/3/3'),'本期未核实（原2034-04-30列示10.00）')
            result=ob.verify(root,paths[-1])
            self.assertTrue(result['ok'],result['issues'])
            paragraphs={p.text for p in Document(paths[-1]).paragraphs}
            statements={p['location']:p['disclosure'] for p in result['pending']
                        if p.get('reason')=='debt_component_period_unverified' and p['location'].startswith('docx/p/')}
            for loc in ('docx/p/11','docx/p/13'):
                actual=statements[loc]
                self.assertIn(actual,paragraphs)
                for value in ('143.00万元','67.00万元','2034年6月31日','2034-09-30','待核实'):
                    self.assertIn(value,actual)
            self.assertIn('25.40万元',statements['docx/p/13'])
            self.assertIn('25.00万元',statements['docx/p/13'])
            for value in ('100.00万元','25.40%','25.00%','原列占比'):
                self.assertIn(value,statements['docx/p/13'])

    def test_components_and_derived_debt_require_their_own_reporting_date(self):
        for definition, dated_bank, conflict in [('2034年6月31日', False, True),
                                                   ('2034年6月31日', True, True),
                                                   ('2034年9月30日', False, False)]:
            with self.subTest(definition=definition, dated_bank=dated_bank), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                paths, ops = rendered(root, definition, dated_bank=dated_bank)
                self.assertEqual(verify_protected_edits(*paths, 'QA', ops)['status'], 'passed')
                read = ob.FinalLocations(paths[-1], ops).read
                self.assertEqual(read('docx/p/8'), LEASE)
                self.assertEqual(read('docx/t/7/5/1'), '143.00')
                self.assertEqual('未核实' in read('docx/t/7/3/1'), conflict)
                self.assertEqual('未核实' in read('docx/t/7/2/1'), conflict and not dated_bank)
                self.assertEqual(read('docx/p/9'), BANK if conflict and not dated_bank else BANK.replace('4月末', '9月末').replace('50.00','70.00'))
                result = ob.verify(root, paths[-1])
                self.assertTrue(result['ok'], result['issues'])
                disclosed = [p['disclosure'] for p in result['pending']
                             if p.get('reason')=='debt_component_period_unverified' and p['location'].startswith('docx/p/')]
                self.assertEqual(bool(disclosed), conflict)
                if conflict:
                    lease = next(p for p in disclosed if '设备融资租赁' in p)
                    for value in (definition, '2034-09-30', '23.00万元', '3.00万元', '20.00万元'):
                        self.assertIn(value, lease)
                    paragraphs = [p.text for p in Document(paths[-1]).paragraphs]
                    self.assertTrue(all(p in paragraphs for p in disclosed))
                    self.assertFalse(any('2034-09-30，发行人合并口径融资租赁余额（含一年内到期部分）为23.00万元' in p for p in paragraphs))
