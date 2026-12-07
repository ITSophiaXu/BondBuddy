"""G1 guard. Private name lists are optional local-only UTF-8 lines.

No matched literal is included in an assertion message. Whitelist entries are
standard dimensions/limits, never sample amounts. Scan strings as well as AST
numbers so Decimal('...') and numeric comparisons cannot bypass the guard.
"""
import ast
import os
from pathlib import Path
import re
import unittest
from .fixtures import generate

ROOT = Path(__file__).resolve().parents[2]
STANDARD = {
    '10000': 'RMB ten-thousand conversion', '100000000': 'RMB hundred-million conversion',
    '4096': 'bounded LRU cache size', '2000': 'report-heading scan byte/character limit',
    '20000': 'report scope evidence scan limit', '1400': 'OOXML label column width in twips',
    '1100': 'OOXML monetary column minimum width in twips',
    '1024': 'KiB conversion', '12000': 'bounded summary character count',
    '32768': 'bounded diagnostic character count',
    '300000': 'Python worker subprocess timeout in milliseconds',
    '660000': 'bounded dual Word rendering timeout in milliseconds',
}


def files():
    folder = ROOT / 'bondbuddy_file_authoring'
    found = set(folder.glob('*financial*.py')) | {folder / 'direct_delivery.py'}
    found |= set((folder / 'financial').glob('*.py'))
    worker = ROOT.parent / 'apps/worker/src'
    found |= set(worker.glob('*financial*.ts')) | {worker / 'file-authoring-stage.ts', worker / 'direct-docx-delivery.ts'}
    return sorted(p for p in found if p.is_file() and '.test.' not in p.name)


def violations():
    forbidden = {generate(seed=n).data['target']['issuer_name'] for n in (7103, 9191)}
    if private := os.environ.get('FC_PRIVATE_NAMES'):
        forbidden.update(n.strip() for n in Path(private).read_text(encoding='utf-8').splitlines() if n.strip())
    found = []
    for path in files():
        text = path.read_text(encoding='utf-8-sig')
        if any(name in text for name in forbidden): found.append((path.name, 'proprietary_name'))
        if path.suffix == '.py':
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant):
                    value = str(node.value)
                    if re.fullmatch(r'\d{4,}(?:\.\d+)?', value) and value not in STANDARD:
                        found.append((path.name, node.lineno, 'unapproved_numeric_literal'))
                if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
                    condition = ast.get_source_segment(text, node.test) or ''
                    if re.search(r"['\"](?:19|20)\d{2}(?:[-年/]\d{1,2})?['\"]", condition):
                        found.append((path.name, node.lineno, 'literal_period_branch'))
        else:
            for i, line in enumerate(text.splitlines(), 1):
                # Ignore universal numeric regex syntax and comments.
                code = line.split('//')[0]
                for number in re.findall(r'(?<![\w\\])\d{4,}(?![\w])', code):
                    if number not in STANDARD: found.append((path.name, i, 'unapproved_numeric_literal'))
            if re.search(r"['\"][^'\"]*(?:19|20)\d{2}[-年][^'\"]*['\"]", text):
                # The pre-existing native extractor has legacy sample-specific
                # selection. PR0 records this debt without changing behavior.
                found.append((path.name, 'literal_period_or_legacy_identity'))
    return sorted(set(found), key=str)


class StaticGuardTests(unittest.TestCase):
    def test_no_sample_rules(self):
        legacy = [v for v in violations() if v[0] == 'native-financial-fact-extractor.ts']
        self.assertEqual([v for v in violations() if v not in legacy], [])
        self.assertEqual(len(legacy), 3, 'Pre-existing guard debt changed: review explicitly')

    @unittest.expectedFailure
    def test_existing_legacy_extractor_debt_R1(self):
        self.assertEqual(violations(), [])

    def test_guard_reaches_python_and_worker(self):
        paths = files()
        self.assertTrue(any(p.suffix == '.py' for p in paths))
        self.assertTrue(any(p.suffix == '.ts' for p in paths))
        self.assertTrue(all(STANDARD.values()))
