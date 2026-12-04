import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER,grid


class OutstandingBonds(unittest.TestCase):
    def run_case(self,mode='ok'):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root=Path(work.name)
        d=Document()
        d.add_paragraph(ISSUER)
        d.add_paragraph('本募集说明书的财务数据均为合并口径。')
        grid(d,[['发行人/本公司/合成山湖','指',ISSUER]])
        d.add_paragraph('表2-1 发行人合并资产负债表')
        d.add_paragraph('单位：万元')
        grid(d,[['项目','2034年4月末','2033年末'],['应付债券','15.00','15.00'],['一年内到期的非流动负债','8.00','7.00']])
        current=mode in ('current_wrong','existing_gap','current_without_reconciled_note','current_unknown_issuer')
        d.add_paragraph('表2-2 截至'+('2034年8月末' if current else '2034年4月末')+'发行人存续债券情况')
        d.add_paragraph('单位：万元')
        term=('2031/2/1-2036/2/1（发行期限与本期附注所列日期不同，待核）' if mode=='resolved_term'
              else '2031/2/1-2036/2/2')
        first='本期未核实（原2034-08-31列示15.00）' if mode=='existing_gap' else '15.00'
        grid(d,[['债券名称','发行人','发行期限','发行规模','发行利率','债券净额'],
                ['合成甲债','合成山湖',term,'15.00','2.50',first],
                ['合成乙债','第三方' if mode in ('unknown_issuer','current_unknown_issuer') else '合成山湖','2032/1/1-2035/1/1','5.00','3.15','5.01' if current else '5.00'],
                ['合计','','','20.00','','20.02' if current else '20.00']])
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        note.add_paragraph('（一）一年内到期的非流动负债')
        grid(note,[['项目','期末余额','年初余额'],['一年内到期的应付债券','50100','50000'],
                   ['应付利息','29900','20000'],['合计','80000','999999' if mode=='bad_opening_due' else '70000']])
        note.add_paragraph('（二）应付债券')
        note.add_paragraph('应付债券的增减变动')
        grid(note,[['债券名称','面值','发行日期','债券期限','发行金额','年初余额（含一年内到期）'],
                   ['合成甲债','150000','2037-1-1' if mode=='future_issue' else '2031-2-1','2031/2/1-2036/2/1','150000','150000'],
                   ['合成乙债','50000','2032-1-1','2032/1/1-2035/1/1','50000','50000'],
                   ['合计','200000','—','—','200000','200000']])
        head=['债券名称','本期发行','溢折价摊销','本期偿还','一年内到期非流动负债','期末余额']
        note.add_paragraph('接上表：（续）')
        grid(note,[head,['合成甲债','','100','','','150101' if mode=='shift' else '150100']])
        note.add_paragraph('接上表：（续）')
        grid(note,[head,['合成乙债','','100','','50100',''],['合计','','200','','50100',
                   '199999' if mode=='current_without_reconciled_note' else '150100']])
        wb=Workbook()
        s=wb.active;s.title='合并资产负债表'
        for r in [[s.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],['项目','期末余额','年初余额'],
                  ['应付债券','150100','150000'],['一年内到期的非流动负债','80000','70000']]:
            s.append(r)
        mats=[]
        for name,role,obj in [('origin.docx','historical',d),('note.docx','notes',note),('actual.xlsx','financial',wb)]:
            p=root/name;obj.save(p)
            mats.append(dict(path=name,role=role,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        before=[dict(end='2034-04-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end='2034-08-31',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        ops=json.loads((root/paths['plan']).read_bytes())['operations']
        clean=root/'clean.docx'
        apply_protected_edits(root/'origin.docx',root/'marked.docx',clean,'Synthetic QA',ops)
        result=verify(root,clean)
        self.assertTrue(result['ok'],result['issues'])
        return root,Document(clean)

    def test_net_balance_includes_both_maturities_and_preserves_original_terms(self):
        root,d=self.run_case()
        self.assertIn('表2-2 截至2034年8月末发行人存续债券情况',[p.text for p in d.paragraphs])
        table=d.tables[-1]
        self.assertEqual([row.cells[-1].text for row in table.rows[1:]],['15.01','5.01','20.02'])
        self.assertTrue(table.cell(1,2).text.startswith('2031/2/1-2036/2/2'))
        self.assertIn('待核',table.cell(1,2).text)
        self.assertEqual(table.cell(2,2).text,'2032/1/1-2035/1/1')
        table.cell(2,5).text='0.00'
        d.save(root/'tampered.docx')
        self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_unreconciled_rollforward_and_unidentified_borrower_preserve_date(self):
        for mode in ('shift','unknown_issuer','bad_opening_due','future_issue'):
            with self.subTest(mode=mode):
                _,d=self.run_case(mode)
                self.assertIn('表2-2 截至2034年4月末发行人存续债券情况',[p.text for p in d.paragraphs])
                self.assertEqual(d.tables[-1].cell(3,5).text,'20.00')

    def test_existing_current_amount_keeps_original_warning_without_losing_sibling_checks(self):
        for mode in ('current_wrong','existing_gap'):
            with self.subTest(mode=mode):
                root,d=self.run_case(mode)
                self.assertEqual(d.tables[-1].cell(1,5).text,'本期未核实（原2034-08-31列示15.00）')
                self.assertEqual(d.tables[-1].cell(2,5).text,'5.01')
                d.tables[-1].cell(2,5).text='4.99'
                d.save(root/'tampered.docx')
                self.assertFalse(verify(root,'tampered.docx')['ok'])

    def test_existing_bond_balances_are_marked_when_the_note_control_fails(self):
        root,d=self.run_case('current_without_reconciled_note')
        for r,v in enumerate(('15.00','5.01','20.02'),1):
            self.assertEqual(d.tables[-1].cell(r,5).text,'本期未核实（原2034-08-31列示'+v+'）')
        d.tables[-1].cell(2,5).text='5.01'
        d.save(root/'unmarked.docx')
        self.assertFalse(verify(root,'unmarked.docx')['ok'])

    def test_confirmed_original_term_clears_an_obsolete_difference_marker(self):
        root,d=self.run_case('resolved_term')
        self.assertEqual(d.tables[-1].cell(1,2).text,'2031/2/1-2036/2/1')
        self.assertEqual(d.tables[-1].cell(1,5).text,'15.01')

    def test_existing_current_schedule_with_another_borrower_marks_unverified_balances(self):
        root,d=self.run_case('current_unknown_issuer')
        table=d.tables[-1]
        self.assertEqual(table.cell(2,1).text,'第三方')
        for r,v in enumerate(('15.00','5.01','20.02'),1):
            self.assertEqual(table.cell(r,5).text,'本期未核实（原2034-08-31列示'+v+'）')
        table.cell(3,5).text='20.02'
        d.save(root/'unmarked.docx')
        self.assertFalse(verify(root,'unmarked.docx')['ok'])
