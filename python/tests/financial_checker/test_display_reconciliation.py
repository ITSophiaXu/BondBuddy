"""Tests first, C36: don't disturb an original, source-backed rounded sum.

Origin: a real normal output gained one damaged retain position. The raw
source and existing disclosure use two valid rounding presentations: rounded
components versus a balancing residual after totals are displayed. Generator
Decimal parameters are the oracle. No client values or checker expected used.
"""
import copy,json,re,tempfile,unittest
from decimal import Decimal,ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from docx import Document
from docx.table import Table
from openpyxl import Workbook
from .fixtures import generate,TRANSFORMS,SCALES
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch
from bondbuddy_file_authoring.check import signature,resolve_revisions
from bondbuddy_file_authoring.word_patch import serialized

AUTHOR='Synthetic display reconciliation'
NAMES=('净利润','归属于母公司所有者的净利润','少数股东损益')


def make(case='tail',transform='identity',source_format='docx',target_unit=None):
    x=generate(transform=transform,case='correct');issuer=x.data['target']['issuer_name'];end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);month=int(end[5:7]);start=str(year)+'-01-01'
    precision=4 if transform=='precision' else 2;target_unit=target_unit or ('亿元' if transform=='unit' else '万元');scale=SCALES[target_unit];quantum=scale*Decimal(1).scaleb(-precision)
    stem=int(abs(Decimal(str(x.workbook.active.cell(4,3).value)))*100)
    raw=[(stem+20)*quantum+Decimal('.23')*quantum,(stem//2+5)*quantum-Decimal('.43')*quantum];raw.append(raw[0]-raw[1]);rounded=lambda value:(value/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP)*quantum
    point=[rounded(v) for v in raw];shown=[point[0],point[1],point[0]-point[1]]
    if case=='correct':shown=list(point)
    if case=='update':shown[-1]=point[-1]+3*quantum
    before=list(shown);expected=list(point) if case=='update' else list(shown)
    x.original=Document();x.source=Document();x.workbook=Workbook();x.workbook.active.title='合并利润表';period=f'{year}年度' if month==12 else f'{year}年1—{month}月'
    for doc,unit,values in ((x.original,target_unit,shown),(x.source,'元',raw)):
        doc.add_paragraph(issuer);doc.add_paragraph('第五节 财务信息','Heading 1');doc.add_paragraph('报告期间：'+period);doc.add_paragraph('发行人合并利润表 单位：'+unit)
        table=doc.add_table(rows=0,cols=2)
        for label,value in [('项目',period),*[(name,format(v/(scale if doc is x.original else 1),f'.{precision if doc is x.original else 4}f')) for name,v in zip(NAMES,values)]]:
            for cell,text in zip(table.add_row().cells,(label,value)):cell.text=text
    original=x.original.tables[0];source=x.source.tables[0]
    if case=='missing':source._tbl.remove(source.rows[3]._tr)
    elif case=='ambiguous':
        clone=Table(copy.deepcopy(source._tbl),x.source._body);clone.cell(3,1).text=format(raw[-1]+7*quantum,'.4f');cap=x.source.add_paragraph(x.source.paragraphs[-1].text);cap._p.addnext(clone._tbl)
    col=1
    for doc in (x.original,x.source):
        if transform=='members':
            table=doc.tables[0];row=table.add_row();row.cells[0].text=issuer+'虚构子公司';row.cells[1].text='0'
        if transform=='rows':
            for table in doc.tables:
                rows=table._tbl.findall(f.q('tr'))[1:];rows[-1].addnext(rows[0])
        if transform=='columns':
            for table in doc.tables:
                for row in table._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
            col=0
        if transform=='ordinal':
            for table in doc.tables:
                for i,row in enumerate(table.rows[1:],1):row.cells[0].text=f'{i}. '+row.cells[0].text
        if transform=='alias':
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace(NAMES[1],'归母净利润')
        if transform=='width':
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
        if transform=='sections':doc.paragraphs[1]._p.addprevious(doc.add_paragraph('第四节 合成独立事项')._p)
        if transform=='tables':
            cap=doc.add_paragraph('发行人合并独立格式参照 单位：元');extra=doc.add_table(rows=2,cols=2)
            for row,vals in zip(extra.rows,[['项目',period],['合成格式参照项','0']]):
                for cell,text in zip(row.cells,vals):cell.text=text
            original_caption=doc.tables[0]._tbl.getprevious();original_caption.addprevious(cap._p);cap._p.addnext(extra._tbl)
    if transform in ('continued','omitted_header'):
        # Split only the original source; the target's complete relation remains
        # physically bounded. This is explicit continuation, never proximity.
        for table in list(x.source.tables):
            other=Table(copy.deepcopy(table._tbl),x.source._body)
            for row in list(other._tbl.findall(f.q('tr')))[1:]:other._tbl.remove(row)
            for row in list(table._tbl.findall(f.q('tr')))[2:]:table._tbl.remove(row);other._tbl.append(row)
            if transform=='omitted_header':other._tbl.remove(other.rows[0]._tr)
            cap=x.source.add_paragraph('发行人合并利润表（续） 单位：元');table._tbl.addnext(cap._p);cap._p.addnext(other._tbl)
    if source_format=='xlsx':
        # Use the real spreadsheet parser. Repeated/split tables are independently
        # represented as separate sheets with their original report declarations.
        book=Workbook();book.remove(book.active)
        for i,table in enumerate(x.source.tables):
            ws=book.create_sheet('合并利润表'+str(i));ws.append([issuer]);ws.append(['单位：元']);ws.append(['报告期间：'+period])
            for row in table.rows:ws.append([cell.text for cell in row.cells])
        x.workbook=book
    x.data['source_reporting_periods']=[{'start':start,'end':end}];x.data['target']['details']['target_reporting_periods']=[{'start':start,'end':end}]
    return x,original,col,expected,raw,target_unit,source_format


def prepared(case='tail',transform='identity',source_format='docx',target_unit=None):
    x,table,col,expected,raw,unit,source_format=make(case,transform,source_format,target_unit)
    sources=originals(x.data['target']['issuer_name'],x.workbook if source_format=='xlsx' else x.source);stream=BytesIO();x.original.save(stream);context={**sources,'baseline':{'name':'original.docx','content':stream.getvalue()},'baseline_periods':x.data['source_reporting_periods']}
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);x.original.save(root/'original.docx');material=sources['materials'][0];name='source.xlsx' if source_format=='xlsx' else 'source.docx';(root/name).write_bytes(material['content']);data={**x.data,'materials':[{'path':'original.docx','role':'baseline'},{'path':name,'role':'financial'}]};(root/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(root) if r.get('financial_layout')])
    x._display_table_index=next(i for i,t in enumerate(x.original.tables) if t._tbl is table._tbl)
    return x,table,col,expected,context,plan,unit


