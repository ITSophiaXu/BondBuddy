import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from docx import Document
from docx.shared import Cm
from openpyxl import load_workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_debt_perimeter import published_totals
from bondbuddy_file_authoring.direct_source_facts import word_content
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_debt_assertions import ISSUER,grid,job


class DebtBalanceBasis(unittest.TestCase):
    def test_caption_column_and_local_note_bind_the_basis_of_each_physical_total(self):
        title='截至2034年9月末发行人合并有息债务期限结构表'
        cols=['全部','一年内到期']
        principal='注：本表金额为合同未偿本金。'
        values={'interest':{960000},'current':{250000}}
        book={'interest':{960000,1000000},'current':{250000,300000}}
        distinct={**values,'interest_principal':{1000000},'current_principal':{300000}}
        cases=[(title,cols,[principal],False,distinct),
               (title+'（合同未偿本金口径）',cols,[],False,distinct),
               (title,['全部合同未偿本金','一年内到期合同未偿本金'],[],False,distinct),
               (title,['全部账面余额','一年内到期本金'],[],False,
                {'interest':book['interest'],'current':values['current'],'current_principal':{300000}}),
               (title,[cols,['账面余额','合同未偿本金']],[],False,
                {'interest':book['interest'],'current':values['current'],'current_principal':{300000}}),
               (title,cols,[],True,book),
               (title,cols,['注：下表金额为合同未偿本金。'],False,book),
               (title,cols,[principal,'说明：本表按账面余额列示。'],False,values),
               (title,cols,['注：本表中青屿银行贷款的统计金额为合同未偿本金。'],False,values),
               (title,cols,['说明：本表金额是否按合同未偿本金列示尚待核对。'],False,values),
               (title+'（账面余额口径）',cols,[principal],False,values)]
        for caption,headers,footnotes,previous,expected in cases:
            with self.subTest(caption=caption,headers=headers,footnotes=footnotes,previous=previous), tempfile.TemporaryDirectory() as work:
                root=Path(work)
                doc=Document()
                doc.add_paragraph(ISSUER+'2034年1-9月财务报表附注')
                doc.add_paragraph('五、合并财务报表项目附注')
                for tenor,cash in [('',96),('一年内到期的',25)]:
                    doc.add_paragraph(f'截至2034年9月末，发行人合并口径{tenor}有息债务总额为{cash}万元。')
                if previous:
                    grid(doc,[['客户','余额'],['青屿银行','5']])
                    doc.add_paragraph('')
                    doc.add_paragraph(principal)
                    doc.add_paragraph('')
                doc.add_paragraph(caption)
                doc.add_paragraph('单位：万元')
                headings=([['项目',*headers[0]],['',*headers[1]]]
                          if isinstance(headers[0],list) else [['项目',*headers]])
                grid(doc,[*headings,['公司债券','100','30'],['合计','100','30']])
                for line in footnotes:
                    doc.add_paragraph(line)
                doc.save(root/'basis.docx')
                sources=SimpleNamespace(notes=[('basis.docx',word_content(root/'basis.docx'))],issuer=ISSUER)
                published=published_totals(sources,'2034-09-30')
                self.assertEqual({k:{n for n,_ in rows} for k,rows in published.items()},expected)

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
