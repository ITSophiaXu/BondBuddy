"""Tests first: an unparsed share operand cannot collapse to a whole account.

Origin: a sourced parent in a member-ratio sentence was selected as the
numerator, and both arithmetic paths could certify its whole-account ratio.
These synthetic probes freeze the member words as evidence, never answers.
"""
import copy,unittest
from decimal import Decimal
from docx.table import Table
from financial_checker.fixtures import TRANSFORMS
from financial_checker.test_period_binding import period_document,document_plan,point
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions
AUTHOR='Synthetic share operand'


def prepared(transform='identity',case='update',side=None,qualifier='中合成子项',anaphora=False):
 x,_,a,_,end,_,u=period_document('correct',transform)
 for doc in (x.original,x.source):
  row=doc.tables[0].add_row();row.cells[0].text='货币资金';row.cells[1].text=str(a/4)
 if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[-1]._tr)
 elif case=='ambiguous':
  row=x.source.tables[0].add_row();row.cells[0].text='货币资金';row.cells[1].text=str(a/3)
 n='货币资金'+(qualifier if side=='numerator' else '')
 d='资产总计'+(qualifier if side=='denominator' else '')
 prefix=n+(f'为{a/4:.2f}{u}，' if anaphora else '')
 x.original.paragraphs[-1].text=f'截至{point(end)}，发行人{prefix}占{d}的比例为{25 if case=="correct" else 3.21:.2f}%。'
 if transform=='precision':
  x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('25.00%','25.0000%').replace('3.21%','3.2100%')
 if transform=='alias':
  for doc in (x.original,x.source):
   for table in doc.tables:
    for row in table.rows:
     for cell in row.cells:cell.text=cell.text.replace('资产总计','总资产')
  x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('资产总计','总资产')
 if transform=='ordinal':
  for doc in (x.original,x.source):
   for table in doc.tables:
    for i,row in enumerate(table.rows[1:],1):row.cells[0].text=str(i)+'、'+row.cells[0].text
 if transform=='rows':
  for doc in (x.original,x.source):
   for table in doc.tables:
    for row in reversed(list(table.rows)[1:]):table._tbl.append(row._tr)
 if transform=='columns':
  for doc in (x.original,x.source):
   for table in doc.tables:
    for row in table.rows:
     a,b=[cell.text for cell in row.cells];row.cells[0].text=b;row.cells[1].text=a
 if transform in ('continued','omitted_header'):
  for table in list(x.source.tables):
   if len(table.rows)<3:continue
   clone=copy.deepcopy(table._tbl);continued=Table(clone,x.source._body)
   continued._tbl.remove(continued.rows[1]._tr);table._tbl.remove(table.rows[-1]._tr)
   if transform=='omitted_header':continued._tbl.remove(continued.rows[0]._tr)
   table._tbl.addnext(x.source.add_paragraph('发行人合并资产负债表（续）')._p)
   table._tbl.getnext().addnext(clone)
 if transform=='members':
  for doc in (x.original,x.source):
   row=doc.tables[0].add_row();row.cells[0].text='虚构合成子公司有限公司';row.cells[1].text=''
 if transform in ('tables','sections'):
  for doc in (x.original,x.source):
   t=doc.add_table(rows=2,cols=2);t.cell(0,0).text='合成类别';t.cell(0,1).text='合成状态';t.cell(1,0).text='合成甲';t.cell(1,1).text='状态甲'
   if transform=='tables':
    cap=doc.add_paragraph('独立合成统计')._p;doc.paragraphs[1]._p.addprevious(cap);cap.addnext(t._tbl)
   else:
    heading=doc.add_paragraph('第六节 独立合成说明')._p;doc.paragraphs[1]._p.addprevious(heading);heading.addnext(t._tbl)
 if transform=='width':
  for doc in (x.original,x.source):
   for table in doc.tables:
    for row in table.rows:
     for cell in row.cells:cell.text=cell.text.translate(str.maketrans('，（）',',()'))
  x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.translate(str.maketrans('，（）',',()'))
 return x,Decimal(25)


