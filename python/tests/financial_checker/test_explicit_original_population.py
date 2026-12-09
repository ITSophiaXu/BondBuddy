"""Tests-first: bind an explicit original population default to its stated domain.

Origin: pending original note states have no local population header/caption;
original prose explicitly declares one default and its financial chapter.
The declaration is preservation evidence, never certification of a new fact.
"""
import copy,re,unittest
from docx import Document
from lxml import etree as E
from financial_checker.test_pending_original_measure import note_fixture,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_preservation as p
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import q,paragraph_text,Patcher,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


def text_node(node,value):
 texts=list(node.iter(q('t')))
 if not texts:texts=[E.SubElement(E.SubElement(node,q('r')),q('t'))]
 for text in texts:text.text=''
 texts[0].text=value


def paragraph(text):
 node=E.Element(q('p'));text_node(node,text);return node


def fixture(mode='document',transform='identity',case='update',population='合并',short=False):
 x,reader,original=note_fixture(transform=transform,case=case);table=original.find(q('body')).find(q('tbl'));old_caption=paragraph_text(table.getprevious());name='财务'+x.data['target']['issuer_name'][-6:-4]+'说明';declarations=[]
 for root in (original,x.original._element):
  body=root.find(q('body'));heading=next(n for n in body if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)) and '财务' in paragraph_text(n));prefix=re.match(r'(第[一二三四五六七八九十]+[章节])',paragraph_text(heading))[1];text_node(heading,prefix+' '+name)
  for n in body:
   if n.tag==q('p') and paragraph_text(n)==old_caption:text_node(n,old_caption.replace('合并','').replace('母公司',''))
  if mode=='named':statement=f'本报告下述“{name}”章节中如无特别说明，则财务数据及财务指标均为{population}口径。'
  elif mode=='chapter':statement=f'如无特别说明，本节财务数据及财务指标均为{population}口径。'
  else:statement=f'本报告中如无特别说明，则财务数据及财务指标均为{population}口径。'
  if short:statement=statement.rstrip('。')+'；'
  declaration=paragraph(statement)
  if mode=='chapter':heading.addnext(declaration)
  else:heading.addprevious(declaration)
  declarations.append(declaration)
 reader.bind_original(original)
 if case=='missing':reader.retention_original=None
 return x,reader,original,declarations,name


