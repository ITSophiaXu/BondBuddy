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


class CaptionedContractLiability(unittest.TestCase):
    def update(self, mode='standard'):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root=Path(work.name)
        original=Document()
        original.add_paragraph(ISSUER)
        original.add_paragraph('本募集说明书的财务数据均为合并口径。')
        original.add_paragraph('表2-1 发行人合并资产负债表')
        original.add_paragraph('单位：万元')
        grouping=mode=='grouped'
        grid(original,[['项目','2034年4月末','2033年末'],['合同负债','3,400.00' if grouping else '15.00','18.00']])
        if mode=='other_company':
            original.add_heading('另一家建筑有限公司',level=2)
        stamped='2034年8月末' if mode=='current_conflict' else '2034年4月末'
        original.add_paragraph('表2-3 截至'+stamped+'合同负债明细')
        original.add_paragraph('单位：万元')
        values=['8.00','9.00','18.00'] if mode=='current_conflict' else ['6.00','9.00','15.00']
        if grouping:
            values=['2,500.00 ','900.00 ','3,400.00 ']
        grid(original,[['项目','账面余额'],*map(list,zip(('预收工程款','预收销售款','合计'),values))])
        note=Document()
        note.add_paragraph(ISSUER+'2034年1-8月财务报表附注')
        note.add_paragraph('五、合并财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币元。')
        note.add_paragraph('（一）合同负债')
        grid(note,[['项目','期末余额','年初余额'],
                   ['预收销售款','15000000' if grouping else '100000','140000'],
                   ['预收工程款','20000000' if grouping else '80000','40000'],
                   ['合计','35000000' if grouping else '180000','180001' if mode=='conflict' else '180000']])
        workbook=Workbook()
        sheet=workbook.active
        sheet.title='合并资产负债表'
        for row in [[sheet.title],['编制单位：'+ISSUER,'2034年8月末','单位：元'],
                    ['项目','期末余额','年初余额'],['合同负债','35000000' if grouping else '180000','180000']]:
            sheet.append(row)
        base='base.docx'
        materials=[]
        for name,role,obj in [(base,'historical',original),('note.docx','notes',note),('interim.xlsx','financial',workbook)]:
            path=root/name
            obj.save(path)
            materials.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2034-04-30',scope='consolidated')]
        materials[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end='2034-08-31',scope='consolidated')]))
        data=dict(materials=materials,input_hash='d'*64,baseline_path=base,baseline_sha256=materials[0]['sha256'],
                  source_reporting_periods=before,target=target)
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(root)
        ops=json.loads((root/files['plan']).read_bytes())['operations']
        apply_protected_edits(root/base,root/'tracked.docx',root/'clean.docx','Synthetic QA',ops)
        result=verify(root,'clean.docx')
        self.assertTrue(result['ok'],result['issues'])
        return root,Document(root/'clean.docx')

    def test_caption_is_the_only_date_and_note_members_reconcile_in_both_columns(self):
        root,doc=self.update()
        self.assertIn('表2-3 截至2034年8月末合同负债明细',[p.text for p in doc.paragraphs])
        self.assertEqual([r.cells[1].text for r in doc.tables[1].rows[1:]],['8.00','10.00','18.00'])
        doc.tables[1].cell(1,1).text='9.00'
        doc.save(root/'changed.docx')
        self.assertFalse(verify(root,'changed.docx')['ok'])

    def test_another_entity_or_unreconciled_note_cannot_move_the_caption_date(self):
        for mode in ('other_company','conflict'):
            with self.subTest(mode=mode):
                _,doc=self.update(mode)
                self.assertIn('表2-3 截至2034年4月末合同负债明细',[p.text for p in doc.paragraphs])
                self.assertEqual([r.cells[1].text for r in doc.tables[1].rows[1:]],['6.00','9.00','15.00'])

    def test_conflicting_existing_current_cell_retains_its_published_date_and_number(self):
        root,doc=self.update('current_conflict')
        self.assertIn('表2-3 截至2034年8月末合同负债明细',[p.text for p in doc.paragraphs])
        cells=[r.cells[1].text for r in doc.tables[1].rows[1:]]
        self.assertEqual(cells,['8.00','本期未核实（原2034-08-31列示9.00）','18.00'])
        doc.tables[1].cell(2,1).text='9.00'
        doc.save(root/'unmarked.docx')
        self.assertFalse(verify(root,'unmarked.docx')['ok'])

    def test_money_that_grows_to_four_digits_uses_original_column_grouping_and_spacing(self):
        _,doc=self.update('grouped')
        self.assertEqual([r.cells[1].text for r in doc.tables[1].rows[1:]],['2,000.00 ','1,500.00 ','3,500.00 '])
