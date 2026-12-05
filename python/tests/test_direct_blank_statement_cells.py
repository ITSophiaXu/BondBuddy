import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection


class BlankStatementCells(unittest.TestCase):
    def run_statement(self, *, treasury=0, closing=150000, owner=None, raw=None):
        from test_direct_income_formulas import IncomeFormulas
        setup = IncomeFormulas()
        self.addCleanup(setup.doCleanups)
        setup.sources(parent=True)
        root = setup.root
        base = Document(root / 'base.docx')
        table = base.tables[0]
        for label in ('流动资产', '其他流动资产', '其他非流动负债', '减：库存股'):
            table.add_row().cells[0].text = label
        base.save(root / 'base.docx')
        book = load_workbook(root / 'book.xlsx')
        sheet = book['母公司资产负债表']
        sheet.append(['其他流动资产', 0, None])
        sheet.append(['其他非流动负债', None, None])
        sheet.append(['减：库存股', raw, None])
        equity = book['母公司所有者权益变动表']
        equity.insert_cols(2)
        equity['B4'] = '减：库存股'
        equity['B5'] = 0
        if treasury is not None:
            equity['B6'] = treasury
        equity['C6'] = closing
        if owner:
            equity['A2'] = '编制单位：' + owner
        book.save(root / 'book.xlsx')
        book.close()
        data = json.loads((root / 'input.json').read_bytes())
        for material in data['materials']:
            material['sha256'] = hashlib.sha256((root / material['path']).read_bytes()).hexdigest()
        data['baseline_sha256'] = data['materials'][0]['sha256']
        (root / 'input.json').write_text(json.dumps(data), encoding='utf-8')
        report = ob.prepare(root)
        ops = json.loads((root / report['plan']).read_bytes())['operations']
        direct_protection.apply_protected_edits(root/'base.docx', root/'marked.docx', root/'clean.docx', 'QA', ops)
        projection = direct_protection.verify_protected_edits(root/'base.docx', root/'marked.docx', root/'clean.docx', 'QA', ops)
        self.assertEqual(projection['status'], 'passed')
        return {r.cells[0].text: r.cells[1].text for r in Document(root/'clean.docx').tables[0].rows}

    def test_explicit_reported_zero_reaches_empty_account_but_not_its_heading_or_an_unknown(self):
        values = self.run_statement()
        self.assertEqual(values['其他流动资产'], '0.00')
        self.assertEqual(values['流动资产'], '')
        self.assertEqual(values['其他非流动负债'], '')

    def test_blank_treasury_account_needs_current_component_in_independently_reconciled_equity(self):
        self.assertEqual(self.run_statement()['减：库存股'], '0.00')
        for options in (dict(treasury=None), dict(closing=151000), dict(owner='合成外部主体有限公司'), dict(raw='=123')):
            with self.subTest(options=options):
                self.assertEqual(self.run_statement(**options)['减：库存股'], '')
