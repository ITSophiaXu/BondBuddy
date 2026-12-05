import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import ISSUER, grid


class BalanceStructure(unittest.TestCase):
    def filing(self, *, mismatch=None, declaration=None, extra_column=False, column_basis=None, prior_warning=False):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        original = Document()
        original.add_paragraph(ISSUER)
        original.add_paragraph('本募集说明书中财务数据均为合并口径。')
        original.add_paragraph('表1-1 发行人合并资产负债表')
        original.add_paragraph('单位：万元')
        grid(original, [
            ['项目', '2036年6月末', '2035年末'],
            ['流动负债合计', '20', '18'], ['非流动负债合计', '30', '42'], ['负债合计', '50', '60'],
        ])
        original.add_paragraph('表1-2 发行人最近两年及一期负债结构情况表')
        if declaration:
            original.add_paragraph(declaration)
        original.add_paragraph('单位：万元、%')
        rows = [
            ['项目', '2036年6月末', '', '2035年末', ''],
            ['', '金额', '比例', '金额', '比例'],
            ['流动负债', '20.00', '40.00', '18.00', '37.00' if mismatch == 'prior share' else '30.00'],
            ['非流动负债', '30.00', '60.00', '42.00', '70.00'],
            ['负债合计', '50.00', '100.00', '60.00', '100.00'],
        ]
        if column_basis:
            rows[0][1]+=column_basis
        if prior_warning:
            rows[2][3]+='（2035-12-31比较数待核）'
        if extra_column:
            for row, more in zip(rows, [('2036年9月末', ''), ('金额', '比例'),
                                        ({'existing amount':'17.00','previous warning':'本期未核实（原2036-09-30列示17.00）'}.get(mismatch,'16.00'),'20.00'),
                                        ('64.00','80.00'), ('80.00','100.00')]):
                row.extend(more)
        grid(original, rows)
        table = original.tables[-1]
        for col in range(1,len(rows[0]),2):
            table.cell(0,col).merge(table.cell(0,col+1)).text = rows[0][col]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = '合并资产负债表'
        for row in [[sheet.title], ['编制单位：'+ISSUER,'2036年9月末','金额单位：人民币万元'],
                    ['项目', '期末余额', '年初余额'], ['流动负债合计',16,30 if mismatch=='comparative' else 18],
                    ['非流动负债合计',64,42],['负债合计',81 if mismatch == 'current total' else 80,
                                             72 if mismatch=='comparative' else 60]]:
            sheet.append(row)
        materials = []
        for doc,name,role in [(original,'original.docx','historical'),(workbook,'current.xlsx','interimFinancial')]:
            doc.save(root/name)
            materials.append(dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()))
        before=[dict(end=d,scope='consolidated') for d in ('2035-12-31','2036-06-30')]
        materials[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='5'*64,baseline_path='original.docx',baseline_sha256=materials[0]['sha256'],materials=materials,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                      before[0],dict(end='2036-09-30',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        plan = prepare(root)
        ops = json.loads((root/plan['plan']).read_bytes())['operations']
        apply_protected_edits(root/'original.docx',root/'marked.docx',root/'clean.docx','Synthetic QA',ops)
        self.root=root
        self.doc=Document(root/'clean.docx')
        return self.doc.tables[-1]

    def test_existing_statement_and_history_certify_each_subtotal_and_percentage(self):
        table = self.filing()
        self.assertIn('9月',table.cell(0,1).text)
        self.assertEqual([[table.cell(r,c).text for c in range(1,5)] for r in (2,3,4)], [
            ['16.00','20.00','18.00','30.00'],['64.00','80.00','42.00','70.00'],
            ['80.00','100.00','60.00','100.00']])
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        table.cell(2,2).text = '40.00'
        self.doc.save(self.root/'tampered.docx')
        self.assertFalse(verify(self.root,'tampered.docx')['ok'])

    def test_scope_and_controls_preserve_historical_period(self):
        for options in [dict(declaration='本表为管理层预测数据。'),dict(declaration='本表列示母公司口径。'),
                        dict(mismatch='prior share'),dict(mismatch='current total'),dict(extra_column=True)]:
            with self.subTest(options=options):
                table=self.filing(**options)
                self.assertIn('6月',table.cell(0,1).text)
                self.assertEqual(table.cell(2,1).text,'20.00')

    def test_column_declaration_precedes_document_scope(self):
        for marker in ('（母公司口径）','（管理层预测）','（美元）'):
            with self.subTest(marker=marker):
                table=self.filing(column_basis=marker)
                self.assertIn('6月',table.cell(0,1).text)
                self.assertEqual(table.cell(2,1).text,'20.00')

    def test_reconciled_present_column_survives_independent_opening_conflict(self):
        table=self.filing(mismatch='comparative')
        self.assertIn('9月',table.cell(0,1).text)
        self.assertEqual(table.cell(4,1).text,'80.00')
        self.assertIn('18.00',table.cell(2,3).text)
        self.assertIn('待核',table.cell(2,3).text)
        self.assertIn('60.00',table.cell(4,3).text)
        self.assertIn('待核',table.cell(4,3).text)
        self.assertEqual(table.cell(3,3).text,'42.00')
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_existing_current_column_preserves_both_dates_and_discloses_conflict_at_original_cell(self):
        table=self.filing(extra_column=True,mismatch='existing amount')
        self.assertIn('6月',table.cell(0,1).text)
        self.assertIn('9月',table.cell(0,5).text)
        self.assertEqual(table.cell(2,5).text,'本期未核实（原2036-09-30列示17.00）')
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        table.cell(2,5).text='17.00'
        self.doc.save(self.root/'removed-warning.docx')
        self.assertFalse(verify(self.root,'removed-warning.docx')['ok'])

    def test_existing_column_with_unreconciled_filing_remains_identifiable_in_word(self):
        table=self.filing(extra_column=True,mismatch='current total')
        self.assertIn('6月',table.cell(0,1).text)
        self.assertIn('9月',table.cell(0,5).text)
        self.assertIn('本期未核实',table.cell(4,5).text)
        self.assertIn('80.00',table.cell(4,5).text)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_existing_warning_can_be_read_again_without_nesting(self):
        table=self.filing(extra_column=True,mismatch='previous warning')
        self.assertEqual(table.cell(2,5).text,'本期未核实（原2036-09-30列示17.00）')
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_existing_comparative_warning_is_retained_or_resolved_against_same_date(self):
        for conflict,expected in [(True,'18.00（2035-12-31比较数待核）'),(False,'18.00')]:
            with self.subTest(conflict=conflict):
                table=self.filing(mismatch='comparative' if conflict else None,prior_warning=True)
                self.assertIn('9月',table.cell(0,1).text)
                self.assertEqual(table.cell(2,3).text,expected)
                self.assertTrue(verify(self.root,'clean.docx')['ok'])
