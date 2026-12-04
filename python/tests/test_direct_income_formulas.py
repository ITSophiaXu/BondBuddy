import hashlib
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import classify_locked_inputs
from test_direct_component_share import grid, ISSUER


class IncomeFormulas(unittest.TestCase):
    def sources(self, *, formula=True, conflict=False, equity='150000', owner=ISSUER, revenue='200000',
                opening='100000', direct='#REF!', minority=False, parent=False, continued_owner=None,
                displayed=None, caption=None, units=None, owner_note=None, date_note='', after_note=None,
                source_note=None, mixed=False):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        base = Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书中财务数据均为合并口径。')
        scope='母公司' if parent else '合并'
        base.add_paragraph('表1-1 发行人'+scope+'资产负债表')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2037年6月末','2036年末'],['资产总计','24','20'],['负债合计','12','10'],
                   ['所有者权益合计','12','10']])
        base.add_paragraph('表1-2 发行人'+scope+'利润表')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2037年1-6月','2036年度'],['营业收入','20','18'],['营业成本','16','12'],['净利润','2.2','1.8']])
        base.add_paragraph(caption or '表1-3 发行人'+scope+'口径盈利能力指标')
        if owner_note:
            base.add_paragraph(owner_note)
        labels=['营业毛利率','平均总资产收益率','加权平均净资产收益率']
        displayed=displayed or ['1.00']*3
        units=units or ['（%）']*3
        self.table=grid(base,[['项目','2037年1-6月'+date_note,'2036年度'],*[
            [label+unit,value,'7.00'] for label,unit,value in zip(labels,units,displayed)],
            *([['营业收入','20','18'],['营业成本','16','12']] if mixed else [])])
        if formula:
            base.add_paragraph('注：上述指标的具体计算公式如下：')
            for idx,(key,rhs) in enumerate(zip(labels,['（营业收入-营业成本）/营业收入','净利润/总资产平均余额','净利润/净资产平均余额']),1):
                base.add_paragraph(f'{idx}.{key}={rhs}')
            if conflict:
                base.add_paragraph('4.营业毛利率=归属于母公司所有者的净利润/营业收入')
        if after_note:
            base.add_paragraph(after_note)
        book = Workbook()
        bs = book.active
        bs.title=scope+'资产负债表'
        heads=[['项目','期末余额','年初余额']]
        continuation=([[bs.title+'（续）'],['编制单位：'+continued_owner,'2037年9月末','单位：元'],*heads]
                      if continued_owner else [])
        for r in [[bs.title],['编制单位：'+ISSUER,'2037年9月末','单位：元'],*heads,
                  ['资产总计','250000','200000'],*continuation,['负债合计','100000','100000'],['所有者权益合计',direct,opening]]:
            bs.append(r)
        profit=book.create_sheet(scope+'利润表')
        for r in [[profit.title],['编制单位：'+ISSUER,'2037年1-9月','单位：元'],['项目','本期金额','上期金额'],
                  ['营业收入',revenue,'230000'],['营业成本','150000','110000'],
                  ['归属于母公司所有者的净利润' if minority else '净利润','30000','20000']]:
            profit.append(r)
        eq=book.create_sheet(scope+'所有者权益变动表')
        for r in [[eq.title],['编制单位：'+owner,'2037年1-9月','单位：元'],['项目','2037年1-9月'],
                  ['','所有者权益合计'],['二、本年年初余额',opening],['四、本期末余额',equity]]:
            eq.append(r)
        if source_note:
            for sheet in book:
                sheet.insert_rows(3)
                sheet.cell(3,1,source_note)
        materials=[]
        for filename,role,doc in [('base.docx','historical',base),('book.xlsx','audit',book)]:
            path=root/filename
            doc.save(path)
            materials.append(dict(path=filename,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        accounting_scope='parent' if parent else 'consolidated'
        before=[dict(end='2037-06-30',scope=accounting_scope)]
        materials[0].update(source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='3'*64,baseline_path='base.docx',baseline_sha256=materials[0]['sha256'],materials=materials,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                    dict(end='2037-09-30',scope=accounting_scope)])))
        self.root=root
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        self.builder=classify_locked_inputs(root,data)[0]
        return self.builder.facts.component_shares

    def test_profitability_percentages_reach_their_attached_physical_table(self):
        from bondbuddy_file_authoring.direct_obligations import prepare, verify
        from bondbuddy_file_authoring.direct_protection import apply_protected_edits
        for parent in (False,True):
            with self.subTest(parent=parent):
                self.sources(displayed=['20.00','10.00','20.00'],parent=parent)
                plan=prepare(self.root)
                ops=json.loads((self.root/plan['plan']).read_bytes())['operations']
                prefix=f'docx/t/{self.table}/'
                rows={o['location']:o for o in ops if o['location'].startswith(prefix)}
                for idx,value in enumerate(['25.00','13.33','24.00'],1):
                    op=rows.get(f'{prefix}{idx}/1',{})
                    self.assertEqual(op.get('new'),value)
                    self.assertTrue(any('#xlsx/' in ref for ref in op['evidence']))
                apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',ops)
                self.assertTrue(verify(self.root,'clean.docx')['ok'])
                table=Document(self.root/'clean.docx').tables[-1]
                self.assertEqual([r.cells[2].text for r in table.rows],['2036年度','7.00','7.00','7.00'])
                rows[f'{prefix}2/1']['evidence']=[]
                (self.root/plan['plan']).write_text(json.dumps(dict(operations=ops)),encoding='utf-8')
                self.assertFalse(verify(self.root,'clean.docx')['ok'])

    def test_profitability_table_requires_its_own_scope_units_definition_and_old_print(self):
        original=['20.00','10.00','20.00']
        for kwargs in [dict(formula=False),dict(conflict=True),dict(displayed=['9.11',*original[1:]]),
                       dict(units=['（倍）','（%）','（%）']),dict(caption='表1-3 担保人合并盈利能力指标'),
                       dict(owner_note='本表仅列发行人母公司口径。'),dict(caption='表1-3 发行人预计盈利能力指标')]:
            with self.subTest(kwargs=kwargs):
                self.sources(**{'displayed':original,**kwargs})
                current=[o['new'] for o in self.builder.operations if o['location']==f'docx/t/{self.table}/1/1']
                self.assertNotIn('25.00',current)

    def test_column_and_attached_notes_control_the_profitability_data_basis(self):
        for kwargs in [dict(date_note='（母公司口径）'),dict(date_note='（管理层预测）'),
                       dict(date_note='（对外担保人资料）'), dict(after_note='注：本表按母公司口径编制。'),
                       dict(after_note='注：上述营业毛利率为管理层预测值。'),
                       dict(source_note='本表所列数据均为管理层预测数。'),
                       dict(source_note='本表按母公司口径编制。')]:
            with self.subTest(kwargs=kwargs):
                self.sources(displayed=['20.00','10.00','20.00'],mixed=True,**kwargs)
                ops={op['location']:op['new'] for op in self.builder.operations}
                prefix=f'docx/t/{self.table}'
                self.assertNotEqual(ops.get(prefix+'/1/1'),'25.00')
                if '上述营业毛利率' in kwargs.get('after_note',''):
                    self.assertEqual(ops.get(prefix+'/2/1'),'13.33')
                    self.assertEqual(ops.get(prefix+'/3/1'),'24.00')
                elif 'source_note' not in kwargs:
                    self.assertNotIn(prefix+'/0/1',ops)

    def test_explicit_percentage_marks_survive_the_update(self):
        self.sources(displayed=['20.00%','10.00％','20.00 %'])
        changes={o['location']:o['new'] for o in self.builder.operations}
        self.assertEqual([changes.get(f'docx/t/{self.table}/{r}/1') for r in (1,2,3)],
                         ['25.00%','13.33％','24.00 %'])

    def test_declared_formulas_crosscheck_their_period_and_measures(self):
        from bondbuddy_file_authoring.direct_income_formulas import evaluate
        s=self.sources()
        for key,expected,old in [('营业毛利率',Decimal('25'),Decimal('20')),('平均总资产收益率',Decimal('100')*30000/225000,Decimal('10')),
                                 ('加权平均净资产收益率',Decimal('24'),Decimal('20'))]:
            new,refs=evaluate(s,key,'consolidated','2037-09-30',current=True)
            self.assertEqual(new,expected)
            self.assertTrue(any('#docx/p/' in r for r in refs))
            self.assertTrue(any('#xlsx/' in r for r in refs))
            self.assertEqual(evaluate(s,key,'consolidated','2037-06-30',current=False)[0],old)
            self.assertIsNone(evaluate(s,key,'parent','2037-09-30',current=True))
        self.assertIsNone(evaluate(s,'平均总资产收益率','consolidated','2036-12-31',current=False))

    def test_a_missing_or_conflicting_definition_or_statement_cannot_supply_a_rate(self):
        from bondbuddy_file_authoring.direct_income_formulas import evaluate
        for changes,label in [(dict(formula=False),'营业毛利率'),(dict(conflict=True),'营业毛利率'),
                              (dict(equity='140000'),'加权平均净资产收益率'),(dict(owner='另一集团有限公司'),'加权平均净资产收益率'),
                              (dict(direct='140000'),'加权平均净资产收益率'),(dict(revenue='0'),'营业毛利率'),
                              (dict(minority=True),'平均总资产收益率'),(dict(continued_owner='另一家集团有限公司'),'加权平均净资产收益率')]:
            with self.subTest(changes=changes):
                self.assertIsNone(evaluate(self.sources(**changes),label,'consolidated','2037-09-30',current=True))

    def test_explicit_parent_scope_and_the_continuation_preparer(self):
        from bondbuddy_file_authoring.direct_income_formulas import evaluate
        s=self.sources(parent=True,continued_owner=ISSUER)
        value,refs=evaluate(s,'加权平均净资产收益率','parent','2037-09-30',current=True)
        self.assertEqual(value,Decimal('24'))
        self.assertTrue(any(r.endswith('/A6') for r in refs))
        self.assertIsNone(evaluate(s,'加权平均净资产收益率','consolidated','2037-09-30',current=True))
