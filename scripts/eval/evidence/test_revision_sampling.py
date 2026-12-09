import json
import tempfile
import unittest
from pathlib import Path

from scripts.eval.evidence.build import RECOMMENDATION
from scripts.eval.evidence.publish import jsonlines, sha
from scripts.eval.evidence.review_sampling import spot_check


class RevisionSamplingTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        base = Path(scope.name)
        self.identity = dict(case_id='sample', gold_sha256='gold', expected_sha256='ruler',
                             historical_sha256='historical', materials=[])
        self.previous = base/'sample.jsonl'
        package = base/'sample'
        package.mkdir()
        classes = [('number','A5'),('number','A5-身份'),('text','A5'),('number','A1-候选')]
        self.rows = []
        for i in range(72):
            kind, cls = classes[i % len(classes)]
            self.rows.append({'row_number':i+1, 'item_id':f'item-{i//2}', 'selector':{'cell':i},
                              'kind':kind, 'class':cls, 'target_locator':{'row':i},
                              'evidence':{'reason':'synthetic'}})
        old_rows = [dict(row, **{'class':'A5'}) for row in self.rows]
        old_bytes = jsonlines(old_rows)
        self.previous.write_bytes(old_bytes)
        self.original, n, _ = spot_check(old_rows, sha(old_bytes), self.identity)
        self.old_sample = package/'spot-check.md'
        self.old_sample.write_bytes(self.original)
        hashes = {'sample.jsonl':sha(old_bytes), 'sample/spot-check.md':sha(self.original)}
        (package/'manifest.json').write_text(json.dumps({**self.identity,'files':hashes,'spot_check_rows':n}), encoding='utf-8')

    def test_new_numeric_suggestions_remain_unresolved(self):
        for cls in ('A5-身份','A1-候选','A5'):
            self.assertEqual(RECOMMENDATION[cls], 'unresolved')

    def test_previous_twenty_preserved_and_twenty_new_occurrences_cover_eligible_strata(self):
        answer = spot_check(self.rows, 'revised', self.identity, self.previous)
        text, count, proof = answer
        self.assertTrue(text.startswith(self.original))
        self.assertEqual(count, 40)
        self.assertEqual(proof['previous_ledger_sha256'], sha(self.previous.read_bytes()))
        entries = [line.split(' | ') for line in text.decode().splitlines() if line.startswith('| ') and line[2:3].isdigit()]
        self.assertEqual(len({entry[0] for entry in entries}), 40)
        self.assertEqual({(e[2],e[3]) for e in entries[20:]}, {('number','A5-身份'),('number','A5'),('text','A5')})
        self.assertEqual(answer, spot_check(self.rows, 'revised', self.identity, self.previous))

    def test_changed_prior_or_reordered_occurrences_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'DENOMINATOR'):
            spot_check(list(reversed(self.rows)), 'revision', self.identity, self.previous)
        with self.assertRaisesRegex(ValueError, 'INPUT'):
            spot_check(self.rows, 'revision', dict(self.identity,gold_sha256='other'), self.previous)
        self.old_sample.write_bytes(self.original + b'altered')
        with self.assertRaisesRegex(ValueError, 'DIGEST'):
            spot_check(self.rows, 'revision', self.identity, self.previous)
