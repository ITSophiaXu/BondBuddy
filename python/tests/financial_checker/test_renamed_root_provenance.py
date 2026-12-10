"""Tests-first: paragraph provenance for a renamed exclusion anchor.

Origin: a recognized relative population declaration, its target root and both
outline levels survive; only the declaration's original root title was renamed
with tracked revisions. The original root label may change only when its immutable paragraph identity, outline and exclusion membership are independently proved.
It must not be used to weaken source counterevidence or either PR3 assertion.
"""
import copy,unittest
from io import BytesIO
from lxml import etree as E
from financial_checker.test_statement_item_identity import locked
from bondbuddy_file_authoring import financial_occurrences as f
from docx import Document
from financial_checker.test_relative_original_population import relative_fixture
from financial_checker.test_explicit_original_population import text_node,paragraph,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_preservation as p
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import q,paragraph_text,Patcher,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


def renamed(transform='identity',case='update',scope='合并',kind='numbered',mode='tracked'):
 x,reader,original,decls,anchors,targets=relative_fixture(transform,case,scope,kind);node=anchors[1];old=paragraph_text(node);new='' if mode=='empty_anchor' else '合成重新命名的范围标题'
 if mode=='untracked':text_node(node,new)
 else:Patcher(x.original._element,True,AUTHOR if mode!='foreign' else 'Other synthetic author').patch(node,old,new)
 return x,reader,original,decls,anchors,targets


