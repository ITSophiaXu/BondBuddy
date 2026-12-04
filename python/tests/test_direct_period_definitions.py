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


class PeriodDefinitions(unittest.TestCase):
    def job(self,bad_issuer=False,*,heading='释义',introduction='在本募集说明书中，除非文中另有所指，下列词语具有如下含义：',
            parent=None,glossary_issuer=ISSUER,prior_term='最近两年及一期',merge_marker=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=self.root=Path(area.name)
        d=Document()
        d.add_paragraph(ISSUER)
        if parent:
            d.add_heading(parent,level=1)
        if heading:
            d.add_heading(heading,level=2 if parent else 1)
        if introduction:
            d.add_paragraph(introduction)
        self.flow='2028年度、2029年度和2030年1-6月'
        self.point='2028年末、2029年末和2030年6月末'
        self.table=grid(d,[['发行人/本公司/公司','指',glossary_issuer],[prior_term,'指',self.flow],
                           ['最近两年及一期末','',self.point],['前次发行审计期间','指',self.flow],
                           ['报告期','指',self.flow+'及2030年7月的补充协议']])
        if merge_marker:
            d.tables[-1].cell(1,1).merge(d.tables[-1].cell(2,1))
        d.add_paragraph('单位：万元')
        w=Workbook()
        w.remove(w.active)
        for title,stamp,row,cols in [('合并资产负债表','2030年9月末','货币资金',['期末余额','年初余额']),
                                    ('合并利润表','2030年1-9月','营业收入',['本期金额','上期金额'])]:
            s=w.create_sheet(title)
            for record in [[title],['编制单位：'+('别家企业有限公司' if bad_issuer else ISSUER),stamp,'单位：万元'],
                           ['项目',*cols],[row,20,10]]:
                s.append(record)
        records=[]
        for obj,name,role in [(d,'base.docx','historical'),(w,'quarter.xlsx','interimFinancial')]:
            obj.save(root/name)
            records.append(dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()))
        before=[dict(end=v,scope='consolidated') for v in ['2028-12-31','2029-12-31','2030-06-30']]
        after=[*before[:-1],dict(scope='consolidated',end='2030-09-30')]
        records[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='d'*64,baseline_path='base.docx',baseline_sha256=records[0]['sha256'],materials=records,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=after)))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(root)
        self.ops=json.loads((root/paths['plan']).read_bytes())['operations']
        return {op['location']:op['new'] for op in self.ops}

    def test_rolls_both_definitions_and_preserves_fixed_or_mixed_terms(self):
        cells=self.job()
        self.assertEqual(cells.get(f'docx/t/{self.table}/1/2'),'2028年度、2029年度和2030年1-9月')
        self.assertEqual(cells.get(f'docx/t/{self.table}/2/2'),'2028年末、2029年末和2030年9月末')
        self.assertNotIn(f'docx/t/{self.table}/3/2',cells)
        self.assertNotIn(f'docx/t/{self.table}/4/2',cells)
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_foreign_statement_cannot_attest_to_the_new_definition(self):
        cells=self.job(bad_issuer=True)
        self.assertNotIn(f'docx/t/{self.table}/1/2',cells)

    def test_external_issuer_prior_contract_and_unsupported_glossary_remain_unchanged(self):
        for change in (dict(parent='附件二 前次发行的受托管理协议'),dict(parent='反担保人合成南山有限公司'),
                       dict(heading='前次募集说明书释义'),dict(heading=None),dict(introduction='合同中，下列术语含义如下：'),
                       dict(glossary_issuer='另一家企业有限公司'),dict(glossary_issuer='')):
            with self.subTest(change=change):
                ops=self.job(**change)
                self.assertNotIn(f'docx/t/{self.table}/1/2',ops)
                self.assertNotIn(f'docx/t/{self.table}/2/2',ops)

    def test_blank_marker_needs_its_own_paired_flow_term(self):
        ops=self.job(prior_term='报告期')
        self.assertIn(f'docx/t/{self.table}/1/2',ops)
        self.assertNotIn(f'docx/t/{self.table}/2/2',ops)

    def test_real_vertical_merge_of_the_marker_preserves_period_cells(self):
        ops=self.job(merge_marker=True)
        self.assertEqual(ops[f'docx/t/{self.table}/1/2'],'2028年度、2029年度和2030年1-9月')
        self.assertEqual(ops[f'docx/t/{self.table}/2/2'],'2028年末、2029年末和2030年9月末')
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
