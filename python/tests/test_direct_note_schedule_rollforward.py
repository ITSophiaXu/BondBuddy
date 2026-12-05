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
    def render(self,root,data,*,expect_no_current=False):
        self.verify_root=root
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(root)
        self.files=files
        ops=json.loads((root/files['plan']).read_bytes())['operations']
        self.ledger=json.loads((root/files['ledger']).read_bytes())
        apply_protected_edits(root/'origin.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)
        result=verify(root,'clean.docx')
        if expect_no_current:
            self.assertFalse(result['ok'])
            self.assertEqual(result['issues'],[{'code':'no_verified_current_period_edits'}])
            self.assertEqual(ops,[])
        else:
            self.assertTrue(result['ok'],result['issues'])
        self.doc=Document(root/'clean.docx')
        return ops

    def job(self,bad=None,ranked=False,*,independent_actual=False,expect_no_current=False,conflicting_aging=False):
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
        cols=['单位名称','期末余额','占应收账款期末余额合计数的比例','坏账准备']
        names=['甲厂','乙厂','丙厂','丁厂','戊厂']
        if ranked:
            base.add_paragraph('表1-6 2036年6月末发行人前五名应收账款情况')
            base.add_paragraph('单位：万元、%')
            old_loss='0.50' if bad=='old-subset' else '0.03'
            old_sum='2.50' if bad=='old-subset' else '0.15'
            individual=[[n,'8.00','14.29',old_loss] for n in names]
            if bad=='old-warning':
                individual[0][3]='本期未核实（原2035-12-31列示0.03）'
            grid(base,[cols,*individual,['合计','40.00','71.43',old_sum]])
        note=Document()
        note.add_paragraph(ISSUER+'2036年1-9月财务报表附注')
        note.add_paragraph('五、合并财务报表项目附注')
        note.add_paragraph('金额单位为人民币元。')
        if conflicting_aging:
            note.add_paragraph('以下项目附注中，“期末”指2036年6月31日数据。')
        note.add_paragraph('（一）应收账款')
        if bad=='forecast-note':
            note.add_paragraph('本节以下财务数据为管理层预测数。')
        note.add_paragraph('1、按账龄披露')
        head=['账龄','期末数','年初数']
        grid(note,[head,['1年以内（含1年）','300000','400000']])
        grid(note,[head,['1年以上','500000','380000'],['小计','800000','780000'],
                   ['减：坏账准备','10000','30000'],['合计','790001' if bad=='ar' else '790000','750000']])
        if ranked:
            note.add_paragraph('2、按欠款方归集的期末余额前五名的应收账款情况：')
            members=[*names[:-1],'己厂'] if bad=='rank' else names
            individual='3000' if bad=='subset' else '500'
            total='15000' if bad=='subset' else '2501' if bad=='loss' else '2500'
            grid(note,[[*cols[:2],cols[2]+'(%)','坏账准备期末余额'],*[[n,'100000','12.50',individual] for n in members],
                       ['合计','500000','62.50',total]])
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
        if independent_actual:
            base.add_paragraph('表1-7 发行人合并利润表')
            base.add_paragraph('单位：万元')
            grid(base,[['项目','2036年1-6月','2035年度'],['营业收入','12.00','18.00']])
            actual=book.create_sheet('合并利润表')
            for row in [[actual.title],['编制单位：'+ISSUER,'2036年1-9月','单位：元'],
                        ['项目','本期金额','上期金额'],['营业收入',160000,145000]]:
                actual.append(row)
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
        if conflicting_aging:
            rule=root/'method.md'
            rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        ops=self.render(root,data,expect_no_current=expect_no_current)
        if ranked:
            return self.doc.tables[-1],[p.text for p in self.doc.paragraphs]
        return self.doc.tables[1],self.doc.tables[2],[x for x in ops if x['location'].startswith((f'docx/t/{a}/',f'docx/t/{b}/'))]

    def test_age_bands_and_other_payable_nature_derive_from_both_formal_dates(self):
        ar,ap,ops=self.job()
        self.assertEqual([r.cells[1].text for r in ar.rows],['2036年9月末','30.00','50.00','1.00','79.00'])
        self.assertEqual([r.cells[1].text for r in ap.rows],['2036年9月末','81.00','4.00','85.00'])
        self.assertEqual([r.cells[1].text for r in self.doc.tables[3].rows],['2036年9月末','15.00','16.00','2.00','29.00'])
        self.assertEqual([r.cells[1].text for r in self.doc.tables[4].rows],['2036年9月末','2.00','1.00','85.00','88.00'])
        self.assertEqual([r.cells[2].text for r in ar.rows],['2035年末','40.00','38.00','3.00','75.00'])
        self.assertTrue(all(any('#xlsx/' in ref for ref in op['evidence']) and any('quarter.docx#docx/t/' in ref for ref in op['evidence']) for op in ops))

    def test_age_bands_and_allowances_keep_their_own_cutoff_across_pages(self):
        ar,_,_=self.job(conflicting_aging=True)
        other=self.doc.tables[3]
        self.assertEqual([ar.cell(4,1).text,other.cell(4,1).text],['79.00','29.00'])
        self.assertEqual([ar.cell(1,1).text,ar.cell(3,1).text,other.cell(1,1).text,other.cell(3,1).text],
                         [f'本期未核实（原2036-06-30列示{x}）' for x in ('23.00','2.00','12.00','2.00')])
        notes=[p.text for p in self.doc.paragraphs if '本表分项期间说明' in p.text]
        for account,first,allowance in [('应收账款','300,000.00','10,000.00'),('其他应收款','150,000.00','20,000.00')]:
            matched,=[n for n in notes if f'附注表列{account}／' in n]
            self.assertIn('2036年6月31日',matched)
            self.assertIn(first+'元',matched)
            self.assertIn(allowance+'元',matched)
            self.assertIn('坏账准备',matched)
            self.assertNotIn('年初数',matched)
            self.assertNotIn('／合计',matched)
            self.assertTrue(any(g.get('disclosure')==matched for g in verify(self.verify_root,'clean.docx')['pending']))

        ar,_,_=self.job('target-present',conflicting_aging=True)
        self.assertEqual(ar.cell(0,1).text,'2036年6月末')
        self.assertEqual(ar.cell(1,1).text,'23.00')
        self.assertEqual(ar.cell(1,3).text,'本期未核实（原2036-09-30列示30.00）')
        self.assertEqual(ar.cell(4,3).text,'79.00')

    def test_allowance_for_top_five_cannot_exceed_company_total(self):
        for conflict,when,old in [('subset','2036-09-30','0.15'),('loss','2036-09-30','0.15'),
                                  ('old-subset','2036-06-30','2.50'),('old-warning','2036-06-30','0.15')]:
            with self.subTest(conflict=conflict):
                table,titles=self.job(bad=conflict,ranked=True)
                self.assertTrue(any('9月末发行人前五名' in p for p in titles))
                for r in range(1,7):
                    self.assertEqual(table.cell(r,1).text,'50.00' if r==6 else '10.00')
                    self.assertEqual(table.cell(r,2).text,'62.50' if r==6 else '12.50')
                    self.assertEqual(table.cell(r,3).text.count('本期未核实'),1)
                self.assertEqual(table.cell(6,3).text,f'本期未核实（原2036-06-30列示{old}）')
                self.assertTrue(any(x.get('reason')=='ranked_allowance_control_disagreement' and x['periods']==[when]
                                    for x in self.ledger['source_issues']))
                if conflict=='old-warning':
                    self.assertEqual(table.cell(1,3).text,'本期未核实（原2035-12-31列示0.03）')
                    table.cell(1,3).text='0.03'
                    self.doc.save(self.verify_root/'tampered.docx')
                    self.assertFalse(verify(self.verify_root,'tampered.docx')['ok'])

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
                ar,_,_=self.job(case,independent_actual=case=='forecast-book')
                self.assertEqual(ar.cell(0,1).text,'2036年6月末')
                self.assertEqual(ar.cell(1,1).text,'23.00')
                if case=='forecast-book':
                    self.assertEqual([row.cells[1].text for row in self.doc.tables[0].rows],
                                     ['2036年6月末','54.00','24.00','58.00'])
                    self.assertEqual([row.cells[1].text for row in self.doc.tables[-1].rows],
                                     ['2036年1-9月','16.00'])

    def test_only_forecast_controls_leave_the_original_untouched_and_fail_delivery(self):
        ar,_,_=self.job('forecast-book',expect_no_current=True)
        self.assertEqual(ar.cell(0,1).text,'2036年6月末')
        self.assertEqual(ar.cell(1,1).text,'23.00')
        self.assertEqual([row.cells[1].text for row in self.doc.tables[0].rows],
                         ['2036年6月末','54.00','24.00','58.00'])

    def test_ranked_customer_amount_share_and_allowance_require_the_same_five_parties(self):
        table,paragraphs=self.job(ranked=True)
        self.assertTrue(any('2036年9月末发行人前五名' in p for p in paragraphs))
        self.assertEqual([c.text for c in table.rows[1].cells],['甲厂','10.00','12.50','0.05'])
        self.assertEqual([c.text for c in table.rows[-1].cells],['合计','50.00','62.50','0.25'])
        table,paras=self.job('rank',ranked=True)
        self.assertTrue(any('2036年6月末发行人前五名' in p for p in paras))
        self.assertEqual(table.cell(1,1).text,'8.00')

    def projects(self,conflict=None,construction=False,*,cutoff=None):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        origin=Document()
        origin.add_paragraph(ISSUER)
        origin.add_paragraph('本募集说明书的财务数据均为合并口径。')
        origin.add_paragraph('表2-1 发行人合并资产负债表')
        origin.add_paragraph('单位：万元')
        grid(origin,[['项目','2034年4月末','2033年末'],['存货','10.00','9.00'],['在建工程','4.00','2.50']])
        origin.add_paragraph('表2-2 截至2034年4月末发行人开发成本构成情况')
        origin.add_paragraph('单位：万元')
        project_rows=[['','项目名称','预计投资总额','期末余额','年初余额'],['1','同名工程','3.00','2.00','1.00'],
                      ['2','同名工程','5.00','4.00','3.00'],['3','收尾工程','2.00','0.00','2.00'],['','合计','10.00','6.00','6.00']]
        if conflict=='extra':
            for row,val in zip(project_rows,['本期增加开发支出','1.00','1.00','0.00','2.00']):
                row.append(val)
        grid(origin,project_rows)
        if construction:
            origin.add_paragraph('表2-3 发行人最近两年及一期末在建工程构成情况')
            origin.add_paragraph('单位：万元')
            construction_rows=[['序号','项目','2034年4月末','2033年末','2032年末'],
                 ['1','旧项目','2.00','1.00','0.50'],['2','在建厂房','1.00','1.00','1.00'],
                 ['3','零星工程','1.00','0.50','0.30'],['','合计','4.00','2.50','1.80']]
            if conflict in ('build-target','build-target-control'):
                for row,value in zip(construction_rows,['2034年8月末','0.50','31.00','1.50','6.50']):
                    row.append(value)
            idx=grid(origin,construction_rows)
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        note.add_paragraph('（一）存货')
        if cutoff:
            note.add_paragraph('以下项目附注中，“期末”指2034年6月31日数据。')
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
        if cutoff:
            for tab in note.tables[-2:]:
                for row in tab.rows[1:]:
                    if row.cells[2].text:
                        row.cells[2].text+='.00'
            if cutoff=='local':
                note.add_paragraph('上表期末余额指2034年8月31日。')
        if construction:
            note.add_paragraph('（二）在建工程')
            note.add_paragraph('1、在建工程明细')
            for h,data in [('期末余额',[('在建厂房','20000'),('园区和校舍建设','30000'),('零星工程','15000'),('合计','65001' if conflict in ('build','build-target-control') else '65000')]),
                           ('年初余额',[('旧项目','10000'),('在建厂房','10000'),('零星工程','5000'),('合计','25000')])]:
                grid(note,[['项目',h,'',''],['','账面余额','减值准备','账面价值'],*[[name,val,'',val] for name,val in data]])
        book=Workbook(); sheet=book.active; sheet.title='合并资产负债表'
        for row in [[sheet.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],['项目','期末余额','年初余额'],
                    ['存货','105000','90000'],['在建工程','65000','25000']]:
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
        if cutoff:
            rule=root/'method.md'
            rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        ops=self.render(root,data)
        if construction:
            return self.doc.tables[-1],self.ledger,[o for o in ops if o["location"].startswith(f"docx/t/{idx}/")]
        return self.doc.tables[1],[p.text for p in self.doc.paragraphs]

    def test_development_cost_blank_and_subtotal_inherit_the_project_column_date(self):
        table,paragraphs=self.projects(cutoff='chapter')
        self.assertEqual([table.cell(r,3).text for r in (1,2,3,4)],
                         ['本期未核实（原2034-04-30列示'+v+'）' for v in ('2.00','4.00','0.00','6.00')])
        pending=[o['gap_summary'] for o in self.ledger['obligations'] if o.get('gap_summary')]
        for words in [('收尾工程','空白','0.00元'),('开发成本','合计','80,000.00元','105,000.00元','6月31日')]:
            self.assertTrue(any(all(t in p for t in words) and p in paragraphs for p in pending),words)
        table,_=self.projects(cutoff='local')
        self.assertEqual(table.cell(1,3).text,'3.00')
        self.assertIn('本期未核实',table.cell(2,3).text)
        self.assertEqual(table.cell(4,3).text,'8.00')
        # Its blank still depends on the undated amount of the other same-name project.
        self.assertIn('本期未核实',table.cell(3,3).text)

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

    def test_construction_rolls_only_named_projects_and_adds_new_current_rows_without_inventing_history(self):
        table,builder,ops=self.projects(construction=True)
        self.assertEqual(table.cell(0,2).text,'2034年8月末')
        self.assertIn('本期未核实',table.cell(1,2).text)
        self.assertEqual(table.cell(1,3).text,'1.00')
        self.assertEqual(table.cell(2,2).text,'2.00')
        self.assertEqual(table.cell(3,2).text,'1.50')
        self.assertEqual([c.text for c in table.rows[4].cells],['4','园区和校舍建设','3.00','原表未单列','原表未单列'])
        self.assertEqual([c.text for c in table.rows[5].cells],['','合计','6.50','2.50','1.80'])
        from bondbuddy_file_authoring.direct_note_schedule_rollforward import verify_added_row
        op,=[o for o in ops if o['kind']=='insert_row']
        expected=next(o for o in builder['obligations'] if o['id']==op['obligation_id'])
        self.assertTrue(verify_added_row(expected,expected,op,op['cells']))
        forged=[*op['cells']];forged[2]='9.00'
        self.assertFalse(verify_added_row(expected,{**expected,'cells':forged},{**op,'cells':forged},forged))
        ledger=json.loads((self.verify_root/self.files['ledger']).read_bytes())
        plan=json.loads((self.verify_root/self.files['plan']).read_bytes())
        next(o for o in ledger['obligations'] if o['id']==expected['id'])['cells']=forged
        next(o for o in plan['operations'] if o.get('obligation_id')==expected['id'])['cells']=forged
        (self.verify_root/self.files['ledger']).write_text(json.dumps(ledger),encoding='utf-8')
        (self.verify_root/self.files['plan']).write_text(json.dumps(plan),encoding='utf-8')
        table.cell(4,2).text='9.00'
        self.doc.save(self.verify_root/'forged.docx')
        check=verify(self.verify_root,'forged.docx')
        self.assertFalse(check['ok'])
        self.assertTrue(any(x.get('id')==expected['id'] for x in check['issues']))
        table,_,ops=self.projects(conflict='build',construction=True)
        self.assertEqual(table.cell(0,2).text,'2034年4月末')
        self.assertFalse(any(o['kind']=='insert_row' for o in ops))

    def test_existing_construction_date_retains_history_marks_conflicts_and_includes_new_disclosures(self):
        table,_,ops=self.projects(conflict='build-target',construction=True)
        self.assertEqual([x.text for x in table.rows[0].cells],
                         ['序号','项目','2034年4月末','2033年末','2032年末','2034年8月末'])
        self.assertEqual([table.cell(2,c).text for c in (2,3,4)],['1.00','1.00','1.00'])
        self.assertEqual(table.cell(1,5).text,'本期未核实（原2034-08-31列示0.50）')
        self.assertEqual(table.cell(2,5).text,'本期未核实（原2034-08-31列示31.00）')
        gaps=verify(self.verify_root,'clean.docx')['pending']
        row_text=table.cell(2,1).text
        matching=[g.get('disclosure','') for g in gaps if g['location'].endswith('/2/5')]
        self.assertTrue(any(row_text in s and '在建工程' in s and '2034年8月末' in s
                            and table.cell(2,5).text in s for s in matching),matching)
        self.assertEqual(table.cell(3,5).text,'1.50')
        self.assertEqual([c.text for c in table.rows[4].cells],['4','园区和校舍建设','原表未单列','原表未单列','原表未单列','3.00'])
        self.assertEqual(table.cell(5,5).text,'6.50')
        table.cell(2,5).text='31.00'
        self.doc.save(self.verify_root/'forged.docx')
        self.assertFalse(verify(self.verify_root,'forged.docx')['ok'])

        table,_,ops=self.projects(conflict='build-target-control',construction=True)
        self.assertTrue(all('本期未核实' in table.cell(r,5).text for r in range(1,len(table.rows))))
        self.assertFalse(any(o['kind']=='insert_row' for o in ops))
