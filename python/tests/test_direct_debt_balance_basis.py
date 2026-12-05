import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from docx.shared import Cm
from openpyxl import load_workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_debt_assertions import job


class DebtBalanceBasis(unittest.TestCase):
    def test_only_a_comparable_formal_total_can_explain_an_unclassified_carrying_amount(self):
        baseline='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'
        for balances,expected_difference in [([],None),([151],8)]:
            with self.subTest(balances=balances), tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                files,_,_=job(root,[baseline],perimeter=False)
                book=load_workbook(root/'quarter.xlsx')
                sheet=book.active
                sheet.append(['有息债务本金总额',160,122])
                for value in balances:
                    sheet.append(['有息负债合计',value,120])
                book.save(root/'quarter.xlsx')
                packet=json.loads((root/'input.json').read_bytes())
                item=next(m for m in packet['materials'] if m['path']=='quarter.xlsx')
                item['sha256']=hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
                (root/'input.json').write_text(json.dumps(packet),encoding='utf-8')
                report=prepare(root)
                ops=json.loads((root/report['plan']).read_bytes())['operations']
                apply_protected_edits(*files,'QA',ops)
                check=verify(root,files[-1])
                self.assertTrue(check['ok'],check['issues'])
                doc=Document(files[-1])
                text=''.join(p.text for p in doc.paragraphs)
                self.assertNotIn('差额17.00万元的融资类别',text)
                self.assertIn('本金总额为160.00万元',text)
                self.assertTrue(any('本金总额为160.00万元' in p.get('disclosure','') for p in check['pending']))
                self.assertIn('账面余额',text)
                if expected_difference is None:
                    self.assertIn('未核实',doc.tables[1].cell(5,1).text)
                else:
                    self.assertIn(f'差额{expected_difference:.2f}万元的融资类别待核实',text)
                    self.assertEqual('151.00',doc.tables[1].cell(5,1).text)

    def test_discount_and_premium_use_the_carrying_amount_in_the_financing_subtotal(self):
        baseline='截至2034年4月末，发行人有息负债余额为100.00万元，占总负债的比例为50.00%。'
        for face,amortisation in [('52','-2'),('48','2'),('50','0')]:
            with self.subTest(face=face), tempfile.TemporaryDirectory() as folder:
                root=Path(folder)
                files,_,_=job(root,[baseline],perimeter=False)
                note=Document(root/'note0.docx')
                table=next(t for t in note.tables if t.cell(0,0).text=='债券名称')
                for label,value in [('面值',face),('溢折价摊销',amortisation)]:
                    table.add_column(Cm(2))
                    table.rows[0].cells[-1].text=label
                    table.rows[1].cells[-1].text=value
                note.save(root/'note0.docx')
                packet=json.loads((root/'input.json').read_bytes())
                item=next(m for m in packet['materials'] if m['path']=='note0.docx')
                item['sha256']=hashlib.sha256((root/item['path']).read_bytes()).hexdigest()
                (root/'input.json').write_text(json.dumps(packet),encoding='utf-8')
                report=prepare(root)
                ops=json.loads((root/report['plan']).read_bytes())['operations']
                apply_protected_edits(*files,'QA',ops)
                self.assertEqual(verify_protected_edits(*files,'QA',ops)['status'],'passed')
                check=verify(root,files[-1])
                self.assertTrue(check['ok'],check['issues'])
                disclosure,=[p['disclosure'] for p in check['pending']
                             if p.get('reason')=='issuer_debt_perimeter_unverified' and p.get('disclosure')
                             and '占总负债的比例' in p['disclosure']]
                self.assertIn(disclosure,[p.text for p in Document(files[-1]).paragraphs])
                self.assertIn('账面余额合计143.00万元',disclosure)
                self.assertNotIn('本金合计',disclosure)
                self.assertIn('待核实',disclosure)
