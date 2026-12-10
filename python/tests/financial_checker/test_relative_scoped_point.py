"""C12 draft: strictly scoped relative point headers bind original coverage.

Origin: after C11's caption fix, B's remaining raw statement headers still have
no date because the independent relative-period parser receives the composite.
Only uniquely declared original report coverage can bind a relative column.
"""
import copy,unittest
from decimal import Decimal
from docx.table import Table
from docx.shared import Twips
from docx import Document
from io import BytesIO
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


def verdict(x,col,amount,extra=None):
    x.original.tables[0].cell(1,col).text=format(amount,'f');sources=originals(x.data['target']['issuer_name'],x.source,*([extra] if extra is not None else []))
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

    def test_formal_balance_side_axes_have_four_cases_and_transformations(self):
        for axis in ('资产','负债和所有者权益','负债及股东权益'):
            for transform in (TRANSFORMS if axis=='资产' else ('identity',)):
                for scope in ('consolidated','parent'):
                    for case in ('update','correct','missing','ambiguous'):
                        with self.subTest(axis=axis,transform=transform,scope=scope,case=case):
                            x,col,amount,before=prepared(transform,case,scope)
                            for table in x.source.tables:table.cell(0,1-col).text=axis
                            plan=locked(x)
                            self.assertEqual(next(p for p in plan['positions'] if p['kind']=='cell')['expected'] is not None,case in ('update','correct'))
                            f.repair_document(x.original._element,plan,'Synthetic balance side axis',originals(x.data['target']['issuer_name'],x.source))
                            actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                            self.assertEqual(actual,amount if case in ('update','correct') else before)
                            self.assertEqual(verdict(x,col,amount)=='independently_verified',case in ('update','correct'))

    def test_unbound_comparison_period_cannot_be_the_declared_current_point(self):
        for term in ('期初','年初','上期','上年'):
            for transform in ('identity','columns'):
                for scope in ('consolidated','parent'):
                    with self.subTest(term=term,transform=transform,scope=scope):
                        x,col,amount,_=prepared(transform=transform,scope=scope)
                        own='合并' if scope=='consolidated' else '母公司'
                        table=x.source.tables[0];table.cell(0,1-col).text='资产';table.add_column(Twips(1800))
                        table.cell(0,2).text=term+'-'+own;table.cell(1,2).text=format(amount*3,'f')
                        self.assertIsNotNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                        self.assertEqual(verdict(x,col,amount),'independently_verified')

    def test_unknown_or_malformed_period_still_vetoes_a_possible_current_fact(self):
        for header in ('','其他期间','上期口径尚未确定'):
            for scope in ('consolidated','parent'):
                with self.subTest(header=header,scope=scope):
                    x,col,amount,_=prepared(scope=scope);table=x.source.tables[0];table.add_column(Twips(1800))
                    table.cell(0,2).text=header;table.cell(1,2).text=format(amount*3,'f')
                    self.assertIsNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                    self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_unbound_comparison_still_vetoes_a_possible_earlier_point(self):
        for scope in ('consolidated','parent'):
            with self.subTest(scope=scope):
                x,col,amount,_=prepared(transform='annual',scope=scope);end=x.data['target']['details']['target_reporting_periods'][0]['end'];old=str(int(end[:4])-1)+'年12月末'
                stream=BytesIO();x.source.save(stream);earlier=Document(BytesIO(stream.getvalue()))
                earlier.paragraphs[1].text='报告期间：'+old;earlier.tables[0].cell(0,col).text=old
                earlier.tables[0].cell(1,col).text=format(amount/2,'f');x.original.tables[0].cell(0,col).text=old
                own='合并' if scope=='consolidated' else '母公司';table=x.source.tables[0];table.add_column(Twips(1800))
                table.cell(0,2).text='期初-'+own;table.cell(1,2).text=format(amount*3,'f')
                self.assertNotEqual(verdict(x,col,amount/2,earlier),'independently_verified')

    def test_pure_original_coverage_metadata_preserves_the_observed_statement_role(self):
        for transform in TRANSFORMS:
            for scope in ('consolidated','parent'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,scope=scope,case=case):
                        x,col,amount,before=prepared(transform,case,scope);end=x.data['target']['details']['target_reporting_periods'][0]['end'];y,m,d=end.split('-')
                        for table in list(x.source.tables):
                            table.cell(0,1-col).text='资产'
                            table._tbl.addprevious(x.source.add_paragraph(y+'年'+str(int(m))+'月'+str(int(d))+'日')._p)
                        plan=locked(x)
                        f.repair_document(x.original._element,plan,'Synthetic coverage caption',originals(x.data['target']['issuer_name'],x.source))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)
                        self.assertEqual(verdict(x,col,amount)=='independently_verified',case in ('update','correct'))

    def test_event_and_conflicting_coverage_metadata_do_not_supply_a_point_role(self):
        for event in (True,False):
            with self.subTest(event=event):
                x,col,amount,_=prepared();end=x.data['target']['details']['target_reporting_periods'][0]['end'];y,m,d=end.split('-')
                text='成立日期：'+y+'年'+str(int(m))+'月'+str(int(d))+'日' if event else str(int(y)-1)+'年12月31日'
                x.source.tables[0]._tbl.addprevious(x.source.add_paragraph(text)._p)
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')
