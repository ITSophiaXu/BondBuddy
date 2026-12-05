import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
import test_direct_income_schedules as fixtures


class CashWorkbookAxis(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.IncomeSchedules()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root

    def refresh(self):
        data=json.loads((self.root/'input.json').read_bytes())
        for f in data['materials']:
            f['sha256']=hashlib.sha256((self.root/f['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(self.root)
        return json.loads((self.root/paths['plan']).read_bytes())['operations']

    def test_equal_comparative_amount_uses_both_columns_without_reassigning_a_date(self):
        t,_,_=self.fixture.cash_composition(prior_bank='23.00',extra_prior='上年年末余额',support_axes=False)
        path=self.root/'quarter.xlsx'
        wb=load_workbook(path)
        ws=wb['合并资产负债表']
        ws['D4']=30
        wb.save(path)
        wb.close()
        ops=self.refresh()
        changes={o['location']:o for o in ops if o['kind']=='replace'}
        self.assertEqual(changes[f'docx/t/{t}/2/1']['new'],'87')
        op=changes.get(f'docx/t/{t}/2/2')
        self.assertIsNotNone(op)
        self.assertEqual(op['new'],'26.00')
        self.assertTrue(all(any(ref.endswith('/'+coord) for ref in op['evidence']) for coord in ('C3','D3','C4','D4')))
        self.assertFalse(any('工作簿的比较列表头含义' in o['new'] for o in ops))
        clean,revision=self.root/'equal-clean.docx',self.root/'equal-revision.docx'
        apply_protected_edits(self.root/'base.docx',revision,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(self.root/'base.docx',revision,clean,'QA',ops)['status'],'passed')
        self.assertTrue(verify(self.root,clean)['ok'])

        # Equal numerals on different measurement bases cannot prove the same balance.
        wb=load_workbook(path)
        ws=wb['合并资产负债表']
        ws.insert_rows(4)
        for c,s in enumerate(('计量基础','账面余额','账面余额','公允价值'),1):
            ws.cell(4,c).value=s
        wb.save(path)
        wb.close()
        self.assertFalse(any(o['location']==f'docx/t/{t}/2/2' for o in self.refresh()))

    def test_column_explanation_reaches_original_schedule_review_and_disclosure(self):
        t,_,ops=self.fixture.cash_composition(prior_bank='23.00',extra_prior='上年末余额')
        note,=[o for o in ops if o['kind']=='insert_after' and '工作簿的比较列表头含义' in o['new']]
        clean,revision=self.root/'cash-clean.docx',self.root/'cash-revision.docx'
        apply_protected_edits(self.root/'base.docx',revision,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(self.root/'base.docx',revision,clean,'QA',ops)['status'],'passed')
        paragraphs=[p.text for p in Document(clean).paragraphs]
        self.assertIn(note['new'],paragraphs)
        state=verify(self.root,clean)
        self.assertTrue(state['ok'],state['issues'])
        self.assertTrue(any(g.get('disclosure')==note['new'] for g in state['pending']))
        two_years=next(o for o in ops if o['location']==f'docx/t/{t}/2/2')
        self.assertTrue(set(note['evidence']).intersection(two_years['evidence']))
        doc=Document(clean)
        next(p for p in doc.paragraphs if p.text==note['new']).text='期间均已核实。'
        doc.save(clean)
        self.assertFalse(verify(self.root,clean)['ok'])

    def test_oppositely_dated_third_row_blocks_reassignment(self):
        t,_,_=self.fixture.cash_composition(prior_bank=23,extra_prior='上年年末余额')
        base=self.root/'base.docx'
        doc=Document(base)
        balances=next(table for table in doc.tables if len(table.rows)>2 and table.cell(1,0).text=='货币资金')
        for cell,txt in zip(balances.add_row().cells,['存货','10','12','9']):
            cell.text=txt
        doc.save(base)
        path=self.root/'quarter.xlsx'
        wb=load_workbook(path)
        wb['合并资产负债表'].append(['存货',15,9,12])
        wb.save(path)
        wb.close()
        operations=self.refresh()
        self.assertFalse(any(o['location']==f'docx/t/{t}/2/2' for o in operations))
        notes=[o['new'] for o in operations if o['kind']=='insert_after']
        self.assertTrue(any('年初余额' in s and '上年年末余额' in s and '本表保留原年度数' in s for s in notes))
