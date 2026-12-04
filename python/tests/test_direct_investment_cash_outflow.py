import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_obligations import grid


class InvestmentCashOutflow(unittest.TestCase):
    def job(self,bad=''):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        issuer='合成现金流测试有限公司'
        doc=Document()
        doc.add_paragraph(issuer)
        wb=Workbook()
        before=[];after=[]
        for i,(basis,scope,invest) in enumerate((('合并','consolidated',135),('母公司','parent',58))):
            title=basis+'现金流量表'
            doc.add_paragraph('发行人'+title)
            doc.add_paragraph('单位：万元')
            hist=[['项目','2034年1-6月','2033年度'],['投资活动现金流入小计','200.00','260.00'],
                  ['购建固定资产、无形资产和其他长期资产所支付的现金','11.00','25.00'],
                  ['投资支付的现金等其他现金流出','77.00','80.00'],['取得子公司及其他营业单位支付的现金净额','2.00','3.00'],
                  ['支付其他与投资活动有关的现金','5.00','4.00'],['投资活动现金流出小计','95.00','112.00'],
                  ['投资活动产生的现金流量净额','105.00','148.00']]
            if bad=='history': hist[6][2]='114.00'
            if scope=='parent':
                hist[1][2]='—'
                hist[7][2]='-112.00'
            annotations={'parent-header':'母公司口径','consolidated-header':'合并口径',
                         'forecast-header':'管理层预测','guarantor-header':'对外担保人资料'}
            if bad in annotations:
                hist[0][1]+='（'+annotations[bad]+'）'
            if bad=='foreign-comparator':
                hist[0][2]+='（对外担保人资料）'
            grid(doc,hist)
            notes={'parent-note':'注：上表按母公司口径编制。','forecast-note':'注：本表所列数据均为管理层预测数。',
                   'matching-note':'上表按'+basis+'口径编制。'}
            if bad in notes:
                doc.add_paragraph(notes[bad])
            if bad in ('separated-note','next-caption'):
                doc.add_paragraph('表9-9 独立事项说明' if bad=='next-caption' else '各数字按照万元列示。')
                doc.add_paragraph('上表按母公司口径编制。')
            sheet=wb.active if i==0 else wb.create_sheet()
            sheet.title=title+'（管理层预测）' if bad=='book-forecast' and i else title
            pledge=4 if bad=='unallocated' else None
            total=11+invest+2+5+(pledge or 0)
            book_title='合并现金流量表' if bad=='scope' and i else title
            for row in [[book_title],['编制单位：'+issuer,'2034年1-6月' if bad=='date' else '2034年1-9月','单位：万元'],['项目','本期金额','上期金额'],
                        ['投资活动现金流入小计',300,160],['购建固定资产、无形资产和其他长期资产支付的现金',11,25],
                        ['投资支付的现金',invest,80],['△质押贷款净增加额',pledge,None],
                        ['取得子公司及其他营业单位支付的现金净额',2,3],['支付其他与投资活动有关的现金',5,4],
                        ['投资活动现金流出小计',total+1 if bad=='subtotal' else total,112],
                        ['投资活动产生的现金流量净额',301-total if bad=='net' else 300-total,48]]:
                sheet.append(row)
            before.append(dict(end='2034-06-30',scope=scope));after.append(dict(end='2034-09-30',scope=scope))
        mats=[]
        for name,role,obj in [('origin.docx','historical',doc),('books.xlsx','financial',wb)]:
            obj.save(root/name)
            mats.append(dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()))
        mats[0]['source_information']=dict(issuer_name=issuer,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='c'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=issuer,details=dict(target_reporting_periods=after)))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root);ops=json.loads((root/paths['plan']).read_bytes())['operations']
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Cash QA',ops)
        verification=verify(root,'clean.docx')
        if bad in ('forecast-header','guarantor-header','forecast-note'):
            self.assertEqual(verification['issues'],[dict(code='no_verified_current_period_edits')])
        elif bad!='date':
            self.assertTrue(verification['ok'],verification['issues'][:3])
        return Document(root/'clean.docx'),ops,root

    def test_scoped_residuals_confirm_issuer_aggregate_without_double_counting(self):
        doc,ops,root=self.job()
        for table,value in zip(doc.tables,('135.00','58.00')):
            self.assertEqual(table.cell(3,1).text,value)
            self.assertEqual(table.cell(3,2).text,'80.00')
            self.assertEqual(table.cell(3,0).text,'投资支付的现金等其他现金流出')
            op=next(o for o in ops if o['new']==value)
            self.assertTrue(any('#xlsx/' in ref for ref in op['evidence']))
            self.assertTrue(any('#docx/t/' in ref for ref in op['evidence']))
        doc.tables[0].cell(3,1).text='77.00'
        doc.save(root/'tampered.docx')
        self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_missing_historical_identity_conflicting_subtotal_and_unallocated_flow(self):
        for bad in ('history','subtotal','unallocated','net'):
            with self.subTest(bad=bad):
                doc,_,_=self.job(bad)
                self.assertTrue(all('未核实' in t.cell(3,1).text for t in doc.tables))

    def test_wrong_date_and_conflicting_issuer_statement_scopes_cannot_supply_a_current_amount(self):
        for bad in ('date','scope','book-forecast'):
            with self.subTest(bad=bad):
                doc,ops,_=self.job(bad)
                self.assertFalse(any(o['old']=='77.00' and o['new']=='58.00' for o in ops))
                self.assertTrue(all(t.cell(3,2).text=='80.00' for t in doc.tables))
                if bad=='date':
                    self.assertFalse(any(o['new'] in ('135.00','58.00') and o['old']=='77.00' for o in ops))

    def test_column_declarations_control_the_entire_cash_flow_column(self):
        for bad,expected in [('parent-header',[False,True]),('consolidated-header',[True,False]),
                             ('forecast-header',[False,False]),('guarantor-header',[False,False])]:
            with self.subTest(bad=bad):
                doc,_,_=self.job(bad)
                for t,current,valid in zip(doc.tables,('135.00','58.00'),expected):
                    self.assertIn('9月' if valid else '6月',t.cell(0,1).text)
                    self.assertEqual(t.cell(3,1).text,current if valid else '77.00')
                    self.assertEqual(t.cell(1,1).text,'300.00' if valid else '200.00')
                    self.assertEqual(t.cell(3,2).text,'80.00')
        doc,_,_=self.job('foreign-comparator')
        self.assertTrue(all('未核实' in t.cell(3,1).text for t in doc.tables))

    def test_attached_table_notes_control_both_rows_and_period_with_matching_scope_allowed(self):
        for bad,expected in [('parent-note',(False,True)),('forecast-note',(False,False)),('matching-note',(True,True)),
                             ('separated-note',(False,True)),('next-caption',(True,True))]:
            with self.subTest(bad=bad):
                doc,_,_=self.job(bad)
                for t,value,allowed in zip(doc.tables,('135.00','58.00'),expected):
                    self.assertIn('9月' if allowed else '6月',t.cell(0,1).text)
                    self.assertEqual(t.cell(3,1).text,value if allowed else '77.00')
                    self.assertEqual(t.cell(1,1).text,'300.00' if allowed else '200.00')
