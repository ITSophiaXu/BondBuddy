"""Tests first: pure prose observations must reuse only complete literal context."""
import copy,unittest
from unittest.mock import patch
from .test_period_binding import period_document
from bondbuddy_file_authoring import direct_financial_review as review
from bondbuddy_file_authoring.word_patch import q


class ProseObservationCacheTests(unittest.TestCase):
    def test_unrelated_xml_change_reuses_prose_but_text_or_scope_must_invalidate(self):
        x,*_=period_document('correct');root=x.original._element;issuer=x.data['target']['issuer_name'];reviewer=review.OriginalReviewer([],issuer)
        with patch.object(review,'_prose_observations',wraps=review._prose_observations) as parse:
            first=reviewer.certify(root);count=parse.call_count;self.assertGreater(count,0)
            other=copy.deepcopy(root);other.set('unrelated-xml-attribute','different')
            second=reviewer.certify(other);self.assertEqual(parse.call_count,count);self.assertEqual(first,second)
            paragraph=other.find(q('body')).findall(q('p'))[-1];paragraph.find('.//'+q('t')).text+='保留新的说明。'
            reviewer.certify(other);self.assertGreater(parse.call_count,count);count=parse.call_count
            caption=other.find(q('body')).findall(q('p'))[-2]
            for node in caption.iter(q('t')):node.text=(node.text or '').replace('合并','母公司')
            after=reviewer.certify(other);self.assertGreater(parse.call_count,count)
            self.assertTrue(any(r['kind']=='prose' and r['key'] and r['key'][1]=='parent' for r in after))

    def test_owner_periods_and_physical_block_address_are_part_of_prose_context(self):
        x,*_=period_document('correct');root=x.original._element;issuer=x.data['target']['issuer_name'];reviewer=review.OriginalReviewer([],issuer)
        with patch.object(review,'_prose_observations',wraps=review._prose_observations) as parse:
            before=reviewer.certify(root);count=parse.call_count
            reviewer.issuer=issuer+'Variant';changed=reviewer.certify(root);self.assertGreater(parse.call_count,count);count=parse.call_count
            self.assertTrue(any(r['kind']=='prose' and r['key'] and r['key'][0]==reviewer.issuer for r in changed))
            reviewer.baseline_periods=({'end':x.data['source_reporting_periods'][0]['end']},)
            reviewer.certify(root);self.assertGreater(parse.call_count,count);count=parse.call_count
            body=root.find(q('body'));paragraph=copy.deepcopy(body.findall(q('p'))[-1]);paragraph.clear();body.insert(0,paragraph)
            shifted=reviewer.certify(root);self.assertGreater(parse.call_count,count)
            self.assertEqual({r['block']+1 for r in before if r['kind']=='prose'},{r['block'] for r in shifted if r['kind']=='prose'})

    def test_nested_results_and_parser_mutations_are_isolated_after_whole_xml_cache_miss(self):
        x,*_=period_document('correct');root=x.original._element;reviewer=review.OriginalReviewer([],x.data['target']['issuer_name']);record={'key':None,'nested':{'values':['original']}}
        with patch.object(review,'_prose_observations',return_value=[record]) as parse:
            first=reviewer.certify(root);count=parse.call_count;first[0]['nested']['values'].append('caller mutation');record['nested']['values'].append('parser mutation')
            other=copy.deepcopy(root);other.set('unrelated-xml-attribute','new')
            second=reviewer.certify(other);self.assertEqual(parse.call_count,count)
            self.assertEqual(second[0]['nested']['values'],['original'])

    def test_prose_cache_belongs_to_one_reviewer_and_never_reuses_source_verdict(self):
        x,*_=period_document('correct');root=x.original._element;issuer=x.data['target']['issuer_name'];a=review.OriginalReviewer([],issuer);b=review.OriginalReviewer([],issuer)
        with patch.object(review,'_prose_observations',wraps=review._prose_observations) as parse:
            a.certify(root);count=parse.call_count;b.certify(root);self.assertGreater(parse.call_count,count)
        from .raw_sources import from_fixture
        sources=from_fixture(x);a=review.OriginalReviewer(sources['materials'],issuer);first=a.certify(root);self.assertIn('independently_verified',{r['review'] for r in first})
        a.index.clear();a.formulas=None;other=copy.deepcopy(root);other.set('unrelated-xml-attribute','new')
        second=a.certify(other);self.assertNotIn('independently_verified',{r['review'] for r in second})