class ShareOperandTests(unittest.TestCase):
 def test_unqualified_share_four_outcomes_all_transformations(self):
  for transform in TRANSFORMS:
   for case in ('update','correct','missing','ambiguous'):
    with self.subTest(transform=transform,case=case):
     x,answer=prepared(transform,case);plan=document_plan(x);ps=[z for z in plan['positions'] if z.get('value_type')=='share'];self.assertEqual(len(ps),1)
     self.assertEqual(ps[0].get('expected') is not None,case in ('update','correct'))
     baseline=copy.deepcopy(x.original._element);ids=[z['id'] for z in plan['positions']]
     report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));text=f.paragraph_text(x.original.paragraphs[-1]._p)
     if case=='update':self.assertTrue(any(z['unit']=='%' and z['value']==answer for z in f.prose_amounts(text)))
     else:self.assertEqual(serialized(baseline),serialized(x.original._element))
     self.assertEqual(set(ids),{z['id'] for z in report['positions']});self.assertEqual(ids,[z['id'] for z in plan['positions']])
     self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(baseline))
     saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(saved,serialized(x.original._element))

 def test_member_operand_four_source_outcomes_all_transformations_stay_pending(self):
  for transform in TRANSFORMS:
   for side in ('numerator','denominator'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,side=side,case=case):
      x,answer=prepared(transform,case,side);plan=document_plan(x);ps=[z for z in plan['positions'] if z.get('value_type')=='share'];self.assertEqual(len(ps),1)
      self.assertIsNone(ps[0].get('expected'))
      baseline=serialized(x.original._element);ids=[z['id'] for z in plan['positions']];report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
      self.assertTrue(baseline==serialized(x.original._element));self.assertEqual(set(ids),{z['id'] for z in report['positions']})

 def test_raw_independent_operands_do_not_trust_a_whole_account_ratio(self):
  for transform in TRANSFORMS:
   for side in ('numerator','denominator'):
    with self.subTest(transform=transform,side=side):
     x,answer=prepared(transform,'correct',side);reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
     rs=[z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z.get('derivation')]
     self.assertTrue(rs);self.assertTrue(all(reader.verdict(z)!='independently_verified' for z in rs))

 def test_opaque_member_and_measure_words_are_not_arithmetic_grammar(self):
  for transform in ('identity','rename','columns','unit'):
   for side in ('numerator','denominator'):
    for qualifier in ('之合成分类','（合成子项）','账面余额','中合成子项'):
     with self.subTest(transform=transform,side=side,qualifier=qualifier):
      x,_=prepared(transform,'correct',side,qualifier);plan=document_plan(x)
      self.assertTrue(all(z.get('expected') is None for z in plan['positions'] if z.get('value_type')=='share'))
      reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);rs=[z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z.get('derivation')]
      self.assertTrue(rs);self.assertTrue(all(reader.verdict(z)!='independently_verified' for z in rs))

 def test_explicit_amount_anaphora_keeps_all_four_outcomes(self):
  for transform in TRANSFORMS:
   for case in ('update','correct','missing','ambiguous'):
    with self.subTest(transform=transform,case=case):
     x,answer=prepared(transform,case,anaphora=True);plan=document_plan(x);ps=[z for z in plan['positions'] if z.get('value_type')=='share'];self.assertEqual(len(ps),1)
     self.assertEqual(ps[0].get('expected') is not None,case in ('update','correct'))
     baseline=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));text=f.paragraph_text(x.original.paragraphs[-1]._p)
     if case=='update':self.assertTrue(any(z['unit']=='%' and z['value']==answer for z in f.prose_amounts(text)))
     elif case=='correct':self.assertTrue(baseline==serialized(x.original._element))

 def test_a_known_leaf_inside_a_member_path_is_still_not_a_whole_operand(self):
  for transform in TRANSFORMS:
   for side in ('numerator','denominator'):
    with self.subTest(transform=transform,side=side):
     x,_=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];u='亿元' if transform=='unit' else '万元'
     t=next(t for t in x.source.tables if any(f.account(c.text)=='项目' for c in t.rows[0].cells));label=next(i for i,c in enumerate(t.rows[0].cells) if f.account(c.text)=='项目');col=1-label
     total=next(f.decimal(r.cells[col].text) for r in t.rows[1:] if f.account(r.cells[label].text)=='资产总计')
     leaf='存货' if side=='numerator' else '无形资产';row=t.add_row();row.cells[label].text=leaf;row.cells[col].text=str(total/5 if side=='numerator' else total/2)
     a='货币资金中存货' if side=='numerator' else '货币资金';b='资产总计中无形资产' if side=='denominator' else '资产总计';answer=Decimal(20 if side=='numerator' else 50)
     x.original.paragraphs[-1].text=f'截至{point(end)}，发行人{a}占{b}的比例为{answer:.2f}%。'
     plan=document_plan(x);ps=[z for z in plan['positions'] if z.get('value_type')=='share'];self.assertEqual(len(ps),1);self.assertIsNone(ps[0].get('expected'))
     reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);rs=[z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z.get('derivation')]
     self.assertTrue(rs);self.assertTrue(all(reader.verdict(z)!='independently_verified' for z in rs))

 def test_new_explicit_numerator_after_a_complete_amount_claim_has_its_own_context(self):
  for transform in TRANSFORMS:
   for case in ('update','correct','missing','ambiguous'):
    with self.subTest(transform=transform,case=case):
     x,answer=prepared(transform,case,anaphora=True);p=x.original.paragraphs[-1];p.text=p.text.replace('，占','，货币资金占').replace(',占',',货币资金占')
     plan=document_plan(x);ps=[z for z in plan['positions'] if z.get('value_type')=='share'];self.assertEqual(len(ps),1)
     self.assertEqual(ps[0].get('expected') is not None,case in ('update','correct'))
     before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));text=f.paragraph_text(x.original.paragraphs[-1]._p)
     if case=='update':self.assertTrue(any(z['unit']=='%' and z['value']==answer for z in f.prose_amounts(text)))
     elif case=='correct':self.assertTrue(before==serialized(x.original._element))
     p=x.original.paragraphs[-1];p.text=f.paragraph_text(p._p).replace('3.21%','25.00%').replace('3.2100%','25.0000%')
     reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);rs=[z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z.get('derivation')]
     self.assertTrue(rs);self.assertEqual(all(reader.verdict(z)=='independently_verified' for z in rs),case in ('update','correct'))

 def test_a_comma_after_a_dangling_parent_is_not_a_complete_numeric_claim(self):
  for transform in TRANSFORMS:
   for link in ('中，','中的，','中1万元，','中存货为1万元，'):
    with self.subTest(transform=transform,link=link):
     x,_=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];t=next(t for t in x.source.tables if any(f.account(c.text)=='项目' for c in t.rows[0].cells));label=next(i for i,c in enumerate(t.rows[0].cells) if f.account(c.text)=='项目');col=1-label
     total=next(f.decimal(r.cells[col].text) for r in t.rows[1:] if f.account(r.cells[label].text)=='资产总计');row=t.add_row();row.cells[label].text='存货';row.cells[col].text=str(total/5)
     x.original.paragraphs[-1].text=f'截至{point(end)}，发行人货币资金{link}存货占资产总计的比例为20.00%。';plan=document_plan(x)
     self.assertTrue(all(z.get('expected') is None for z in plan['positions'] if z.get('value_type')=='share'))
     reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);rs=[z for z in scan(x.original._element,x.data['target']['issuer_name'],target=True) if z.get('derivation')]
     self.assertTrue(rs);self.assertTrue(all(reader.verdict(z)!='independently_verified' for z in rs))

 def test_frozen_valid_primary_operands_cannot_authorize_changed_model_membership(self):
  for transform in TRANSFORMS:
   for side in ('numerator','denominator'):
    with self.subTest(transform=transform,side=side):
     x,_=prepared(transform);plan=document_plan(x);p=x.original.paragraphs[-1];name='货币资金' if side=='numerator' else '总资产' if transform=='alias' else '资产总计';p.text=p.text.replace(name,name+'中合成子项')
     before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertTrue(before==serialized(x.original._element))

 def test_primary_cannot_erase_two_explicit_populations(self):
  for transform in TRANSFORMS:
   for scope in ('合并及母公司','母公司及合并','合并，母公司'):
    with self.subTest(transform=transform,scope=scope):
     x,_=prepared(transform,'correct');p=x.original.paragraphs[-1];p.text=p.text.replace('发行人货币资金','发行人'+scope+'货币资金');ps=[r for r in document_plan(x)['positions'] if r.get('value_type')=='share'];self.assertEqual(len(ps),1);self.assertIsNone(ps[0].get('expected'))

 def test_independent_raw_review_cannot_erase_two_explicit_populations(self):
  for transform in TRANSFORMS:
   for scope in ('合并及母公司','母公司及合并','合并，母公司'):
    with self.subTest(transform=transform,scope=scope):
     x,_=prepared(transform,'correct');p=x.original.paragraphs[-1];p.text=p.text.replace('发行人货币资金','发行人'+scope+'货币资金');reader=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name']);rs=[r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r.get('derivation')];self.assertTrue(rs);self.assertTrue(all(reader.verdict(r)!='independently_verified' for r in rs))

if __name__=='__main__':unittest.main()