class ExplicitOriginalPopulationTests(unittest.TestCase):
 def test_document_current_chapter_and_literal_section_reference_four_outcomes_all_transformations(self):
  for transform in TRANSFORMS:
   for mode in ('document','chapter','named'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,mode=mode,case=case):
      x,reader,original,_,_=fixture(mode,transform,case);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR)
      if case=='update':
       self.assertTrue(changes);blocks={r['block'] for r in changes};self.assertEqual(reader.check(before,trial,blocks)[:2],(True,'independent_original_restored_pending'))
       states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))
      else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_weak_partial_ambiguous_wrong_or_late_domains_never_authorize(self):
  for transform in ('identity','rename','columns','unit'):
   for mode in ('weak','partial','both','wrong_reference','late','other_chapter','duplicate_reference','missing','partial_after_default','both_after_default','conflict_after_default','unknown_after_default'):
    with self.subTest(transform=transform,mode=mode):
     kind='named' if mode in ('wrong_reference','duplicate_reference') else 'chapter' if mode=='other_chapter' else 'document';x,reader,original,decls,name=fixture(kind,transform)
     for root,decl in zip((original,x.original._element),decls):
      body=root.find(q('body'))
      if mode=='weak':text_node(decl,'本报告中的财务数据可参考合并财务报表。')
      elif mode=='partial':text_node(decl,'本报告中如无特别说明，则部分财务数据均为合并口径。')
      elif mode=='both':text_node(decl,paragraph_text(decl).replace('均为合并口径','均为合并及母公司口径'))
      elif mode=='wrong_reference':text_node(decl,paragraph_text(decl).replace(name,'独立合成财务章节'))
      elif mode=='late':body.remove(decl);body.insert(len(body)-1,decl)
      elif mode=='other_chapter':body.find(q('tbl')).getprevious().addprevious(paragraph('第六节 独立合成财务章节'))
      elif mode=='duplicate_reference':
       heading=next(n for n in body if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)) and name in paragraph_text(n));body.insert(len(body)-1,copy.deepcopy(heading))
      elif mode=='missing':body.remove(decl)
      else:
       extra=paragraph_text(decl)
       if mode=='partial_after_default':extra=extra.replace('财务数据','部分财务数据').replace('合并口径','母公司口径')
       elif mode=='both_after_default':extra=extra.replace('合并口径','合并及母公司口径')
       elif mode=='conflict_after_default':extra=extra.replace('合并口径','母公司口径')
       else:extra=extra.replace('合并口径','未确定口径')
       decl.addnext(paragraph(extra))
     reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_model_cannot_change_remove_or_retarget_immutable_population_evidence(self):
  for transform in ('identity','rename','columns','unit','sections'):
   for mode in ('changed_scope','removed','wrong_reference'):
    with self.subTest(transform=transform,mode=mode):
     kind='named' if mode=='wrong_reference' else 'document';x,reader,original,decls,name=fixture(kind,transform);node=decls[1];old=paragraph_text(node);new='' if mode=='removed' else old.replace(name,'其他合成财务章节') if mode=='wrong_reference' else old.replace('合并口径','母公司口径');Patcher(x.original._element,True,AUTHOR).patch(node,old,new);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
     self.assertEqual(signature(resolve_revisions(copy.deepcopy(before),False,AUTHOR)),signature(original));self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_parent_context_supported_by_the_bound_population_still_remains_uncertified(self):
  for transform in TRANSFORMS:
   with self.subTest(transform=transform):
    x,reader,original,_,_=fixture('document',transform,population='母公司',short=True);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR);self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_local_explicit_population_is_not_overwritten_by_the_default(self):
  for transform in ('identity','columns','unit'):
   x,reader,original,_,_=fixture('document',transform)
   for root in (original,x.original._element):
    cap=root.find(q('body')).find(q('tbl')).getprevious();text_node(cap,paragraph_text(cap).replace('发行人','发行人母公司'))
   reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(transform=transform):
    changes=p.prepare(before,trial,reader,AUTHOR);self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_context_does_not_supply_missing_account_unit_period_or_financial_purpose(self):
  for mode in ('unknown_account','missing_unit','missing_period','other_purpose'):
   x,reader,original,_,_=fixture()
   for root in (original,x.original._element):
    body=root.find(q('body'));table=body.find(q('tbl'))
    if mode=='unknown_account':text_node(table.getprevious(),'发行人未确定项目明细 单位：万元')
    elif mode=='missing_unit':
     for n in root.iter():
      if n.tag in (q('t'),q('delText')):n.text=(n.text or '').replace('万元','').replace('亿元','')
    elif mode=='missing_period':
     for n in table.findall(q('tr'))[0].findall(q('tc'))[2].iter():
      if n.tag in (q('t'),q('delText')):n.text='尚待确认期间'
    else:
     for n in body:
      if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)):text_node(n,'第五节 独立业务说明')
   reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(mode=mode):self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_a_raw_source_default_cannot_hide_behind_an_inconsistent_existing_scope_key(self):
  for source_case in ('matching_population','explicit_other_population'):
   x,reader,original,_,_=fixture('document',population='母公司',short=True);doc=Document();doc.add_paragraph(reader.issuer);doc.add_paragraph('本报告中如无特别说明，则财务数据及财务指标均为母公司口径。');doc.add_paragraph('第五节 财务信息');source=original.find(q('body')).find(q('tbl'));caption=paragraph_text(source.getprevious());caption=caption.replace('发行人','发行人合并') if source_case=='explicit_other_population' else caption;doc.add_paragraph(caption);clone=copy.deepcopy(source);doc._body._body.insert(len(doc._body._body)-1,clone);next(clone.findall(q('tr'))[1].findall(q('tc'))[1].iter(q('t'))).text='7';next(clone.findall(q('tr'))[0].findall(q('tc'))[1].iter(q('t'))).text+=' 账面价值';x.source=doc;sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(source_case=source_case):
    self.assertTrue(any(k[4]=='note' for k in reader.index));changes=p.prepare(before,trial,reader,AUTHOR)
    if source_case=='matching_population':self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
    else:self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'))


 def test_another_unique_referenced_section_does_not_replace_this_document_default(self):
  x,reader,original,_,_=fixture('document');other='其他合成财务事项'
  for root in (original,x.original._element):
   body=root.find(q('body'));heading=next(n for n in body if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)) and '财务' in paragraph_text(n));heading.addprevious(paragraph(f'本报告下述“{other}”章节中如无特别说明，则财务数据及财务指标均为母公司口径。'));body.insert(len(body)-1,paragraph('第六节 '+other))
  reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR);self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))


 def test_direct_and_numbered_literal_section_references_are_exact_domains(self):
  for transform in TRANSFORMS:
   for mode in ('direct','numbered','wrong_number'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,mode=mode,case=case):
      x,reader,original,decls,name=fixture('named',transform,case)
      for root,decl in zip((original,x.original._element),decls):
       heading=next(n for n in root.find(q('body')) if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)) and name in paragraph_text(n))
       reference=name if mode=='direct' else paragraph_text(heading)
       if mode=='wrong_number':reference=re.sub(r'^第[一二三四五六七八九十]+','第九十九',reference)
       text_node(decl,f'本报告{reference}章节中若无特殊说明，则财务数据及财务指标均为合并口径。')
      reader.bind_original(original)
      if case=='missing':reader.retention_original=None
      before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR)
      if mode!='wrong_number' and case=='update':
       self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'))
      else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))



 def test_relative_other_sections_never_borrow_a_same_named_heading(self):
  for transform in TRANSFORMS:
   for reference in ('其他','其它','其余','相关','有关','“其他”'):
    with self.subTest(transform=transform,reference=reference):
     x,reader,original,decls,_=fixture('named',transform);name=reference.strip('“”')
     for root,decl in zip((original,x.original._element),decls):
      text_node(decl,f'本报告{reference}章节中若无特殊说明，则财务数据及财务指标均为合并口径。');body=root.find(q('body'));table=body.find(q('tbl'));heading=paragraph(name);properties=E.Element(q('pPr'));E.SubElement(properties,q('outlineLvl'),{q('val'):'2'});heading.insert(0,properties);table.getprevious().addprevious(heading)
     reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR)
     if reference.startswith('“'):
      self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'))
     else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
     self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))


if __name__=='__main__':unittest.main()
