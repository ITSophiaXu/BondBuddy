"""C12 draft: strictly scoped relative point headers bind original coverage.

Origin: after C11's caption fix, B's remaining raw statement headers still have
no date because the independent relative-period parser receives the composite.
Only uniquely declared original report coverage can bind a relative column.
"""
import copy,unittest
from decimal import Decimal
from docx.table import Table
from .fixtures import TRANSFORMS
from .test_statement_item_identity import probe
from .test_incomplete_scope import locked
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan


def prepared(transform='identity',case='update',scope='consolidated',form='期末-{}'):
    x,col,_,amount,before=probe('balance',transform,'correct' if case=='correct' else 'update')
    own='合并' if scope=='consolidated' else '母公司';end=x.data['target']['details']['target_reporting_periods'][0]['end'];y,m,d=end.split('-')
    for doc in (x.original,x.source):doc.paragraphs[-1].text='发行人'+own+'资产负债表 单位：'+('亿元' if transform=='unit' else '万元')
    declaration=x.source.add_paragraph('报告期间：'+y+'年'+str(int(m))+'月'+str(int(d))+'日')._p
    x.source.paragraphs[0]._p.addnext(declaration)
    x.source.tables[0].cell(0,col).text=form.format(own)
    if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if case=='ambiguous':
        clone=copy.deepcopy(x.source.tables[0]._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        Table(clone,x.source._body).cell(1,col).text=format(amount*2,'f')
    return x,col,amount,before


def verdict(x,col,amount):
    x.original.tables[0].cell(1,col).text=format(amount,'f');sources=originals(x.data['target']['issuer_name'],x.source)
    reviewer=OriginalReviewer(sources['materials'],sources['issuer_name']);reviewer.bind_original(x.original._element)
    record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
    return reviewer.verdict(record)


class RelativeScopedPointTests(unittest.TestCase):
    def test_four_cases_two_scopes_all_pr0_transformations(self):
        for transform in TRANSFORMS:
            for scope in ('consolidated','parent'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,scope=scope,case=case):
                        x,col,amount,before=prepared(transform,case,scope);plan=locked(x)
                        p=next(p for p in plan['positions'] if p['kind']=='cell')
                        self.assertEqual(p['expected'] is not None,case in ('update','correct'))
                        f.repair_document(x.original._element,plan,'Synthetic relative scope',originals(x.data['target']['issuer_name'],x.source))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)
                        self.assertEqual(verdict(x,col,amount)=='independently_verified',case in ('update','correct'))

    def test_presentation_forms_preserve_point_identity(self):
        for form in ('本期-{}','期末—{}','期末：{}','期末/{}','期末（{}）','期末({})','期末余额-{}'):
            for scope in ('consolidated','parent'):
                with self.subTest(form=form,scope=scope):
                    x,col,amount,_=prepared(scope=scope,form=form)
                    self.assertIsNotNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                    self.assertEqual(verdict(x,col,amount),'independently_verified')

    def test_a_point_report_date_does_not_establish_a_flow_start(self):
        for scope in ('consolidated','parent'):
            with self.subTest(scope=scope):
                x,col,amount,_=prepared(scope=scope,form='本期发生额-{}')
                self.assertIsNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_unknown_or_conflicting_report_coverage_cannot_come_from_target(self):
        for missing in (True,False):
            with self.subTest(missing=missing):
                x,col,amount,_=prepared()
                if missing:x.source.paragraphs[1]._p.getparent().remove(x.source.paragraphs[1]._p)
                else:
                    end=x.data['target']['details']['target_reporting_periods'][0]['end'];other=str(int(end[:4])-1)+'年12月31日'
                    x.source.paragraphs[1]._p.addnext(x.source.add_paragraph('报告期间：'+other)._p)
                self.assertIsNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_entity_literal_and_entity_axis_cannot_use_relative_financial_grammar(self):
        for mode in ('literal','axis'):
            with self.subTest(mode=mode):
                x,col,amount,_=prepared(scope='parent')
                if mode=='literal':
                    old=x.data['target']['issuer_name'];literal='期末-母公司'
                    for doc in (x.original,x.source):
                        for paragraph in doc.paragraphs:paragraph.text=paragraph.text.replace(old,literal)
                    x.data['target']['issuer_name']=literal
                else:x.source.tables[0].cell(0,1-col).text='公司名称'
                self.assertIsNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_new_compound_point_exception_does_not_expand_to_unproven_opening_or_prior(self):
        x,col,amount,_=prepared(scope='parent')
        table=next(b for b in f.layout_document(x.source._element.body) if b['kind']=='t')
        table['_identity_issuer']=x.data['target']['issuer_name']
        for text in ('期初-母公司','年初-母公司','上期-母公司','上年-母公司'):
            with self.subTest(header=text):self.assertEqual(f.point_header_evidence(text,table),'')
