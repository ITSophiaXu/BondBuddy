"""Tests first for repeated exact-input table-lineage proof work.

Origin: the unchanged-budget C41 Node timeout. These synthetic probes freeze
structural proof semantics, invalidation and ownership before an optimization.
They do not supply a financial answer or relax any review gate.
"""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from decimal import Decimal
from .fixtures import generate, TRANSFORMS
from bondbuddy_file_authoring import check
from bondbuddy_file_authoring import direct_financial_preservation as preservation
from bondbuddy_file_authoring.word_patch import Patcher, q, serialized

AUTHOR = 'Synthetic lineage author'


def fixture(transform='identity', case='update'):
    doc = generate(transform=transform, case=case).original
    table = doc.tables[0]
    original = copy.deepcopy(doc._element)
    paragraph = table.cell(1, 0 if transform == 'columns' else 1).paragraphs[0]
    old = paragraph.text
    if case != 'correct':
        Patcher(doc._element, True, AUTHOR).patch(paragraph._p, old, str(Decimal(old) + 1))
    return doc._element, SimpleNamespace(retention_original=original, retention_author=AUTHOR)

class TableLineageCacheTests(unittest.TestCase):
    def test_equal_roots_reuse_only_the_structural_rejection(self):
        root, reviewer = fixture()
        before = serialized(root)
        with patch.object(check, 'resolve_revisions', wraps=check.resolve_revisions) as resolve:
            self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})
            self.assertEqual(preservation._original_tables(copy.deepcopy(root), reviewer), {3: 3})
            self.assertEqual(resolve.call_count, 1)
        self.assertEqual(serialized(root), before)

    def test_PR0_four_outcomes_and_all_transformations_preserve_lineage(self):
        for transform in TRANSFORMS:
            for case in ('update', 'correct', 'missing', 'ambiguous'):
                with self.subTest(transform=transform, case=case):
                    root, reviewer = fixture(transform, case)
                    before = serialized(root)
                    self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})
                    self.assertEqual(preservation._original_tables(copy.deepcopy(root), reviewer), {3: 3})
                    self.assertEqual(serialized(root), before)
    def test_returned_mapping_is_detached_from_later_results(self):
        root, reviewer = fixture()
        first = preservation._original_tables(root, reviewer)
        self.assertEqual(first, {3: 3})
        first.clear()
        self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})

    def test_changed_raw_root_must_repeat_rejection_and_fail_closed(self):
        for mode in ('text', 'structure', 'revision_author'):
            with self.subTest(mode=mode):
                root, reviewer = fixture()
                self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})
                if mode == 'text':
                    root.find(q('body')).find(q('p')).find('.//' + q('t')).text = 'Changed claim'
                elif mode == 'structure':
                    root.find('.//' + q('gridCol')).set(q('w'), '11')
                else:
                    for node in root.iter(q('ins'), q('del')):
                        node.set(q('author'), 'Different author')
                self.assertEqual(preservation._original_tables(root, reviewer), {})

    def test_original_and_author_changes_invalidate_a_success(self):
        for mode in ('original', 'author', 'missing_original', 'missing_author'):
            with self.subTest(mode=mode):
                root, reviewer = fixture()
                self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})
                if mode == 'original':
                    reviewer.retention_original.find('.//' + q('t')).text = 'Changed original'
                elif mode == 'author':
                    reviewer.retention_author = 'Different author'
                elif mode == 'missing_original':
                    reviewer.retention_original = None
                else:
                    reviewer.retention_author = None
                self.assertEqual(preservation._original_tables(root, reviewer), {})

    def test_failed_proof_cannot_survive_a_corrected_original(self):
        root, reviewer = fixture()
        valid = copy.deepcopy(reviewer.retention_original)
        reviewer.retention_original.find('.//' + q('t')).text = 'Wrong original'
        self.assertEqual(preservation._original_tables(root, reviewer), {})
        reviewer.retention_original = valid
        self.assertEqual(preservation._original_tables(root, reviewer), {3: 3})

    def test_cache_is_bounded_and_reviewer_local(self):
        root, reviewer = fixture()
        roots = [copy.deepcopy(root) for _ in range(4)]
        for index, variant in enumerate(roots):
            variant.set('synthetic-raw-variant', str(index))
        with patch.object(check, 'resolve_revisions', wraps=check.resolve_revisions) as resolve:
            for variant in roots:
                self.assertEqual(preservation._original_tables(variant, reviewer), {3: 3})
            self.assertEqual(resolve.call_count, 4)
            self.assertEqual(preservation._original_tables(roots[0], reviewer), {3: 3})
            self.assertEqual(resolve.call_count, 5)
            other = SimpleNamespace(retention_original=reviewer.retention_original, retention_author=AUTHOR)
            self.assertEqual(preservation._original_tables(root, other), {3: 3})
            self.assertEqual(resolve.call_count, 6)


if __name__ == '__main__':
    unittest.main()