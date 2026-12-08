"""Tests first for exact-input reviewer observation reuse, without verdict reuse."""
import copy,unittest
from unittest.mock import patch
from docx import Document
from .test_period_binding import period_document
from .raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_review as review
from bondbuddy_file_authoring.direct_financial_preservation import _views
from bondbuddy_file_authoring.word_patch import q,serialized


class ReviewObservationCacheTests(unittest.TestCase):
    def test_equal_input_reuses_parse_but_changed_xml_or_context_must_parse_again(self):
        root=Document()._element;reviewer=review.OriginalReviewer([],'Synthetic')
        with patch.object(review,'scan',return_value=[]) as scan:
            reviewer.certify(root);reviewer.certify(copy.deepcopy(root));self.assertEqual(scan.call_count,1)
            # Even changes invisible to the accepted signature invalidate XML.
            root.set('different-xml','yes');reviewer.certify(root);self.assertEqual(scan.call_count,2)
            reviewer.baseline_periods=({'end':'2037-09-30'},);reviewer.certify(root);self.assertEqual(scan.call_count,3)
            reviewer.original_units={('synthetic',):{'万元'}};reviewer.certify(root);self.assertEqual(scan.call_count,4)
            reviewer.issuer='Another synthetic owner';reviewer.certify(root);self.assertEqual(scan.call_count,5)

    def test_cached_observations_are_deeply_isolated_and_source_verdict_is_fresh(self):
        root=Document()._element;reviewer=review.OriginalReviewer([],'Synthetic')
        record={'key':None,'nested':{'values':['original']}}
        with patch.object(review,'scan',return_value=[record]) as scan:
            first=reviewer.certify(root);first[0]['nested']['values'].append('caller mutation')
            record['nested']['values'].append('parser mutation')
            second=reviewer.certify(root);self.assertEqual(second[0]['nested']['values'],['original']);self.assertEqual(scan.call_count,1)
        x,*_=period_document('correct');sources=from_fixture(x);reviewer=review.OriginalReviewer(sources['materials'],sources['issuer_name']);root=x.original._element
        first=reviewer.certify(root);self.assertIn('independently_verified',{r['review'] for r in first})
        reviewer.index.clear();reviewer.formulas=None
        second=reviewer.certify(root);self.assertNotIn('independently_verified',{r['review'] for r in second})

    def test_cache_is_bounded_and_not_shared_between_reviewers(self):
        roots=[Document()._element for _ in range(3)]
        for i,root in enumerate(roots):root.set('case',str(i))
        a=review.OriginalReviewer([],'Synthetic');b=review.OriginalReviewer([],'Synthetic')
        with patch.object(review,'scan',return_value=[]) as scan:
            for root in roots:a.certify(root)
            a.certify(roots[0]);self.assertEqual(scan.call_count,4)
            b.certify(roots[0]);self.assertEqual(scan.call_count,5)

    def test_cached_observations_never_reuse_mutable_view_nodes(self):
        x,*_=period_document('correct');sources=from_fixture(x);reviewer=review.OriginalReviewer(sources['materials'],sources['issuer_name']);root=x.original._element;other=copy.deepcopy(root)
        a=_views(root,reviewer);b=_views(other,reviewer)
        self.assertTrue(a);self.assertEqual(set(a),set(b))
        for key in a:
            for old,new in zip(a[key],b[key]):
                self.assertIsNot(old['node'],new['node']);self.assertIs(new['node'].getparent(),other.find(q('body')))
        self.assertEqual(serialized(root),serialized(other))
