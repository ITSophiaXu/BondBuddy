"""Tests first C40: preserve surviving raw original rows without inventing identity.

Origin: an immutable row with an unclassified account label was repurposed by
this author, while old period/unit/header/value claims still survive. Neither
an implicit population nor an unknown canonical account may become a financial
key. Only original literals can reappear, pending independent source review.
"""
import copy,hashlib,json,re,tempfile,unittest
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from docx import Document
from lxml import etree as E
from openpyxl import load_workbook
from financial_checker.fixtures import TRANSFORMS
from financial_checker.test_surviving_original_claims import fixture as previous_fixture,matching_rows,AUTHOR
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch,direct_financial_surviving as surviving
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import Patcher,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions
from bondbuddy_file_authoring.financial.primitives import entity_literal


def packed(doc,root=None):
 stream=BytesIO();doc.save(stream)
 if root is None:return stream.getvalue()
 with ZipFile(BytesIO(stream.getvalue())) as z:parts={n:z.read(n) for n in z.namelist()}
 parts['word/document.xml']=serialized(root);out=BytesIO()
 with ZipFile(out,'w') as z:
  for n,b in parts.items():z.writestr(n,b)
 return out.getvalue()


def fixture(transform='identity',case='update',kind='mixed',population='unqualified',source_format='docx',negative=None,caption_mode='qualified'):
 x,_,context,original,name,new,amount,label_col,old_col=previous_fixture(transform,'note',case,source_format,negative if negative in ('source_refuted','other_author','missing_unit','missing_period','changed_shared_value') else None)
 raw_caption='合成非规范资金分类';quantum=Decimal(1).scaleb(-4 if transform=='precision' else -2);ratio=(amount%Decimal(71)+Decimal(11)).quantize(quantum);wide=lambda text:str(text).translate(str.maketrans('0123456789','０１２３４５６７８９')) if transform=='width' else str(text)
 def title(text):
  text=text.replace('固定资产明细',raw_caption)
  if caption_mode.endswith('_business'):text=text.replace('财务信息','合成业务信息')
  if caption_mode!='qualified' and raw_caption in text:
   metadata=re.search(r'(?:金额单位|单位)[:：]\s*(?:人民币)?(?:亿元|万元|元)',text)
   if metadata:
    continuation=re.search(r'[（(]续(?:表)?[）)]',text)
    prefix=continuation[0]+' ' if continuation else ''
    return prefix+(metadata[0] if caption_mode.startswith('unit_only') else '发行人明细情况表 '+metadata[0])
  return text.replace('合并','母公司') if population=='parent' else text if population=='consolidated' else text.replace('合并','').replace('母公司','')
 def ratio_node(cell,root):
  for paragraph in cell.findall(f.q('p')):
   old=f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),False,AUTHOR));new=f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),True,AUTHOR))
   if f.periods(old) or f.periods(new):
    E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text=' 占比';continue
   old_value,new_value=f.decimal(old),f.decimal(new)
   if old_value is None or new_value is None:continue
   old_literal=wide(format((old_value/amount*ratio).quantize(quantum),'f'));new_literal=wide(format((new_value/amount*ratio).quantize(quantum),'f'))
   for child in list(paragraph):
    if child.tag!=f.q('pPr'):paragraph.remove(child)
   E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text=old_literal
   if old_literal!=new_literal:Patcher(root,True,AUTHOR).patch(paragraph,old_literal,new_literal)
 def transform_root(root):
  if caption_mode.startswith('unit_only'):
   # A preceding nonnumeric table ends the caption window, while the actual
   # financial/business chapter purpose remains unchanged. Unit metadata alone
   # cannot otherwise stop the chapter heading from becoming the table title.
   first=next((p for p in root.iter(f.q('p')) if '固定资产明细' in f.paragraph_text(p)),None)
   if first is not None:
    spacer=Document().add_table(rows=2,cols=2)
    for row,values in zip(spacer.rows,[['项目','说明'],['合成格式参照','无金额']]):
     for cell,text in zip(row.cells,values):cell.text=text
    first.addprevious(copy.deepcopy(spacer._tbl))
  for n in root.iter(f.q('t'),f.q('delText')):
   if n.text:n.text=title(n.text)
  for table in root.iter(f.q('tbl')):
   rows=table.findall(f.q('tr'))
   if not rows or any(len(row.findall(f.q('tc')))!=3 for row in rows):continue
   if kind=='ratio':
    for row in rows:
     for ci,cell in enumerate(row.findall(f.q('tc'))):
      if ci!=label_col:ratio_node(cell,root)
   elif kind=='mixed':
    clones=[]
    for row in rows:
     cells=list(row.findall(f.q('tc')))
     for ci,cell in enumerate(cells):
      if ci!=label_col:
       clone=copy.deepcopy(cell);ratio_node(clone,root);row.append(clone);clones.append(clone)
    grid=table.find(f.q('tblGrid'))
    if grid is not None:
     columns=list(grid)
     for ci,col in enumerate(columns):
      if ci!=label_col:grid.append(copy.deepcopy(col))
    ids=[int(n.get(f.q('id'),'0')) for n in root.iter() if n.tag in (f.q('ins'),f.q('del'))];next_id=max(ids,default=0)+1
    for clone in clones:
     for n in clone.iter():
      if n.tag in (f.q('ins'),f.q('del')):n.set(f.q('id'),str(next_id));next_id+=1
 transform_root(original);transform_root(x.original._element)
 # Preserve original package/style parts while replacing only the synthetic XML.
 baseline=packed(x.original,original)
 if 'baseline' in context:context['baseline']['content']=baseline
 materials=[]
 for m in context['materials']:
  if m['name'].endswith('.docx'):
   doc=Document(BytesIO(m['content']));transform_root(doc._element);content=packed(doc)
  else:
   book=load_workbook(BytesIO(m['content']))
   for sheet in book:
    sheet.title=title(sheet.title)
    for row in sheet:
     for c in row:
      if isinstance(c.value,str):c.value=title(c.value)
    if kind=='ratio':
     for row in sheet:
      for c in row:
       if isinstance(c.value,(int,float)):c.value=float((Decimal(str(c.value))/amount*ratio).quantize(quantum))
       elif isinstance(c.value,str) and f.periods(c.value):c.value+=' 占比'
    elif kind=='mixed':
     width=sheet.max_column
     for ri in range(1,sheet.max_row+1):
      for ci in range(2,width+1):
       value=sheet.cell(ri,ci).value
       if isinstance(value,(int,float)):value=float((Decimal(str(value))/amount*ratio).quantize(quantum))
       elif isinstance(value,str) and f.periods(value):value+=' 占比'
       sheet.cell(ri,width+ci-1,value)
   out=BytesIO();book.save(out);content=out.getvalue()
  materials.append({**m,'content':content})
 context['materials']=materials
 if negative in ('untracked_label','changed_population','no_shared_period'):
  for table in x.original.tables:
   for row in table.rows:
    if f.paragraph_text(row.cells[label_col].paragraphs[0]._p)==new and negative=='untracked_label':
     p=row.cells[label_col].paragraphs[0]._p
     for child in list(p):p.remove(child)
     run=E.SubElement(p,f.q('r'));E.SubElement(run,f.q('t')).text=new
   if negative=='no_shared_period':
    for row in table.rows:
     if row.cells[label_col].text!='项目':continue
     for ci,cell in enumerate(row.cells):
      if ci==label_col:continue
      for paragraph in cell._tc.findall(f.q('p')):
       prior=f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),False,AUTHOR));current=f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),True,AUTHOR));dates=f.periods(current)
       if not dates:continue
       year=int(dates[0]['end'][:4]);updated=current.replace(str(year),str(year+3))
       for child in list(paragraph):
        if child.tag!=f.q('pPr'):paragraph.remove(child)
       E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text=prior;Patcher(x.original._element,True,AUTHOR).patch(paragraph,prior,updated)
  if negative=='untracked_label':
   labels=[row.cells[label_col].paragraphs[0]._p for table in x.original.tables for row in table.rows if f.paragraph_text(row.cells[label_col].paragraphs[0]._p)==new]
   assert len(labels)==1 and not any(n.tag in (f.q('ins'),f.q('del'),f.q('moveFrom'),f.q('moveTo')) for n in labels[0].iter())
   assert signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR))!=signature(original)
  if negative=='changed_population':
   for p in x.original.paragraphs:
    if raw_caption in p.text:
     Patcher(x.original._element,True,AUTHOR).patch(p._p,p.text,p.text.replace('发行人','发行人母公司'))
 data=copy.deepcopy(x.data);data['source_reporting_periods']=context['baseline_periods']
 with tempfile.TemporaryDirectory() as td:
  folder=Path(td);(folder/'original.docx').write_bytes(baseline);inputs=[{'path':'original.docx','role':'baseline'}]
  for m in context['materials']:(folder/m['name']).write_bytes(m['content']);inputs.append({'path':m['name'],'role':'financial'})
  data['materials']=inputs
  if 'baseline_sha256' in data:data['baseline_sha256']=hashlib.sha256(baseline).hexdigest()
  (folder/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(folder) if r.get('financial_layout')])
 x.data=data;expected=ratio if kind=='ratio' else amount
 return x,plan,context,original,name,new,expected,label_col,old_col


