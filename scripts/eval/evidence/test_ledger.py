import unittest
from ledger import check_denominator, stratified_sample

class EvidenceLedgerTests(unittest.TestCase):
    def test_denominator_checks_each_occurrence_in_order(self):
        rows = [{'item_id': 'example-a'}, {'item_id': 'example-a'}, {'item_id': 'example-b'}]
        check_denominator(rows, list(rows))
        with self.assertRaises(ValueError):
            check_denominator(rows, [rows[0], rows[2], rows[2]])

    def test_spot_check_is_reproducible_and_includes_rare_conclusions(self):
        rows = [{'row_number': i + 1, 'class': 'A3' if i < 30 else 'A4'} for i in range(31)]
        first = stratified_sample(rows, 'synthetic-frozen-input', 20)
        self.assertEqual(first, stratified_sample(rows, 'synthetic-frozen-input', 20))
        self.assertEqual(len({r['row_number'] for r in first}), 20)
        self.assertEqual({r['class'] for r in first}, {'A3', 'A4'})
