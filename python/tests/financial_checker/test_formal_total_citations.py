"""Tests first: formal aggregate headings and literal total-noun citations.

Origin: independent raw prose review rejected nominal aggregate references.
These are accounting-language cases, not a list of private sample aliases.
"""
import copy,unittest
from decimal import Decimal
from io import BytesIO
from docx.table import Table
from .fixtures import TRANSFORMS
from .test_period_binding import period_document,document_plan,point
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions

AUTHOR='Synthetic formal total citation'
PAIRS=(('所有者权益合计','所有者权益总额'),('流动资产合计','流动资产总额'),
       ('非流动资产合计','非流动资产总额'),('流动负债合计','流动负债总额'),('非流动负债合计','非流动负债总额'),('归属于母公司所有者权益合计','归属于母公司所有者权益总额'))


def prepared(transform='identity',case='update',pair=PAIRS[0],mode='normal'):
    x,_,a,_,end,old,unit=period_document('correct',transform);p=x.original.paragraphs[-1];canonical,nominal=pair;precision=4 if transform=='precision' else 2
    if transform=='yuan':
        a*=10000;unit='元'
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:
                    value=f.decimal(node.text)
                    node.text=str(value*10000) if value is not None else node.text.replace('万元','元')
    if mode=='opaque_owner':
        old_owner=x.data['target']['issuer_name'];new_owner='虚构合并2061年母公司资产总额有限公司';x.data['target']['issuer_name']=new_owner
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace(old_owner,new_owner)
    for doc in (x.original,x.source):
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if f.account(cell.text)=='资产总计':cell.text='净资产' if transform=='alias' and canonical=='所有者权益合计' else canonical
        table=doc.tables[0]
        if transform=='rows':
            target=table.rows[1]._tr;row=table.add_row();row.cells[0].text='货币资金';row.cells[1].text=str(a/7);target.addprevious(row._tr)
        if transform=='members':
            row=table.add_row();row.cells[0].text='虚构独立子公司有限公司'
        if transform=='ordinal':
            for row in table.rows[1:]:row.cells[0].text='（一）'+row.cells[0].text
        if transform=='columns':
            for row in table._tbl.findall(f.q('tr')):row.append(row.findall(f.q('tc'))[0])
        if transform in ('continued','omitted_header'):
            # The actual tested aggregate row is in the explicit continuation.
            target=next(r for r in table.rows if any(f.account(c.text)==canonical for c in r.cells));clone=copy.deepcopy(table._tbl);continued=Table(clone,doc._body)
            while len(continued.rows)>1:continued._tbl.remove(continued.rows[1]._tr)
            continued._tbl.append(copy.deepcopy(target._tr));table._tbl.remove(target._tr)
            # Keep an ordinary parsed row in the first physical table.
            row=table.add_row();row.cells[0].text='货币资金';row.cells[1].text=str(a/7)
            if transform=='omitted_header':continued._tbl.remove(continued.rows[0]._tr)
            cap=doc.add_paragraph('发行人合并资产负债表（续）')._p;table._tbl.addnext(cap);cap.addnext(clone)
        if transform in ('tables','sections'):
            cap=doc.add_paragraph('第六节 独立合成说明' if transform=='sections' else '独立合成统计')._p
            aux=doc.add_table(rows=2,cols=2);aux.cell(0,0).text='合成类别';aux.cell(0,1).text='合成状态';aux.cell(1,0).text='甲';aux.cell(1,1).text='有效'
            doc.paragraphs[1]._p.addprevious(cap);cap.addnext(aux._tbl)
    if case=='missing':
        for table in x.source.tables:
            for row in list(table.rows):
                if any(f.account(c.text)==canonical for c in row.cells):table._tbl.remove(row._tr)
    if case=='ambiguous':
        x.source.add_paragraph('发行人合并资产负债表 单位：'+unit);t=x.source.add_table(rows=2,cols=2)
        for cell,text in zip(t.rows[0].cells,('项目',point(end))):cell.text=text
        for cell,text in zip(t.rows[1].cells,(canonical,str(a*3))):cell.text=text
    value=a if case=='correct' else a/2
    label=nominal
    if mode=='unsupported':label='存货总额'
    elif mode=='restricted':label='受限'+label
    elif mode=='subset':label='其中：'+label
    elif mode=='gross_annotation':label+='（账面余额）'
    elif mode=='scope_annotation':label+='（母公司口径）'
    elif mode=='unknown_annotation':label+='（合成未解释分类）'
    elif mode=='incomplete_total':label=label+'的一部分'
    elif mode=='attribution':label='归属于母公司所有者权益总额'
    owner='其他公司合并' if mode=='foreign' else '发行人母公司' if mode=='scope' else '发行人合并'
    if mode=='no_population':owner='发行人'
    if transform=='alias':owner='本公司合并'
    if mode=='opaque_owner':owner=x.data['target']['issuer_name']+'合并'
    text=f'截至{point(end)}，{owner}{label}为{value:,.{precision}f}{unit}。公司于{point(old)}签署文件。'
    body=x.original._element.body;body.remove(p._p);body.insert(len(body)-1,p._p);p.text=text
    if transform=='width':
        for doc in (x.original,x.source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    return x,a,canonical,p


class FormalTotalCitationTests(unittest.TestCase):
    def test_raw_formal_totals_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for pair in PAIRS:
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,pair=pair,case=case):
                        x,amount,canonical,p=prepared(transform,case,pair);sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name']);before=serialized(x.original._element)
                        rows=[r for r in reader.certify(x.original._element) if r['kind']=='prose'];self.assertEqual(len(rows),1)
                        self.assertIsNotNone(rows[0]['key']);self.assertEqual(rows[0]['key'][2],canonical);self.assertEqual(rows[0]['key'][7],'account');self.assertEqual(rows[0]['key'][3],())
                        if case=='correct':self.assertEqual(rows[0]['review'],'independently_verified')
                        elif case=='update':self.assertEqual(rows[0]['review'],'independent_value_mismatch')
                        else:self.assertNotEqual(rows[0]['review'],'independently_verified')
                        self.assertEqual(before,serialized(x.original._element))

    def test_existing_primary_equity_proposal_is_independently_reviewed_and_reversible(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,amount,canonical,p=prepared(transform,case);plan=document_plan(x);original=copy.deepcopy(x.original._element);sources=from_fixture(x);stream=BytesIO();x.original.save(stream);sources['baseline']={'name':'original.docx','content':stream.getvalue()};ids=[z['id'] for z in plan['positions']]
                    before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    if case=='update':
                        prose=[z for z in report['positions'] if z['kind']=='prose'];self.assertTrue(prose);self.assertTrue(all(z['verdict']=='correct' for z in prose),[(z['verdict'],z.get('reason')) for z in prose]);self.assertEqual([v['value'] for v in f.prose_amounts(f.paragraph_text(p._p))],[amount])
                    else:self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(ids,[z['id'] for z in report['positions']]);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(saved,serialized(x.original._element))

    def test_nominal_suffix_cannot_erase_members_measures_scopes_or_foreign_owners(self):
        for transform in ('identity','rename','unit','quarter','half'):
            for mode in ('unsupported','restricted','subset','gross_annotation','scope_annotation','unknown_annotation','incomplete_total','foreign','scope','attribution','no_population'):
                with self.subTest(transform=transform,mode=mode):
                    x,_,_,_=prepared(transform,'correct',mode=mode);sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name']);before=serialized(x.original._element)
                    rows=[r for r in reader.certify(x.original._element) if r['kind']=='prose'];self.assertTrue(rows);self.assertTrue(all(r['review']!='independently_verified' for r in rows))
                    self.assertEqual(before,serialized(x.original._element))

    def test_all_rmb_units_and_opaque_legal_owner_keep_the_typed_total(self):
        for transform,mode in (('identity','normal'),('unit','normal'),('yuan','normal'),('identity','opaque_owner')):
            with self.subTest(transform=transform,mode=mode):
                x,_,canonical,_=prepared(transform,'correct',mode=mode);sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                self.assertEqual(len(rows),1);self.assertIsNotNone(rows[0]['key']);self.assertEqual(rows[0]['key'][2],canonical);self.assertEqual(rows[0]['review'],'independently_verified')

    def test_incomplete_possible_source_total_cannot_be_ignored_as_corroboration(self):
        for mode in ('missing_scope','missing_date','opaque_annotation','zero_conflict','other_period','other_scope','other_measure','other_owner'):
            with self.subTest(mode=mode):
                x,amount,_,_=prepared(case='correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='万元'
                old=str(int(end[:4])-5)+end[4:];label='所有者权益总额';owner='发行人合并';date=point(end);value=amount*2
                if mode in ('missing_scope','other_period','zero_conflict'):owner='发行人'
                if mode=='missing_date':date=''
                if mode=='opaque_annotation':label+='（合成未解释分类）'
                if mode=='zero_conflict':value=Decimal(0)
                if mode=='other_period':date=point(old)
                if mode=='other_scope':owner='发行人母公司'
                if mode=='other_measure':label+='（账面余额）'
                if mode=='other_owner':owner='虚构外部公司有限公司合并'
                x.source.add_paragraph((('截至'+date+'，') if date else '')+f'{owner}{label}为{value:,.2f}{unit}。')
                sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose'];self.assertEqual(len(rows),1)
                if mode.startswith('other_'):self.assertEqual(rows[0]['review'],'independently_verified')
                else:self.assertNotEqual(rows[0]['review'],'independently_verified')

    def test_nominal_scalar_requires_a_unique_literal_point_date(self):
        # Failure class: a new total noun must not inherit the legacy scalar
        # parser's last-date shortcut when one amount follows multiple points.
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for separator in ('、','及','和'):
                with self.subTest(transform=transform,separator=separator):
                    x,_,_,p=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];earlier=str(int(end[:4])-1)+end[4:]
                    p.text=p.text.replace('截至'+point(end),'截至'+point(earlier)+separator+point(end),1)
                    sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(rows),1);self.assertNotEqual(rows[0]['review'],'independently_verified')

    def test_ambiguous_source_scalar_does_not_create_a_single_period_total(self):
        # An otherwise missing aggregate is not supplied by an ambiguous
        # two-date/one-amount source claim, even when its value matches.
        for transform in ('identity','rename','unit','annual','quarter','half'):
            with self.subTest(transform=transform):
                x,amount,canonical,_=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];earlier=str(int(end[:4])-1)+end[4:]
                for table in x.source.tables:
                    for row in list(table.rows):
                        if any(f.account(cell.text)==canonical for cell in row.cells):table._tbl.remove(row._tr)
                unit='亿元' if transform=='unit' else '万元'
                x.source.add_paragraph(f'截至{point(earlier)}及{point(end)}，发行人合并所有者权益总额为{amount:,.2f}{unit}。')
                sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                self.assertEqual(len(rows),1);self.assertNotEqual(rows[0]['review'],'independently_verified')
    def test_new_total_cannot_borrow_neighbor_owner_or_population(self):
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for side in ('target','source'):
                for mode in ('bare','borrowed_scope','borrowed_owner'):
                    with self.subTest(transform=transform,side=side,mode=mode):
                        x,amount,canonical,p=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                        prefix={'bare':'','borrowed_scope':'发行人','borrowed_owner':'合并'}[mode]
                        text=f'截至{point(end)}，虚构外部公司有限公司合并辅助项目为{amount*3:,.2f}{unit}，{prefix}所有者权益总额为{amount:,.2f}{unit}。'
                        if side=='target':p.text=text
                        else:
                            for table in x.source.tables:
                                for row in list(table.rows):
                                    if any(f.account(cell.text)==canonical for cell in row.cells):table._tbl.remove(row._tr)
                            x.source.add_paragraph(text)
                        sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                        self.assertEqual(len(rows),2 if side=='target' else 1);self.assertNotEqual(rows[-1]['review'],'independently_verified')

    def test_explicit_total_issuer_and_population_are_local_to_each_predicate(self):
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for side in ('target','source'):
                with self.subTest(transform=transform,side=side):
                    x,amount,canonical,p=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                    text=f'截至{point(end)}，虚构外部公司有限公司母公司辅助项目为{amount*3:,.2f}{unit}，发行人合并所有者权益总额为{amount:,.2f}{unit}。'
                    if side=='target':p.text=text
                    else:
                        for table in x.source.tables:
                            for row in list(table.rows):
                                if any(f.account(cell.text)==canonical for cell in row.cells):table._tbl.remove(row._tr)
                        x.source.add_paragraph(text)
                    sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(rows),2 if side=='target' else 1);self.assertEqual(rows[-1]['review'],'independently_verified')

    def test_quoted_or_generic_company_total_has_no_new_issuer_authority(self):
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for side in ('target','source'):
                for mode in ('generic_company','foreign_quote'):
                    with self.subTest(transform=transform,side=side,mode=mode):
                        x,amount,canonical,p=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                        text=(f'截至{point(end)}，虚构外部公司有限公司合并辅助项目为{amount*3:,.2f}{unit}，公司合并所有者权益总额为{amount:,.2f}{unit}。' if mode=='generic_company' else
                              f'虚构外部公司有限公司的资料载明：“截至{point(end)}，本公司合并所有者权益总额为{amount:,.2f}{unit}。”')
                        if side=='target':p.text=text
                        else:
                            for table in x.source.tables:
                                for row in list(table.rows):
                                    if any(f.account(cell.text)==canonical for cell in row.cells):table._tbl.remove(row._tr)
                            x.source.add_paragraph(text)
                        sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                        self.assertTrue(rows);self.assertNotEqual(rows[-1]['review'],'independently_verified')

    def test_subset_prefix_remains_a_veto_to_new_typed_totals(self):
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for side in ('target','source'):
                with self.subTest(transform=transform,side=side):
                    x,amount,canonical,p=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                    text=f'其中：截至{point(end)}，发行人合并所有者权益总额为{amount:,.2f}{unit}。'
                    if side=='target':p.text=text
                    else:
                        for table in x.source.tables:
                            for row in list(table.rows):
                                if any(f.account(cell.text)==canonical for cell in row.cells):table._tbl.remove(row._tr)
                        x.source.add_paragraph(text)
                    sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(rows),1);self.assertNotEqual(rows[0]['review'],'independently_verified')
    def test_unowned_total_claims_cannot_disappear_beside_complete_issuer_source(self):
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for mode in ('generic_company','unknown_prefix','omitted_owner','borrowed_other_scope'):
                with self.subTest(transform=transform,mode=mode):
                    x,amount,_,_=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                    prefix={'generic_company':'公司合并','unknown_prefix':'相关主体合并','omitted_owner':'合并','borrowed_other_scope':'发行人'}[mode]
                    lead=(f'虚构外部公司有限公司母公司辅助项目为{amount*3:,.2f}{unit}，' if mode=='borrowed_other_scope' else '')
                    x.source.add_paragraph(f'截至{point(end)}，{lead}{prefix}所有者权益总额为{amount*2:,.2f}{unit}。')
                    sources=from_fixture(x);rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(rows),1);self.assertNotEqual(rows[0]['review'],'independently_verified')

    def test_opaque_declared_issuer_spelling_keeps_explicit_total_ownership(self):
        x,_,canonical,_=prepared('width','correct',mode='opaque_owner');sources=from_fixture(x)
        rows=[r for r in OriginalReviewer(sources['materials'],sources['issuer_name']).certify(x.original._element) if r['kind']=='prose']
        self.assertEqual(len(rows),1);self.assertIsNotNone(rows[0]['key']);self.assertEqual(rows[0]['key'][2],canonical);self.assertEqual(rows[0]['review'],'independently_verified')

    def test_unknown_source_publisher_retains_possible_counterevidence(self):
        # Failure class: a separate source without publisher evidence was
        # wrongly considered a proven different owner. Roundtrip real bytes
        # so the test cannot pass on an unmodified deepcopy of a DOCX part.
        from docx import Document
        for transform in ('identity','rename','unit','annual','quarter','half'):
            for owner in ('unknown','distinct'):
                with self.subTest(transform=transform,owner=owner):
                    x,amount,_,_=prepared(transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];unit='亿元' if transform=='unit' else '万元'
                    stream=BytesIO();x.source.save(stream);extra=Document(BytesIO(stream.getvalue()))
                    for child in list(extra._element.body):
                        if child.tag!=f.q('sectPr'):extra._element.body.remove(child)
                    prefix='公司合并' if owner=='unknown' else '虚构外部公司有限公司合并'
                    extra.add_paragraph(f'截至{point(end)}，{prefix}所有者权益总额为{amount*2:,.2f}{unit}。')
                    stream=BytesIO();extra.save(stream);content=stream.getvalue();actual=Document(BytesIO(content))
                    self.assertEqual(len(actual.tables),0);self.assertEqual(len(actual.paragraphs),1);self.assertEqual(actual.paragraphs[0].text,extra.paragraphs[0].text)
                    sources=from_fixture(x);sources['materials'].append({'name':'unattributed-notes.docx','content':content})
                    reader=OriginalReviewer(sources['materials'],sources['issuer_name']);rows=[r for r in reader.certify(x.original._element) if r['kind']=='prose']
                    self.assertEqual(len(rows),1)
                    if owner=='unknown':
                        self.assertEqual(len(reader.incomplete_nominal_claims),1);self.assertIsNone(reader.incomplete_nominal_claims[0]['owner']);self.assertNotEqual(rows[0]['review'],'independently_verified')
                    else:self.assertEqual(rows[0]['review'],'independently_verified')
