"""Reproduce the difference between a primary statement's printed line marker and an account name."""
import hashlib
import unittest
from docx import Document
from openpyxl import load_workbook
import test_direct_obligations as fixtures
from test_direct_obligations import grid,dump

class PrimaryStatementMarkers(unittest.TestCase):
    def test_scoped_statutory_markers_preserve_identity_and_never_fill_formula_errors(self):
        fix=fixtures.DisclosureObligations()
        fix.setUp()
        self.addCleanup(fix.doCleanups)
        doc=Document(fix.root/'baseline.docx')
        doc.add_paragraph('发行人合并利润表')
        doc.add_paragraph('单位：万元')
        t=grid(doc,[['项目','2030年1-6月'],['少数股东损益','1.25'],['归属于少数股东的综合收益总额','2.50'],
                    ['归属于母公司所有者的净利润','11.00'],['其他收益','8.00']])
        pos=list(doc.element.body).index(t._tbl)
        book=load_workbook(fix.root/'statement.xlsx')
        sheet=book.create_sheet('合并利润表')
        for r in [['合并利润表'],['编制单位：'+fix.issuer,'2030年1-9月','单位：万元'],['项目','本期金额','上期金额'],
                  ['*少数股东损益',-2,1],['*归属于少数股东的综合收益总额',3,2],['归属于母公司所有者的净利润',15,11],
                  ['其他收益','#REF!',8]]:
            sheet.append(r)
        doc.save(fix.root/'baseline.docx')
        book.save(fix.root/'statement.xlsx')
        book.close()
        for m in fix.data['materials']:
            m['sha256']=hashlib.sha256((fix.root/m['path']).read_bytes()).hexdigest()
        fix.data['baseline_sha256']=fix.data['materials'][0]['sha256']
        dump(fix.root/'input.json',fix.data)
        ops={o['location']:o['new'] for o in fix.prepare()['plan']['operations'] if o['kind']=='replace'}
        self.assertEqual(ops.get(f'docx/t/{pos}/1/1'),'-2.00')
        self.assertEqual(ops.get(f'docx/t/{pos}/2/1'),'3.00')
        self.assertEqual(ops.get(f'docx/t/{pos}/3/1'),'15.00')
        self.assertIn('未核实',ops.get(f'docx/t/{pos}/4/1',''))

if __name__=='__main__':
    unittest.main()
