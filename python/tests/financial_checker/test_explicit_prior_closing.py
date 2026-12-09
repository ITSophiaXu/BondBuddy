"""Prospective synthetic counterexamples: an explicitly named prior closing.

Origin: incomplete source headers include explicit prior-year closing labels.
Unlike an opening observation this literally denotes a closing; no inferred
opening/closing equivalence is permitted. Not an implementation or oracle edit.
"""
import copy,unittest
from financial_checker.test_calendar_opening_point import prepared,AUTHOR
from financial_checker.fixtures import TRANSFORMS,SCALES
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions

class ExplicitClosingTests(unittest.TestCase):
 def test_primary_must_also_use_raw_source_closing_evidence(self):
  for transform in TRANSFORMS:
   for case in ('update','correct','missing','ambiguous'):
    with self.subTest(transform=transform,case=case):
     x,col,amount,before,_=prepared(transform,case,form='上年年末余额')
     plan=f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},{'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])
     measure='亿元' if transform=='unit' else '万元'
     positions=[z for z in plan['positions'] if z['kind']=='cell' and z.get('old',{}).get('row')==1 and z.get('old',{}).get('cell')==col]
     self.assertTrue(positions)
     self.assertEqual(any(z.get('expected') is not None for z in positions),case in ('update','correct'))
     for z in positions:
      if z.get('expected') is not None:self.assertEqual(f.decimal(z['expected']),amount*SCALES[measure])

 def test_prior_calendar_closing_four_outcomes_all_transformations(self):
  for transform in TRANSFORMS:
   for scope in ('consolidated','parent'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,scope=scope,case=case):
      x,col,amount,before,plan=prepared(transform,case,scope,form='上年年末余额')
      record=next(r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r['kind']=='cell' and r['row']==1 and r['cell']==col)
      measure='亿元' if transform=='unit' else '万元';self.assertEqual(record['unit'],measure)
      reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);proven={**record,'value':amount*SCALES[measure]}
      self.assertEqual(reader.verdict(proven)=='independently_verified',case in ('update','correct'))
      original=copy.deepcopy(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
      self.assertEqual(f.decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text']),amount if case in ('update','correct') else before)
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
      saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_missing_conflicting_event_and_noncalendar_context_cannot_bind(self):
  for transform in ('identity','columns','unit'):
   for mode in ('missing','conflict','event','noncalendar'):
    with self.subTest(transform=transform,mode=mode):
     x,col,amount,before,plan=prepared(transform,form='上年年末余额',mode=mode)
     saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

if __name__=='__main__':unittest.main()
