"""Tests first: literal respectively-series references retain their own dates.

Origin: source-backed references in tracked rewritten original paragraphs were
rejected after the locator assigned every printed amount the last date. The
frozen requirements and source data are never used as locator answers.
"""
import copy,unittest
from decimal import Decimal
from io import BytesIO
from docx.table import Table
from .fixtures import TRANSFORMS
from .test_period_binding import period_document,document_plan,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import Patcher,serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer

AUTHOR='Synthetic literal prose series'


def prepared(transform='identity',case='update',mode='normal'):
    x,_,a,_,end,_,unit=period_document('correct',transform);p=x.original.paragraphs[-1]
    if transform=='yuan':
        a*=10000;unit='元'
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace('万元','元')
    y=int(end[:4]);dates=[f'{y-2}-12-31',f'{y-1}-12-31',end]
    if mode=='reverse':dates=dates[::-1]
    precision=4 if transform=='precision' else 2
    values=[(a/Decimal(n)).quantize(Decimal(1).scaleb(-precision)) for n in (4,2,1)]
    label='总资产' if transform=='alias' else '资产总计'
    for doc in (x.original,x.source):
        for table in list(doc.tables):table._tbl.getparent().remove(table._tbl)
        table=doc.add_table(rows=2,cols=len(dates)+1)
        for cell,text in zip(table.rows[0].cells,['项目',*(point(d) for d in dates)]):cell.text=text
        for cell,text in zip(table.rows[1].cells,[label,*(str(v) for v in values)]):cell.text=text
        if transform=='rows':
            row=table.add_row();row.cells[0].text='货币资金'
            for cell,v in zip(row.cells[1:],values):cell.text=str(v/5)
            table.rows[1]._tr.addprevious(row._tr)
        if transform=='members':
            row=table.add_row();row.cells[0].text='虚构独立子公司有限公司'
        if transform=='ordinal':table.rows[1].cells[0].text='（一）'+table.rows[1].cells[0].text
        if transform=='columns':
            for row in table._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
        if transform in ('continued','omitted_header'):
            clone=copy.deepcopy(table._tbl);continued=Table(clone,doc._body)
            if transform=='omitted_header':continued._tbl.remove(continued.rows[0]._tr)
            cap=doc.add_paragraph('发行人合并资产负债表（续）')._p;table._tbl.addnext(cap);cap.addnext(clone)
        if transform in ('tables','sections'):
            cap=doc.add_paragraph('第六节 独立合成说明' if transform=='sections' else '独立合成统计')._p
            aux=doc.add_table(rows=2,cols=2);aux.cell(0,0).text='合成类别';aux.cell(0,1).text='合成状态';aux.cell(1,0).text='甲';aux.cell(1,1).text='有效'
            doc.paragraphs[1]._p.addprevious(cap);cap.addnext(aux._tbl)
    if case=='missing':
        for table in list(x.source.tables):table._tbl.getparent().remove(table._tbl)
    elif case=='ambiguous':
        table=next(t for t in x.source.tables if any(f.account(c.text)==f.account(label) for r in t.rows for c in r.cells));clone=copy.deepcopy(table._tbl)
        conflict=next(row for row in clone.findall(f.q('tr')) if any(f.account(''.join(n.text or '' for n in cell.iter(f.q('t'))))==f.account(label) for cell in row.findall(f.q('tc'))))
        for node in conflict.iter(f.q('t')):
            if f.decimal(node.text) is not None:node.text=str(f.decimal(node.text)*3)
        cap=x.source.add_paragraph('发行人合并资产负债表 单位：'+unit)._p;cap.addnext(clone)
    observed=values if case=='correct' else [v/2 for v in values]
    dates_text='、'.join(point(d) for d in dates)
    text=f'截至{dates_text}，发行人合并{label}分别为'+'、'.join(f'{v:,.{precision}f}{unit}' for v in observed)+'。保留独立说明。'
    # The target paragraph must be in the financial section after the tables.
    body=x.original._element.body;body.remove(p._p);body.insert(len(body)-1,p._p)
    p.text=text
    x.data['source_reporting_periods']=[{'end':d} for d in dates]
    x.data['target']['details']['target_reporting_periods']=[{'end':d} for d in dates]
    if transform=='width':
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    plan=document_plan(x);original=copy.deepcopy(x.original._element);sources=from_fixture(x);stream=BytesIO();x.original.save(stream);sources['baseline']={'name':'original.docx','content':stream.getvalue()};sources['baseline_periods']=[{'end':d} for d in dates]
    raw=f.paragraph_text(p._p);rewritten=raw.replace('发行人合并'+label+'分别为','发行人合并披露的'+label+'金额分别为')
    if mode=='scope':rewritten=rewritten.replace('合并','母公司')
    if mode=='foreign':rewritten=rewritten.replace('发行人合并','其他公司合并')
    if mode=='measure':rewritten=rewritten.replace(label+'金额',label+'账面余额')
    if mode=='short':rewritten=rewritten.replace(point(dates[0])+'、','',1)
    if mode=='duplicate_date':rewritten=rewritten.replace(point(dates[0]),point(dates[1]))
    if mode=='duplicate_claim':rewritten=rewritten+rewritten
    if mode in ('range','event','comparison','extra_date','implicit','double_scope'):
        prefix='截至'+'、'.join(point(d) for d in dates)+'，'
        replacement={
            'range':f'截至{dates[0][:4]}—{dates[1][:4]}年末、{point(dates[2])}，',
            'event':f'公司于{point(dates[0])}签署文件，截至{point(dates[1])}、{point(dates[2])}，',
            'comparison':f'截至{point(dates[0])}、{point(dates[1])}，较{point(dates[2])}，',
            'extra_date':'截至'+point(str(int(dates[0][:4])-1)+'-12-31')+'、'+'、'.join(point(d) for d in dates)+'，',
            'implicit':'报告期内，','double_scope':prefix}[mode]
        rewritten=rewritten.replace(prefix,replacement)
        if mode=='double_scope':rewritten=rewritten.replace('发行人合并','发行人合并及母公司')
    if mode.startswith('gap_'):
        joiner={'gap_space':'  、  ','gap_letter':'s','gap_slash':chr(92)}[mode]
        rewritten=rewritten.replace(unit+'、',unit+joiner)
    Patcher(x.original._element,True,AUTHOR).patch(p._p,raw,rewritten)
    if mode=='no_baseline':sources.pop('baseline')
    if mode=='broken_rejection':x.original.paragraphs[0].text='虚构未经修订的不同原稿'
    return x,plan,sources,original,dates,values,p


