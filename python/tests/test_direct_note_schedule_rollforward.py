import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import grid, ISSUER


class PhysicalNoteSchedules(unittest.TestCase):
    def render(self,root,data):
        self.verify_root=root
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(root)
        ops=json.loads((root/files['plan']).read_bytes())['operations']
        self.ledger=json.loads((root/files['ledger']).read_bytes())
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)
        result=verify(root,'clean.docx')
        self.assertTrue(result['ok'],result['issues'])
        self.doc=Document(root/'clean.docx')
        return ops

    def job(self,bad=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        base=Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书的财务数据均为合并口径。')
        base.add_paragraph('表1-1 发行人合并资产负债表')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2036年6月末','2035年末'],['应收账款','54.00','75.00'],['其他应收款','24.00','25.00'],['其他应付款','58.00','85.00']])
        cutoff={'asof':'截至2036年6月末','bare-date':'2036年6月末','conflict-caption':'截至2036年5月末'}.get(bad,'最近两年及一期末')
        base.add_paragraph('表1-2 '+cutoff+('发行人母公司' if bad=='owner' else '发行人')+'应收账款账龄情况')
        if bad=='forecast-old':
            base.add_paragraph('本表为管理层预测数据。')
        base.add_paragraph('单位：万元')
        age=[['账龄','2036年6月末','2035年末'],['1年以内','23.00','41.00' if bad=='prior' else '40.00'],
             ['1年以上','33.00','38.00'],['坏账准备金额','2.00','3.00'],['合计','54.00','75.00']]
        if bad in ('target-present','target-conflict'):
            for row,extra in zip(age,['2036年9月末','31.00' if bad=='target-conflict' else '30.00','50.00','1.00','79.00']):
                row.append(extra)
        a=grid(base,age)
        base.add_paragraph('表1-3 最近两年及一期末发行人按款项性质列示的其他应付款情况')
        base.add_paragraph('单位：万元')
        b=grid(base,[['项目','2036年6月末','2035年末'],['往来款','50.00','78.00'],['押金','8.00','2.00'],['合计','58.00','80.00']])
        base.add_paragraph('表1-4 最近两年及一期末发行人其他应收款账龄情况')
        base.add_paragraph('单位：万元')
        grid(base,[['账龄','2036年6月末','2035年末'],['1年以内','12.00','10.00'],['1年以上','14.00','18.00'],
                   ['坏账准备金额','2.00','3.00'],['合计','24.00','25.00']])
        base.add_paragraph('表1-5 最近两年及一期末发行人其他应付款情况')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2036年6月末','2035年末'],['应付利息','0.00','3.00'],['应付股利','0.00','2.00'],
                   ['其他应付款','58.00','80.00'],['合计','58.00','85.00']])
        note=Document()
        note.add_paragraph(ISSUER+'2036年1-9月财务报表附注')
        note.add_paragraph('五、合并财务报表项目附注')
        note.add_paragraph('金额单位为人民币元。')
        note.add_paragraph('（一）应收账款')
        if bad=='forecast-note':
            note.add_paragraph('本节以下财务数据为管理层预测数。')
        note.add_paragraph('1、按账龄披露')
        head=['账龄','期末数','年初数']
        grid(note,[head,['1年以内（含1年）','300000','400000']])
        grid(note,[head,['1年以上','500000','380000'],['小计','800000','780000'],
                   ['减：坏账准备','10000','30000'],['合计','790001' if bad=='ar' else '790000','750000']])
        note.add_paragraph('（二）其他应付款')
        grid(note,[['项目','期末余额','年初余额'],['应付利息','20000','30000'],['应付股利','10000','20000'],
                   ['其他应付款','850000','800000'],['合计','880000','850000']])
        note.add_paragraph('（1）按照款项性质列示')
        grid(note,[['款项性质','期末余额','年初余额'],['往来款','810000','780000'],['押金','40000','20000'],
                   ['合计','850000','851000' if bad=='ap' else '800000']])
        note.add_paragraph('（三）其他应收款')
        grid(note,[['项目','期末余额','年初余额'],['应收利息','',''],['应收股利','',''],['其他应收款','290000','250000'],['合计','290000','250000']])
        note.add_paragraph('（1）按账龄披露')
        grid(note,[head,['1年以内','150000','100000'],['1年以上','160000','180000'],['小计','310000','280000'],
                   ['减：坏账准备','20000','30000'],['合计','290000','250000']])
        book=Workbook(); sheet=book.active; sheet.title='合并资产负债表'
        for row in [[sheet.title],*([['本表为管理层预测数据。']] if bad=='forecast-book' else []),
                    ['编制单位：'+ISSUER,'2036年9月末','单位：元'],['项目','期末余额','年初余额'],
                    ['应收账款','790000','750000'],['其他应收款','290000','250000'],['其他应付款','880000','850000']]:
            sheet.append(row)
        mats=[]
        for file,role,obj in [('origin.docx','historical',base),('quarter.docx','notes',note),('book.xlsx','financial',book)]:
            path=root/file
            obj.save(path)
            mats.append(dict(path=file,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2036-06-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,
                      details=dict(target_reporting_periods=[dict(end='2036-09-30',scope='consolidated')])))
        ops=self.render(root,data)
        return self.doc.tables[1],self.doc.tables[2],[x for x in ops if x['location'].startswith((f'docx/t/{a}/',f'docx/t/{b}/'))]

    def test_age_bands_and_other_payable_nature_derive_from_both_formal_dates(self):
        ar,ap,ops=self.job()
        self.assertEqual([r.cells[1].text for r in ar.rows],['2036年9月末','30.00','50.00','1.00','79.00'])
        self.assertEqual([r.cells[1].text for r in ap.rows],['2036年9月末','81.00','4.00','85.00'])
        self.assertEqual([r.cells[1].text for r in self.doc.tables[3].rows],['2036年9月末','15.00','16.00','2.00','29.00'])
        self.assertEqual([r.cells[1].text for r in self.doc.tables[4].rows],['2036年9月末','2.00','1.00','85.00','88.00'])
        self.assertEqual([r.cells[2].text for r in ar.rows],['2035年末','40.00','38.00','3.00','75.00'])
        self.assertTrue(all(any('#xlsx/' in ref for ref in op['evidence']) and any('quarter.docx#docx/t/' in ref for ref in op['evidence']) for op in ops))

    def test_broken_note_net_opening_comparison_and_parent_do_not_roll(self):
        for conflict in ('ar','prior','owner','ap'):
            with self.subTest(conflict=conflict):
                ar,ap,_=self.job(conflict)
                self.assertEqual((ap if conflict=='ap' else ar).cell(0,1).text,'2036年6月末')

    def test_explicit_cutoff_moves_with_the_column_and_conflicting_dates_remain_historical(self):
        for case in ('asof','bare-date','conflict-caption'):
            with self.subTest(case=case):
                ar,_,_=self.job(case)
                titles=[p.text for p in self.doc.paragraphs if p.text.startswith('表1-2')]
                self.assertEqual(len(titles),1)
                self.assertIn('2036年5月末' if case=='conflict-caption' else '2036年9月末',titles[0])
                self.assertEqual(ar.cell(0,1).text,'2036年6月末' if case=='conflict-caption' else '2036年9月末')
                self.assertEqual(ar.cell(1,1).text,'23.00' if case=='conflict-caption' else '30.00')

    def test_existing_target_column_is_retained_and_checked_without_redating_the_old_one(self):
        for case in ('target-present','target-conflict'):
            with self.subTest(case=case):
                ar,_,_=self.job(case)
                self.assertEqual([c.text for c in ar.rows[0].cells],['账龄','2036年6月末','2035年末','2036年9月末'])
                self.assertEqual(ar.cell(1,1).text,'23.00')
                self.assertEqual(ar.cell(1,3).text,'本期未核实（原2036-09-30列示31.00）' if case=='target-conflict' else '30.00')
                field='note_existing_target_conflicts' if case=='target-conflict' else 'note_existing_target_verified'
                self.assertTrue(any(x.get('target_check')==field for x in self.ledger['obligations']))
                if case=='target-conflict':
                    self.assertTrue(any(x.get('reason')==field and len(x['conflicting_cells'])==1 for x in self.ledger['source_issues']))
                    for altered in ('31.00','已经核实（原2036-09-30列示31.00）'):
                        ar.cell(1,3).text=altered
                        self.doc.save(self.verify_root/'tampered.docx')
                        check=verify(self.verify_root,'tampered.docx')
                        self.assertFalse(check['ok'])
                        self.assertTrue(any(i.get('location','').endswith('/1/3') for i in check['issues']))

    def test_forecast_basis_in_either_disclosure_or_its_workbook_control_cannot_roll_actuals(self):
        for case in ('forecast-old','forecast-note','forecast-book'):
            with self.subTest(case=case):
                ar,_,_=self.job(case)
                self.assertEqual(ar.cell(0,1).text,'2036年6月末')
                self.assertEqual(ar.cell(1,1).text,'23.00')

    def projects(self,conflict=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        origin=Document()
        origin.add_paragraph(ISSUER)
        origin.add_paragraph('本募集说明书的财务数据均为合并口径。')
        origin.add_paragraph('表2-1 发行人合并资产负债表')
        origin.add_paragraph('单位：万元')
        grid(origin,[['项目','2034年4月末','2033年末'],['存货','10.00','9.00']])
        origin.add_paragraph('表2-2 截至2034年4月末发行人开发成本构成情况')
        origin.add_paragraph('单位：万元')
        project_rows=[['','项目名称','预计投资总额','期末余额','年初余额'],['1','同名工程','3.00','2.00','1.00'],
                      ['2','同名工程','5.00','4.00','3.00'],['3','收尾工程','2.00','0.00','2.00'],['','合计','10.00','6.00','6.00']]
        if conflict=='extra':
            for row,val in zip(project_rows,['本期增加开发支出','1.00','1.00','0.00','2.00']):
                row.append(val)
        grid(origin,project_rows)
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        note.add_paragraph('（一）存货')
        note.add_paragraph('1、存货分类')
        for day,component,total in [('期末余额','80000','105000'),('年初余额','60000','90000')]:
            grid(note,[['项目',day,'',''],['','账面余额','跌价准备','账面价值'],
                       ['开发成本',component,'',component],['原材料',str(int(total)-int(component)),'',str(int(total)-int(component))],
                       ['合计',total,'',total]])
        note.add_paragraph('2、开发成本')
        head=['项目名称','预计投资总额（万元）','期末余额','年初余额']
        grid(note,[head,['同名工程','5.00','50000','30000']])
        grid(note,[head,['同名工程','5.00' if conflict=='duplicate' else '3.00','30000','10000'],
                   ['收尾工程','2.00','','20000'],['合计','10.00','80001' if conflict=='control' else '80000','60000']])
        book=Workbook(); sheet=book.active; sheet.title='合并资产负债表'
        for row in [[sheet.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],['项目','期末余额','年初余额'],['存货','105000','90000']]:
            sheet.append(row)
        mats=[]
        for name,role,obj in [('origin.docx','historical',origin),('quarter.docx','notes',note),('book.xlsx','financial',book)]:
            path=root/name;obj.save(path)
            mats.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2034-04-30',scope='consolidated')]
        mats[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(materials=mats,input_hash='d'*64,baseline_path='origin.docx',baseline_sha256=mats[0]['sha256'],
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,
                      details=dict(target_reporting_periods=[dict(end='2034-08-31',scope='consolidated')])))
        self.render(root,data)
        return self.doc.tables[1],[p.text for p in self.doc.paragraphs]

    def test_project_identity_includes_budget_and_blank_is_not_a_published_zero(self):
        table,paragraphs=self.projects()
        self.assertTrue(any('2034年8月末发行人开发成本' in p for p in paragraphs))
        self.assertEqual([table.cell(i,3).text for i in (1,2,4)],['3.00','5.00','8.00'])
        self.assertIn('本期未核实',table.cell(3,3).text)
        self.assertEqual(table.cell(3,4).text,'2.00')
        for conflict in ('duplicate','control'):
            table,paras=self.projects(conflict)
            self.assertTrue(any('2034年4月末发行人开发成本' in p for p in paras))
            self.assertEqual(table.cell(4,3).text,'6.00')

    def test_project_flow_column_keeps_entire_original_cutoff_and_all_figures(self):
        table,paragraphs=self.projects('extra')
        self.assertTrue(any('2034年4月末发行人开发成本' in p for p in paragraphs))
        self.assertEqual([r.cells[3].text for r in table.rows],['期末余额','2.00','4.00','0.00','6.00'])
        self.assertEqual([r.cells[5].text for r in table.rows],['本期增加开发支出','1.00','1.00','0.00','2.00'])
