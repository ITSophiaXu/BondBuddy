"""Tests first: complete note evidence behind merged source HEADERS.

Failure class: applicability and parsed source identities are complete, but
raw header merges alone discard the entire source note. No client literals.
"""
import copy,re,unittest
from unittest.mock import patch
from contextlib import nullcontext
from bondbuddy_file_authoring.financial.fact_identity import make_identity
from decimal import Decimal
from collections import Counter
from docx.table import Table
from .fixtures import TRANSFORMS
from .test_disclosures import disclosure_document
from .test_period_binding import document_plan
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.financial.fact_identity import complete
from bondbuddy_file_authoring.check import signature,resolve_revisions

AUTHOR='Synthetic merged note headers'


def fixture(case='update',transform='identity',name='投资收益',negative=None):
    x,expected,caption=disclosure_document(case,transform,name,states=True)
    expected=[list(row) for row in expected]
    notes=[(x.source,t) for t in x.source.tables[1:]]
    if case=='correct':notes.extend((x.original,t) for t in x.original.tables[1:])
    if transform=='members':
        value=(Decimal(expected[0][1])/7).quantize(Decimal('.01'));expected[0][1]=str(Decimal(expected[0][1])-value);expected.insert(1,['额外合成类别',str(value)])
        for doc,t in notes:
            t.rows[2].cells[1].text=str(Decimal(t.rows[2].cells[1].text)-value);row=t.add_row();row.cells[0].text='额外合成类别';row.cells[1].text=str(value);t.rows[2]._tr.addnext(row._tr)
    if transform=='alias':
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace('完整构成明细','完整组成明细')
    for doc,t in notes:
        if doc is x.source:
            t.cell(0,0).merge(t.cell(1,0)).text='项目'
        if transform=='rows':
            rows=t._tbl.findall(f.q('tr'))[2:-1]
            for row in rows:t._tbl.remove(row)
            for row in reversed(rows):t._tbl.insert(t._tbl.index(t._tbl.findall(f.q('tr'))[-1]),row)
        if transform=='ordinal':
            for i,row in enumerate(t.rows[2:-1],1):row.cells[0].text=f'{i}. '+row.cells[0].text
        if transform=='columns' and doc is x.original:
            for row in t._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
        if transform=='precision':
            for row in t.rows[2:]:
                for c in row.cells:
                    if f.decimal(c.text) is not None:c.text=f'{Decimal(c.text):.4f}'
    if transform=='columns':
        # Reorder the local simple template. Merged-source column movement
        # has incomplete legacy identities and remains a separate veto case.
        for row in x.original.tables[0]._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
    if transform=='tables' and x.source.tables[1:]:
        t=x.source.tables[-1]._tbl;cap=t.getprevious();body=x.source._element.body;body.remove(cap);body.remove(t);body.insert(2,cap);body.insert(3,t)
    if transform=='sections':
        for doc in (x.original,x.source):
            h=doc.add_paragraph('第四节 独立合成说明')._p;doc.paragraphs[1]._p.addprevious(h)
    if transform in ('continued','omitted_header'):
        # The existing logical-source parser must retain this explicit bounded
        # continuation; no new proximity-based continuation rule is requested.
        for doc,t in list(notes):
            if doc is not x.source:continue
            clone=copy.deepcopy(t._tbl);continued=Table(clone,doc._body)
            while len(continued.rows)>2:continued._tbl.remove(continued.rows[2]._tr)
            move=t._tbl.findall(f.q('tr'))[3:]
            for row in move:t._tbl.remove(row);continued._tbl.append(row)
            if transform=='omitted_header':
                for row in list(continued._tbl.findall(f.q('tr')))[:2]:continued._tbl.remove(row)
            cap=doc.add_paragraph(caption+'（续）')._p;t._tbl.addnext(cap);cap.addnext(clone)
    if transform=='width':
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    if negative and len(x.source.tables)>1:
        t=x.source.tables[-1]
        if negative=='source_columns':
            for row in t._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
        elif negative=='body_merge':t.cell(2,0).merge(t.cell(2,1))
        elif negative=='unknown_column':
            t.add_column(900000)
            for i,row in enumerate(t.rows):row.cells[-1].text='未解释分类' if i<2 else '独立合成文字'
        elif negative=='missing_period':
            for node in t._tbl.iter(f.q('t')):
                if node.text:node.text=re.sub(r'\d{4}年[^。；;\n]*','无期间',node.text)
        elif negative=='scope':
            for node in x.source._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace('发行人合并'+name,'发行人母公司'+name)
    return x,expected



