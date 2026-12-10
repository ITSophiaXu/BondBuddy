"""Tests-first: bind a relative other-chapters default to proved outlines.

Origin: pending original note states have an exact header-rotation witness,
but their explicit population default excludes its own original root chapter.
The declaration must never become an all-document default or a financial key.
"""
import copy,re,unittest
from io import BytesIO
from docx import Document
from financial_checker.raw_sources import from_fixture
from financial_checker.test_statement_item_identity import locked
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from lxml import etree as E
from financial_checker.test_explicit_original_population import fixture,paragraph,text_node,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from bondbuddy_file_authoring import direct_financial_preservation as p,direct_financial_population as population
from bondbuddy_file_authoring.word_patch import q,paragraph_text,Patcher,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


def outline(node,level):
 props=node.find(q('pPr'))
 if props is None:props=E.Element(q('pPr'));node.insert(0,props)
 old=props.find(q('outlineLvl'))
 if old is not None:props.remove(old)
 E.SubElement(props,q('outlineLvl'),{q('val'):str(level)})


def relative_fixture(transform='identity',case='update',scope='合并',kind='numbered'):
 x,reader,original,decls,name=fixture('document',transform,case,population=scope)
 anchors=[];targets=[]
 for root,decl in zip((original,x.original._element),decls):
  body=root.find(q('body'));target=next(n for n in body if n.tag==q('p') and re.match(r'第[一二三四五六七八九十]+[章节]',paragraph_text(n)) and name in paragraph_text(n))
  outline(target,0);anchor=paragraph(('第一章 ' if kind=='numbered' else '')+'合成适用说明');outline(anchor,0);decl.addprevious(anchor)
  text_node(decl,f'本报告其他章节中如无特别说明，则财务数据及财务指标均为{scope}口径。');anchors.append(anchor);targets.append(target)
 reader.bind_original(original)
 if case=='missing':reader.retention_original=None
 return x,reader,original,decls,anchors,targets


