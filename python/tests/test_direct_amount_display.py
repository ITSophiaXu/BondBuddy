import hashlib
import unittest
from docx import Document
from openpyxl import load_workbook
import test_direct_obligations as fixtures


class TableAmountDisplay(unittest.TestCase):
    def test_group_new_four_digit_amounts_only_with_consistent_original_amount_styles(self):
        fix=fixtures.DisclosureObligations()
        fix.setUp()
        self.addCleanup(fix.doCleanups)
        document=Document(fix.root/'baseline.docx')
        addresses=[]
        for sample in ['2,300.00','2300.00']:
            document.add_paragraph('发行人合并利润表')
            document.add_paragraph('单位：万元')
            table=fixtures.grid(document,[['项目','2030年1-6月'],['营业收入','3,400.00'],['营业成本',sample],
                                          ['管理费用','950.00'],['财务费用','90.00']])
            addresses.append('docx/t/'+str(list(document.element.body).index(table._tbl))+'/3/1')
        book=load_workbook(fix.root/'statement.xlsx')
        sheet=book.create_sheet('合并利润表')
        for row in [['合并利润表'],['编制单位：'+fix.issuer,'2030年1-9月','单位：万元'],['项目','本期金额','上期金额'],
                    ['营业收入',7200,5200],['营业成本',4500,3100],['管理费用',1520.25,850],['财务费用',105,60]]:
            sheet.append(row)
        document.save(fix.root/'baseline.docx')
        book.save(fix.root/'statement.xlsx')
        book.close()
        for m in fix.data['materials']:
            m['sha256']=hashlib.sha256((fix.root/m['path']).read_bytes()).hexdigest()
        fix.data['baseline_sha256']=fix.data['materials'][0]['sha256']
        fixtures.dump(fix.root/'input.json',fix.data)
        ops={o['location']:o for o in fix.prepare()['plan']['operations']}
        self.assertEqual([ops[loc]['new'] for loc in addresses],['1,520.25','1520.25'])
        self.assertIn('baseline.docx#'+addresses[0].replace('/3/1','/1/1'),ops[addresses[0]]['evidence'])