def extra_observation(transform='identity',mode=None):
    x,expected=fixture(transform=transform,name='其他应收款');end=x.data['target']['details']['target_reporting_periods'][0]['end'];table=x.source.tables[-1]
    if mode!='missing_year':
        declaration=x.source.add_paragraph('报告期间：'+end)._p;x.source.paragraphs[0]._p.addnext(declaration)
    from .test_period_binding import point
    other=str(int(end[:4])-2)+end[4:]
    table.add_column(900000);table.rows[0].cells[-1].text='期间不明' if mode=='missing_year' else '年初-合并' if mode=='untyped_opening' else point(other);table.rows[1].cells[-1].text='未经解释计量' if mode=='unknown_measure' else '账面价值'
    for row in table.rows[2:]:
        raw=row.cells[1].text;value=f.decimal(raw);row.cells[-1].text=str(value*3) if value is not None else raw
    if mode=='unknown_value':table.rows[2].cells[-1].text='未解释字符串'
    return x,expected

def assert_expected(test,table,expected):
    # Generator values are the independent answers. Never read plan.expected.
    actual=[]
    for row in f.table_layout(table._tbl)[1:]:
        if len(row)<2:continue
        value=row[-1]['text'];amount=f.decimal(value)
        actual.append(('number',amount) if amount is not None else ('empty','' if not value.strip() else 'dash' if re.fullmatch(r'[-—–－]+',value.strip()) else '<unparsed>'))
    wanted=[('number',Decimal(v)) if v not in ('','—') else ('empty','' if v=='' else 'dash') for _,v in expected]
    test.assertCountEqual(actual,wanted)


