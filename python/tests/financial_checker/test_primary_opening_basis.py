"""Tests first, C35: primary source parsing must retain opening observation.

Origin: complete source note cells have the same effective date as independent
raw records, but primary identities omit their opening qualifier. This merges
opening and closing facts and vetoes independently supported closing updates.
Only PR0 synthetic documents and generator Decimal values are used as answers.
"""
import copy,re,unittest
from io import BytesIO
from decimal import Decimal
from docx import Document
from docx.table import Table
from .fixtures import TRANSFORMS
from .raw_sources import originals
from .test_source_structure import note
from .test_calendar_opening_point import prepared
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial.fact_identity import complete
from bondbuddy_file_authoring.direct_financial_review import scan
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions

AUTHOR='Synthetic primary observation'
BASIS='opening_observation'


def clone(doc):
    out=BytesIO();doc.save(out);return Document(BytesIO(out.getvalue()))


def fresh(x,docs):
    layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)}]
    layouts.extend({'file':f'synthetic-{i}.docx','financial':True,'blocks':f.layout_document(doc._element.body)} for i,doc in enumerate(docs))
    return f.build_plan(x.data,layouts)


def mixed_notes(case='update',transform='identity',form='年初'):
    x,_,raw=note('correct',transform);current=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(current[:4]);end=str(year-1)+'-12-31'
    expected=[list(row) for row in raw]
    for doc in (x.original,x.source):
        doc.tables[0].cell(0,1).text=end
        if transform=='members':
            table=doc.tables[0];values=[str((Decimal(v)/5).quantize(Decimal('.01'))) for v in expected[0]];row=table.add_row();row.cells[0].text='新增合成性质'
            for cell,value in zip(row.cells[1:],values):cell.text=value
            table.rows[-2]._tr.addprevious(row._tr)
            for ci,value in enumerate(values,1):table.rows[-1].cells[ci].text=str(Decimal(table.rows[-1].cells[ci].text)+Decimal(value))
    if transform=='members':
        values=[str((Decimal(v)/5).quantize(Decimal('.01'))) for v in expected[0]];expected[-1]=[str(Decimal(v)+Decimal(a)) for v,a in zip(expected[-1],values)];expected.insert(-1,values)
    x.data['target']['details']['target_reporting_periods']=[{'end':end}];x.data['source_reporting_periods']=[{'end':end}]
    x._opening_target=x.original.tables[0]
    closing=clone(x.source);opening=x.source
    opening.paragraphs[0]._p.addnext(opening.add_paragraph('报告期间：'+str(year)+'年1—'+str(int(current[5:7]))+'月')._p)
    opening.tables[0].cell(0,1).text=form
    for row in opening.tables[0].rows[2:]:
        for cell in row.cells[1:]:cell.text=str(Decimal(cell.text)*3)
    if case!='correct':
        for row in x.original.tables[0].rows[2:]:
            for cell in row.cells[1:]:cell.text=str(Decimal(cell.text)/2)
    docs=[closing,opening]
    if case=='missing':docs=[opening]
    elif case=='ambiguous':
        other=clone(closing)
        for row in other.tables[0].rows[2:]:
            for cell in row.cells[1:]:cell.text=str(Decimal(cell.text)*2)
        docs.append(other)
    for doc in [x.original,*docs]:
        table=doc.tables[0]
        if transform=='rows':
            a,b=table._tbl.findall(f.q('tr'))[2:4];a.addprevious(b)
        if transform=='columns':
            for row in table._tbl.findall(f.q('tr'))[1:]:
                cells=row.findall(f.q('tc'));cells[1].addprevious(cells[3])
        if transform=='ordinal':
            for i,row in enumerate(table.rows[2:-1],1):row.cells[0].text=f'{i}. '+row.cells[0].text
        if transform=='precision':
            for row in table.rows[2:]:
                for cell in row.cells[1:]:cell.text=f'{Decimal(cell.text):.4f}'
        if transform in ('continued','omitted_header') and doc is not x.original:
            other=Table(copy.deepcopy(table._tbl),doc._body)
            for row in list(other._tbl.findall(f.q('tr')))[2:]:other._tbl.remove(row)
            for row in list(table._tbl.findall(f.q('tr')))[3:]:table._tbl.remove(row);other._tbl.append(row)
            if transform=='omitted_header':
                for row in list(other._tbl.findall(f.q('tr')))[:2]:other._tbl.remove(row)
            cap=doc.add_paragraph(doc.paragraphs[-1].text+'（续）')._p;table._tbl.addnext(cap);cap.addnext(other._tbl)
        if transform=='tables':
            cap=doc.add_paragraph('发行人合并独立格式参照 单位：万元');extra=doc.add_table(rows=2,cols=2)
            for row,values in zip(extra.rows,[['项目',end],['合成格式参照','0']]):
                for cell,value in zip(row.cells,values):cell.text=value
            table._tbl.getprevious().addprevious(cap._p);cap._p.addnext(extra._tbl)
        if transform=='sections':doc.paragraphs[1]._p.addprevious(doc.add_paragraph('第四节 合成独立说明')._p)
        if transform in ('width','alias'):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９')) if transform=='width' else node.text.replace('坏账准备','减值准备')
    if transform=='rows':expected[0],expected[1]=expected[1],expected[0]
    if transform=='columns':expected=[[row[2],row[0],row[1]] for row in expected]
    return x,docs,expected


