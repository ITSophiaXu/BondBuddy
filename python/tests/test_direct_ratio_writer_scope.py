from copy import deepcopy
from hashlib import sha256
import json
import unittest

from openpyxl import load_workbook

import test_direct_financial_ratio_schedules as fixtures
from bondbuddy_file_authoring.direct_obligations import FinalLocations, prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class RatioWriterScope(unittest.TestCase):
    job = fixtures.RollingRatioSchedules.job
    lead = '2037年、2038年1-6月，发行人应收账款周转率分别为1.30和1.00。'

    def add_parent_statements(self):
        path = self.root / 'book.xlsx'
        book = load_workbook(path)
        for sheet in list(book):
            parent = book.copy_worksheet(sheet)
            parent.title = sheet.title.replace('合并', '母公司')
            parent['A1'] = parent.title
            for row in parent.iter_rows(min_row=4):
                row[1].value *= 3
        book.save(path)
        book.close()
        config = json.loads((self.root / 'input.json').read_bytes())
        next(m for m in config['materials'] if m['path'] == path.name)['sha256'] = sha256(path.read_bytes()).hexdigest()
        (self.root / 'input.json').write_text(json.dumps(config), encoding='utf-8')
        files = prepare(self.root)
        self.ops = json.loads((self.root / files['plan']).read_bytes())['operations']

    def check_coedit(self, claim, old, updated, with_parent=False):
        source = self.lead + claim
        self.job(paragraph=source)
        if with_parent:
            self.add_parent_statements()
        loc = f'docx/p/{self.p}'
        op = next(o for o in self.ops if o['kind'] == 'replace' and o['location'] == loc)
        expected = self.lead.replace('1-6月', '1-9月').replace('和1.00', '和2.00') + claim
        self.assertEqual(op['new'], expected)
        clean = self.root / 'clean.docx'
        apply_protected_edits(self.root/'base.docx', self.root/'tracked.docx', clean, 'QA', self.ops)
        self.assertEqual(FinalLocations(clean, self.ops).read(loc), expected)
        self.assertTrue(verify(self.root, clean)['ok'])

        plan = deepcopy(self.ops)
        forged = next(o for o in plan if o['kind'] == 'replace' and o['location'] == loc)
        binding = forged['field_binding']
        forged['new'] = binding['new'] = expected.replace(old, updated)
        start = source.rindex(old)
        binding['other_spans'].append(dict(start=start, end=start+len(old), value=updated))
        with self.assertRaisesRegex(ValueError, 'FIELD_AUTHORITY'):
            apply_protected_edits(self.root/'base.docx', self.root/'forged.docx',
                                  self.root/'forged-clean.docx', 'QA', plan)

    def test_parent_turnover_cannot_borrow_the_consolidated_ratio_row(self):
        self.check_coedit('报告期内，发行人母公司存货周转率分别为0.78及0.40。', '0.40', '0.80')

    def test_parent_revenue_cannot_borrow_the_consolidated_amount_row(self):
        self.check_coedit('报告期内，发行人母公司营业收入分别为12.00万元及10.00万元。', '10.00', '24.00')

    def test_parent_statements_with_identical_dates_do_not_authorize_the_consolidated_table(self):
        self.check_coedit('报告期内，发行人母公司存货周转率分别为0.78及0.40。', '0.40', '0.80',
                          with_parent=True)

    def test_following_named_scope_controls_the_companion_amount(self):
        self.check_coedit('报告期内，发行人存货周转率分别为0.78及0.40。上述存货指标为母公司口径。',
                          '0.40', '0.80')