class MergedNoteHeaderTests(unittest.TestCase):
    def test_four_outcomes_all_pr0_transformations_preserve_raw_requirements(self):
        for transform in TRANSFORMS:
            for name in ('投资收益','管理费用','其他应收款'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,name=name,case=case):
                        x,expected=fixture(case,transform,name);before=copy.deepcopy(x.original._element);plan=document_plan(x);ids=[z['id'] for z in plan['positions']];count=len(x.original.tables)
                        if case=='update':
                            source=[z for z in plan.get('source_value_states',[]) if z.get('identity',{}).get('role')=='note' and z['identity'].get('account')==name]
                            self.assertEqual(len(source),len(expected));self.assertTrue(all(complete(z['identity']) for z in source))
                            self.assertEqual(len(plan.get('disclosures',[])),1);self.assertTrue(plan['disclosures'][0]['safe'])
                        report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                        if case=='update':
                            self.assertEqual(len(x.original.tables),count+1);assert_expected(self,x.original.tables[-1],expected)
                            self.assertTrue(all(z['verdict']=='correct' for z in report['positions'] if z.get('disclosure') or z.get('disclosure_requirement')))
                        else:self.assertEqual(serialized(before),serialized(x.original._element))
                        self.assertEqual(ids,[z['id'] for z in report['positions']]);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before))
                        first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(first,serialized(x.original._element))

    def test_merged_headers_do_not_authorize_unproved_body_or_metadata(self):
        for mode in ('body_merge','unknown_column','missing_period','scope','source_columns'):
            with self.subTest(mode=mode):
                x,_=fixture(negative=mode);before=serialized(x.original._element);plan=document_plan(x)
                self.assertFalse(any(z['safe'] for z in plan.get('disclosures',[])))
                f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element))

    def test_original_complex_template_is_still_pending(self):
        x,_=fixture();x.original.tables[0].cell(0,0).merge(x.original.tables[0].cell(0,1));before=serialized(x.original._element);plan=document_plan(x)
        self.assertFalse(any(z['safe'] for z in plan.get('disclosures',[])));f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element))


    def test_horizontal_measure_headers_keep_each_measure_and_member(self):
        from .test_source_structure import note
        from .test_period_binding import point
        x,_,raw=note();end=x.data['target']['details']['target_reporting_periods'][0]['end'];u='万元'
        for child in list(x.original._element.body):
            if child.tag!=f.q('sectPr'):x.original._element.body.remove(child)
        x.original.add_paragraph(x.data['target']['issuer_name']);x.original.add_paragraph('第五节 财务信息')
        x.original.add_paragraph('发行人合并主要财务指标 单位：'+u);template=x.original.add_table(rows=2,cols=4)
        labels=('账面余额','坏账准备','账面价值')
        for c,v in zip(template.rows[0].cells,('项目',*(point(end)+' '+label for label in labels))):c.text=v
        for c,v in zip(template.rows[1].cells,('合成格式参照项','1','2','3')):c.text=v
        x.original.add_paragraph(f'截至{point(end)}，发行人其他应收款构成明细分析：其他应收款为{raw[2][2]}万元。')
        plan=document_plan(x);states=[z for z in plan['source_value_states'] if z.get('identity',{}).get('role')=='note'];self.assertEqual(len(states),9);self.assertTrue(all(complete(z['identity']) for z in states));self.assertTrue(any(z['kind']=='prose' and z['account']=='其他应收款' for z in plan['positions']))
        self.assertEqual(len(plan.get('disclosures',[])),1);self.assertTrue(plan['disclosures'][0]['safe'])
        before=copy.deepcopy(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(len(x.original.tables),2)
        table=x.original.tables[-1];visible=f.table_layout(table._tbl);headers=[c['text'] for c in visible[0]];members=('性质甲','性质乙','合计')
        expected={(member,label):Decimal(raw[ri][ci]) for ri,member in enumerate(members) for ci,label in enumerate(labels)}
        for row in visible[1:]:
            for hi,cell in enumerate(row[1:],1):
                label=next((v for v in labels if headers[hi].endswith(v.replace('坏账准备','减值准备'))),None);self.assertIsNotNone(label);self.assertEqual(f.decimal(cell['text']),expected[(row[0]['text'],label)])
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before))
        first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(first,serialized(x.original._element))

    def test_poisoned_merged_header_blueprint_is_independently_rolled_back(self):
        x,expected=fixture();plan=document_plan(x);self.assertEqual(len(plan.get('disclosures',[])),1);self.assertTrue(plan['disclosures'][0]['safe'])
        plan['disclosures'][0]['rows'][1][1]=str(Decimal(expected[0][1])*2);before=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element));self.assertTrue(any(g['status']=='rolled_back' for g in report['groups']))


    def test_known_other_observation_columns_are_structure_only(self):
        for transform in ('identity','rename','unit','quarter','half','annual'):
            with self.subTest(transform=transform):
                x,expected=extra_observation(transform);plan=document_plan(x);states=[z for z in plan['source_value_states'] if z.get('identity',{}).get('role')=='note']
                self.assertEqual(len(states),len(expected)*2);self.assertTrue(all(complete(z['identity']) for z in states));self.assertTrue(any(z['identity']['end'] not in {v['end'] for v in x.data['target']['details']['target_reporting_periods']} for z in states))
                self.assertEqual(len(plan.get('disclosures',[])),1);self.assertTrue(plan['disclosures'][0]['safe']);self.assertEqual(len(plan['disclosures'][0]['rows'][0]),2)
                before=copy.deepcopy(x.original._element);count=len(x.original.tables);report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(len(x.original.tables),count+1);assert_expected(self,x.original.tables[-1],expected)
                self.assertFalse(any('年初' in c['text'] for c in f.table_layout(x.original.tables[-1]._tbl)[0]));self.assertTrue(all(not z.get('identity',{}).get('limits') for z in plan['positions'] if z.get('disclosure')))
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before));first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(first,serialized(x.original._element))

    def test_unknown_extra_observations_do_not_disappear_in_projection(self):
        for mode in ('missing_year','unknown_measure','unknown_value','untyped_opening'):
            with self.subTest(mode=mode):
                x,_=extra_observation(mode=mode);before=serialized(x.original._element)
                def legacy_untyped_producer(*args,**kwargs):
                    ident=make_identity(*args,**kwargs)
                    ident['limits']=tuple(v for v in ident['limits'] if v!='opening_observation')
                    return ident
                # C35 fixes the real producer. Preserve the original C34 veto
                # against legacy/fault-injected input that still omits basis.
                guard=patch('bondbuddy_file_authoring.financial.parsing.make_identity',side_effect=legacy_untyped_producer) if mode=='untyped_opening' else nullcontext()
                with guard:plan=document_plan(x)
                if mode=='untyped_opening':
                    states=[z for z in plan['source_value_states'] if z.get('identity',{}).get('role')=='note'];self.assertTrue(all(complete(z['identity']) for z in states));self.assertFalse(any(z['identity']['limits'] for z in states))
                self.assertFalse(any(z['safe'] for z in plan.get('disclosures',[])));f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x));self.assertEqual(before,serialized(x.original._element))
