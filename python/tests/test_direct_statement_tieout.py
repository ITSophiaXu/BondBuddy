import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_statement_tieout import tieout
from bondbuddy_file_authoring.direct_equity_rollforward import confirmed, schedules
from decimal import Decimal


class PhysicalStatementTests(unittest.TestCase):
    def test_equity_rollforward_binds_the_column_period_before_cross_checking_net_assets(self):
        book=Workbook()
        sheet=book.active
        sheet.title='合并所有者权益变动表'
        for row in [
            ['合并所有者权益变动表'],['编制单位：示例发行人','2031年1-9月','金额单位：人民币元'],
            ['项目','2031年1-9月',None,'项目','2030年1-9'],
            ['', '少数股东权益','所有者权益合计','','所有者权益合计'],
            ['二、本年年初余额',None,40,None,100],['三、本年增减变动金额',None,12.01,None,50],
            ['四、本年年末余额',None,52.0100000001,None,150]]:
            sheet.append(row)
        for row in sheet.iter_rows(min_row=5):
            for cell in row[1:]:
                cell.number_format='#,##0.00'
        rolls=schedules(book,'示例发行人','book.xlsx')
        self.assertEqual(len(rolls),1)
        self.assertEqual(len(rolls[0]['operands']),3)
        self.assertTrue(confirmed(rolls,'consolidated','2031-09-30',(Decimal('100.01'),Decimal('.005')),(Decimal(48),Decimal('.005'))))
        self.assertIsNone(confirmed(rolls,'consolidated','2031-09-30',(Decimal(101),Decimal('.005')),(Decimal(48),Decimal('.005'))))
        sheet['C6']=11
        self.assertEqual(schedules(book,'示例发行人','book.xlsx'),[])
        book.close()

    def test_requires_each_main_statement_for_the_same_reporting_date(self):
        names = {'资产负债表': [('资产总计', 200), ('负债合计', 130), ('所有者权益合计', 70)],
                 '利润表': [('营业收入', 120), ('净利润', 9)],
                 '现金流量表': [('经营活动产生的现金流量净额', 13)]}
        with tempfile.TemporaryDirectory() as area:
            root = Path(area)
            book = Workbook()
            book.remove(book.active)
            doc = Document()
            doc.add_paragraph('示例发行人')
            for name, rows in names.items():
                sheet = book.create_sheet('合并' + name)
                sheet.append(['合并' + name])
                sheet.append(['编制单位：示例发行人', '2025年9月30日', '单位：元'])
                sheet.append(['项目', '期末余额' if name == '资产负债表' else '本期金额'])
                doc.add_paragraph('合并' + name)
                doc.add_paragraph('单位：万元')
                table = doc.add_table(rows=0, cols=2)
                for left, right in [('项目', '2025年9月末' if name == '资产负债表' else '2025年1-9月'), *rows]:
                    cells = table.add_row().cells
                    cells[0].text, cells[1].text = left, str(right)
                for label, amount in rows:
                    sheet.append([label, amount * 10000])
            workbook, clean = root / 'book.xlsx', root / 'clean.docx'
            book.save(workbook)
            doc.save(clean)
            result = tieout([workbook], clean, '示例发行人', '2025-09-30')
            self.assertEqual('passed', result['status'], result)
            self.assertEqual(7, result['compared'])
            table.cell(0, 1).text = '2025年1-6月'
            doc.save(clean)
            self.assertNotEqual('passed', tieout([workbook], clean, '示例发行人', '2025-09-30')['status'])
            table.cell(0, 1).text = '2025年1-9月'
            table.cell(1, 1).text = '999'
            doc.save(clean)
            self.assertEqual('mismatch', tieout([workbook], clean, '示例发行人', '2025-09-30')['status'])
