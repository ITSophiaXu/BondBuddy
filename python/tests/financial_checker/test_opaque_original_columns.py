"""Tests first C41: opaque column literals may be preserved, never certified.

Origin: a surviving original row has no canonical financial account and a
column has uninterpreted text. Financial identity must stay unknown. Exact
original/header/period/unit/value lineage can support pending literal history.
"""
import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from lxml import etree as E
from .fixtures import TRANSFORMS
from .test_opaque_surviving_original_claims import fixture as previous,packed,matching_rows,AUTHOR
from .test_statement_item_identity import probe
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch,direct_financial_surviving as surviving
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan
from bondbuddy_file_authoring.check import signature,resolve_revisions
from bondbuddy_file_authoring.word_patch import serialized,Patcher
from bondbuddy_file_authoring.financial.repair import replace_text
from bondbuddy_file_authoring.financial.primitives import entity_literal

OPAQUE='合成旁列观察'


def opaque_headers(root,label_col,word=OPAQUE):
    for table in root.iter(f.q('tbl')):
        for row in table.findall(f.q('tr')):
            for ci,cell in enumerate(row.findall(f.q('tc'))):
                if ci==label_col:continue
                for p in cell.findall(f.q('p')):
                    text=f.paragraph_text(resolve_revisions(copy.deepcopy(p),True,AUTHOR))
                    if f.periods(text):E.SubElement(E.SubElement(p,f.q('r')),f.q('t')).text=' '+word


def replan(x,context,original):
    baseline=packed(x.original,original)
    if 'baseline' in context:context['baseline']['content']=baseline
    data=copy.deepcopy(x.data)
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/'original.docx').write_bytes(baseline);inputs=[{'path':'original.docx','role':'baseline'}]
        for material in context['materials']:
            (root/material['name']).write_bytes(material['content']);inputs.append({'path':material['name'],'role':'financial'})
        data['materials']=inputs
        if 'baseline_sha256' in data:data['baseline_sha256']=hashlib.sha256(baseline).hexdigest()
        (root/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(root) if r.get('financial_layout')])
    x.data=data
    return plan


def fixture(transform='identity',case='update',kind='mixed',population='unqualified',source_format='docx',negative=None):
    inherited=negative if negative in ('source_refuted','other_author','untracked_label','changed_shared_value','no_shared_period','missing_unit','missing_period','changed_population') else None
    caption='unit_only_business' if negative=='outside_financial' else 'neutral'
    x,_,context,original,name,new,value,col,oldcol=previous(transform,case,kind,population,source_format,inherited,caption)
    word='关联方'+OPAQUE if negative=='member_axis' else OPAQUE
    opaque_headers(original,col,word);opaque_headers(x.original._element,col,word)
    if negative=='changed_population':
        captions=[p for p in x.original._element.iter(f.q('p')) if '发行人明细情况表' in f.paragraph_text(p)]
        assert captions,'The negative must change an observed declaration, not a removed caption'
        for p in captions:
            text=f.paragraph_text(p);Patcher(x.original._element,True,AUTHOR).patch(p,text,text.replace('发行人明细情况表','发行人母公司明细情况表'))
    if negative=='changed_header':
        for table in x.original.tables:
            for row in table.rows:
                for ci,cell in enumerate(row.cells):
                    if ci==col:continue
                    for p in cell._tc.findall(f.q('p')):
                        text=f.paragraph_text(resolve_revisions(copy.deepcopy(p),True,AUTHOR))
                        if OPAQUE in text:replace_text(p,f.paragraph_text(p),text.replace(OPAQUE,OPAQUE+'乙'),Patcher(x.original._element,True,AUTHOR),AUTHOR)
    plan=replan(x,context,original)
    if negative=='missing_original':context.pop('baseline',None)
    return x,plan,context,original,name,new,value,col,oldcol


