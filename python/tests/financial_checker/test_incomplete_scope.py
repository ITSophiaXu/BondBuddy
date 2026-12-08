"""C9 tests-first: an incomplete peer only vetoes a possibly equal scope.

Origin: corrected C8 diagnosis and raw-source tracing found complete facts vetoed
by unparsed observations whose explicit reporting scope was the opposite one.
"""
import copy,unittest
from decimal import Decimal
from docx import Document
from docx.table import Table
from .fixtures import TRANSFORMS
from .test_statement_item_identity import probe
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan

AUTHOR='Synthetic scope isolation'


def prepared(transform='identity',case='update',target_scope='consolidated'):
    x,col,name,amount,before=probe('balance',transform,'correct' if case=='correct' else 'update')
    own='合并' if target_scope=='consolidated' else '母公司';other='母公司' if own=='合并' else '合并'
    unit='亿元' if transform=='unit' else '万元'
    for doc in (x.original,x.source):doc.paragraphs[-1].text='发行人'+own+'资产负债表 单位：'+unit
    clone=copy.deepcopy(x.source.tables[0]._tbl)
    peer_scope=own if case=='ambiguous' else other
    x.source.add_paragraph('发行人'+peer_scope+'资产负债表 单位：'+unit)._p.addnext(clone)
    peer=Table(clone,x.source._body);peer.cell(0,col).text='';peer.cell(1,col).text=format(amount*3,'f')
    if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    return x,col,amount,before


def locked(x,extra=None):
    layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
             {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]
    if extra is not None:layouts.append({'file':'other.docx','financial':True,'blocks':f.layout_document(extra._element.body)})
    return f.build_plan(x.data,layouts)


class IncompleteScopeTests(unittest.TestCase):
    def test_explicit_opposite_scope_does_not_veto_complete_facts_in_four_cases(self):
        for transform in TRANSFORMS:
            for scope in ('consolidated','parent'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,scope=scope,case=case):
                        x,col,amount,before=prepared(transform,case,scope);plan=locked(x)
                        p=next(p for p in plan['positions'] if p['kind']=='cell')
                        if case in ('update','correct'):self.assertIsNotNone(p['expected'])
                        f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],x.source))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)

    def test_independent_source_review_keeps_the_same_scope_veto(self):
        for scope in ('consolidated','parent'):
            for case in ('update','ambiguous'):
                with self.subTest(scope=scope,case=case):
                    x,col,amount,before=prepared(case=case,target_scope=scope)
                    x.original.tables[0].cell(1,col).text=format(amount,'f')
                    sources=originals(x.data['target']['issuer_name'],x.source)
                    reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
                    record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
                    self.assertEqual(reviewer.verdict(record)=='independently_verified',case=='update')

    def test_unknown_scope_is_not_treated_as_an_opposite_scope(self):
        x,col,amount,before=prepared();extra=Document();extra.add_paragraph(x.data['target']['issuer_name']);extra.add_paragraph('资产负债表 单位：万元')
        clone=copy.deepcopy(x.source.tables[0]._tbl);extra._element.body.insert(len(extra._element.body)-1,clone)
        table=Table(clone,extra._body);table.cell(0,col).text='';table.cell(1,col).text=format(amount*4,'f')
        plan=locked(x,extra);p=next(p for p in plan['positions'] if p['kind']=='cell')
        self.assertIsNone(p['expected'])
        sources=originals(x.data['target']['issuer_name'],x.source,extra)
        f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',','')),before)
        x.original.tables[0].cell(1,col).text=format(amount,'f')
        reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
        record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
        self.assertNotEqual(reviewer.verdict(record),'independently_verified')

    def test_conflicting_scope_headers_do_not_inherit_the_opposite_table_caption(self):
        x,col,amount,before=prepared()
        x.source.tables[1].cell(0,col).text='合并与母公司口径尚未区分'
        plan=locked(x);p=next(p for p in plan['positions'] if p['kind']=='cell')
        with self.subTest(stage='primary'):self.assertIsNone(p['expected'])
        x.original.tables[0].cell(1,col).text=format(amount,'f')
        sources=originals(x.data['target']['issuer_name'],x.source)
        reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
        record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
        with self.subTest(stage='independent'):self.assertNotEqual(reviewer.verdict(record),'independently_verified')

    def test_a_more_specific_scope_header_may_refine_a_combined_parent_header(self):
        x,col,amount,before=prepared();peer=x.source.tables[1]
        row=peer._tbl.findall(f.q('tr'))[0];peer._tbl.insert(peer._tbl.index(row),copy.deepcopy(row))
        peer.cell(0,col).text='合并及母公司口径';peer.cell(1,col).text='母公司'
        plan=locked(x);p=next(p for p in plan['positions'] if p['kind']=='cell')
        with self.subTest(stage='primary'):self.assertIsNotNone(p['expected'])
        x.original.tables[0].cell(1,col).text=format(amount,'f')
        sources=originals(x.data['target']['issuer_name'],x.source)
        reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
        record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
        with self.subTest(stage='independent'):self.assertEqual(reviewer.verdict(record),'independently_verified')
