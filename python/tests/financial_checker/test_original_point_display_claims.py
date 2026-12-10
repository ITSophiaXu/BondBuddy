"""C42 tests first: original point display and immutable declaration witnesses.

Origin: a surviving unclassified original row is rejected solely because its
closing-point number display changes and/or a tracked scope-anchor title changes.
All fixtures derive from PR0; no project text, amount or checker expected is an
oracle. Positive cases preserve only unchanged original literals, still pending.
"""
import copy,json,re,unittest
from bondbuddy_file_authoring.financial.primitives import SCALES
from lxml import etree as E
from financial_checker.test_opaque_surviving_original_claims import fixture as previous,AUTHOR,packed,matching_rows
from financial_checker.fixtures import TRANSFORMS
from financial_checker.test_opaque_original_columns import replan
from bondbuddy_file_authoring import financial_occurrences as f,direct_financial_preservation as preservation,direct_financial_surviving as surviving
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import Patcher,serialized

def display(text,numbered,form='period_end'):
 dates=f.periods(text)
 if not dates:return text
 for date in reversed(dates):
  y,m,d=map(int,date['end'].split('-'));value=(str(y)+'年末数' if m==12 and d==31 else str(y)+'年'+str(m)+'月末数') if numbered else date['end']
  if numbered and form=='absolute_suffix':value=date['end']+' 期末数'
  if numbered and form=='full_date_suffix':value=str(y)+'年'+str(m)+'月'+str(d)+'日末数'
  lo,hi=date['span'];text=text[:lo]+value+text[hi:]
 return text

def fixture(transform='annual',case='update',display_change=True,relative_root=False,form='period_end',negative=None,kind='amount',source_format='docx'):
 x,_,context,original,name,new,value,col,oldcol=previous(transform=transform,case=case,kind=kind,source_format=source_format,negative=negative if negative in ('source_refuted','other_author','untracked_label','changed_shared_value','no_shared_period','missing_unit','missing_period') else None,caption_mode='neutral')
 for root,current in ((original,False),(x.original._element,True)):
  for table in root.iter(f.q('tbl')):
   for row in table.findall(f.q('tr'))[:1]:
    for ci,cell in enumerate(row.findall(f.q('tc'))):
     if ci==col:continue
     for p in cell.findall(f.q('p')):
      old=f.paragraph_text(resolve_revisions(copy.deepcopy(p),False,AUTHOR));accepted=f.paragraph_text(resolve_revisions(copy.deepcopy(p),True,AUTHOR))
      if not f.periods(old):continue
      old=display(old,True,form) if display_change else old;accepted=display(accepted,False) if current else old
      if transform=='width':
       wide=str.maketrans('0123456789','０１２３４５６７８９');old=old.translate(wide);accepted=accepted.translate(wide)
      qualifiers={'opening':'期初数','measurement':'账面余额','assurance':'未经审计','footnote':'注一','unknown_column':'合成分类旁列','relative_period':'上期末数'}
      if current and negative in qualifiers:accepted+=' '+qualifiers[negative]
      for child in list(p):
       if child.tag!=f.q('pPr'):p.remove(child)
      E.SubElement(E.SubElement(p,f.q('r')),f.q('t')).text=old
      if old!=accepted:Patcher(root,True,AUTHOR).patch(p,old,accepted)
 if relative_root:
  from financial_checker.test_relative_original_population import outline,paragraph
  from bondbuddy_file_authoring.word_patch import paragraph_text
  for root,current in ((original,False),(x.original._element,True)):
   target=next(n for n in root.find(f.q('body')) if n.tag==f.q('p') and '财务信息' in paragraph_text(n))
   outline(target,0);anchor=paragraph('合成适用说明');outline(anchor,0);declaration=paragraph('本报告其他章节中如无特别说明，则财务数据及财务指标均为合并口径。');target.addprevious(anchor);target.addprevious(declaration)
   if current:
    Patcher(root,True,AUTHOR if negative!='foreign_root' else 'Other synthetic author').patch(anchor,paragraph_text(anchor),'合成更名后的适用说明')
    if negative in ('scope','domain','remove_declaration'):
     old=paragraph_text(declaration);new='' if negative=='remove_declaration' else old.replace('合并口径','母公司口径') if negative=='scope' else old.replace('其他章节','本章');Patcher(root,True,AUTHOR).patch(declaration,old,new)
    if negative=='outline':outline(anchor,1)
 plan=replan(x,context,original)
 if negative=='missing_original':context.pop('baseline',None)
 return x,plan,context,original,name,new,value,col,oldcol