class OpaqueOriginalColumnClaimTests(unittest.TestCase):
    def test_fixture_has_exact_original_lineage_and_unknown_financial_identity(self):
        for kind in ('amount','ratio','mixed'):
            for population in ('unqualified','parent','consolidated'):
                with self.subTest(kind=kind,population=population):
                    x,_,context,original,name,_,_,_,_=fixture(kind=kind,population=population)
                    reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original)
                    records=[r for r in reader.retention_records if r.get('label_claim')==entity_literal(name)]
                    self.assertTrue(records)
                    self.assertTrue(all(r['key'] is None and r.get('value') is not None and r['period_claim'][1] and r['unit'] for r in records))
                    self.assertTrue(all(any(OPAQUE in h for h in r['header_claim']) for r in records))
                    self.assertTrue(all(reader.verdict(r)!='independently_verified' for r in records))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_four_outcomes_all_transformations_preserve_only_surviving_literals(self):
        cases=[(t,'mixed') for t in TRANSFORMS]+[('identity',kind) for kind in ('amount','ratio')]
        for transform,kind in cases:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,kind=kind,case=case):
                    x,plan,context,original,name,new,value,col,oldcol=fixture(transform,case,kind);before=serialized(x.original._element)
                    report=f.repair_document(x.original._element,plan,AUTHOR,context)
                    if case=='update':
                        rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value)
                        self.assertEqual(len(matching_rows(x.original,col,new)),1)
                        self.assertTrue(any(g.get('phase')=='pending_original_preservation' and g.get('status')=='committed' for g in report['groups']))
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                        reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods'])
                        restored=[r for r in reader.observations(x.original._element) if r.get('label_claim')==entity_literal(name)]
                        self.assertTrue(restored);self.assertTrue(all(r['key'] is None and r.get('raw_original_row') and reader.verdict(r)!='independently_verified' for r in restored))
                    else:self.assertEqual(before,serialized(x.original._element))
                    if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

    def test_source_original_population_or_header_counterevidence_remains_a_veto(self):
        for kind in ('amount','ratio','mixed'):
            for mode in ('source_refuted','other_author','untracked_label','changed_shared_value','no_shared_period','missing_unit','missing_period','changed_population','changed_header','member_axis','missing_original','outside_financial'):
                if kind=='ratio' and mode=='missing_unit':continue
                with self.subTest(kind=kind,mode=mode):
                    x,plan,context,_,_,_,_,_,_=fixture(kind=kind,negative=mode);before=serialized(x.original._element)
                    f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))
        for kind in ('amount','ratio','mixed'):
            with self.subTest(kind=kind,source_format='xlsx'):
                x,plan,context,_,_,_,_,_,_=fixture(kind=kind,source_format='xlsx',negative='source_refuted');before=serialized(x.original._element)
                f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

    def test_unknown_header_still_cannot_authorize_a_known_financial_account(self):
        x,col,_,_,_=probe('balance','identity',case='correct');issuer=x.data['target']['issuer_name']
        control=[r for r in scan(x.original._element,issuer,target=True) if r.get('kind')=='cell' and r.get('value') is not None]
        self.assertTrue(control);self.assertTrue(all(r['key'] is not None for r in control))
        for doc in (x.original,x.source):opaque_headers(doc._element,1-col)
        context=originals(issuer,x.source);reader=OriginalReviewer(context['materials'],issuer)
        records=[r for r in scan(x.original._element,issuer,target=True) if r.get('kind')=='cell' and r.get('value') is not None]
        self.assertTrue(records);self.assertTrue(all(r['key'] is None and not r.get('raw_original_row') and reader.verdict(r)!='independently_verified' for r in records))

    def test_equally_dated_columns_keep_distinct_opaque_literals_and_never_borrow(self):
        for mode in ('distinct','duplicate_model_header'):
            with self.subTest(mode=mode):
                x,_,context,original,name,new,value,col,oldcol=fixture(kind='amount')
                # Duplicate the same surviving period, not the same physical
                # slot: the tracked model band has already rolled its dates.
                current_table=next(x.original._element.iter(f.q('tbl')))
                shared=f.periods(f.paragraph_text(current_table.findall(f.q('tr'))[0].findall(f.q('tc'))[oldcol].find(f.q('p'))))[0]['end']
                for root in (original,x.original._element):
                    for table in root.iter(f.q('tbl')):
                        slots=[ci for ci,cell in enumerate(table.findall(f.q('tr'))[0].findall(f.q('tc'))) if any(d['end']==shared for d in f.periods(f.paragraph_text(cell.find(f.q('p')))))]
                        self.assertEqual(len(slots),1)
                        source_col=slots[0]
                        grid=table.find(f.q('tblGrid'))
                        if grid is not None:grid.append(copy.deepcopy(list(grid)[source_col]))
                        for row in table.findall(f.q('tr')):
                            cell=resolve_revisions(copy.deepcopy(row.findall(f.q('tc'))[source_col]),True,AUTHOR);row.append(cell)
                            for n in cell.iter(f.q('t'),f.q('delText')):
                                if n.text:n.text=n.text.replace(OPAQUE,OPAQUE+'乙')
                if mode=='duplicate_model_header':
                    for table in x.original.tables:
                        for row in table.rows:
                            p=row.cells[-1].paragraphs[0]._p;text=f.paragraph_text(resolve_revisions(copy.deepcopy(p),True,AUTHOR))
                            if OPAQUE+'乙' in text:replace_text(p,f.paragraph_text(p),text.replace(OPAQUE+'乙',OPAQUE),Patcher(x.original._element,True,AUTHOR),AUTHOR)
                plan=replan(x,context,original);before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,context)
                if mode=='distinct':
                    rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value);self.assertEqual(f.decimal(rows[0][-1]['text']),value);self.assertNotEqual(f.summary(report)['status'],'passed')
                else:self.assertEqual(before,serialized(x.original._element))
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_pending_producer_cannot_forge_history_or_registration(self):
        for mode in ('value','label','author','source','immutable_original','empty','duplicate','wrong_row'):
            with self.subTest(mode=mode):
                x,plan,context,original,name,_,value,col,oldcol=fixture();before=serialized(x.original._element);prepare=surviving.prepare;attempted=[]
                reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original)
                available=any((r.get('raw_original_row') or {}).get('column_claim') is not None for r in reader.retention_records if r.get('label_claim')==entity_literal(name))
                def tamper(left,right,reviewer,author):
                    result=prepare(left,right,reviewer,author)
                    if not result:return result
                    attempted.append(True)
                    if mode in ('empty','duplicate','wrong_row'):
                        return [] if mode=='empty' else result+[dict(result[0])] if mode=='duplicate' else [{**r,'row':r['row']+1} for r in result]
                    rows=[r for table in right.iter(f.q('tbl')) for r in table.findall(f.q('tr')) if r.find(f.q('trPr')+'/'+f.q('ins')) is not None];self.assertEqual(len(rows),1);row=rows[0]
                    if mode=='author':row.find(f.q('trPr')+'/'+f.q('ins')).set(f.q('author'),'Other synthetic author')
                    elif mode=='source':
                        r=next(r for r in reviewer.retention_records if r.get('label_claim')==entity_literal(name) and r.get('value') is not None);reviewer.preservation_source_records.append({**r,'value':r['value']*7})
                    elif mode=='immutable_original':
                        r=next(r for r in reviewer.retention_original.iter(f.q('tr')) if f.paragraph_text(r.findall(f.q('tc'))[col].find(f.q('p')))==name);next(r.findall(f.q('tc'))[oldcol].iter(f.q('t'))).text='合成原稿篡改'
                    else:
                        cell=row.findall(f.q('tc'))[oldcol if mode=='value' else col];nodes=list(cell.iter(f.q('t')))
                        for n in nodes:n.text=''
                        nodes[0].text=str(value*7) if mode=='value' else '合成另一声明'
                    return result
                with patch.object(surviving,'prepare',tamper):f.repair_document(x.original._element,plan,AUTHOR,context)
                self.assertEqual(before,serialized(x.original._element))
                if available:self.assertTrue(attempted,'An active pending producer must reach the tamper counterexample')


if __name__=='__main__':unittest.main()
