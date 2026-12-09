"""Prospective preservation-view equivalence checks for a pure optimization.

These tests also pass before caching. They freeze live-node ownership, literal
metadata, all parsing/lineage inputs and fresh source verdicts; no checker
expected value is used as an independent financial answer.
"""
import copy
import unittest
from decimal import Decimal
from lxml import etree as E
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from financial_checker.test_pending_original_measure import note_fixture, AUTHOR
from financial_checker.test_explicit_original_population import text_node
from financial_checker.test_original_retention import prepared, AUTHOR as NUMERIC_AUTHOR
from bondbuddy_file_authoring import direct_financial_preservation as p
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import q, paragraph_text, serialized


def frozen(views):
    return copy.deepcopy({anchor: [dict(view, node=E.tostring(view['node'])) for view in group]
                          for anchor, group in views.items()})


def fresh(x, reader):
    source = from_fixture(x)
    other = OriginalReviewer(source['materials'], reader.issuer, reader.baseline_periods)
    other.bind_original(copy.deepcopy(reader.retention_original))
    other.original_units = copy.deepcopy(reader.original_units)
    other.retention_author = getattr(reader, 'retention_author', None)
    return other


class PreservationViewEquivalenceTests(unittest.TestCase):
    def test_repeated_views_and_identical_clones_use_their_own_live_nodes(self):
        for transform in TRANSFORMS:
            for case in ('update', 'correct', 'missing', 'ambiguous'):
                with self.subTest(transform=transform, case=case):
                    x, reader, original = note_fixture(transform=transform, case=case)
                    root = x.original._element
                    expected = frozen(p._views(root, reader))
                    for clone in (root, root, copy.deepcopy(root)):
                        views = p._views(clone, reader)
                        self.assertEqual(frozen(views), expected)
                        for group in views.values():
                            for view in group:
                                self.assertIs(view['node'], clone.find(q('body'))[view['block']])
                    clone = copy.deepcopy(root)
                    views = p._views(clone, reader)
                    before = serialized(root)
                    for group in views.values():
                        for view in group:
                            view['node'].set('synthetic-view-owner', 'changed')
                    self.assertEqual(serialized(root), before)
                    self.assertEqual(frozen(p._views(root, reader)), expected)

    def test_returned_metadata_cannot_change_a_later_view(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, reader, _ = note_fixture(transform=transform)
                root = x.original._element
                views = p._views(root, reader)
                expected = frozen(views)
                for group in views.values():
                    for view in group:
                        for record in view['records'].values():
                            record['value'] = Decimal(1)
                        view['records'].clear()
                        view['claims'].clear()
                        view['population_context'] = {'status': 'synthetic-tamper'}
                self.assertEqual(frozen(p._views(root, reader)), expected)

    def test_explicit_observation_inputs_and_xml_changes_are_independent(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, reader, _ = note_fixture(transform=transform)
                root = x.original._element
                records = reader.observations(root, include_empty=True)
                first = frozen(p._views(root, reader, records))
                numeric = next(r for r in records if r['kind'] == 'cell' and r.get('value') is not None)
                numeric['value'] += numeric['quantum'] * 17
                current = frozen(p._views(root, reader, records))
                self.assertNotEqual(first, current)
                self.assertEqual(current, frozen(p._views(root, fresh(x, reader), copy.deepcopy(records))))
                root.find(q('body')).find(q('tbl')).set('synthetic-input-version', 'changed')
                self.assertEqual(frozen(p._views(root, reader)), frozen(p._views(root, fresh(x, reader))))

    def test_borrowed_unit_context_matches_a_fresh_independent_parse(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, reader, original = note_fixture(transform=transform)
                for root in (original, x.original._element):
                    caption = root.find(q('body')).find(q('tbl')).getprevious()
                    text_node(caption, '表 1-1 ' + paragraph_text(caption))
                reader.bind_original(original)
                caption = x.original._element.find(q('body')).find(q('tbl')).getprevious()
                text_node(caption, paragraph_text(caption).replace('单位：万元', '').replace('单位：亿元', ''))
                root = x.original._element
                self.assertTrue(reader.original_units)
                prior = frozen(p._views(root, reader))
                observed = []
                for unit in ('元', '万元', '亿元'):
                    reader.original_units = {key: {unit} for key in reader.original_units}
                    current = frozen(p._views(root, reader))
                    self.assertEqual(current, frozen(p._views(root, fresh(x, reader))))
                    observed.append(current)
                if any(record.get('unit') for group in prior.values() for view in group for record in view['records'].values()):
                    self.assertTrue(any(prior != result for result in observed))
                else:
                    self.assertTrue(all(record.get('unit') is None for group in observed[-1].values() for view in group for record in view['records'].values()))

    def test_original_lineage_author_and_record_context_remain_inputs(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, reader, original = note_fixture(transform=transform)
                for root in (original, x.original._element):
                    text_node(root.find(q('body')).find(q('tbl')).getprevious(), '发行人合并 单位：万元')
                reader.bind_original(original)
                reader.retention_author = AUTHOR
                root = x.original._element
                initial = frozen(p._views(root, reader))
                self.assertTrue(initial)
                reader.retention_author = 'Another synthetic retention author'
                current = frozen(p._views(root, reader))
                self.assertNotEqual(initial, current)
                self.assertEqual(current, frozen(p._views(root, fresh(x, reader))))
                reader.retention_author = AUTHOR
                reader.bind_original(original)
                initial = frozen(p._views(root, reader))
                reader.retention_records[0]['label_claim'] += '独立原稿标签'
                current = frozen(p._views(root, reader))
                other = fresh(x, reader)
                other.retention_records = copy.deepcopy(reader.retention_records)
                self.assertNotEqual(initial, current)
                self.assertEqual(current, frozen(p._views(root, other)))
                reader.bind_original(original)
                p._views(root, reader)
                node = next(reader.retention_original.iter(q('t')))
                node.text = (node.text or '') + '原稿结构已变'
                current = frozen(p._views(root, reader))
                self.assertFalse(current)
                self.assertEqual(current, frozen(p._views(root, fresh(x, reader))))

    def test_owner_and_report_context_equal_a_fresh_parse(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, reader, _ = note_fixture(transform=transform)
                root = x.original._element
                p._views(root, reader)
                end = x.data['target']['details']['target_reporting_periods'][0]['end']
                reader.baseline_periods = ({'end': str(int(end[:4]) + 1) + end[4:]},)
                self.assertEqual(frozen(p._views(root, reader)), frozen(p._views(root, fresh(x, reader))))
                reader.issuer += '独立合成主体'
                self.assertEqual(frozen(p._views(root, reader)), frozen(p._views(root, fresh(x, reader))))

    def test_current_source_verdict_is_not_a_view_result(self):
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x, _, _, _, original, source = prepared(transform, 'missing', True)
                reader = OriginalReviewer(source['materials'], source['issuer_name'], x.data.get('source_reporting_periods', []))
                reader.bind_original(original)
                reader.retention_author = NUMERIC_AUTHOR
                root = copy.deepcopy(x.original._element)
                first = copy.deepcopy(root)
                self.assertTrue(p.prepare(root, first, reader, NUMERIC_AUTHOR))
                p._views(root, reader)
                for record in reader.retention_records:
                    if record.get('key') and record.get('value') is not None:
                        reader.index[record['key']] = [dict(record, value=record['value'] + record['quantum'] * 17)]
                after = copy.deepcopy(root)
                self.assertFalse(p.prepare(root, after, reader, NUMERIC_AUTHOR))
                self.assertEqual(serialized(root), serialized(after))


if __name__ == '__main__':
    unittest.main()