def amounts(table,col):
    values={}
    for row in f.table_layout(table._tbl)[1:]:
        label=f.account(row[1-col]['text'])
        if label in NAMES:values[label]=f.decimal(row[col]['text'])
    return values


class DisplayReconciliationTests(unittest.TestCase):
    def test_existing_original_balancing_residual_is_preserved_all_transformations(self):
        for transform in TRANSFORMS:
            # DOCX continuation retains a logical original source table. XLSX
            # continuation sheets are separate evidence and stay a negative.
            formats=('docx',) if transform in ('continued','omitted_header') else ('docx','xlsx')
            for source_format in formats:
                with self.subTest(transform=transform,source_format=source_format):
                    x,table,col,expected,context,plan,unit=prepared(transform=transform,source_format=source_format);before=serialized(x.original._element);ids=[r['id'] for r in plan['positions']]
                    f.repair_document(x.original._element,plan,AUTHOR,context)
                    self.assertEqual(serialized(x.original._element),before)
                    self.assertEqual(amounts(x.original.tables[x._display_table_index],col),{name:value/SCALES[unit] for name,value in zip(NAMES,expected)})
                    self.assertEqual(ids,[r['id'] for r in plan['positions']])
                    first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(first,serialized(x.original._element))

    def test_source_backed_updates_correct_outputs_missing_and_conflicting_sources(self):
        for case in ('update','correct','missing','ambiguous'):
            for transform in TRANSFORMS:
                formats=('docx',) if transform in ('continued','omitted_header') else ('docx','xlsx')
                for source_format in formats:
                    for unit in (('元','万元','亿元') if transform=='identity' else (None,)):
                        with self.subTest(case=case,transform=transform,source_format=source_format,unit=unit):
                            x,table,col,expected,context,plan,unit=prepared(case,transform,source_format,unit);before=copy.deepcopy(x.original._element)
                            report=f.repair_document(x.original._element,plan,AUTHOR,context)
                            self.assertEqual(amounts(x.original.tables[x._display_table_index],col),{name:value/SCALES[unit] for name,value in zip(NAMES,expected)})
                            if case!='update':self.assertEqual(serialized(before),serialized(x.original._element))
                            self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(before))
                            first=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(first,serialized(x.original._element))

    def test_income_statement_default_measure_is_an_interval_with_explicit_overrides(self):
        from bondbuddy_file_authoring.direct_financial_review import scan
        for mode in ('default','explicit_balance','missing_start'):
            with self.subTest(mode=mode):
                x,_,_,_,_,_,_=make()
                if mode=='explicit_balance':x.source.tables[0].cell(0,1).text+=' 账面余额'
                elif mode=='missing_start':
                    end=x.data['target']['details']['target_reporting_periods'][0]['end'];x.source.paragraphs[2].text='报告期间：'+end;x.source.tables[0].cell(0,1).text='本期金额'
                rows=[r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell' and r.get('account') in NAMES]
                self.assertEqual(len(rows),3)
                if mode=='missing_start':self.assertTrue(all(r['key'] is None for r in rows))
                else:
                    self.assertTrue(all(r['key'] for r in rows));self.assertEqual({r['key'][6] for r in rows},{'gross' if mode=='explicit_balance' else 'flow'})

    def test_incomplete_sibling_evidence_is_counterevidence_not_write_authority(self):
        x,table,col,expected,context,plan,unit=prepared();unknown=Document();unknown.add_paragraph(x.data['target']['issuer_name']);unknown.add_paragraph('发行人合并利润表 单位：元');extra=unknown.add_table(rows=2,cols=2)
        for row,values in zip(extra.rows,[['项目','金额'],['净利润','1.00']]):
            for cell,text in zip(row.cells,values):cell.text=text
        blob=BytesIO();unknown.save(blob);context['materials'].append({'name':'incomplete-sibling.docx','content':blob.getvalue()});before=serialized(x.original._element)
        f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

    def test_a_model_invented_residual_cannot_override_the_original_point_presentation(self):
        from bondbuddy_file_authoring.word_patch import Patcher
        x,table,col,expected,context,plan,unit=prepared('correct');values=amounts(x.original.tables[x._display_table_index],col);residual=values[NAMES[0]]-values[NAMES[1]]
        row=next(row for row in table.rows[1:] if f.account(row.cells[1-col].text)==NAMES[-1]);paragraph=row.cells[col].paragraphs[0]._p;old=f.paragraph_text(paragraph);Patcher(x.original._element,True,AUTHOR).patch(paragraph,old,format(residual,'f'))
        self.assertNotEqual(amounts(x.original.tables[x._display_table_index],col)[NAMES[-1]],expected[-1]/SCALES[unit])
        f.repair_document(x.original._element,plan,AUTHOR,context)
        self.assertEqual(amounts(x.original.tables[x._display_table_index],col),{name:value/SCALES[unit] for name,value in zip(NAMES,expected)})

    def test_repeated_original_identities_require_tracked_table_lineage(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        from bondbuddy_file_authoring.word_patch import Patcher
        x,table,col,_,context,_,unit=prepared();other=Table(copy.deepcopy(table._tbl),x.original._body)
        for row in other.rows[1:]:row.cells[col].text=format(Decimal(row.cells[col].text)*2,'f')
        x.original.add_paragraph('发行人合并利润表（简表） 单位：'+unit)._p.addnext(other._tbl)
        before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);body=trial.find(f.q('body'));node=body.find(f.q('tbl'));block=list(body).index(node)
        raw=Decimal(x.source.tables[0].cell(3,1).text);point=(raw/SCALES[unit]).quantize(Decimal('.01'),rounding=ROUND_HALF_UP);paragraph=node.findall(f.q('tr'))[3].findall(f.q('tc'))[col].find(f.q('p'));Patcher(trial,True,AUTHOR).patch(paragraph,f.paragraph_text(paragraph),format(point,'f'))
        reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(before);reader.retention_author=AUTHOR
        ok,reason,_=reader.check(before,trial,{block});self.assertFalse(ok);self.assertEqual(reason,'independent_existing_display_reconciliation_preserved')
