"""Prospective tests: keep a complete literal statement parent path as membership.

Origin: source profiling found explicit statement rows rejected solely because
their literal row path has more than one component. No parent may be erased or
converted to a whole-account equivalence. Synthetic PR0-derived data only.
"""
import copy,unittest
from docx.oxml import OxmlElement
from financial_checker.test_statement_item_identity import probe,locked
from financial_checker.fixtures import TRANSFORMS,SCALES
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import serialized,q
from bondbuddy_file_authoring.check import signature,resolve_revisions
AUTHOR='Synthetic qualified statement'

def prepared(role='cash',transform='identity',case='update',other_parent=False):
 x,col,name,amount,before=probe(role,transform,case)
 parent='合成呈报组'+name
 for doc in (x.original,x.source):
  for table in doc.tables:
   data=list(table.rows)[1:];row=table.add_row()
   row.cells[1-col].text=parent+('不同' if other_parent and doc is x.source else '');row.cells[col].text=''
   table._tbl.insert(table._tbl.index(table.rows[0]._tr)+1,row._tr)
   for child in data:
    p=child.cells[1-col].paragraphs[0]._p;ind=OxmlElement('w:ind');ind.set(q('left'),'360');p.get_or_add_pPr().append(ind)
 return x,col,name,amount,before,parent

class QualifiedStatementTests(unittest.TestCase):
 def test_income_and_cash_paths_remain_different_even_with_equal_leaf_and_amount(self):
  for transform in ('identity','columns','unit'):
   for role,other in (('income','cash'),('cash','income')):
    with self.subTest(transform=transform,role=role):
     x,col,name,amount,before,parent=prepared(role,transform)
     titles={'income':'利润表','cash':'现金流量表'}
     x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace(titles[role],titles[other])
     a=next(z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z['kind']=='cell' and z['row']==2 and z['cell']==col)
     b=next(z for z in scan(x.source._element,x.data['target']['issuer_name']) if z['kind']=='cell' and z['row']==2 and z['cell']==col)
     self.assertIsNotNone(a['key']);self.assertIsNotNone(b['key']);self.assertNotEqual(a['key'],b['key'])
     baseline=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(baseline,serialized(x.original._element))

 def test_note_entity_disclaimer_metadata_and_whereof_paths_remain_pending(self):
  for transform in ('identity','columns','unit'):
   for mode in ('note','entity_parent','disclaimer_parent','metadata_parent','whereof'):
    with self.subTest(transform=transform,mode=mode):
     x,col,name,amount,before,parent=prepared(transform=transform)
     for doc in (x.original,x.source):
      for table in doc.tables:
       if mode=='entity_parent':table.cell(1,1-col).text='虚构呈报主体有限公司'
       elif mode=='disclaimer_parent':table.cell(1,1-col).text='尚未确定口径的分类项目'
       elif mode=='metadata_parent':table.cell(1,1-col).text='行次'
       elif mode=='whereof':table.cell(2,1-col).text='其中：'+name
      if mode=='note':doc.paragraphs[-1].text=doc.paragraphs[-1].text.replace('现金流量表','现金流量表附注明细')
     baseline=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(baseline,serialized(x.original._element))

 def test_four_outcomes_all_transformations_and_statement_roles(self):
  for role in ('balance','income','cash'):
   for transform in TRANSFORMS:
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(role=role,transform=transform,case=case):
      x,col,name,amount,before,parent=prepared(role,transform,case);plan=locked(x)
      record=next(z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z['kind']=='cell' and z['row']==2 and z['cell']==col)
      self.assertIsNotNone(record['key']);self.assertTrue(record['key'][3]);self.assertEqual(record['key'][7],'member')
      self.assertIn(parent,record['key'][3]);self.assertIn(name,record['key'][3])
      positions=[z for z in plan['positions'] if z['kind']=='cell' and z.get('old',{}).get('row')==2 and z.get('old',{}).get('cell')==col]
      self.assertTrue(positions);self.assertEqual(any(z.get('expected') is not None for z in positions),case in ('update','correct'))
      measure='亿元' if transform=='unit' else '万元';self.assertEqual(record['unit'],measure)
      reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);self.assertEqual(reader.verdict({**record,'value':amount*SCALES[measure]})=='independently_verified',case in ('update','correct'))
      baseline=copy.deepcopy(x.original._element);frozen=[z['id'] for z in plan['positions']]
      report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
      self.assertEqual([z['id'] for z in plan['positions']],frozen)
      self.assertEqual({z['id'] for z in report['positions']},set(frozen));self.assertEqual(len(report['positions']),len(frozen))
      self.assertEqual(f.decimal(f.table_layout(x.original.tables[0]._tbl)[2][col]['text']),amount if case in ('update','correct') else before)
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(baseline))
      saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_a_different_parent_does_not_certify_an_equal_leaf_or_amount(self):
  for transform in TRANSFORMS:
   with self.subTest(transform=transform):
    x,col,name,amount,before,parent=prepared(transform=transform,other_parent=True)
    baseline=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(baseline,serialized(x.original._element))

 def test_qualified_children_cannot_corroborate_an_unqualified_whole_row(self):
  for transform in TRANSFORMS:
   with self.subTest(transform=transform):
    x,col,name,amount,before,parent=prepared(transform=transform)
    table=x.original.tables[0];table._tbl.remove(table.rows[1]._tr)
    for ind in list(table.cell(1,1-col)._tc.iter(q('ind'))):ind.getparent().remove(ind)
    baseline=serialized(x.original._element);f.repair_document(x.original._element,locked(x),AUTHOR,from_fixture(x));self.assertEqual(baseline,serialized(x.original._element))

if __name__=='__main__':unittest.main()
