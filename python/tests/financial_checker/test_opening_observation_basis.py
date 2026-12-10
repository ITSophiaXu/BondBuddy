"""C25 repair 1, tests first: a bound opening cannot prove a historical closing.

Origin: one newly damaged retain/history position was supported solely by an
opening observation. Four outcomes use distinct independently supplied closing
and opening originals; the oracle is generator data and fixture unit scales.
Only synthetic materials are used. No candidate expected is used as truth.
"""
import copy,unittest
from io import BytesIO
from docx import Document
from financial_checker.fixtures import TRANSFORMS,SCALES
from financial_checker.test_calendar_opening_point import prepared,AUTHOR
from financial_checker.raw_sources import originals,from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature

def mixed(transform='identity',case='update',scope='consolidated'):
 x,col,amount,before,plan=prepared(transform,'correct' if case=='correct' else 'update',scope)
 stream=BytesIO();x.source.save(stream);closing=Document(BytesIO(stream.getvalue()))
 wanted=x.data['target']['details']['target_reporting_periods'][0]['end'];closing.tables[0].cell(0,col).text=wanted
 x.source.tables[0].cell(1,col).text=format(amount if case=='missing' else amount*3,'f')
 documents=[closing,x.source]
 if case=='missing':closing.tables[0]._tbl.remove(closing.tables[0].rows[1]._tr)
 elif case=='ambiguous':
  stream=BytesIO();closing.save(stream);other=Document(BytesIO(stream.getvalue()));other.tables[0].cell(1,col).text=format(amount*2,'f');documents.append(other)
 return x,col,amount,before,plan,originals(x.data['target']['issuer_name'],*documents)

class OpeningBasisTests(unittest.TestCase):
 def test_explicit_report_start_keeps_period_opening_distinct_too(self):
  for transform in ('identity','columns','unit'):
   for term in ('年初余额','期初余额'):
    with self.subTest(transform=transform,term=term):
     x,col,amount,before,plan=prepared(transform,form=term)
     end=x.data['target']['details']['target_reporting_periods'][0]['end']
     for paragraph in x.source.paragraphs:
      if paragraph.text.startswith('报告期间'):
       paragraph.text='报告期间：'+str(int(end[:4])+1)+'年1—9月'
     closing=next(r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r['kind']=='cell' and r['row']==1 and r['cell']==col)
     opening=next(r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell' and r['row']==1 and r['cell']==col)
     self.assertIsNotNone(opening['key']);self.assertEqual(opening['key'][10],closing['key'][10]);self.assertNotEqual(opening['key'],closing['key'])

 def test_opening_is_bound_but_cannot_replace_closing_four_outcomes_all_transformations(self):
  for transform in TRANSFORMS:
   for scope in ('consolidated','parent'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,scope=scope,case=case):
      x,col,amount,before,plan,sources=mixed(transform,case,scope);baseline=copy.deepcopy(x.original._element)
      record=next(r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r['kind']=='cell' and r['row']==1 and r['cell']==col)
      opening=next(r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell' and r['row']==1 and r['cell']==col)
      self.assertIsNotNone(opening['key']);self.assertNotEqual(opening['key'],record['key'])
      measure='亿元' if transform=='unit' else '万元';self.assertEqual(record['unit'],measure)
      reader=OriginalReviewer(sources['materials'],sources['issuer_name']);proven={**record,'value':amount*SCALES[measure]}
      self.assertEqual(reader.verdict(proven)=='independently_verified',case in ('update','correct'))
      f.repair_document(x.original._element,plan,AUTHOR,sources)
      self.assertEqual(f.decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text']),amount if case in ('update','correct') else before)
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(baseline))
      saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(saved,serialized(x.original._element))

 def test_only_opening_cannot_corroborate_a_poisoned_historical_closing_proposal(self):
  for transform in TRANSFORMS:
   for scope in ('consolidated','parent'):
    with self.subTest(transform=transform,scope=scope):
     x,col,amount,before,plan=prepared(transform,'correct',scope);measure='亿元' if transform=='unit' else '万元'
     x.source.tables[0].cell(1,col).text=format(amount*3,'f')
     for position in plan['positions']:
      if position['kind']=='cell':position.update(expected=format(amount*3*SCALES[measure],'f'),action='update')
     saved=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
     self.assertEqual(saved,serialized(x.original._element));self.assertNotEqual(f.summary(report)['status'],'passed')

if __name__=='__main__':unittest.main()
