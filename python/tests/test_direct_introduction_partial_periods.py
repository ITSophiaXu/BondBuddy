import hashlib
import unittest

from docx import Document
from bondbuddy_file_authoring.direct_obligations import verify

import test_direct_note_schedule_rollforward as fixtures


class PartialScheduleIntroductions(unittest.TestCase):
    source_fixture = fixtures.PhysicalNoteSchedules.projects
    lead = '截至2034年4月末，发行人开发成本构成如下：'

    def render(self, root, data):
        baseline = root / data['baseline_path']
        doc = Document(baseline)
        caption = next(p for p in doc.paragraphs if p.text.startswith('表2-2'))
        intro = caption.insert_paragraph_before(self.lead)
        self.location = f'docx/p/{doc.element.body.index(intro._p)}'
        doc.save(baseline)
        data['baseline_sha256'] = data['materials'][0]['sha256'] = hashlib.sha256(baseline.read_bytes()).hexdigest()
        self.operations = fixtures.PhysicalNoteSchedules.render(self, root, data)
        return self.operations

    def test_partial_schedule_dates_its_introduction_and_preserves_a_separate_historical_clause(self):
        history = '截至2033年末，公司已完成上一轮项目核查。'
        self.lead = history + self.lead
        _, paragraphs = self.source_fixture(cutoff='chapter')
        self.assertTrue(any(p.startswith('表2-2') and '2034年8月末' in p for p in paragraphs))
        replacements = [o for o in self.operations if o['location'] == self.location and o['kind'] == 'replace']
        self.assertEqual(len(replacements), 1)
        new = replacements[0]['new']
        self.assertTrue(new.startswith(history))
        self.assertIn('2034年8月末', new)
        self.assertNotIn('截至2034年4月末，发行人开发成本构成如下', new)
        self.assertIn(new, paragraphs)
        qualifier = paragraphs[paragraphs.index(new) + 1]
        self.assertIn('历史比较', qualifier)
        self.assertIn('待核实', qualifier)
        original = Document(self.verify_root / 'origin.docx')
        table_index = original.element.body.index(original.tables[1]._tbl)
        self.assertIn(f'origin.docx#docx/t/{table_index}/1/3', replacements[0]['evidence'])

        # A current caption cannot justify the intro when its historical-only
        # cells have independently been changed to unconditional current values.
        altered = Document(self.verify_root / 'clean.docx')
        altered.tables[1].cell(1, 3).text = '9.00'
        altered.save(self.verify_root / 'altered.docx')
        report = verify(self.verify_root, 'altered.docx')
        self.assertIn(replacements[0]['obligation_id'], [issue.get('id') for issue in report['issues']])

    def test_retains_standalone_historical_claims_other_entities_and_unrolled_tables(self):
        for lead, conflict in [
                ('截至2034年4月末，发行人开发成本构成已经审计。', None),
                ('截至2034年4月末，担保人开发成本构成如下：', None),
                ('截至2034年4月末，发行人预计开发成本构成如下：', None),
                (self.lead, 'control')]:
            with self.subTest(lead=lead, conflict=conflict):
                self.lead = lead
                _, paragraphs = self.source_fixture(conflict, cutoff='chapter')
                self.assertIn(lead, paragraphs)
                self.assertFalse(any(o['location'] == self.location and o['kind'] == 'replace' for o in self.operations))
