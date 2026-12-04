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


class IncomeSchedules(unittest.TestCase):
    def test_unlabelled_table_cannot_resolve_ambiguous_history_with_a_missing_current_statement(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from bondbuddy_file_authoring import direct_statement_schedules as schedule
        from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
        from decimal import Decimal
        dates={'2029-12-31':{'amount':1},'2030-06-30':{'amount':2}}
        pairs={(scope,day):('2030-09-30' if day=='2030-06-30' else day)
               for scope in ('consolidated','parent') for day in dates}
        src=SimpleNamespace(series=SimpleNamespace(pairs=pairs),cell=lambda *args: 'original')
        block={'rows':[['合计','40.00','40.00']]}
        def fact(sources,metric,scope,day,current,refs):
            if current and scope=='parent':
                raise AmbiguousNote()
            return (Decimal(50) if current else Decimal(40)),Decimal(100)
        with patch.object(schedule,'statement_total',fact):
            self.assertIsNone(schedule.identify(src,block,'营业收入',dict(scope=None),'元',dates))

    def test_difference_of_rounded_historical_cells_has_bounded_uncertainty(self):
        from bondbuddy_file_authoring.direct_statement_schedules import compatible_difference
        revenue=dict(value='50.00',unit='万元')
        cost=dict(value='40.00',unit='万元')
        self.assertTrue(compatible_difference(revenue,cost,'10.01','万元'))
        self.assertFalse(compatible_difference(revenue,cost,'10.02','万元'))
        self.assertFalse(compatible_difference(revenue,cost,'10.00','亿元'))

    def setUp(self):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root=Path(area.name)

    def build(self, subject='发行人', subtotal='50.00', clash=False,note_period='2031年1-9月',note_prior=5,
              previous_header='上期金额',local_declaration=None,declaration_before=False):
        base=Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书中财务数据均为合并口径。')
        base.add_paragraph('发行人合并利润表')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2031年1-6月','2030年度','2029年度'],['营业收入','50.00','100.00','120.00'],
                   ['营业成本','40.00','75.00','60.00'],['财务费用','3.00','4.00','5.00']])
        self.tables=[]
        for caption in [subject+'营业收入情况',subject+'营业收入构成']:
            if local_declaration and declaration_before:
                base.add_paragraph(local_declaration)
            base.add_paragraph('表4-11 最近两年及一期'+caption)
            if local_declaration and not declaration_before:
                base.add_paragraph(local_declaration)
            base.add_paragraph('单位：万元、%')
            self.tables.append(grid(base,[['项目','2031年1-6月','2030年度','2029年度'],
                                         ['零售业务','50.00','100.00','120.00'],
                                         ['合计',subtotal,'100.00','120.00']]))
        base.add_paragraph('表5-12 '+subject+'近两年及一期财务费用明细')
        base.add_paragraph('单位：万元')
        self.detail=grid(base,[['项目','2031年1-6月','2030年度','2029年度'],
                               ['手续费','1.00','1.00','2.00'],['其他','2.00','3.00','3.00'],
                               ['合计','3.00','4.00','5.00']])
        book=Workbook()
        sheet=book.active
        sheet.title='合并利润表'
        for row in [[sheet.title],['编制单位：'+ISSUER,'2031年1-9月','单位：万元'],
                    ['项目','本期金额',previous_header],['营业收入',80,70],['营业成本',48,45],['财务费用',6,5]]:
            sheet.append(row)
        note=Document()
        note.add_paragraph(ISSUER+'2031年1-9月财务报表附注')
        note.add_paragraph('五、合并财务报表项目附注')
        note.add_paragraph('本期指'+note_period+'，金额单位为人民币万元。')
        note.add_paragraph('（三）财务费用')
        grid(note,[['项目','本期金额','上期金额'],['手续费',2,1],['其他',3 if clash else 4,note_prior-1],['合计',6,note_prior]])
        files=[]
        for path,role,doc in [('base.docx','historical',base),('quarter.xlsx','interimFinancial',book),('note.docx','notes',note)]:
            doc.save(self.root/path)
            files.append(dict(path=path,role=role,sha256=hashlib.sha256((self.root/path).read_bytes()).hexdigest()))
        before=[dict(end=d,scope='consolidated') for d in ('2029-12-31','2030-12-31','2031-06-30')]
        after=[*before[:-1],dict(end='2031-09-30',scope='consolidated')]
        files[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='d'*64,baseline_path='base.docx',baseline_sha256=files[0]['sha256'],materials=files,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=after)))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        self.paths=prepare(self.root)
        self.ops=json.loads((self.root/self.paths['plan']).read_bytes())['operations']
        self.cells={op['location']:op['new'] for op in self.ops}

    def test_primary_total_and_note_detail_reach_each_repeated_table(self):
        self.build()
        for table in self.tables:
            self.assertEqual(self.cells.get(f'docx/t/{table}/0/1'),'2031年1-9月')
            self.assertEqual(self.cells.get(f'docx/t/{table}/2/1'),'80.00')
            self.assertIn('原2031-06-30列示50.00',self.cells.get(f'docx/t/{table}/1/1',''))
            self.assertNotIn(f'docx/t/{table}/2/2',self.cells)
        for row,expected in [(1,'2.00'),(2,'4.00'),(3,'6.00')]:
            self.assertEqual(self.cells.get(f'docx/t/{self.detail}/{row}/1'),expected)
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_narrow_scope_and_historical_conflict_cannot_use_issuer_total(self):
        for options in [dict(subject='子公司'),dict(subject='发行人零售业务'),dict(subtotal='49.99')]:
            with self.subTest(options=options):
                self.build(**options)
                self.assertFalse(any(self.cells.get(f'docx/t/{t}/2/1')=='80.00' for t in self.tables))

    def test_local_basis_or_different_owner_protects_the_whole_dated_column(self):
        for wording in ('本表仅列发行人母公司口径。','编制主体：合成外部主体有限公司。',
                        '本表列示备考合并口径。','币种：美元。'):
            for before in (False,True):
                with self.subTest(wording=wording,before=before):
                    self.build(local_declaration=wording,declaration_before=before)
                    for t in self.tables:
                        self.assertNotIn(f'docx/t/{t}/0/1',self.cells)
                        self.assertNotIn(f'docx/t/{t}/2/1',self.cells)

    def test_nonreconciling_note_cannot_supply_components(self):
        self.build(clash=True)
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/3/1'),'6.00')
        self.assertIn('原2031-06-30列示1.00',self.cells.get(f'docx/t/{self.detail}/1/1',''))

    def test_conflicting_note_period_requires_both_independent_statement_columns(self):
        self.build(note_period='2031年1-6月',note_prior=4)
        self.assertIn('原2031-06-30列示1.00',self.cells.get(f'docx/t/{self.detail}/1/1',''))
        self.build(note_period='2031年1-6月')
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/1/1'),'2.00')

    def test_explicit_comparator_header_must_be_the_same_window_in_the_prior_year(self):
        self.build(previous_header='2030年1-9月')
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/1/1'),'2.00')
        self.build(previous_header='2030年1-6月')
        self.assertIn('原2031-06-30',self.cells.get(f'docx/t/{self.detail}/1/1',''))

    def test_asset_composition_uses_point_periods_and_signed_current_detail(self):
        self.build()
        doc=Document(self.root/'base.docx')
        doc.add_paragraph('发行人合并资产负债表')
        doc.add_paragraph('单位：万元')
        grid(doc,[['项目','2031年6月末','2030年末','2029年末'],['货币资金','50','30','20']])
        doc.add_paragraph('表3-8 最近两年及一期末发行人货币资金构成情况')
        doc.add_paragraph('单位：万元')
        t=grid(doc,[['项目','2031年6月末','2030年末','2029年末'],['库存现金',5,4,2],
                    ['银行存款',45,26,18],['合计',50,30,20]])
        doc.save(self.root/'base.docx')
        from openpyxl import load_workbook
        book=load_workbook(self.root/'quarter.xlsx')
        sheet=book.create_sheet('合并资产负债表')
        for row in [[sheet.title],['编制单位：'+ISSUER,'2031年9月末','单位：万元'],['项目','期末余额','年初余额'],['货币资金',90,30]]:
            sheet.append(row)
        book.save(self.root/'quarter.xlsx')
        book.close()
        note=Document(self.root/'note.docx')
        note.add_paragraph('（四）货币资金')
        grid(note,[['项目','期末余额','年初余额'],['现金',3,4],['银行存款',87,26],['合计',90,30]])
        note.save(self.root/'note.docx')
        data=json.loads((self.root/'input.json').read_bytes())
        for f in data['materials']:
            f['sha256']=hashlib.sha256((self.root/f['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        plan=prepare(self.root)
        ops=json.loads((self.root/plan['plan']).read_bytes())['operations']
        cells={op['location']:op['new'] for op in ops}
        self.assertEqual([cells.get(f'docx/t/{t}/{r}/1') for r in range(4)],['2031年9月末','3','87','90'])
