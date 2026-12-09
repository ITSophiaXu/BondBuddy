"""Tests first: an unmodeled whereof ancestor cannot disappear from identity.

Origin: a synthetic extension of the qualified-path counterexamples proved an
ordinary parent and a whereof parent collapsed after canonicalization. Keep
unsupported subset ancestry pending. No customer data or checker answer oracle.
"""
import copy,unittest
from docx.table import Table
from financial_checker.test_qualified_statement_path import prepared,AUTHOR,locked
from financial_checker.fixtures import TRANSFORMS,SCALES
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions

def subset(doc,col):
 for table in doc.tables:table.cell(1,1-col).text='其中：'+table.cell(1,1-col).text

class QualifiedAncestryTests(unittest.TestCase):
 def test_plain_path_four_outcomes_with_missing_ordinary_parent_evidence(self):
  for role in ('balance','income','cash'):
   for transform in TRANSFORMS:
    for outcome in ('update','correct','missing','ambiguous'):
     with self.subTest(role=role,transform=transform,outcome=outcome):
      x,col,name,amount,before,parent=prepared(role,transform,'ambiguous' if outcome=='ambiguous' else 'correct' if outcome=='correct' else 'update')
      if outcome=='missing':subset(x.source,col)
      record=next(z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z['kind']=='cell' and z['row']==2 and z['cell']==col)
      measure='亿元' if transform=='unit' else '万元';self.assertEqual(record['unit'],measure)
      reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
      self.assertEqual(reader.verdict({**record,'value':amount*SCALES[measure]})=='independently_verified',outcome in ('update','correct'))
      baseline=copy.deepcopy(x.original._element);plan=locked(x);frozen=[z['id'] for z in plan['positions']]
      report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
      self.assertEqual(f.decimal(f.table_layout(x.original.tables[0]._tbl)[2][col]['text']),amount if outcome in ('update','correct') else before)
      self.assertEqual({z['id'] for z in report['positions']},set(frozen));self.assertEqual(len(report['positions']),len(frozen))
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(baseline))
      saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_original_and_shared_subset_ancestry_stays_pending(self):
  for role in ('balance','income','cash'):
   for transform in ('identity','columns','unit'):
    for mode in ('target','both'):
     with self.subTest(role=role,transform=transform,mode=mode):
      x,col,name,amount,before,parent=prepared(role,transform);subset(x.original,col)
      if mode=='both':subset(x.source,col)
      saved=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_whereof_parent_on_a_continued_source_is_not_lost(self):
  for transform in ('identity','columns','unit'):
   with self.subTest(transform=transform):
    x,col,name,amount,before,parent=prepared(transform=transform);subset(x.source,col)
    first=x.source.tables[0];clone=copy.deepcopy(first._tbl);continued=Table(clone,x.source._body)
    continued._tbl.remove(continued.rows[1]._tr);first._tbl.remove(first.rows[2]._tr)
    x.source.add_paragraph(x.source.paragraphs[-1].text+'（续表）')._p.addnext(clone)
    saved=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_a_frozen_primary_plain_path_does_not_authorize_changed_source_ancestry(self):
  for transform in TRANSFORMS:
   with self.subTest(transform=transform):
    x,col,name,amount,before,parent=prepared(transform=transform);plan=locked(x);subset(x.source,col)
    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

if __name__=='__main__':unittest.main()
