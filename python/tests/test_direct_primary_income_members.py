import hashlib
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from openpyxl import Workbook
from openpyxl.comments import Comment

from bondbuddy_file_authoring.direct_note_period_limits import Printed, independent_source
from bondbuddy_file_authoring.direct_obligations import Facts
from bondbuddy_file_authoring.direct_source_facts import index_sources


class PrimaryIncomeMembers(unittest.TestCase):
    day = '2031-09-30'
    owner = '合成海湾建设有限公司'

    def book(self, *, parent='投资收益', child='其中：对联营企业和合营企业的投资收益',
             memo='注意标颜色的部分根据最终版附注补充', issuer=None, scope='合并',
             period='2031年1-9月', header=None, figure=-142.5678, fmt='#,##0.00;[Red](#,##0.00)',comment='',
             comparative=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        book = Workbook()
        sheet = book.active
        sheet.title = scope + '利润表'
        sheet.append([sheet.title])
        sheet.append(['编制单位：' + (issuer or self.owner), period, '金额单位：人民币元'])
        sheet.append(['项目', '附注', header or period, '2030年1-9月', '备注'])
        sheet.append([parent, '五、（一）', 700, 500])
        sheet.append([child, None, figure, comparative, memo])
        sheet['C5'].number_format = fmt
        if comment:
            sheet['C5'].comment=Comment(comment,'合成编制人')
        path = root/'book.xlsx'
        book.save(path)
        book.close()
        material = dict(path=path.name, role='audit', sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        data = dict(baseline_path='base.docx', materials=[material])
        facts, _ = index_sources(root, data, self.owner)
        index = Facts(facts, self.owner)
        index.component_shares = SimpleNamespace(issuer=self.owner, root=root, data=data)
        return index

    def field(self, topic='投资收益', row='权益法核算的长期股权投资收益', value='-142.57'):
        return Printed('note.docx', '本期', '2031年1-6月', topic, topic, row, '本期金额',
                       Decimal(value), '元', ())

    def test_equity_income_requires_its_physical_parent_period_and_displayed_amount(self):
        field = self.field()
        self.assertTrue(independent_source(self.book(),field,self.day))
        for kwargs in (dict(parent='其他收益'),dict(issuer='合成西海实业有限公司'),dict(scope='母公司'),
                       dict(period='2031年1-6月'),dict(header='2031年7-9月'),
                       dict(memo='本行金额已作废，禁止引用'),dict(figure=-142.58),
                       dict(child='其中：处置长期股权投资产生的投资收益')):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(independent_source(self.book(**kwargs),field,self.day))

    def test_subsidy_excludes_other_income_a_nonrecurring_column_and_unrelated_aggregates(self):
        index = self.book(parent='加：营业外收入',child='其中：政府补助',figure=391,
                          memo='注意政府补助与最终版附注核对')
        field=self.field('营业外收入','与日常活动无关的政府补助','391.00')
        self.assertTrue(independent_source(index,field,self.day))
        for other in (replace(field,topic='其他收益'),replace(field,column='计入当期非经常性损益的金额'),
                      replace(field,row='基础设施补贴'),replace(field,value=Decimal('390.99'))):
            with self.subTest(other=other):
                self.assertIsNone(independent_source(index,other,self.day))

    def test_numeric_cell_withdrawal_and_negative_display_precision(self):
        for kwargs in (dict(comment='本行金额已撤回。'),dict(fmt='#,##0.00;[Red](#,##0.0000)')):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(independent_source(self.book(**kwargs),self.field(),self.day))

    def test_substitute_values_and_unknown_current_figures_cannot_date_a_note(self):
        for field in ('comment', 'memo'):
            for notice in ('暂以上期数代填。', '本期实际发生额尚未取得。',
                           '本期金额未经核实。', '该数字为占位值。', '金额未知。'):
                with self.subTest(field=field, notice=notice):
                    result = independent_source(self.book(**{field: notice}), self.field(), self.day)
                    self.assertIsNone(result)
        for reminder in ('请与最终版附注核对。', '本期金额经复核与上期相同。', '仅附注分类尚待核对。',
                         '上期金额未知，本期金额已核对。'):
            with self.subTest(reminder=reminder):
                result = independent_source(self.book(comment=reminder), self.field(), self.day)
                self.assertTrue(result)
        self.assertTrue(independent_source(self.book(comparative='比较数暂以上年数字代填。'), self.field(), self.day))
