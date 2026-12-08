import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.eval.evidence.build import read_output_changes


class GenerationTests(unittest.TestCase):
    def test_scored_document_and_every_sidecar_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = root / 'output.docx'
            doc.write_bytes(b'synthetic-output')
            evidence = {'output_sha256':hashlib.sha256(doc.read_bytes()).hexdigest()}
            parts = {'changes.jsonl':b'{"id":"first"}\n', 'core.jsonl':b'', 'evidence.json':json.dumps(evidence).encode(), 'text-audit.jsonl':b''}
            hashes = [hashlib.sha256(data).hexdigest() for data in parts.values()]
            generation = hashlib.sha256(json.dumps(hashes,separators=(',',':')).encode()).hexdigest()
            directory = root / generation
            directory.mkdir()
            for name,data in parts.items():
                (directory / name).write_bytes(data)
            card = {'case_id':'synthetic','expected_sha256':'test-digest','changes_ref':f'private://scores/example/{generation}/changes.jsonl'}
            (root/'scorecard.json').write_text(json.dumps(card))
            job = {**card, 'changes_path':directory/'changes.jsonl', 'output_docx':doc}
            self.assertEqual(read_output_changes(job), [{'id':'first'}])
            doc.write_bytes(b'other-output')
            with self.assertRaisesRegex(ValueError,'DOCUMENT_MISMATCH'):
                read_output_changes(job)
            (directory/'changes.jsonl').write_bytes(b'{"id":"other"}\n')
            with self.assertRaises(ValueError):
                read_output_changes(job)
