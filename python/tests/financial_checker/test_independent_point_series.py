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
    if transform=='columns':
        for row in table._tbl.findall(review.q('tr')):row.append(row.findall(review.q('tc'))[0])
    elif transform=='rows':
        row=table.add_row();row.cells[0].text='负债合计'
        for cell,value in zip(row.cells[1:],values):cell.text=str(value/5)
    elif transform=='ordinal':table.rows[1].cells[0].text='（一）'+table.rows[1].cells[0].text
    elif transform=='width':
        for node in x.source._element.iter(review.q('t')):
            if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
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

    def test_changing_an_unconfirmed_range_cannot_hide_behind_an_unchanged_amount(self):
        x,dates,values=series(mode='short');unit='万元';end=dates[-1];y=int(end[:4]);row=x.source.tables[0].add_row();row.cells[0].text='负债合计'
        liabilities=[(v/5).quantize(Decimal('.01')) for v in values]
        for cell,value in zip(row.cells[1:],liabilities):cell.text=str(value)
        suffix=f'截至{point(end)}，发行人母公司负债合计为{values[-1]:,.2f}{unit}。'
        correct=f'截至{point(end)}，发行人母公司负债合计为{liabilities[-1]:,.2f}{unit}。'
        x.original.paragraphs[-1].text+=suffix;before=x.original._element;after=copy.deepcopy(before)
        node=after.find(review.q('body')).findall(review.q('p'))[-1].find('.//'+review.q('t'))
        node.text=node.text.replace(f'{y-3}—{y-1}年末',f'{y-4}—{y-1}年末',1).replace(suffix,correct)
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);block=after.find(review.q('body')).index(after.find(review.q('body')).findall(review.q('p'))[-1])
        passed,_,_=reader.check(before,after,{block});self.assertFalse(passed)

    def test_derived_respectively_arity_mismatch_stays_unconfirmed(self):
        x,_,_=series(mode='short');p=x.original.paragraphs[-1]
        p.text=p.text.replace('资产总计分别为','资产总计占负债合计的比例分别为').replace('万元','%')
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r.get('derivation')]
        self.assertTrue(found);self.assertTrue(all(r['period_claim']==(None,None) for r in found))

    def test_unconfirmed_source_series_remains_a_possible_conflict(self):
        x,_,_=series();other,_,_=series(mode='short');x.source.add_paragraph(other.original.paragraphs[-1].text)
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
        self.assertTrue(found);self.assertTrue(all(r['review']!='independently_verified' for r in found))

    def test_known_other_scope_limit_dimension_or_period_cannot_shadow_the_source(self):
        for mode in ('scope','limit','dimension','period'):
            with self.subTest(mode=mode):
                x,dates,_=series();other,_,_=series(mode='short');text=other.original.paragraphs[-1].text;y=int(dates[-1][:4])
                if mode=='scope':text=text.replace('母公司','合并')
                elif mode=='limit':text=text.replace('资产总计','受限资产总计')
                elif mode=='dimension':text=text.replace('万元','%')
                else:
                    text=text.replace(f'{y-3}—{y-1}年末',f'{y-8}—{y-6}年末').replace(point(dates[-1]),point(str(y-5)+dates[-1][4:]))
                x.source.add_paragraph(text);sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
                self.assertEqual(len(found),4);self.assertTrue(all(r['review']=='independently_verified' for r in found),[(r['period_claim'],r['review']) for r in found])

    def test_event_range_first_year_cannot_change_during_an_independent_numeric_fix(self):
        x,dates,values=series(mode='event');end=dates[-1];y=int(end[:4]);unit='万元';row=x.source.tables[0].add_row();row.cells[0].text='负债合计'
        liabilities=[(v/5).quantize(Decimal('.01')) for v in values]
        for cell,value in zip(row.cells[1:],liabilities):cell.text=str(value)
        suffix=f'截至{point(end)}，发行人母公司负债合计为{values[-1]:,.2f}{unit}。';correct=f'截至{point(end)}，发行人母公司负债合计为{liabilities[-1]:,.2f}{unit}。'
        x.original.paragraphs[-1].text+=suffix;before=x.original._element;after=copy.deepcopy(before);node=after.find(review.q('body')).findall(review.q('p'))[-1].find('.//'+review.q('t'))
        node.text=node.text.replace(f'{y-3}—{y-1}年末',f'{y-4}—{y-1}年末',1).replace(suffix,correct)
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);block=after.find(review.q('body')).index(after.find(review.q('body')).findall(review.q('p'))[-1]);passed,reason,_=reader.check(before,after,{block});self.assertFalse(passed);self.assertEqual(reason,'independent_event_date_changed')

    def test_explicit_annual_flow_range_and_mixed_ratio_keep_each_operand_period(self):
        import unicodedata
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,dates,values=series(case,transform,'flow');end=dates[-1];y,m,_=end.split('-');interval=f'{y}年1-{int(m)}月'
                    for node in x.source._element.iter(review.q('t')):
                        if node.text:node.text=node.text.replace('资产总计','营业收入')
                    for cell in x.source.tables[0].rows[0].cells:
                        if unicodedata.normalize('NFKC',cell.text)==point(end):cell.text=interval
                    for paragraph in x.original.paragraphs[:-1]:paragraph.text=paragraph.text.replace('合并','母公司')
                    text=unicodedata.normalize('NFKC',x.original.paragraphs[-1].text).replace('资产总计分别为','营业收入为').replace(point(end),interval)
                    # The two independently declared series have different units;
                    # a percentage series cannot absorb a monetary operand.
                    row=x.source.tables[0].add_row();row.cells[0].text='营业成本'
                    for cell,value in zip(row.cells[1:],values):cell.text=str(value/5)
                    ratios=['500%']*len(dates)
                    if case=='update':ratios[-1]='400%'
                    text=text.rstrip('。')+'，营业收入占营业成本比重分别为'+'、'.join(ratios)+'。'
                    if transform=='columns':
                        row._tr.append(row._tr.findall(review.q('tc'))[0])
                    if transform=='width':text=text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
                    x.original.paragraphs[-1].text=text;sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r['kind']=='prose'];amounts=[r for r in found if not r.get('derivation')];ratios=[r for r in found if r.get('derivation')]
                    self.assertEqual(len(amounts),len(dates));self.assertEqual(len(ratios),len(dates))
                    self.assertEqual([r['period_claim'][1] for r in amounts],dates);self.assertEqual([r['period_claim'][1] for r in ratios],dates)
                    self.assertTrue(all(r['review']=='independently_verified' for r in amounts[:-1]));self.assertTrue(all(r['review']=='independently_verified' for r in ratios[:-1]))
                    if case=='correct':self.assertTrue(all(r['review']=='independently_verified' for r in found))
                    else:self.assertTrue(all(r['review']!='independently_verified' for r in (amounts[-1],ratios[-1])))

    def test_annual_event_range_cannot_become_a_derived_financial_series(self):
        x,dates,values=series(mode='event')
        for paragraph in x.original.paragraphs[:-1]:paragraph.text=paragraph.text.replace('合并','母公司')
        for node in x.source._element.iter(review.q('t')):
            if node.text:node.text=node.text.replace('资产总计','营业收入')
        row=x.source.tables[0].add_row();row.cells[0].text='营业成本'
        for cell,value in zip(row.cells[1:],values):cell.text=str(value/5)
        x.original.paragraphs[-1].text=x.original.paragraphs[-1].text.replace('年末签署','年度签署').replace('资产总计分别为','营业收入占营业成本比重分别为')
        import re
        x.original.paragraphs[-1].text=re.sub(r'\d[\d,.]*万元','500%',x.original.paragraphs[-1].text)
        sources=from_fixture(x);reader=review.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r.get('derivation')]
        self.assertEqual(len(found),len(dates));self.assertTrue(all(r['period_claim']==(None,None) for r in found))
        self.assertTrue(all(r['review']!='independently_verified' for r in found))
