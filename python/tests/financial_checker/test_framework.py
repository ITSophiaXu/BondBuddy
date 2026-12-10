import ast
import copy
from pathlib import Path
import tempfile
import unittest
from . import fixtures, oracle
from .fixtures import generate, TRANSFORMS


class FrameworkTests(unittest.TestCase):
    def test_oracle_has_no_product_dependency(self):
        for module in (fixtures, oracle):
            source = Path(module.__file__).read_text(encoding='utf-8')
            imports = [ast.unparse(n) for n in ast.walk(ast.parse(source)) if isinstance(n, (ast.Import, ast.ImportFrom))]
            self.assertFalse(any('financial_occurrences' in n or 'direct_financial' in n or 'bondbuddy_file_authoring' in n for n in imports))

    def test_reproducible_all_transformations_and_four_cases(self):
        for transform in TRANSFORMS:
            for case in ('update', 'correct', 'missing', 'ambiguous'):
                with self.subTest(transform=transform, case=case):
                    a = generate(transform=transform, case=case)
                    b = generate(transform=transform, case=case)
                    self.assertEqual(a.original._element.xml, b.original._element.xml)
                    self.assertEqual(a.source._element.xml, b.source._element.xml)
                    self.assertEqual(a.answers, b.answers)
                    scores = oracle.score(a.original._element, a.original._element, a.answers)
                    self.assertEqual(scores['broken'], 0)
                    with tempfile.TemporaryDirectory() as td:
                        a.save(td)
                        self.assertEqual(len(list(Path(td).iterdir())), 3)

    def test_independent_scorer_detects_corruption_and_deleted_position(self):
        a = generate(case='correct', stable=353); root = copy.deepcopy(a.original._element)
        p = next(p for p in root.iter() if p.get(fixtures.TAG) == 'cell-0')
        p.getparent().remove(p)
        result = oracle.score(a.original._element, root, a.answers)
        self.assertEqual(result['broken'], 1)
        self.assertEqual(result['total'], 357)

    def test_all_transformations_actually_replayed(self):
        from .replay import replay
        result = replay()
        self.assertTrue(set(TRANSFORMS) <= {r['transform'] for r in result['cases']})
        self.assertEqual(len(result['cases']), (len(TRANSFORMS)+9)*4)


if __name__ == '__main__': unittest.main()