class RelativeOriginalPopulationTests(unittest.TestCase):
 def test_generated_inputs_have_unique_explicit_root_anchors_and_exact_original_rejection(self):
  for transform in TRANSFORMS:
   for kind in ('numbered','styled'):
    x,reader,original,decls,anchors,targets=relative_fixture(transform,kind=kind)
    with self.subTest(transform=transform,kind=kind):
     for root,decl,anchor,target in zip((original,x.original._element),decls,anchors,targets):
      body=root.find(q('body'));self.assertLess(body.index(anchor),body.index(decl));self.assertLess(body.index(decl),body.index(target));self.assertEqual(population._heading(anchor,paragraph_text(anchor),reader.issuer)['style_level'],0);self.assertEqual(population._heading(target,paragraph_text(target),reader.issuer)['style_level'],0);self.assertEqual(sum(paragraph_text(n)==paragraph_text(anchor) for n in body if n.tag==q('p')),1)
     self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

 def test_relative_exclusion_four_outcomes_all_transformations_remain_pending_only(self):
  for transform in TRANSFORMS:
   for kind in ('numbered','styled'):
    for scope in ('合并','母公司'):
     for case in ('update','correct','missing','ambiguous'):
      with self.subTest(transform=transform,kind=kind,scope=scope,case=case):
       x,reader,original,_,_,_=relative_fixture(transform,case,scope,kind);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR)
       if case=='update':
        self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))
       else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
       self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_same_root_descendants_missing_or_ambiguous_outline_and_unknown_domains_never_authorize(self):
  for mode in ('same_root','descendant_root','missing_anchor','unproved_anchor_level','nested_declaration','duplicate_anchor','missing_target','unproved_target_level','duplicate_target','late','partial','both','related','no_condition'):
   for kind in ('numbered','styled'):
    x,reader,original,decls,anchors,targets=relative_fixture(kind=kind)
    for root,decl,anchor,target in zip((original,x.original._element),decls,anchors,targets):
     body=root.find(q('body'))
     if mode=='same_root':
      props=target.find(q('pPr'))
      for prop in list(props):
       if prop.tag in (q('outlineLvl'),q('pStyle')):props.remove(prop)
      text_node(target,re.sub(r'^第[一二三四五六七八九十]+章','第五节',paragraph_text(target)))
     elif mode=='descendant_root':outline(target,1)
     elif mode=='missing_anchor':body.remove(anchor)
     elif mode=='unproved_anchor_level':
      props=anchor.find(q('pPr'));props.remove(props.find(q('outlineLvl')));text_node(anchor,'合成适用说明')
     elif mode=='nested_declaration':
      child=paragraph('合成子段');outline(child,1);decl.addprevious(child)
     elif mode=='duplicate_anchor':body.insert(len(body)-1,copy.deepcopy(anchor))
     elif mode=='missing_target':target.getparent().replace(target,paragraph(paragraph_text(target)))
     elif mode=='unproved_target_level':
      props=target.find(q('pPr'))
      for prop in list(props):
       if prop.tag in (q('outlineLvl'),q('pStyle')):props.remove(prop)
     elif mode=='duplicate_target':body.insert(len(body)-1,copy.deepcopy(target))
     elif mode=='late':body.remove(decl);body.insert(len(body)-1,decl)
     elif mode=='partial':text_node(decl,paragraph_text(decl).replace('财务数据','部分财务数据'))
     elif mode=='both':text_node(decl,paragraph_text(decl).replace('合并口径','合并及母公司口径'))
     elif mode=='related':text_node(decl,paragraph_text(decl).replace('其他章节','相关章节'))
     elif mode=='no_condition':text_node(decl,paragraph_text(decl).replace('如无特别说明，则',''))
    reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
    with self.subTest(mode=mode,kind=kind):
     self.assertTrue(p._views(before,reader),'negative must retain an independently readable financial table')
     self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_changed_removed_or_retargeted_model_domain_cannot_borrow_original_proof(self):
  for mode in ('scope','remove','anchor','target','domain','anchor_rename','target_rename','anchor_level','target_level'):
   x,reader,original,decls,anchors,targets=relative_fixture();node=decls[1] if mode in ('scope','remove','domain') else anchors[1] if mode.startswith('anchor') else targets[1];old=paragraph_text(node);new='' if mode=='remove' else old.replace('合并口径','母公司口径') if mode=='scope' else old.replace('其他章节','本章') if mode=='domain' else old+'改名' if mode.endswith('_rename') else '合成未确定边界'
   if mode.endswith('_level'):
    # This untracked outline change must not borrow immutable original evidence.
    outline(node,1);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   elif mode in ('anchor','anchor_rename'):
    # C39 revises the former literal-only policy: a tracked rename with proved
    # paragraph lineage is tested positively in test_renamed_root_provenance.
    # These cases still reject a renamed root WITHOUT immutable rejection proof.
    text_node(node,new);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   else:Patcher(x.original._element,True,AUTHOR).patch(node,old,new);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(mode=mode):
    if not mode.endswith('_level') and mode not in ('anchor','anchor_rename'):self.assertEqual(signature(resolve_revisions(copy.deepcopy(before),False,AUTHOR)),signature(original))
    self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_relative_declaration_does_not_replace_local_explicit_population(self):
  x,reader,original,_,_,_=relative_fixture(scope='母公司')
  for root in (original,x.original._element):
   table=root.find(q('body')).find(q('tbl'));text_node(table.getprevious(),paragraph_text(table.getprevious()).replace('发行人','发行人合并'))
  reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=p.prepare(before,trial,reader,AUTHOR);self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))



 def test_source_counterevidence_still_vetoes_under_a_proved_relative_domain(self):
  for source_case in ('numeric','numeric_missing_measure','other_state','unknown_scope','converted_source_unit','complete_other_population'):
   x,reader,original,_,_,_=relative_fixture();doc=Document();doc.add_paragraph(reader.issuer);doc.add_paragraph('第五节 财务信息');source=original.find(q('body')).find(q('tbl'));caption=paragraph_text(source.getprevious());caption=caption.replace('发行人','发行人母公司') if source_case=='complete_other_population' else caption.replace('发行人','发行人合并及母公司') if source_case=='unknown_scope' else caption.replace('发行人','发行人合并')
   if source_case=='converted_source_unit':caption=caption.replace('万元','元')
   doc.add_paragraph(caption);clone=copy.deepcopy(source);doc._body._body.insert(len(doc._body._body)-1,clone);next(clone.findall(q('tr'))[1].findall(q('tc'))[1].iter(q('t'))).text='' if source_case=='other_state' else '7'
   if source_case!='numeric_missing_measure':next(clone.findall(q('tr'))[0].findall(q('tc'))[1].iter(q('t'))).text+=' 账面价值'
   x.source=doc;sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(source_case=source_case):
    # All negatives retain the exact same explicit financial target and outline as the positive.
    self.assertIn('财务',paragraph_text(next(n for n in original.find(q('body')) if n.tag==q('p') and '财务' in paragraph_text(n) and re.match(r'第',paragraph_text(n)))))
    changes=p.prepare(before,trial,reader,AUTHOR)
    if source_case=='complete_other_population':self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'))
    else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))

 def test_full_repair_transactions_preserve_pending_literal_and_remain_reversible_and_idempotent(self):
  for transform in ('identity','rename','columns','unit','rows','sections'):
   for kind in ('numbered','styled'):
    x,_,original,_,_,_=relative_fixture(transform,kind=kind);plan=locked(x);stream=BytesIO()
    # Build a genuine original DOCX package, retaining all original styles and document settings.
    baseline=Document()
    body=baseline._element.find(q('body'));body.clear()
    for node in original.find(q('body')):body.append(copy.deepcopy(node))
    baseline.save(stream);sources={**from_fixture(x),'baseline':{'name':'synthetic-original.docx','content':stream.getvalue()}};root=x.original._element
    with self.subTest(transform=transform,kind=kind):
     report=f.repair_document(root,plan,AUTHOR,sources);self.assertGreater(report.get('original_retention',{}).get('restored',0),0);self.assertNotEqual(f.summary(report)['status'],'passed');self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original));accepted=signature(resolve_revisions(copy.deepcopy(root),True,AUTHOR));self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),True)),accepted)
     reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));states=[r for r in reader.observations(root,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));before=serialized(root);f.repair_document(root,plan,AUTHOR,sources);self.assertEqual(serialized(root),before)

if __name__=='__main__':unittest.main()