class OpaqueSurvivingOriginalClaimTests(unittest.TestCase):
 def test_fixture_has_unknown_account_and_no_source_answer_but_real_original_lineage(self):
  for kind in ('amount','ratio','mixed'):
   for population in ('unqualified','parent','consolidated'):
    x,_,context,original,name,_,_,_,_=fixture(kind=kind,population=population);reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original);records=[r for r in reader.retention_records if entity_literal(r.get('label_claim',''))==entity_literal(name)]
    with self.subTest(kind=kind,population=population):
     self.assertTrue(records);self.assertTrue(all(r['key'] is None and not r.get('preservation_gap') for r in records));self.assertTrue(all(reader.verdict(r)!='independently_verified' for r in records));self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

 def test_four_outcomes_all_transformations_never_certify_unclassified_financial_facts(self):
  for transform in TRANSFORMS:
   for kind in ('amount','ratio','mixed'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(transform=transform,kind=kind,case=case):
      x,plan,context,original,name,new,value,col,oldcol=fixture(transform,case,kind);before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,context)
      if case=='update':
       rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value);self.assertEqual(len(matching_rows(x.original,col,new)),1);self.assertNotEqual(f.summary(report)['status'],'passed');self.assertTrue(any(g.get('reason')=='independent_original_restored_pending' and g.get('status')=='committed' for g in report['groups']))
       reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);restored=[r for r in reader.observations(x.original._element) if entity_literal(r.get('label_claim',''))==entity_literal(name)];self.assertTrue(restored);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' for r in restored))
      else:self.assertEqual(before,serialized(x.original._element))
      if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
      saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

 def test_source_counterevidence_or_missing_changed_original_evidence_never_allows_preservation(self):
  for kind in ('amount','ratio','mixed'):
   for mode in ('source_refuted','other_author','changed_shared_value','untracked_label','changed_population','no_shared_period'):
    with self.subTest(kind=kind,mode=mode):
     x,plan,context,_,_,_,_,_,_=fixture(kind=kind,negative=mode);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))
  for mode in ('missing_unit','missing_period'):
   x,plan,context,_,_,_,_,_,_=fixture(kind='amount',negative=mode);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

 def test_spreadsheet_sources_and_explicit_or_unconfirmed_population_keep_the_same_pending_contract(self):
  for population in ('unqualified','parent','consolidated'):
   for kind in ('amount','ratio','mixed'):
    for case in ('update','correct','missing','ambiguous'):
     with self.subTest(population=population,kind=kind,case=case):
      x,plan,context,_,name,_,value,col,oldcol=fixture(case=case,kind=kind,population=population,source_format='xlsx');before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context)
      if case=='update':rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value)
      else:self.assertEqual(before,serialized(x.original._element))

 def test_independent_review_rejects_tampered_unknown_account_history(self):
  from unittest.mock import patch
  for mode in ('value','label','author','source','immutable_original'):
   with self.subTest(mode=mode):
    x,plan,context,_,name,_,value,col,oldcol=fixture();before=serialized(x.original._element);prepare=surviving.prepare
    def tamper(left,right,reviewer,author):
     result=prepare(left,right,reviewer,author);self.assertTrue(result);rows=[row for table in right.iter(f.q('tbl')) for row in table.findall(f.q('tr')) if row.find(f.q('trPr')+'/'+f.q('ins')) is not None];self.assertEqual(len(rows),1);row=rows[0]
     if mode=='author':row.find(f.q('trPr')+'/'+f.q('ins')).set(f.q('author'),'Other synthetic author')
     elif mode=='source':
      raw=next(r for r in reviewer.retention_records if entity_literal(r.get('label_claim',''))==entity_literal(name) and r.get('value') is not None);reviewer.preservation_source_records.append({**raw,'value':raw['value']*7})
     elif mode=='immutable_original':
      raw=next(r for r in reviewer.retention_original.iter(f.q('tr')) if f.paragraph_text(r.findall(f.q('tc'))[col].find(f.q('p')))==name);next(raw.findall(f.q('tc'))[oldcol].iter(f.q('t'))).text='合成原稿篡改'
     else:
      cell=row.findall(f.q('tc'))[oldcol if mode=='value' else col];nodes=list(cell.iter(f.q('t')))
      for n in nodes:n.text=''
      nodes[0].text=str(value*7) if mode=='value' else '合成另一声明'
     return result
    with patch.object(surviving,'prepare',tamper):f.repair_document(x.original._element,plan,AUTHOR,context)
    self.assertEqual(before,serialized(x.original._element))

 def test_pending_manifest_still_must_describe_all_actual_inserted_numeric_cells(self):
  from unittest.mock import patch
  for mode in ('empty','duplicate','wrong_row'):
   with self.subTest(mode=mode):
    x,plan,context,_,_,_,_,_,_=fixture();before=serialized(x.original._element);prepare=surviving.prepare
    def bad(left,right,reviewer,author):
     result=prepare(left,right,reviewer,author);self.assertTrue(result)
     return [] if mode=='empty' else result+[dict(result[0])] if mode=='duplicate' else [{**r,'row':r['row']+1} for r in result]
    with patch.object(surviving,'prepare',bad):f.repair_document(x.original._element,plan,AUTHOR,context)
    self.assertEqual(before,serialized(x.original._element))

 def test_default_population_declaration_cannot_be_changed_or_removed_to_reuse_raw_claims(self):
  for mode in ('same_decl','changed_decl','removed_decl','changed_domain','ambiguous_decl'):
   with self.subTest(mode=mode):
    x,_,context,original,name,_,value,col,oldcol=fixture();statement='本报告中如无特别说明，则财务数据均为合并口径。';nodes=[]
    for root in (original,x.original._element):
     node=E.Element(f.q('p'));E.SubElement(E.SubElement(node,f.q('r')),f.q('t')).text=statement;root.find(f.q('body')).insert(1,node);nodes.append(node)
    baseline=packed(x.original,original);context['baseline']['content']=baseline
    if mode!='same_decl':
     text='' if mode=='removed_decl' else statement.replace('合并口径','母公司口径') if mode=='changed_decl' else statement.replace('本报告中','本节') if mode=='changed_domain' else statement+statement.replace('合并口径','母公司口径');Patcher(x.original._element,True,AUTHOR).patch(nodes[1],statement,text)
    data=copy.deepcopy(x.data)
    with tempfile.TemporaryDirectory() as td:
     folder=Path(td);(folder/'original.docx').write_bytes(baseline);inputs=[{'path':'original.docx','role':'baseline'}]
     for m in context['materials']:(folder/m['name']).write_bytes(m['content']);inputs.append({'path':m['name'],'role':'financial'})
     data['materials']=inputs
     if 'baseline_sha256' in data:data['baseline_sha256']=hashlib.sha256(baseline).hexdigest()
     (folder/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(folder) if r.get('financial_layout')])
    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original));before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context)
    if mode=='same_decl':
     history=matching_rows(x.original,col,name);self.assertEqual(len(history),1);self.assertEqual(f.decimal(history[0][oldcol]['text']),value)
    else:self.assertEqual(before,serialized(x.original._element))
    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

 def test_unit_only_and_neutral_captions_have_known_empty_raw_perimeter_four_outcomes(self):
  scenarios=[(transform,'mixed',caption) for transform in TRANSFORMS for caption in ('unit_only','neutral')]+[('identity',kind,caption) for kind in ('amount','ratio') for caption in ('unit_only','neutral')]
  for transform,kind,caption in scenarios:
   for case in ('update','correct','missing','ambiguous'):
    with self.subTest(transform=transform,kind=kind,caption=caption,case=case):
     x,plan,context,original,name,new,value,col,oldcol=fixture(transform,case,kind,caption_mode=caption);reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original);records=[r for r in reader.retention_records if entity_literal(r.get('label_claim',''))==entity_literal(name)];self.assertTrue(records);self.assertTrue(all(r['key'] is None and isinstance((r.get('raw_original_row') or {}).get('perimeter'),str) and r['raw_original_row']['perimeter']=='' for r in records));before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,context)
     if case=='update':
      history=matching_rows(x.original,col,name);self.assertEqual(len(history),1);self.assertEqual(f.decimal(history[0][oldcol]['text']),value);self.assertEqual(len(matching_rows(x.original,col,new)),1);self.assertNotEqual(f.summary(report)['status'],'passed');parsed=reader.observations(x.original._element);restored=[r for r in parsed if entity_literal(r.get('label_claim',''))==entity_literal(name)];self.assertTrue(restored);self.assertTrue(all(r['key'] is None and reader.verdict(r)!='independently_verified' and r['raw_original_row']['scope_status']=='unconfirmed' and r['raw_original_row']['scope'] is None for r in restored))
     else:self.assertEqual(before,serialized(x.original._element))
     if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
     saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

 def test_empty_raw_perimeter_never_supplies_missing_financial_purpose_source_or_original_proof(self):
  for kind in ('amount','ratio','mixed'):
   for mode in ('source_refuted','untracked_label','other_author','missing_unit','missing_period','changed_shared_value','no_shared_period','missing_original','outside_financial'):
    if kind=='ratio' and mode=='missing_unit':continue
    with self.subTest(kind=kind,mode=mode):
     x,plan,context,original,_,_,_,_,_=fixture(kind=kind,negative=mode if mode not in ('missing_original','outside_financial') else None,caption_mode='unit_only_business' if mode=='outside_financial' else 'unit_only')
     if mode=='missing_original':context.pop('baseline')
     before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))
  for kind in ('amount','ratio','mixed'):
   x,plan,context,_,_,_,_,_,_=fixture(kind=kind,source_format='xlsx',negative='source_refuted',caption_mode='unit_only');before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

if __name__=='__main__':unittest.main()