class ProseLiteralSeriesTests(unittest.TestCase):
    def test_four_outcomes_all_transformations_track_each_period_and_keep_denominator(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,plan,sources,original,dates,values,p=prepared(transform,case)
                    ps=[z for z in plan['positions'] if z['kind']=='prose'];self.assertEqual(len(ps),len(dates));self.assertTrue(all(z.get('period_count')==len(dates) for z in ps))
                    before=serialized(x.original._element);ids=[z['id'] for z in plan['positions']]
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources);actual=[z for z in report['positions'] if z['kind']=='prose']
                    if case=='update':
                        self.assertTrue(all(z['verdict']=='correct' for z in actual),[(z['verdict'],z.get('reason')) for z in actual])
                        observed=[m['value'] for m in f.prose_amounts(f.paragraph_text(p._p))];self.assertEqual(observed,values)
                    else:self.assertEqual(before,serialized(x.original._element))
                    self.assertIn('保留独立说明',f.paragraph_text(p._p));self.assertEqual(ids,[z['id'] for z in report['positions']]);self.assertEqual(ids,[z['id'] for z in plan['positions']])
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(saved,serialized(x.original._element))

    def test_missing_original_ambiguous_dates_and_changed_identity_never_authorize_series(self):
        for transform in ('identity','rename','unit','quarter','half'):
            for mode in ('no_baseline','broken_rejection','scope','foreign','measure','short','duplicate_date','duplicate_claim'):
                with self.subTest(transform=transform,mode=mode):
                    x,plan,sources,_,_,_,_=prepared(transform,mode=mode);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(before,serialized(x.original._element))

    def test_literal_printed_order_is_preserved_instead_of_sorting_periods(self):
        x,plan,sources,_,dates,values,p=prepared(mode='reverse');before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        # The original planner currently sorts its period inventory; conflicting
        # frozen ordinals must remain pending, never silently remapped.
        self.assertEqual(before,serialized(x.original._element))
        self.assertTrue(any(z['verdict']!='correct' for z in report['positions'] if z['kind']=='prose'))

    def test_independent_raw_reader_retains_the_actual_literal_series(self):
        x,plan,sources,_,dates,values,_=prepared(case='correct');reader=OriginalReviewer(sources['materials'],sources['issuer_name'],sources['baseline_periods']);rows=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
        self.assertEqual([r['period_claim'][1] for r in rows],dates);self.assertTrue(all(r['review']=='independently_verified' for r in rows));self.assertEqual(len(rows),len(values))

    def test_all_rmb_display_units_keep_the_same_series_contract(self):
        for transform in ('identity','unit','yuan'):
            with self.subTest(transform=transform):
                x,plan,sources,_,_,values,p=prepared(transform);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                self.assertEqual([m['value'] for m in f.prose_amounts(f.paragraph_text(p._p))],values)
                self.assertTrue(all(z['verdict']=='correct' for z in report['positions'] if z['kind']=='prose'))

    def test_nonliteral_or_nondata_series_never_borrow_frozen_requested_dates(self):
        for mode in ('range','event','comparison','extra_date','implicit','double_scope'):
            with self.subTest(mode=mode):
                x,plan,sources,_,_,_,_=prepared(mode=mode)
                before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(before,serialized(x.original._element))

    def test_literal_enumeration_gaps_accept_spaces_and_refuse_letters_or_backslashes(self):
        for mode in ('gap_space','gap_letter','gap_slash'):
            with self.subTest(mode=mode):
                x,plan,sources,_,_,values,p=prepared(mode=mode);before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                if mode=='gap_space':
                    self.assertEqual([m['value'] for m in f.prose_amounts(f.paragraph_text(p._p))],values)
                    self.assertTrue(all(z['verdict']=='correct' for z in report['positions'] if z['kind']=='prose'))
                else:self.assertEqual(before,serialized(x.original._element))