class RenamedRootProvenanceTests(unittest.TestCase):
 def test_exact_rejected_original_root_can_survive_a_tracked_title_rename_four_outcomes(self):
  for transform in TRANSFORMS:
   for kind in ('numbered','styled'):
    for scope in ('合并','母公司'):
     for case in ('update','correct','missing','ambiguous'):
      with self.subTest(transform=transform,kind=kind,scope=scope,case=case):
       x,reader,original,_,_,_=renamed(transform,case,scope,kind);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);self.assertEqual(signature(resolve_revisions(copy.deepcopy(before),False,AUTHOR)),signature(original));changes=p.prepare(before,trial,reader,AUTHOR)
       if case=='update':
        self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));states=[r for r in reader.observations(trial,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))
       else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))
       self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

 def test_no_untracked_foreign_or_missing_original_proof_can_create_root_identity(self):
  for mode in ('untracked','foreign','missing','removed_declaration','different_scope','different_domain','changed_target_root','empty_anchor','changed_outline','duplicate_anchor','forged_marker','inserted_root','reordered_root','inserted_root_wrapper','foreign_header','direct_without_rotation'):
   x,reader,original,decls,anchors,targets=renamed(mode=mode if mode in ('untracked','foreign','empty_anchor') else 'tracked');root=x.original._element;body=root.find(q('body'))
   if mode=='missing':reader.retention_original=None
   elif mode in ('removed_declaration','different_scope','different_domain'):
    node=decls[1];old=paragraph_text(node);new='' if mode=='removed_declaration' else old.replace('合并口径','母公司口径') if mode=='different_scope' else old.replace('其他章节','本章');Patcher(root,True,AUTHOR).patch(node,old,new)
   elif mode=='changed_target_root':
    node=targets[1];old=paragraph_text(node);Patcher(root,True,AUTHOR).patch(node,old,old+'改名')
   elif mode=='changed_outline':anchors[1].find(q('pPr')+'/'+q('outlineLvl')).set(q('val'),'1')
   elif mode=='duplicate_anchor':body.insert(len(body)-1,copy.deepcopy(anchors[1]))
   elif mode=='forged_marker':
    reader.retention_original=None
    for n in body:
     if n.tag in (q('p'),q('tbl')):n.set('{urn:synthetic:untrusted-origin}original','0')
   elif mode=='inserted_root':
    n=paragraph('合成新增未证明根');props=E.Element(q('pPr'));n.insert(0,props);E.SubElement(props,q('outlineLvl'),{q('val'):'0'});decls[1].addprevious(n)
   elif mode=='reordered_root':
    n=anchors[1];body.remove(n);targets[1].addnext(n)
   elif mode=='inserted_root_wrapper':
    wrapper=E.Element(q('ins'),{q('author'):AUTHOR,q('id'):'991'});n=paragraph('合成新增未证明根');props=E.Element(q('pPr'));n.insert(0,props);E.SubElement(props,q('outlineLvl'),{q('val'):'0'});wrapper.append(n);decls[1].addprevious(wrapper)
   elif mode=='foreign_header':
    for n in body.find(q('tbl')).findall(q('tr'))[0].iter():
     if n.tag in (q('ins'),q('del')):n.set(q('author'),'Other synthetic author')
   elif mode=='direct_without_rotation':
    root=resolve_revisions(copy.deepcopy(root),False,AUTHOR);body=root.find(q('body'));n=next(n for n in body if n.tag==q('p') and paragraph_text(n)==paragraph_text(anchors[0]));old=paragraph_text(n);Patcher(root,True,AUTHOR).patch(n,old,'合成重新命名的范围标题');cell=body.find(q('tbl')).findall(q('tr'))[1].findall(q('tc'))[1].find(q('p'));Patcher(root,True,AUTHOR).patch(cell,paragraph_text(cell),'7')
   before=copy.deepcopy(root);trial=copy.deepcopy(before)
   with self.subTest(mode=mode):self.assertTrue(p._views(before,reader));self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

 def test_same_unknown_or_convertible_source_counterevidence_still_vetoes(self):
  for source_case in ('numeric','numeric_missing_measure','other_state','unknown_scope','converted_source_unit','complete_other_population'):
   x,reader,original,_,_,_=renamed();doc=Document();doc.add_paragraph(reader.issuer);doc.add_paragraph('第五节 财务信息');source=original.find(q('body')).find(q('tbl'));cap=paragraph_text(source.getprevious());cap=cap.replace('发行人','发行人母公司') if source_case=='complete_other_population' else cap.replace('发行人','发行人合并及母公司') if source_case=='unknown_scope' else cap.replace('发行人','发行人合并')
   if source_case=='converted_source_unit':cap=cap.replace('万元','元')
   doc.add_paragraph(cap);clone=copy.deepcopy(source);doc._body._body.insert(len(doc._body._body)-1,clone);next(clone.findall(q('tr'))[1].findall(q('tc'))[1].iter(q('t'))).text='' if source_case=='other_state' else '7'
   if source_case!='numeric_missing_measure':next(clone.findall(q('tr'))[0].findall(q('tc'))[1].iter(q('t'))).text+=' 账面价值'
   x.source=doc;sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(source_case=source_case):
    self.assertTrue(p._views(before,reader));changes=p.prepare(before,trial,reader,AUTHOR)
    if source_case=='complete_other_population':self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'))
    else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))


 def test_fixture_has_same_declared_domain_and_typed_roots_but_only_anchor_title_differs(self):
  for transform in TRANSFORMS:
   for kind in ('numbered','styled'):
    x,reader,original,_,anchors,_=renamed(transform,kind=kind);before=x.original._element;raw=p._views(original,reader,reader.retention_records);current=p._views(before,reader);pairs=[]
    for key,left in raw.items():
     if len(left)==1 and len(current.get(key,()))==1:
      a=left[0].get('population_context') or {};b=current[key][0].get('population_context') or {};aw=a.get('relative_witness',());bw=b.get('relative_witness',())
      if len(aw)==len(bw)==1:pairs.append((a,b,aw[0],bw[0]))
    with self.subTest(transform=transform,kind=kind):
     self.assertTrue(pairs);self.assertEqual(signature(resolve_revisions(copy.deepcopy(before),False,AUTHOR)),signature(original))
     self.assertTrue(all(a['status']==b['status']=='proven' and [u[j]==v[j] for j in range(5)]==[True,False,True,True,True] for a,b,u,v in pairs));self.assertNotEqual(paragraph_text(anchors[0]),paragraph_text(anchors[1]))

 def test_full_repair_transactions_require_real_original_package_and_remain_pending(self):
  for transform in ('identity','rename','columns','unit','rows','sections'):
   for kind in ('numbered','styled'):
    x,_,original,_,_,_=renamed(transform,kind=kind);plan=locked(x);baseline=Document();body=baseline._element.find(q('body'));body.clear()
    for n in original.find(q('body')):body.append(copy.deepcopy(n))
    stream=BytesIO();baseline.save(stream);sources={**from_fixture(x),'baseline':{'name':'synthetic-original.docx','content':stream.getvalue()}};root=x.original._element
    with self.subTest(transform=transform,kind=kind):
     report=f.repair_document(root,plan,AUTHOR,sources);self.assertGreater(report.get('original_retention',{}).get('restored',0),0);self.assertNotEqual(f.summary(report)['status'],'passed');self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original));self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),True,AUTHOR)),signature(resolve_revisions(copy.deepcopy(root),True)))
     reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));states=[r for r in reader.observations(root,include_empty=True) if r.get('source_state')];self.assertTrue(states);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in states));before=serialized(root);f.repair_document(root,plan,AUTHOR,sources);self.assertEqual(serialized(root),before)


 def test_navigation_bookmarks_are_transparent_to_paragraph_origin_not_authority(self):
  for variant in ('balanced','unbalanced','model_only'):
   for kind in ('numbered','styled'):
    for case in ('update','correct','missing','ambiguous'):
     x,reader,original,_,anchors,targets=renamed(case=case,kind=kind)
     def start():return E.Element(q('bookmarkStart'),{q('id'):'41',q('name'):'synthetic_navigation'})
     def end(value='41'):return E.Element(q('bookmarkEnd'),{q('id'):value})
     if variant!='model_only':anchors[0].addprevious(start());targets[0].addprevious(end())
     if variant=='balanced':anchors[1].addprevious(start());targets[1].addprevious(end())
     elif variant=='unbalanced':anchors[1].addprevious(end('91'));targets[1].addprevious(end('92'))
     else:anchors[1].addprevious(start());targets[1].addprevious(end())
     reader.bind_original(original)
     if case=='missing':reader.retention_original=None
     before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
     with self.subTest(variant=variant,kind=kind,case=case):
      self.assertEqual(signature(resolve_revisions(copy.deepcopy(before),False,AUTHOR)),signature(original));self.assertTrue(p._views(before,reader));changes=p.prepare(before,trial,reader,AUTHOR)
      if case=='update':
       self.assertTrue(changes);self.assertEqual(reader.check(before,trial,{r['block'] for r in changes})[:2],(True,'independent_original_restored_pending'));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR));self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))
       # The complete repair path receives a genuine original DOCX package.
       baseline=Document();body=baseline._element.find(q('body'));body.clear()
       for n in original.find(q('body')):body.append(copy.deepcopy(n))
       stream=BytesIO();baseline.save(stream);sources={**from_fixture(x),'baseline':{'name':'synthetic-original.docx','content':stream.getvalue()}};root=x.original._element;plan=locked(x);report=f.repair_document(root,plan,AUTHOR,sources);self.assertGreater(report.get('original_retention',{}).get('restored',0),0);self.assertNotEqual(f.summary(report)['status'],'passed');self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original));raw=serialized(root);f.repair_document(root,plan,AUTHOR,sources);self.assertEqual(serialized(root),raw)
      else:self.assertFalse(changes);self.assertEqual(serialized(before),serialized(trial))


 def test_bookmark_shaped_containers_or_body_text_are_not_transparent(self):
  for mode in ('paragraph_child','direct_text','body_tail'):
   x,reader,original,_,anchors,_=renamed();n=E.Element(q('bookmarkEnd'),{q('id'):'41'})
   if mode=='paragraph_child':n.append(paragraph('合成未证明根标题'))
   elif mode=='direct_text':n.text='合成未证明正文'
   else:n.tail='合成未证明正文'
   anchors[1].addprevious(n);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
   with self.subTest(mode=mode):self.assertTrue(p._views(before,reader));self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

if __name__=='__main__':unittest.main()
