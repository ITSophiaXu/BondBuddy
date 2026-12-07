import unittest

from bondbuddy_file_authoring.direct_table_audit import review


class DirectTableAuditTest(unittest.TestCase):
    def setUp(self):
        self.audit = {
            'version': 'direct-table-audit-v1',
            'source_tables': 2,
            'retained_source_tables': 1,
            'deleted_source_tables': [{'source_table_id': 'docx/t/0'}],
            'inserted_tables': 1,
            'accepted_tables': 2,
        }

    def test_missing_ledger_is_reported(self):
        result = review(self.audit, None)
        self.assertEqual(result['issues'], [{'source_table_id': 'docx/t/0', 'reason': 'missing_or_duplicate_decision'}])

    def test_specific_replacement_is_accepted(self):
        ledger = {'version': 'direct-table-decisions-v1', 'decisions': [
            {'source_table_id': 'docx/t/0', 'reason_text': 'Current-period replacement',
             'evidence_refs': ['financial note page 3 table 2'], 'replacement_locations': ['docx/t/1']}]}
        result = review(self.audit, ledger)
        self.assertEqual(result['issues'], [])
        self.assertEqual(result['reviewed_deletions'], 1)

    def test_fictitious_replacement_is_reported(self):
        ledger = {'version': 'direct-table-decisions-v1', 'decisions': [{'source_table_id': 'docx/t/0', 'reason_text': 'Replaced',
                                'evidence_refs': ['note 3'], 'replacement_locations': ['docx/t/99']}]}
        self.assertEqual(review(self.audit, ledger)['issues'][0]['reason'], 'replacement_location_missing')

    def test_no_replacement_needs_explanation(self):
        ledger = {'version': 'direct-table-decisions-v1', 'decisions': [{'source_table_id': 'docx/t/0', 'reason_text': 'Out of scope',
                                'evidence_refs': ['source p.2'], 'replacement_locations': []}]}
        self.assertEqual(review(self.audit, ledger)['issues'][0]['reason'], 'replacement_explanation_missing')


if __name__ == '__main__':
    unittest.main()
