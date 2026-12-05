import hashlib
import json
import unittest
from docx import Document
from openpyxl import load_workbook
from bondbuddy_file_authoring import direct_note_period_limits as limits, direct_obligations as ob
import test_direct_component_share as fixtures
from test_direct_component_share import grid
import test_direct_payable_components as ordinary


class PayableClassificationBridges(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp
    job=ordinary.PayableComponents.job

    def fields(self,*,other_caption='按照款项性质列示',project_caption='2、专项应付款',
               history_open='4',project_flow='20000',scope='',other_open='50000',
               extra_prior='0.00',other_balance='120000',closing_marker='',project_marker='',project_second='项目乙',counterflow=False,
               historical_other_marker=''):
        self.job(calendar='资产负债表项目“期末”指2036年6月31日。')
        data=ob.load(self.root/'input.json')
        old=Document(self.root/'base.docx'); note=Document(self.root/'notes.docx')
        old.add_paragraph('本募集说明书所引财务数据均为合并口径。')
        # All values are synthetic. Both named components differ between year-end and September.
        statement=old.tables[0].add_row()
        for cell,txt in zip(statement.cells,('其他应付款','10','9','7')):cell.text=txt
        order=['项目','2036年6月末','2035年末','2034年末']
        for label,rows in [
                ('其他应付款情况',[['应付利息','-','-','-'],['应付股利','-','-','-'],
                             ['其他应付款','10','9','7'],['合计','10','9','7']]),
                ('按款项性质列示的其他应付款情况',[['往来款','4',history_open,'2'],['押金','6','5','5'],
                                        ['合计','10','9','7']]),
                ('专项应付款情况',[['项目甲','3','3','2'],['项目乙','6','4','3'],['历史项目','-',extra_prior,'-'],['合计','9','7','5']])]:
            old.add_paragraph('表2-3 发行人最近两年及一期末'+label)
            old.add_paragraph('单位：万元')
            grid(old,[order,*rows])
            if historical_other_marker and label.startswith('按款项性质'):
                old.add_paragraph(historical_other_marker)
        if scope:
            note.paragraphs[2].insert_paragraph_before(scope)
            self.summary+=1
        note.add_paragraph(project_caption)
        self.projects=grid(note,[['项目','年初余额','本年增加','本年减少','期末余额'],
                          ['项目甲','30000',project_flow,'','50000'],[project_second,'40000','10000' if counterflow else '','','40000'],
                          ['合计','70000','20000','0','90000']])
        if project_marker:note.add_paragraph(project_marker)
        note.add_paragraph('（二）其他应付款')
        self.classification=grid(note,[['项目','期末余额','年初余额'],['应付利息','',''],['应付股利','',''],
                                 ['其他应付款',other_balance,'90000'],['合计',other_balance,'90000']])
        note.add_paragraph('（1）'+other_caption)
        self.nature=grid(note,[['款项性质','期末余额','年初余额'],['往来款','70000','40000'],
                             ['押金','50000',other_open],['合计','120000','90000']])
        if closing_marker:note.add_paragraph(closing_marker)
        book=load_workbook(self.root/'book.xlsx')
        book.active.append(['其他应付款',120000.000001,90000]);book.save(self.root/'book.xlsx');book.close()
        old.save(self.root/'base.docx');note.save(self.root/'notes.docx')
        for material in data['materials']:
            material['sha256']=hashlib.sha256((self.root/material['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        job,ok,*_=ob.classify_locked_inputs(self.root,data)
        self.assertTrue(ok)
        end='2036-09-30'; fields=limits.source_columns(job.facts.component_shares,end)
        return {(t,r,c):limits.independent_source(job.facts,fields[f'notes.docx#docx/t/{t}/{r}/{c}'],end)
                for t,r,c in [(self.classification,3,1),(self.classification,4,1),
                               (self.nature,1,1),(self.nature,2,1),(self.nature,3,1),(self.summary,2,1),
                               (self.projects,1,4),(self.projects,2,4),(self.projects,3,4)]}

    def test_only_physically_cross_checked_subaccount_and_schedule_totals_are_dated(self):
        result=self.fields()
        self.assertEqual({k for k,v in result.items() if v},
                         {(self.classification,3,1),(self.classification,4,1),(self.nature,3,1),
                          (self.summary,2,1),(self.projects,3,4)})

    def test_partial_or_mismatched_independent_witness_does_not_date_its_category(self):
        for opts,side in [
                (dict(other_caption='按照款项性质列示（部分）'),'other'),
                (dict(history_open='3'),'other'),(dict(other_open='49999.99'),'other'),
                (dict(other_balance='120000.01'),'other'),
                (dict(project_caption='2、专项应付款中的部分项目'),'special'),
                (dict(project_flow='20000.01'),'special'),(dict(project_flow='未披露'),'special'),
                (dict(extra_prior='1'),'special'),(dict(extra_prior='-'),'special'),
                (dict(project_second='项目乙调整项'),'special'),
                (dict(project_flow='10000',counterflow=True),'special'),
                (dict(closing_marker='本表空白代表未披露。'),'other'),
                (dict(scope='本章以下分类只包含部分项目。'),'both')]:
            with self.subTest(opts=opts):
                result=self.fields(**opts)
                if side in ('other','both'):
                    self.assertFalse(result[self.nature,3,1])
                    self.assertFalse(result[self.classification,3,1])
                if side in ('special','both'):
                    self.assertFalse(result[self.summary,2,1])
                    self.assertFalse(result[self.projects,3,4])

    def test_local_measurement_and_report_date_qualifications_apply_only_to_their_own_table(self):
        for line,permitted in [('注：本表不得用于认定报告期归属。',False),('注：本表为评估价值，不代表账面余额。',False),
                               ('注：本表所列金额不代表账面余额。',False),('注：本表不使用公允价值，一律按账面余额列示。',True),
                               ('注：本表不得按公允价值计量，一律按账面余额列示。',True)]:
            for where in ('closing_marker','project_marker'):
                with self.subTest(line=line,where=where):
                    result=self.fields(**{where:line})
                    for pos in [(self.classification,3,1),(self.classification,4,1),(self.nature,3,1)]:
                        self.assertEqual(bool(result[pos]),where!='closing_marker' or permitted)
                    for pos in [(self.summary,2,1),(self.projects,3,4)]:
                        self.assertEqual(bool(result[pos]),where!='project_marker' or permitted)

    def test_historical_schedule_qualification_applies_to_its_own_comparative_only(self):
        for line,permitted in [('注：本表不得用于认定报告期归属。',False),('注：本表不使用公允价值，一律按账面余额列示。',True)]:
            with self.subTest(line=line):
                result=self.fields(historical_other_marker=line)
                self.assertEqual(tuple(bool(result[p]) for p in
                                     ((self.classification,3,1),(self.classification,4,1),(self.nature,3,1))),(permitted,)*3)
                self.assertTrue(result[self.summary,2,1] and result[self.projects,3,4])

    def test_scoped_report_date_basis_and_express_prohibitions(self):
        examples=[
            ('本章各分类表不得用于认定分类或明细的报告期归属。',False,False),
            ('本章各分类表期末余额均为2036年8月31日；不使用九月末数据。',False,False),
            ('计量政策：以下分类表按公允价值列示。',False,False),
            ('披露口径：以下分类只包含部分项目。',False,False),
            ('本章各分类表采用母公司口径。',False,False),
            ('本章各分类表的编制单位为另一公司有限公司。',False,False),
            ('本章各分类表不使用公允价值，一律按账面余额列示。',True,True),
            ('本章存货分类表仅列示部分项目。',True,True),
            ('本章其他应付款分类表仅列示部分项目。',False,True),
            ('本章存货分类表仅列示部分项目。本章其他应付款分类表按公允价值列示。',False,True),
            ('披露范围：以下分类表仅列示部分项目。',False,False),
            ('下列项目附注中，“期末”指2036年6月31日数据。',True,True),
            ('本章存货分类表仅列示部分项目；其他应付款分类表不得用于认定报告期归属。',False,True),
            ('本章存货分类表仅列示部分项目；其他应付款分类不得用于认定报告期归属。',False,True),
            ('本章各分类表期末余额指2036年6月31日。',False,False),
            ('本章各分类表期末余额均为2036年9月30日。',True,True),
        ]
        for line,other,special in examples:
            with self.subTest(line=line):
                result=self.fields(scope=line)
                self.assertEqual([bool(result[key]) for key in [(self.classification,3,1),(self.nature,3,1),
                                 (self.summary,2,1),(self.projects,3,4)]],[other,other,special,special])

    def test_another_accounts_parent_scope_does_not_replace_the_issuers_payable_statement_scope(self):
        for line in ('本章存货分类表按母公司口径列示。',
                     '本章存货分类表按母公司口径列示。其他应付款分类表按合并口径列示。'):
            with self.subTest(line=line):
                result=self.fields(scope=line)
                self.assertTrue(all(result[k] for k in [(self.classification,3,1),(self.nature,3,1),
                                                        (self.summary,2,1),(self.projects,3,4)]))
