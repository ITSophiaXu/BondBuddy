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

    def test_conflicting_note_period_keeps_reconciled_components_under_the_printed_note_calendar(self):
        self.build(note_period='2031年1-6月',note_prior=4)
        self.assertIn('原2031-06-30列示1.00',self.cells.get(f'docx/t/{self.detail}/1/1',''))
        self.build(note_period='2031年1-6月')
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/1/1'),'附注列示2.00；本期归属未核实（原2031-06-30列示1.00）')
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/3/1'),'6.00')

    def test_explicit_comparator_header_must_be_the_same_window_in_the_prior_year(self):
        self.build(previous_header='2030年1-9月')
        self.assertEqual(self.cells.get(f'docx/t/{self.detail}/1/1'),'2.00')
        self.build(previous_header='2030年1-6月')
        self.assertIn('原2031-06-30',self.cells.get(f'docx/t/{self.detail}/1/1',''))

    def cash_composition(self, prior_bank=26, prior_cash=4, note_total=30, prior_header='年初余额',
                         note_heading=None, comparative_label='银行存款', note_footer=None, extra_prior=None,
                         support_axes=True):
        self.build()
        doc=Document(self.root/'base.docx')
        doc.add_paragraph('发行人合并资产负债表')
        doc.add_paragraph('单位：万元')
        history=[['项目','2031年6月末','2030年末','2029年末'],['货币资金','50','30','20']]
        if support_axes:
            history.append(['资产总计','240','210','170'])
        grid(doc,history)
        doc.add_paragraph('表3-8 最近两年及一期末发行人货币资金构成情况')
        doc.add_paragraph('单位：万元')
        t=grid(doc,[['项目','2031年6月末','2030年末','2029年末'],['库存现金',5,prior_cash,2],
                    [comparative_label,45,prior_bank,18],['合计',50,30,20]])
        doc.save(self.root/'base.docx')
        from openpyxl import load_workbook
        book=load_workbook(self.root/'quarter.xlsx')
        sheet=book.create_sheet('合并资产负债表')
        statement=[[sheet.title],['编制单位：'+ISSUER,'2031年9月末','单位：万元'],['项目','期末余额','年初余额'],['货币资金',90,30]]
        if support_axes:
            statement.append(['资产总计',250,210])
        if extra_prior:
            statement[2].append(extra_prior)
            statement[3].append(20)
            if support_axes:
                statement[4].append(170)
        for row in statement:
            sheet.append(row)
        book.save(self.root/'quarter.xlsx')
        book.close()
        note=Document(self.root/'note.docx')
        note.add_paragraph('（四）货币资金')
        if note_heading:
            note.add_paragraph(note_heading)
        grid(note,[['项目','期末余额',prior_header],['现金',3,4],['银行存款',87,26],['合计',90,note_total]])
        if note_footer:
            note.add_paragraph(note_footer)
        note.save(self.root/'note.docx')
        data=json.loads((self.root/'input.json').read_bytes())
        for f in data['materials']:
            f['sha256']=hashlib.sha256((self.root/f['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        plan=prepare(self.root)
        ops=json.loads((self.root/plan['plan']).read_bytes())['operations']
        cells={op['location']:op['new'] for op in ops}
        return t,cells,ops

    def test_asset_composition_uses_point_periods_and_signed_current_detail(self):
        t,cells,_=self.cash_composition()
        self.assertEqual([cells.get(f'docx/t/{t}/{r}/1') for r in range(4)],['2031年9月末','3','87','90'])

    def test_single_cash_comparative_error_reconciled_in_original_cell(self):
        t,cells,ops=self.cash_composition(prior_bank='23.00')
        location=f'docx/t/{t}/2/2'
        self.assertEqual(cells.get(location),'26.00')
        corrected=next(o for o in ops if o['location']==location)
        self.assertTrue(any('#xlsx/' in ref for ref in corrected['evidence']))
        self.assertTrue(any('note.docx#docx/t/' in ref for ref in corrected['evidence']))
        self.assertNotIn(f'docx/t/{t}/2/3',cells)
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',ops)
        report=verify(self.root,'clean.docx')
        self.assertTrue(report['ok'],report)

    def test_cash_comparative_requires_an_identifiable_error_and_unchanged_basis(self):
        for options in (dict(prior_cash=7),dict(note_total=28),dict(prior_header='重述后年初余额'),
                        dict(prior_header='2029年末'),dict(comparative_label='其中：一般存款'),
                        dict(note_heading='本表仅列母公司数据。'),dict(note_footer='注：年初比较数据已追溯调整。'),
                        dict(note_heading='年初指本季度初。'),
                        dict(note_footer='因会计政策变更，本表年初余额已经追溯调整。'),
                        dict(note_footer='上述年初余额已经追溯调整。')):
            with self.subTest(options=options):
                t,cells,_=self.cash_composition(prior_bank=23,**options)
                self.assertNotIn(f'docx/t/{t}/2/2',cells)

    def test_conflicting_comparative_headers_need_independent_years_and_an_explanation(self):
        for heading in ('上年年末余额','上年末余额'):
            with self.subTest(heading=heading):
                t,cells,ops=self.cash_composition(prior_bank=23,extra_prior=heading)
                self.assertEqual(cells.get(f'docx/t/{t}/2/2'),'26')
                self.assertTrue(any(op['kind']=='insert_after' and heading in op['new'] and '年初余额' in op['new']
                                    and '30' in op['new'] and '20' in op['new'] for op in ops))
                t,cells,_=self.cash_composition(prior_bank=23,extra_prior=heading,support_axes=False)
                self.assertNotIn(f'docx/t/{t}/2/2',cells)
        t,cells,_=self.cash_composition(prior_bank=23,extra_prior='2030年末')
        self.assertNotIn(f'docx/t/{t}/2/2',cells)
class NonoperatingResidualPeriod(unittest.TestCase):
    def test_only_the_period_of_the_actual_residual_operands_can_date_a_missing_member(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from unittest.mock import patch
        from bondbuddy_file_authoring import direct_statement_schedules as statement
        from test_direct_asset_note_columns import block
        issuer='合成西海实业有限公司'
        day='2037-09-30'
        def proof(period,local=None,second_missing=False):
            rows=[['项目','本期金额','上期金额'],['经营外项目甲','15.75','5.50'],
                  ['经营外项目乙','','2.00'],['经营外项目丙','' if second_missing else '20.55','3.00'],
                  ['合计','15.75' if second_missing else '36.30','10.50']]
            notes=[dict(index=0,text=issuer+'2037年9月30日财务报表附注'),
                   dict(index=1,text='三、合并财务报表项目附注'),
                   dict(index=2,text='除另有指明者外，“本期”指'+period+'，单位：元。'),
                   dict(index=3,text='（一）营业外收入'),block(4,rows)]
            if local:
                notes.append(dict(index=5,text=local))
            sources=SimpleNamespace(notes=[('financial.docx',notes)],issuer=issuer)
            withheld={}
            with patch.object(statement,'statement_comparator',return_value=Decimal('10.50')):
                if period=='2037年1-6月' and not local:
                    standard=statement.note_members(sources,'营业外收入',day,Decimal(rows[-1][1]))
                    self.assertIsNone(standard[0]['经营外项目乙'])
                values,refs,_=statement.note_members(sources,'营业外收入',day,Decimal(rows[-1][1]),withheld_details=withheld)
            self.assertIn('financial.docx#docx/t/4/2/1',refs)
            self.assertEqual(values['经营外项目甲'],Decimal('15.75'))
            if period=='2037年1-6月' and not local:
                operands,description=withheld['经营外项目乙']
                self.assertEqual(operands,{f'financial.docx#docx/t/4/{r}/1' for r in (1,2,3,4)})
                for entry in ('本期合计36.30元','经营外项目甲15.75元','经营外项目丙20.55元','差额为0.00元'):
                    self.assertIn(entry,description)
            else:
                self.assertFalse(withheld)
            return values['经营外项目乙']
        self.assertIsNone(proof('2037年1-6月'))
        self.assertEqual(proof('2037年1-9月'),0)
        self.assertEqual(proof('2037年1-6月','上表“本期”指2037年1-9月。'),0)
        self.assertIsNone(proof('2037年1-9月',second_missing=True))