class OriginalPointDisplayClaimTests(unittest.TestCase):
 def test_fixtures_have_bound_point_literals_and_exact_original_lineage(self):
  for form in ('period_end','absolute_suffix','full_date_suffix'):
   for display_change,relative_root in ((True,False),(False,True),(True,True)):
    x,_,context,original,name,new,value,col,oldcol=fixture(form=form,display_change=display_change,relative_root=relative_root)
    reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original);reader.retention_author=AUTHOR;root=x.original._element
    old=[r for r in reader.retention_records if r.get('label_claim')==f.entity_literal(name)];current=[r for r in reader.observations(root,baseline_periods=reader.baseline_periods,include_empty=True,original_units=reader.original_units) if r.get('label_claim')==f.entity_literal(new)];pairs=[(a,b) for a in old for b in current if a.get('period_claim')==b.get('period_claim')]
    with self.subTest(form=form,display_change=display_change,relative_root=relative_root):
     self.assertTrue(old);self.assertTrue(current);self.assertEqual(len(pairs),1);self.assertTrue(all(r['key'] is None and surviving._raw_claim(r) for r in old+current));self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original))
     a,b=pairs[0];self.assertIsNone(a['period_claim'][0]);self.assertEqual(a['unit'],b['unit']);self.assertEqual(a['value'],b['value']);self.assertEqual(a['value'],value*SCALES.get(a['unit'],1))
     raw=preservation._views(original,reader,reader.retention_records);model=preservation._views(root,reader);seen=False
     for anchor,views in raw.items():
      if len(views)!=1 or len(model.get(anchor,()))!=1:continue
      left,right=views[0],model[anchor][0];row=surviving._row(left,next(ri for (ri,ci),r in left['records'].items() if r.get('label_claim')==f.entity_literal(name)))
      self.assertIsNotNone(row);self.assertTrue(all(surviving._safe_source(r,left,reader) for r in row['records'].values()))
      if relative_root:
       lc,rc=left['population_context'],right['population_context'];self.assertEqual(lc['status'],rc['status']);self.assertEqual(lc['status'],'proven');self.assertEqual(lc['scope'],rc['scope']);self.assertNotEqual(lc['relative_witness'],rc['relative_witness']);self.assertTrue(preservation._same_relative_paragraphs(right,reader,lc,rc))
      seen=True
     self.assertTrue(seen)

 def test_four_outcomes_all_transformations_preserve_only_original_shared_points(self):
  for transform in TRANSFORMS:
   for display_change,relative_root in ((True,False),(False,True),(True,True)):
    for case in ('update','correct','missing','ambiguous'):
     x,plan,context,original,name,new,value,col,oldcol=fixture(transform,case,display_change,relative_root);root=x.original._element;before=serialized(root)
     with self.subTest(transform=transform,case=case,display_change=display_change,relative_root=relative_root):
      report=f.repair_document(root,plan,AUTHOR,context)
      if case=='update':
       rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value);self.assertEqual(len(matching_rows(x.original,col,new)),1);self.assertTrue(any(g.get('phase')=='pending_original_preservation' and g.get('status')=='committed' for g in report['groups']));self.assertNotEqual(f.summary(report)['status'],'passed')
       reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);restored=[r for r in reader.observations(root,include_empty=True) if r.get('label_claim')==f.entity_literal(name)];self.assertTrue(restored);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in restored))
      else:self.assertEqual(before,serialized(root))
      if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original))
      saved=serialized(root);f.repair_document(root,plan,AUTHOR,context);self.assertEqual(serialized(root),saved)

 def test_closing_display_forms_keep_amount_and_ratio_columns_separate(self):
  for form in ('period_end','absolute_suffix','full_date_suffix'):
   for kind in ('amount','ratio','mixed'):
    x,plan,context,original,name,new,value,col,oldcol=fixture(form=form,kind=kind,relative_root=True);root=x.original._element
    with self.subTest(form=form,kind=kind):
     report=f.repair_document(root,plan,AUTHOR,context);rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value);self.assertTrue(report.get('original_retention',{}).get('restored'));self.assertNotEqual(f.summary(report)['status'],'passed');self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original))

 def test_missing_counterevidence_or_different_claims_never_borrow_a_point(self):
  for negative in ('opening','measurement','assurance','footnote','unknown_column','relative_period','scope','domain','remove_declaration','foreign_root','outline','source_refuted','other_author','untracked_label','changed_shared_value','no_shared_period','missing_unit','missing_period','missing_original'):
   x,plan,context,_,_,_,_,_,_=fixture(relative_root=True,negative=negative);before=serialized(x.original._element)
   with self.subTest(negative=negative):f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(serialized(x.original._element),before)
  for source_format in ('docx','xlsx'):
   x,plan,context,_,_,_,_,_,_=fixture(relative_root=True,negative='source_refuted',source_format=source_format);before=serialized(x.original._element)
   with self.subTest(source_format=source_format):f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(serialized(x.original._element),before)

 def test_duplicate_equivalent_point_columns_remain_ambiguous_without_value_selection(self):
  x,_,context,original,name,new,value,col,oldcol=fixture(relative_root=True);root=x.original._element;current_table=next(root.iter(f.q('tbl')));shared=f.periods(f.paragraph_text(current_table.findall(f.q('tr'))[0].findall(f.q('tc'))[oldcol].find(f.q('p'))))[0]['end']
  for document,current in ((original,False),(root,True)):
   for table in document.iter(f.q('tbl')):
    rows=table.findall(f.q('tr'));slots=[ci for ci,cell in enumerate(rows[0].findall(f.q('tc'))) if any(d['end']==shared for d in f.periods(f.paragraph_text(cell.find(f.q('p')))))];self.assertEqual(len(slots),1);slot=slots[0];grid=table.find(f.q('tblGrid'))
    if grid is not None:grid.append(copy.deepcopy(list(grid)[slot]))
    for ri,row in enumerate(rows):
     clone=resolve_revisions(copy.deepcopy(row.findall(f.q('tc'))[slot]),True,AUTHOR)
     if ri==0:
      p=clone.find(f.q('p'))
      for child in list(p):
       if child.tag!=f.q('pPr'):p.remove(child)
      E.SubElement(E.SubElement(p,f.q('r')),f.q('t')).text=shared
     row.append(clone)
  plan=replan(x,context,original);self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,AUTHOR)),signature(original));before=serialized(root);f.repair_document(root,plan,AUTHOR,context);self.assertEqual(serialized(root),before);self.assertFalse(matching_rows(x.original,col,name))

 def test_source_counterevidence_is_rechecked_after_preparing_a_pending_row(self):
  x,_,context,original,name,new,value,col,oldcol=fixture(relative_root=True);reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original);reader.retention_author=AUTHOR;before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);changes=surviving.prepare(before,trial,reader,AUTHOR);self.assertTrue(changes)
  old=[r for r in reader.retention_records if r.get('label_claim')==f.entity_literal(name)];self.assertTrue(old)
  # This is an independently observed source-shaped counterexample, never a
  # primary-plan expected value and never a proposed replacement answer.
  reader.preservation_source_records.extend(copy.deepcopy(old));self.assertFalse(reader.check(before,trial,{r['block'] for r in changes})[0])


if __name__=='__main__':unittest.main()
