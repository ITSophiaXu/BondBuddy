"""Locked denominator and independently scored baseline debt."""
import json
from pathlib import Path
import unittest
from .replay import replay


class BaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = json.loads(Path(__file__).with_name('baseline.json').read_text(encoding='utf-8'))
        cls.result = replay()

    def test_no_new_regressions_per_scenario(self):
        self.assertEqual(self.result['oracle_sha256'], self.baseline['oracle_sha256'],
                         'Frozen fixture/oracle changed; never move the baseline to make a product fix pass')
        current = {(c['transform'], c['case']): c for c in self.result['cases']}
        for old in self.baseline['cases']:
            key = old['transform'], old['case']
            with self.subTest(scenario=key):
                new = current[key]
                self.assertEqual(new['host']['total'], old['host']['total'])
                self.assertLessEqual(new['host']['broken'], old['host']['broken'])
                self.assertLessEqual(new['host']['unresolved'], old['host']['unresolved'])

    def test_353_originally_correct_positions(self):
        cohort = next(c for c in self.result['cases'] if c['transform'] == 'identity' and c['case'] == 'correct')
        self.assertEqual(cohort['host']['broken'], 0)
        self.assertEqual(cohort['host']['maintained_correct'], 357)

    def test_identity_repair_never_corrupts_an_originally_correct_position(self):
        self.assertEqual(self.result['totals']['broken'],0)

    @unittest.expectedFailure
    def test_R1_R2_R10_baseline_known_failures(self):
        # Remove xfail only once all independently observed damage is repaired.
        self.assertEqual(self.result['totals']['broken'], 0)
        self.assertEqual(self.result['totals']['unresolved'], 0)
