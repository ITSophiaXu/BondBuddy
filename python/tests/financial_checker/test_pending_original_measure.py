"""Tests-first C29: original glyph preservation with an explicit measurement gap.
Origin: real failure class is same-author header rotation of original note
member/subset blank/dash; period, unit and raw path survive, measure is absent.

Literal expectations come from the synthetic original, never a financial oracle.
No quantity measurement may be invented: the state must remain uncertified.
"""
import copy,unittest
from financial_checker.test_header_only_rotation import fixture,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_preservation as p
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import q,paragraph_text,serialized,Patcher
from bondbuddy_file_authoring.check import signature,resolve_revisions


def note_fixture(transform='identity',literal='—',case='update',parent='固定资产'):
 x,_,amount,prior,original=fixture('missing',transform);col=0 if transform=='columns' else 1
 for root in (original,x.original._element):
  body=root.find(q('body'));table=body.find(q('tbl'));caption=table.getprevious()
  for n in caption.iter(q('t')):n.text='发行人合并'+parent+'明细 单位：'+('亿元' if transform=='unit' else '万元')
  next(table.findall(q('tr'))[1].findall(q('tc'))[col].iter(q('t'))).text=literal
 if case=='correct':
  node=x.original.tables[0].cell(1,2).paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(node,paragraph_text(node),literal)
 elif case=='ambiguous':
  for root in (original,x.original._element):
   body=root.find(q('body'));table=body.find(q('tbl'));copy_of_caption=copy.deepcopy(table.getprevious());clone=copy.deepcopy(table)
   body.insert(len(body)-1,copy_of_caption);body.insert(len(body)-1,clone)
 source=from_fixture(x);reader=OriginalReviewer(source['materials'],source['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);reader.retention_author=AUTHOR
 if case=='missing':reader.retention_original=None
 return x,reader,original


class PendingOriginalLiteralTests(unittest.TestCase):
 def test_unknown_measure_is_never_certified_but_exact_original_state_can_roll_back_a_header_rotation(self):
  for transform in TRANSFORMS:
   for literal in ('','—'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,literal=literal,case=case):
      x,reader,original=note_fixture(transform,literal,case);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
      states=[r for r in reader.retention_records if r.get('source_state')==('blank' if not literal else 'dash')]
      self.assertTrue(states);self.assertTrue(all(r['key'] is None for r in states));self.assertTrue(all(reader.verdict(r)!='independently_verified' for r in states))
      proposed=p.prepare(before,trial,reader,AUTHOR)
      if case=='update':
       self.assertTrue(proposed);body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));node=body[bi].findall(q('tr'))[1].findall(q('tc'))[2].find(q('p'))
       self.assertEqual(paragraph_text(node),literal);self.assertEqual(reader.check(before,trial,{bi})[:2],(True,'independent_original_restored_pending'))
       final=[r for r in reader.observations(trial,baseline_periods=reader.baseline_periods,include_empty=True,original_units=reader.original_units) if r.get('source_state')]
       self.assertTrue(all(r['key'] is None for r in final));self.assertTrue(all(reader.verdict(r)!='independently_verified' for r in final));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))
      else:self.assertFalse(proposed);self.assertTrue(serialized(before)==serialized(trial))
      if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_an_explicitly_unknown_label_conflicting_scope_or_lost_original_provenance_cannot_supply_a_claim(self):
  for transform in ('identity','columns','unit'):
   for mode in ('unknown_label','conflicting_scope','untracked','other_author'):
    with self.subTest(transform=transform,mode=mode):
     x,reader,original=note_fixture(transform);col=0 if transform=='columns' else 1
     if mode in ('unknown_label','conflicting_scope'):
      for root in (original,x.original._element):
       table=root.find(q('body')).find(q('tbl'))
       if mode=='unknown_label':next(table.findall(q('tr'))[1].findall(q('tc'))[1-col].iter(q('t'))).text='尚未确定口径的分类项目'
       else:
        for n in table.getprevious().iter(q('t')):n.text=(n.text or '').replace('合并','合并及母公司')
      reader.bind_original(original)
     elif mode=='untracked':x.original.tables[0].cell(1,2).text='0'
     else:
      for n in x.original.tables[0].rows[0]._tr.iter():
       if n.tag in (q('ins'),q('del')):n.set(q('author'),'Another synthetic author')
     before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertTrue(serialized(before)==serialized(trial))


 def test_whereof_path_keeps_every_parent_and_remains_uncertified(self):
  for transform in TRANSFORMS:
   x,reader,original=note_fixture(transform);col=0 if transform=='columns' else 1
   for root in (original,x.original._element):
    row=root.find(q('body')).find(q('tbl')).findall(q('tr'))[1]
    text=next(row.findall(q('tc'))[1-col].iter(q('t')));text.text='其中：'+text.text
   reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(transform=transform):
    self.assertTrue(p.prepare(before,trial,reader,AUTHOR));body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'))
    self.assertEqual(reader.check(before,trial,{bi})[:2],(True,'independent_original_restored_pending'))
    states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')]
    self.assertTrue(states);self.assertTrue(all(r['key'] is None for r in states));self.assertTrue(all(r['label_claim'].startswith('其中') for r in states))
    self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_missing_period_unit_account_or_unique_column_never_becomes_a_usable_identity(self):
  for mode in ('missing_period','missing_unit','unknown_account','duplicate_period'):
   x,reader,original=note_fixture();roots=(original,x.original._element)
   for root in roots:
    table=root.find(q('body')).find(q('tbl'))
    if mode=='missing_period':
     for n in table.findall(q('tr'))[0].findall(q('tc'))[2].iter():
      if n.tag in (q('t'),q('delText')):n.text='待确认期间'
    elif mode=='missing_unit':
     for n in root.iter():
      if n.tag in (q('t'),q('delText')):n.text=(n.text or '').replace('万元','').replace('亿元','')
    elif mode=='unknown_account':
     for n in table.getprevious().iter(q('t')):n.text='发行人合并尚未识别项目明细 单位：万元'
   if mode=='duplicate_period':
    table=x.original.tables[0];node=table.cell(0,1).paragraphs[0]._p;old=resolve_revisions(copy.deepcopy(node),False,AUTHOR)
    Patcher(x.original._element,True,AUTHOR).patch(old,paragraph_text(old),paragraph_text(table.cell(0,2).paragraphs[0]._p));node.getparent().replace(node,old)
   reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(mode=mode):self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_raw_numeric_or_different_state_source_vetoes_a_possible_measurement_gap(self):
  from docx import Document
  for source_case in ('numeric','numeric_missing_measure','other_state','unconfirmed_measure','unknown_scope','converted_source_unit'):
   x,reader,original=note_fixture();doc=Document();doc.add_paragraph(reader.issuer);doc.add_paragraph('第五节 财务信息')
   table=original.find(q('body')).find(q('tbl'));doc.add_paragraph(paragraph_text(table.getprevious()));clone=copy.deepcopy(table);doc._body._body.insert(len(doc._body._body)-1,clone)
   value=clone.findall(q('tr'))[1].findall(q('tc'))[1]
   next(value.iter(q('t'))).text='7' if source_case!='other_state' else ''
   header=clone.findall(q('tr'))[0].findall(q('tc'))[1]
   if source_case!='numeric_missing_measure':
    next(header.iter(q('t'))).text+=(' 未确定计量' if source_case=='unconfirmed_measure' else ' 账面价值')
   if source_case=='unknown_scope':
    for n in clone.getprevious().iter(q('t')):n.text=(n.text or '').replace('合并','合并及母公司')
   elif source_case=='converted_source_unit':
    for n in clone.getprevious().iter(q('t')):n.text=(n.text or '').replace('万元','元')
   x.source=doc;sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(source_case=source_case):self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_measurement_gap_cannot_restore_an_arbitrary_direct_value_edit(self):
  from financial_checker.test_statement_item_identity import probe
  for literal in ('','—'):
   x,col,_,_,_=probe('balance','identity','correct');caption=x.original.tables[0]._tbl.getprevious()
   for n in caption.iter(q('t')):n.text='发行人合并固定资产明细 单位：万元'
   x.original.tables[0].cell(1,col).text=literal;original=copy.deepcopy(x.original._element);node=x.original.tables[0].cell(1,col).paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(node,paragraph_text(node),'7')
   sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(literal=literal):self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))


 def test_restored_glyphs_remain_exact_and_unverified(self):
  from lxml import etree as E
  for literal,wrong in (('', '—'),('—',''),('—','–'),('', '0'),('—','0')):
   x,reader,original=note_fixture(literal=literal);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(literal=literal,wrong=wrong):
    self.assertTrue(p.prepare(before,trial,reader,AUTHOR));body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));node=body[bi].findall(q('tr'))[1].findall(q('tc'))[2].find(q('p'))
    accepted=list(node.iter(q('t')))
    for n in accepted:n.text=''
    if accepted:accepted[0].text=wrong
    else:E.SubElement(E.SubElement(E.SubElement(node,q('ins'),{q('author'):AUTHOR,q('id'):'1'}),q('r')),q('t')).text=wrong
    self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))
    observations=reader.observations(trial,include_empty=True);record=next(r for r in observations if r['kind']=='cell' and r['block']==bi and r['row']==1 and r['cell']==2)
    self.assertIsNone(record['key']);self.assertNotEqual(reader.verdict(record),'independently_verified');self.assertFalse(p.restored_record(record,before,trial,reader));self.assertFalse(reader.check(before,trial,{bi})[0])


 def test_nested_subset_retains_the_complete_raw_parent_path(self):
  for transform in TRANSFORMS:
   x,reader,original=note_fixture(transform);col=0 if transform=='columns' else 1
   for root in (original,x.original._element):
    table=root.find(q('body')).find(q('tbl'));child=table.findall(q('tr'))[1];parent=copy.deepcopy(child);cells=parent.findall(q('tc'))
    for ci,cell in enumerate(cells):next(cell.iter(q('t'))).text='一、合成分类层' if ci==1-col else '0'
    table.insert(list(table).index(child),parent);label=next(child.findall(q('tc'))[1-col].iter(q('t')));label.text='其中：'+label.text
   reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(transform=transform):
    originals=[r for r in reader.retention_records if r.get('source_state')];self.assertTrue(originals);self.assertTrue(all(len(r['row_member_path'])==2 for r in originals))
    self.assertTrue(p.prepare(before,trial,reader,AUTHOR));body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));self.assertEqual(reader.check(before,trial,{bi})[:2],(True,'independent_original_restored_pending'))
    states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and len(r['row_member_path'])==2 for r in states));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))


 def test_a_complete_different_source_identity_cannot_certify_the_unknown_measure_claim(self):
  from docx import Document
  for transform in ('identity','columns','unit'):
   for dimension in ('parent_account','population'):
    x,reader,original=note_fixture(transform);col=0 if transform=='columns' else 1;doc=Document();doc.add_paragraph(reader.issuer);doc.add_paragraph('第五节 财务信息');table=original.find(q('body')).find(q('tbl'));caption=paragraph_text(table.getprevious());caption=caption.replace('固定资产','无形资产') if dimension=='parent_account' else caption.replace('合并','母公司');doc.add_paragraph(caption);clone=copy.deepcopy(table);doc._body._body.insert(len(doc._body._body)-1,clone);next(clone.findall(q('tr'))[1].findall(q('tc'))[col].iter(q('t'))).text='7';next(clone.findall(q('tr'))[0].findall(q('tc'))[col].iter(q('t'))).text+=' 账面价值';x.source=doc;sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
    with self.subTest(transform=transform,dimension=dimension):
     source_keys=[k for k in reader.index if k[4]=='note'];self.assertTrue(source_keys)
     self.assertTrue(all(k[2]=='无形资产' if dimension=='parent_account' else k[1]=='parent' for k in source_keys))
     self.assertTrue(p.prepare(before,trial,reader,AUTHOR));body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));self.assertEqual(reader.check(before,trial,{bi})[:2],(True,'independent_original_restored_pending'));states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

if __name__=='__main__':unittest.main()
