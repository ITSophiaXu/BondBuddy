"""Draft C18 tests: original table-local flow coverage plus strict scoped headers.
Origin: source has explicit interval immediately before a flow statement, after
an earlier statement; a global-only date reader cannot bind its relative columns.
"""
import copy,unittest,unicodedata
from decimal import Decimal
from docx import Document
from financial_checker.test_statement_item_identity import probe
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_review as v
from bondbuddy_file_authoring.word_patch import serialized


def fixture(case='update',transform='identity',mode='valid'):
    x,col,name,amount,_=probe('income',transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];y,m,d=end.split('-');start=f'{y}-01-01';period=f'{y}年1-{int(m)}月';unit='亿元' if transform=='unit' else '万元'
    if mode=='non_ytd':period=f'{y}年2-{int(m)}月'
    doc=Document();doc.add_paragraph('编制单位：'+x.data['target']['issuer_name']);doc.add_paragraph(f'截至{y}年{int(m)}月{int(d)}日');doc.add_paragraph('合并资产负债表 单位：'+unit)
    t=doc.add_table(rows=2,cols=2);t.cell(0,0).text='项目';t.cell(0,1).text='期末';t.cell(1,0).text='资产总计';t.cell(1,1).text=str(amount*7)
    doc.add_paragraph('利润表')
    coverage=period if case!='missing' else f'{y}年{int(m)}月{int(d)}日'
    doc.add_paragraph(coverage)
    if case=='ambiguous':doc.add_paragraph(f'{y}年2-{int(m)}月' if int(m)>1 else str(int(y)-1)+'年1-12月')
    if mode=='unknown_caption':doc.add_paragraph('另一个用途未声明的表格')
    doc.add_paragraph('编制单位：'+x.data['target']['issuer_name']);doc.add_paragraph('单位：'+unit)
    table=doc.add_table(rows=2,cols=5);headers=['项目','本期\n母公司','本期\n合并','上期\n母公司','上期\n合并']
    if mode=='malformed_scope':headers[2]='本期/合并/母公司'
    for cell,value in zip(table.rows[0].cells,headers):cell.text=value
    for cell,value in zip(table.rows[1].cells,[name,str(amount*3),str(amount),str(amount*5),str(amount*2)]):cell.text=value
    if mode=='no_axis':table.cell(0,0).text='客户单位'
    if transform=='columns':
        for row in table._tbl.findall(v.q('tr')):row.append(row.findall(v.q('tc'))[0])
    if transform=='ordinal':table.cell(1,0).text='（一）'+name
    if transform=='width':
        for node in doc._element.iter(v.q('t')):
            if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    x.source=doc;x.original.tables[0].cell(0,col).text=period
    if case=='update':x.original.tables[0].cell(1,col).text=str(amount/2)
    return x,amount


class LocalFlowCoverageTests(unittest.TestCase):
    def test_explicit_table_interval_four_cases_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,amount=fixture(case,transform);sources=from_fixture(x);reader=v.OriginalReviewer(sources['materials'],sources['issuer_name']);found=[r for r in reader.certify(x.original._element) if r['kind']=='cell'];self.assertEqual(len(found),1)
                    if case=='update':self.assertEqual(found[0]['review'],'independent_value_mismatch')
                    elif case=='correct':self.assertEqual(found[0]['review'],'independently_verified')
                    else:self.assertNotEqual(found[0]['review'],'independently_verified')

    def test_unrelated_caption_malformed_scope_and_entity_axes_cannot_supply_a_flow(self):
        for mode in ('unknown_caption','malformed_scope','no_axis'):
            with self.subTest(mode=mode):
                x,_=fixture('correct',mode=mode);sources=from_fixture(x);reader=v.OriginalReviewer(sources['materials'],sources['issuer_name']);found=reader.certify(x.original._element);self.assertTrue(found);self.assertTrue(all(r['review']!='independently_verified' for r in found))

    def test_explicit_non_ytd_current_interval_does_not_invent_a_prior_interval(self):
        x,_=fixture('correct',mode='non_ytd');sources=from_fixture(x);reader=v.OriginalReviewer(sources['materials'],sources['issuer_name']);found=reader.certify(x.original._element);self.assertEqual(len(found),1);self.assertEqual(found[0]['review'],'independently_verified')
        end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);self.assertTrue(any(k[9]==f'{year}-02-01' for k in reader.index));self.assertFalse(any(k[10][:4]==str(year-1) for k in reader.index))

    def test_ambiguous_local_coverage_peer_remains_possible_conflicting_evidence(self):
        x,_=fixture('correct');other,_=fixture('ambiguous');sources=from_fixture(x);peer=from_fixture(other)
        materials=[*sources['materials'],*[{**m,'name':'peer-'+m['name']} for m in peer['materials']]]
        reader=v.OriginalReviewer(materials,sources['issuer_name']);found=reader.certify(x.original._element);self.assertEqual(len(found),1);self.assertNotEqual(found[0]['review'],'independently_verified')

if __name__=='__main__':unittest.main()
