import tempfile
import unittest
from pathlib import Path

from docx import Document

from bondbuddy_file_authoring.direct_obligations import FinalLocations, readable_gap
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits


class PhysicalHeaderReadback(unittest.TestCase):
    def test_summary_reads_the_final_span_and_subheader_above_every_physical_cell(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            d = Document()
            d.add_paragraph('表九 融资结构')
            t = d.add_table(rows=3,cols=7)
            t.cell(0,0).text = '融资方式'
            for col,axis in enumerate(('一年以内','2034年6月末','2033年末')):
                left = 2*col+1
                t.cell(0,left).merge(t.cell(0,left+1)).text = axis
                t.cell(1,left).text = '金额'
                t.cell(1,left+1).text = '占比'
            t.cell(2,0).text = '租赁'
            for c in range(1,7):
                t.cell(2,c).text = '1.00'
            d.save(root/'old.docx')
            op = dict(kind='replace',location='docx/t/1/0/2',old='2034年6月末',new='2034年9月末',
                      obligation_id='period',evidence=['statement.xlsx#xlsx/quarter/B1'])
            ops = [op]
            paths = [root/name for name in ('old.docx','marked.docx','clean.docx')]
            apply_protected_edits(*paths,'QA',ops)
            self.assertEqual(verify_protected_edits(*paths,'QA',ops)['status'],'passed')
            old,clean = FinalLocations(paths[0],[]),FinalLocations(paths[-1],ops)
            names=('一年以内','2034年9月末','2033年末')
            for c in range(1,7):
                with self.subTest(c=c):
                    summary = readable_gap(dict(location=f'docx/t/1/2/{c}'),old,clean,None)
                    axis=names[(c-1)//2]
                    self.assertIn(axis,summary)
                    self.assertIn('金额' if c%2 else '占比',summary)
                    self.assertFalse(any(other in summary for other in names if other!=axis))
                    self.assertIn('租赁',summary)
