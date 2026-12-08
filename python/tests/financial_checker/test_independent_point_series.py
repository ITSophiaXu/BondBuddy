"""Tests first: literal year-end series and respectively arity are evidence.

Origin: four accepted amounts following a year range plus one interim date
were all assigned the last date, producing three false independent mismatches.
"""
import copy,unittest
from decimal import Decimal
from .fixtures import TRANSFORMS
from .test_period_binding import period_document,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_review as review
from bondbuddy_file_authoring.word_patch import serialized


def series(case='correct',transform='identity',mode='valid'):
    x,_,a,_,end,_,unit=period_document('correct',transform)
    y=int(end[:4]);dates=[f'{yy}-12-31' for yy in range(y-3,y)]+[end]
    values=[(a/Decimal(n)).quantize(Decimal('.01')) for n in (4,3,2,1)]
    x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('合并','母公司')
    old=x.source.tables[0]._tbl;old.getparent().remove(old)
    table=x.source.add_table(rows=2,cols=len(dates)+1)
    for cell,value in zip(table.rows[0].cells,['项目',*(point(d) for d in dates)]):cell.text=value
    for cell,value in zip(table.rows[1].cells,['资产总计',*(str(v) for v in values)]):cell.text=value
    if case=='missing':table.rows[1].cells[-1].text=''
    elif case=='ambiguous':
        x.source.add_paragraph(x.source.paragraphs[-1].text);duplicate=copy.deepcopy(table._tbl)
        duplicate.findall(review.q('tr'))[1].findall(review.q('tc'))[-1].find('.//'+review.q('t')).text=str(a*2)
        x.source._element.body.insert(len(x.source._element.body)-1,duplicate)
    observed=list(values)
    if case=='update':observed[-1]=(a/5).quantize(Decimal('.01'))
    range_text=f'{y-3}—{y-1}年末'
    if mode=='reverse':range_text=f'{y-1}—{y-3}年末'
    elif mode=='flow':range_text=f'{y-3}—{y-1}年度'
    elif mode=='too_wide':range_text=f'{y-10}—{y-1}年末'
    prefix=range_text+'及'+point(end)
    if mode=='duplicate':prefix+='、'+point(end)
    if mode=='event':prefix='公司于'+range_text+'签署合同，截至'+point(end)
    if mode=='short':observed=observed[:-1]
    text=prefix+'，发行人母公司资产总计分别为'+'、'.join(f'{v:,.2f}'+unit for v in observed)+'。'
    if transform=='width':text=text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    x.original.paragraphs[-1].text=text
    return x,dates,values


class IndependentPointSeriesTests(unittest.TestCase):
    def test_literal_closed_range_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,dates,_=series(case,transform);sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);before=serialized(x.original._element)
                    found=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(found),len(dates));self.assertEqual([r['period_claim'][1] for r in found],dates)
                    self.assertTrue(all(r['review']=='independently_verified' for r in found[:-1]))
                    if case=='update':self.assertEqual(found[-1]['review'],'independent_value_mismatch')
                    elif case=='correct':self.assertEqual(found[-1]['review'],'independently_verified')
                    else:self.assertNotEqual(found[-1]['review'],'independently_verified')
                    self.assertEqual(before,serialized(x.original._element))

    def test_mismatch_reversed_duplicate_flow_and_event_ranges_are_unconfirmed(self):
        for mode in ('short','reverse','duplicate','flow','event','too_wide'):
            with self.subTest(mode=mode):
                x,_,_=series(mode=mode);sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
                self.assertTrue(found);self.assertTrue(all(r['key'] is None for r in found),[(r['period_claim'],r['review']) for r in found])

    def test_implicit_metadata_arity_mismatch_never_reuses_the_last_period(self):
        x,dates,_=series(mode='short');x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.split('，',1)[1]
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name'],[{'end':d} for d in dates]);found=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
        self.assertTrue(found);self.assertTrue(all(r['key'] is None for r in found))