class PrimaryOpeningBasisTests(unittest.TestCase):
    def test_fresh_primary_plan_four_outcomes_all_real_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,docs,expected=mixed_notes(case,transform);plan=fresh(x,docs);before=copy.deepcopy(x.original._element);ids=[r['id'] for r in plan['positions']]
                    openings=[r for r in plan['source_value_states'] if r['source']=='synthetic-'+str(0 if case=='missing' else 1)+'.docx' and r['identity']['account']=='其他应收款']
                    self.assertTrue(openings);self.assertTrue(all(BASIS in r['identity']['limits'] for r in openings));self.assertTrue(all(complete(r['identity']) for r in openings));self.assertTrue(all(r.get('observation_status')=='distinct_opening_observation' for r in openings))
                    self.assertTrue(all(BASIS not in r.get('identity',{}).get('limits',()) for r in plan['positions']))
                    f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],*docs))
                    actual=[[f.decimal(c['text']) for c in row[1:]] for row in f.table_layout(x._opening_target._tbl)[2:]]
                    if case in ('update','correct'):self.assertEqual(actual,[[Decimal(v) for v in row] for row in expected])
                    else:self.assertEqual(serialized(before),serialized(x.original._element))
                    self.assertEqual(ids,[r['id'] for r in plan['positions']]);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before))
                    first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],*docs));self.assertEqual(first,serialized(x.original._element))

    def test_only_original_source_coverage_binds_opening_basis(self):
        for form,mode in [('年初余额',None),('期初余额',None),('年初余额','missing'),('期初余额','period'),('年初余额','conflict'),('年初余额','event'),('年初余额','noncalendar')]:
            with self.subTest(form=form,mode=mode):
                x,col,amount,before,_=prepared(form=form,mode=mode)
                if form=='期初余额' and mode is None:
                    for p in x.source.paragraphs:
                        if p.text.startswith('报告期间'):
                            end=x.data['target']['details']['target_reporting_periods'][0]['end'];p.text='报告期间：'+str(int(end[:4])+1)+'年1—9月'
                plan=fresh(x,[x.source]);facts=plan['source_value_states'];raw=[r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell' and r['row']==1 and r['cell']==col]
                self.assertTrue(raw)
                if mode is None:
                    self.assertTrue(facts);self.assertTrue(all(BASIS in r['identity']['limits'] for r in facts));self.assertTrue(all(r['key'] and BASIS in r['key'][8] for r in raw))
                else:self.assertFalse(any(complete(r['identity']) for r in facts))
                self.assertFalse(any(p.get('expected') is not None for p in plan['positions'] if p['kind']=='cell'))

    def test_explicit_prior_closing_is_not_relabelled_as_an_opening(self):
        for form in ('上年年末余额','上年年末账面余额'):
            x,col,amount,before,_=prepared(form=form);plan=fresh(x,[x.source]);facts=plan['source_value_states'];self.assertTrue(facts)
            self.assertTrue(all(BASIS not in r['identity']['limits'] for r in facts));self.assertEqual(any(p.get('expected') is not None for p in plan['positions'] if p['kind']=='cell'),form!='上年年末账面余额')

    def test_changed_observation_in_a_continuation_does_not_inherit_closing(self):
        x,docs,_=mixed_notes();doc=docs[0];table=doc.tables[0];end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4])+1
        doc.paragraphs[0]._p.addnext(doc.add_paragraph('报告期间：'+str(year)+'年1—9月')._p)
        cap=doc.add_paragraph(doc.paragraphs[-1].text+'（续）');extra=Table(copy.deepcopy(table._tbl),doc._body);cap._p.addnext(extra._tbl);extra.cell(0,1).text='年初余额'
        plan=fresh(x,[doc]);self.assertTrue(any('continuation_evidence_insufficient' in reason for reason in plan['unresolved']))
        opening=[r for r in plan['source_value_states'] if BASIS in r.get('identity',{}).get('limits',())];self.assertTrue(opening)

    def test_repeated_header_observation_change_is_not_silently_discarded(self):
        x,docs,_=mixed_notes();doc=docs[0];table=doc.tables[0];end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4])+1
        doc.paragraphs[0]._p.addnext(doc.add_paragraph('报告期间：'+str(year)+'年1—9月')._p)
        headers=[copy.deepcopy(row) for row in table._tbl.findall(f.q('tr'))[:2]]
        cell=headers[0].findall(f.q('tc'))[1];cell.find('.//'+f.q('t')).text='年初'
        data=table._tbl.findall(f.q('tr'))[3]
        for row in headers:table._tbl.insert(table._tbl.index(data),row)
        plan=fresh(x,[doc]);self.assertTrue(any('sections_unresolved' in reason for reason in plan['unresolved']));self.assertFalse(any(p.get('expected') is not None for p in plan['positions'] if p['kind']=='cell'))

    def test_real_xlsx_primary_path_keeps_opening_distinct_from_closing(self):
        import json,tempfile
        from pathlib import Path
        from openpyxl import Workbook
        from bondbuddy_file_authoring.direct_batch import _records
        for case in ('update','correct','missing','ambiguous'):
            with self.subTest(case=case):
                x,docs,expected=mixed_notes(case);books=[]
                with tempfile.TemporaryDirectory() as td:
                    root=Path(td);data=copy.deepcopy(x.data);data['materials']=[];x.original.save(root/'original.docx');data['materials'].append({'path':'original.docx','role':'baseline'})
                    for i,doc in enumerate(docs):
                        book=Workbook();sheet=book.active;sheet.title='合并其他应收款按性质明细'
                        for paragraph in doc.paragraphs:sheet.append([paragraph.text])
                        # Materialize the merged period parent for each monetary
                        # column, retaining literal complete spreadsheet axes.
                        for row in doc.tables[0].rows:sheet.append([cell.text for cell in row.cells])
                        name=f'synthetic-{i}.xlsx';book.save(root/name);books.append(book);data['materials'].append({'path':name,'role':'notes'})
                    (root/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
                    plan=f.build_plan(data,[r['financial_layout'] for r in _records(root) if r.get('financial_layout')]);openings=[r for r in plan['source_value_states'] if r['source']==f'synthetic-{0 if case=="missing" else 1}.xlsx']
                    self.assertTrue(openings);self.assertTrue(all(BASIS in r['identity']['limits'] for r in openings));self.assertTrue(all(complete(r['identity']) for r in openings));self.assertTrue(all(r.get('observation_status')=='distinct_opening_observation' for r in openings))
                    before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],*books))
                    if case in ('update','correct'):self.assertEqual([[f.decimal(c['text']) for c in row[1:]] for row in f.table_layout(x._opening_target._tbl)[2:]],[[Decimal(v) for v in row] for row in expected])
                    else:self.assertEqual(before,serialized(x.original._element))

    def test_opening_point_cannot_invent_a_flow_interval_or_cross_scope(self):
        for mode in ('flow','scope','adjusted'):
            with self.subTest(mode=mode):
                x,docs,_=mixed_notes();doc=docs[0]
                if mode=='scope':
                    for p in doc.paragraphs:p.text=p.text.replace('发行人合并','发行人母公司')
                elif mode=='adjusted':doc.tables[0].cell(0,1).text='年初（调整后）'
                else:
                    end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4])+1
                    doc.paragraphs[0]._p.addnext(doc.add_paragraph('报告期间：'+str(year)+'年1—9月')._p)
                    doc.paragraphs[-1].text='发行人合并营业收入按性质明细 单位：万元';doc.tables[0].cell(0,1).text='年初'
                    for cell in doc.tables[0].rows[1].cells[1:]:cell.text='本期发生额'
                plan=fresh(x,[doc]);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],doc));self.assertEqual(before,serialized(x.original._element))
                if mode=='flow':self.assertFalse(any(complete(r['identity']) for r in plan['source_value_states']))

    def test_unbound_opening_source_cells_stay_in_the_raw_ledger(self):
        for form,mode in [('年初余额','missing'),('期初余额','period'),('年初余额','conflict'),('年初余额','event'),('年初余额','noncalendar')]:
            with self.subTest(form=form,mode=mode):
                x,col,amount,before,_=prepared(form=form,mode=mode);plan=fresh(x,[x.source]);states=plan['source_value_states']
                self.assertEqual(len(states),1)
                self.assertFalse(complete(states[0]['identity']));self.assertEqual(states[0]['identity']['end'],'unknown')
                self.assertIn(BASIS,states[0]['identity']['limits']);self.assertEqual(states[0]['observation_status'],'source_opening_period_unconfirmed')
                self.assertFalse(any(p.get('expected') is not None for p in plan['positions'] if p['kind']=='cell'))

    def test_unbound_continuation_does_not_consume_or_drop_observation_cells(self):
        x,docs,_=mixed_notes();doc=docs[0];table=doc.tables[0];extra=Table(copy.deepcopy(table._tbl),doc._body);extra.cell(0,1).text='期初'
        cap=doc.add_paragraph(doc.paragraphs[-1].text+'（续）');cap._p.addnext(extra._tbl)
        plan=fresh(x,[doc]);self.assertEqual(len(plan['source_value_states']),18)
        unknown=[r for r in plan['source_value_states'] if r['identity']['end']=='unknown'];self.assertEqual(len(unknown),9)
        self.assertTrue(all(BASIS in r['identity']['limits'] for r in unknown));self.assertTrue(all(r['observation_status']=='source_opening_period_unconfirmed' for r in unknown))

    def test_unqualified_new_statement_rows_use_closing_and_retain_missing_requirements(self):
        from .fixtures import generate
        for case in ('update','correct','missing','ambiguous'):
            with self.subTest(case=case):
                x=generate(case='correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);wanted=str(year-1)+'-12-31';amount=None
                for doc in (x.original,x.source):
                    table=doc.tables[0];table.cell(0,1).text=wanted
                    for row in table.rows[1:]:
                        if row.cells[0].text=='货币资金':amount=Decimal(row.cells[1].text)
                    seen=False
                    for node in list(doc._element.body):
                        if node is table._tbl:seen=True;continue
                        if seen and node.tag!=f.q('sectPr'):doc._element.body.remove(node)
                x.data['target']['details']['target_reporting_periods']=[{'end':wanted}];x.data['source_reporting_periods']=[{'end':wanted}]
                closing=clone(x.source);opening=x.source;opening.paragraphs[0]._p.addnext(opening.add_paragraph('报告期间：'+str(year)+'年1—9月')._p);opening.tables[0].cell(0,1).text='年初余额'
                for row in opening.tables[0].rows[1:]:
                    if row.cells[0].text=='货币资金':row.cells[1].text=str(amount*3)
                if case!='correct':
                    for row in list(x.original.tables[0].rows)[1:]:
                        if row.cells[0].text=='货币资金':x.original.tables[0]._tbl.remove(row._tr)
                docs=[closing,opening]
                if case=='missing':docs=[opening]
                elif case=='ambiguous':
                    other=clone(closing)
                    for row in other.tables[0].rows[1:]:
                        if row.cells[0].text=='货币资金':row.cells[1].text=str(amount*2)
                    docs.append(other)
                before=serialized(x.original._element);plan=fresh(x,docs);new=[p for p in plan['positions'] if p['kind']=='cell' and p['account']=='货币资金' and p.get('old') is None]
                if case=='update':self.assertTrue(new);self.assertEqual({f.decimal(p['expected']) for p in new},{amount*10000})
                else:self.assertFalse(any(p.get('expected') is not None for p in new))
                f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],*docs))
                if case=='update':self.assertTrue(any(row[0]['text']=='货币资金' and f.decimal(row[1]['text'])==amount for row in f.table_layout(x.original.tables[0]._tbl)[1:]))
                else:self.assertEqual(before,serialized(x.original._element))
