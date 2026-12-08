"""C10 tests first: relative-period/scope headers are not entity names.

Origin: C9 raw-source tracing found strict composite statement headers erased by
an entity identifier, causing incomplete opposite-scope peers to veto facts.
All evidence and amounts below come only from the PR0 synthetic generator.
"""
import unittest
from decimal import Decimal
from .fixtures import TRANSFORMS
from .test_incomplete_scope import prepared,locked,AUTHOR
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer,scan


def composite(transform='identity',case='update',target_scope='consolidated',header=None):
    x,col,amount,before=prepared(transform,case,target_scope)
    x.source.paragraphs[-1].text='资产负债表 单位：'+('亿元' if transform=='unit' else '万元')
    other='母公司' if target_scope=='consolidated' else '合并'
    if case=='ambiguous':other='合并' if target_scope=='consolidated' else '母公司'
    x.source.tables[1].cell(0,col).text=header or '本期-'+other
    return x,col,amount,before


def verdict(x,col,amount):
    x.original.tables[0].cell(1,col).text=format(amount,'f')
    sources=originals(x.data['target']['issuer_name'],x.source)
    review=OriginalReviewer(sources['materials'],sources['issuer_name']);review.bind_original(x.original._element)
    record=next(r for r in scan(x.original._element,sources['issuer_name'],target=True) if r['kind']=='cell' and r.get('value') is not None)
    return review.verdict(record)


class CompositeScopeHeaderTests(unittest.TestCase):
    def test_four_cases_both_scopes_and_all_pr0_transformations(self):
        for transform in TRANSFORMS:
            for scope in ('consolidated','parent'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,scope=scope,case=case):
                        x,col,amount,before=composite(transform,case,scope);plan=locked(x)
                        p=next(p for p in plan['positions'] if p['kind']=='cell')
                        self.assertEqual(p['expected'] is not None,case in ('update','correct'))
                        f.repair_document(x.original._element,plan,AUTHOR,originals(x.data['target']['issuer_name'],x.source))
                        actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)

    def test_separators_brackets_and_relative_periods_are_scope_only(self):
        for relative in ('本期','本年','上期','上年','期末','期初','年初'):
            for form in ('-{}','—{}','－{}',':{}','：{}','/{}',' {}','（{}）','({})'):
                with self.subTest(relative=relative,form=form):
                    x,col,amount,_=composite(header=relative+form.format('母公司'))
                    plan=locked(x);p=next(p for p in plan['positions'] if p['kind']=='cell')
                    self.assertIsNotNone(p['expected'])
                    self.assertEqual(verdict(x,col,amount),'independently_verified')
                    # Scope recovery must never certify the peer's unknown period.
                    peer=[r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell' and r['block']==len(x.source._element.body)-2]
                    self.assertTrue(peer)
                    self.assertTrue(all(r['key'] is None for r in peer))

    def test_same_unknown_malformed_and_conflicting_headers_still_veto(self):
        for header in ('本期-合并','本期-','本期母公司','本期-母公司及合并','本期-母公司说明','本期(母公司','尚未区分口径'):
            with self.subTest(header=header):
                x,col,amount,_=composite(header=header);p=next(p for p in locked(x)['positions'] if p['kind']=='cell')
                self.assertIsNone(p['expected'])
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_declared_entity_literal_takes_precedence_over_financial_syntax(self):
        x,col,amount,_=composite();old=x.data['target']['issuer_name'];literal='本期-母公司'
        for doc in (x.original,x.source):
            for paragraph in doc.paragraphs:paragraph.text=paragraph.text.replace(old,literal)
        x.data['target']['issuer_name']=literal
        p=next(p for p in locked(x)['positions'] if p['kind']=='cell')
        self.assertIsNone(p['expected']);self.assertNotEqual(verdict(x,col,amount),'independently_verified')

    def test_entity_axis_or_non_statement_role_cannot_use_composite_exception(self):
        for axis,title in (('公司名称','资产负债表'),('项目','往来明细表')):
            with self.subTest(axis=axis,title=title):
                x,col,amount,_=composite();x.source.tables[1].cell(0,1-col).text=axis
                x.source.paragraphs[-1].text=title+' 单位：万元'
                for doc in (x.original,x.source):
                    for table in doc.tables:table.cell(1,1-col).text='资产总计'
                # Independent raw observations must retain unknown scope here.
                records=[r for r in scan(x.source._element,x.data['target']['issuer_name']) if r['kind']=='cell']
                self.assertNotEqual(records[-1]['scope_claim'],'parent')
                self.assertIsNone(next(p for p in locked(x)['positions'] if p['kind']=='cell')['expected'])
                self.assertNotEqual(verdict(x,col,amount),'independently_verified')
