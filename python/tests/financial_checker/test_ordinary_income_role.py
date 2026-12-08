"""Draft: independent ordinary-income statement role evidence is not a bare alias.
Origin: target total-revenue identity differs only by concept from the raw ordinary
statement's sole aggregate operating-revenue line; all other source dimensions match.
"""
import copy,unittest,unicodedata
from decimal import Decimal
from docx.table import Table
from financial_checker.test_statement_item_identity import probe
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_review as v


def fixture(case='update',transform='identity',mode='ordinary'):
    x,col,name,amount,_=probe('income',transform,'correct');end=x.data['target']['details']['target_reporting_periods'][0]['end'];y,m,_=end.split('-');coverage=f'{y}年1-{int(m)}月';label=1-col
    for doc in (x.original,x.source):doc.tables[0].cell(0,col).text=coverage
    x.original.tables[0].cell(1,label).text='营业总收入';x.original.tables[0].cell(1,col).text=str(amount/2 if case=='update' else amount)
    t=x.source.tables[0];t.cell(1,label).text='七、营业收入'
    row=t.add_row();row.cells[label].text='减：营业成本';row.cells[col].text=str(amount/2)
    row=t.add_row();row.cells[label].text='九、营业利润';row.cells[col].text=str(amount/2)
    if case=='missing':t.cell(1,col).text=''
    if mode=='no_hierarchy':t.cell(1,label).text='营业收入'
    elif mode=='no_closing':t._tbl.remove(t.rows[-1]._tr)
    elif mode=='no_subtraction':t.cell(2,label).text='其他项目'
    elif mode=='extra_revenue':
        row=t.add_row();row.cells[label].text='另一合成收入';row.cells[col].text=str(amount/7)
    elif mode=='note':x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('利润表','利润表附注明细')
    elif mode=='explicit_total':
        row=t.add_row();row.cells[label].text='三、营业总收入';row.cells[col].text=str(amount*2);x.original.tables[0].cell(1,col).text=str(amount*2)
    elif mode=='missing_period':t.cell(0,col).text='金额'
    elif mode=='parent_missing_period':
        t.cell(0,col).text='金额';x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('合并','母公司')
    if mode in ('subset_closing','closing_child','flat_closing_child'):
        if mode!='closing_child':
            t.cell(1,label).text='营业收入';t.cell(3,label).text='其中：营业利润' if mode=='subset_closing' else '营业利润'
        if mode!='subset_closing':
            from lxml import etree as E
            props=E.SubElement(t.cell(3,label).paragraphs[0]._p,v.q('pPr'));E.SubElement(props,v.q('ind'),{v.q('left'):'420'})
    if mode=='outlined_subset_closing':
        t.cell(1,label).text='  七、营业收入';t.cell(3,label).text='  九、其中：营业利润'
    if mode in ('hidden_parent','numeric_parent'):
        from lxml import etree as E
        for i in (1,3):
            props=E.SubElement(t.cell(i,label).paragraphs[0]._p,v.q('pPr'));E.SubElement(props,v.q('ind'),{v.q('left'):'420'})
        row=t.add_row();row.cells[label].text='合成业务范围';row.cells[col].text='' if mode=='hidden_parent' else str(amount/7);t._tbl.insert(t._tbl.index(t.rows[1]._tr),row._tr)
    if transform=='rows':
        rows=t._tbl.findall(v.q('tr'))
        if len(rows)>3:t._tbl.insert(t._tbl.index(rows[1]),rows[-1])
    if transform=='ordinal':
        t.cell(1,label).text='（七）营业收入'
        for row in t.rows:
            if '营业利润' in row.cells[label].text:row.cells[label].text='（九）营业利润'
    if transform=='width':
        for doc in (x.source,x.original):
            for node in doc._element.iter(v.q('t')):
                if node.text:node.text=node.text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
    if case=='ambiguous':
        clone=copy.deepcopy(t._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        cells=Table(clone,x.source._body)
        for row in cells.rows:
            if '营业收入' in row.cells[label].text:row.cells[col].text=str(amount*3)
    return x,amount


class OrdinaryToplineTests(unittest.TestCase):
    def test_role_proof_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,amount=fixture(case,transform);s=from_fixture(x);reader=v.OriginalReviewer(s['materials'],s['issuer_name']);found=reader.certify(x.original._element);self.assertEqual(len(found),1)
                    if case=='update':self.assertEqual(found[0]['review'],'independent_value_mismatch')
                    elif case=='correct':self.assertEqual(found[0]['review'],'independently_verified')
                    else:self.assertNotEqual(found[0]['review'],'independently_verified')

    def test_missing_format_evidence_never_creates_a_total_alias(self):
        for mode in ('no_hierarchy','no_closing','no_subtraction','extra_revenue','note','subset_closing','closing_child','flat_closing_child','outlined_subset_closing','hidden_parent','numeric_parent'):
            with self.subTest(mode=mode):
                x,_=fixture('correct',mode=mode);s=from_fixture(x);found=v.OriginalReviewer(s['materials'],s['issuer_name']).certify(x.original._element);self.assertTrue(found);self.assertTrue(all(r['review']!='independently_verified' for r in found))

    def test_explicit_total_and_its_operating_component_are_not_collapsed(self):
        x,_=fixture('correct',mode='explicit_total');s=from_fixture(x);found=v.OriginalReviewer(s['materials'],s['issuer_name']).certify(x.original._element);self.assertEqual(len(found),1);self.assertEqual(found[0]['review'],'independently_verified')

    def test_incomplete_ordinary_peer_vetoes_only_a_possible_same_population(self):
        for mode in ('missing_period','parent_missing_period'):
            with self.subTest(mode=mode):
                x,_=fixture('correct');peer,_=fixture('correct',mode=mode);a=from_fixture(x);b=from_fixture(peer);r=v.OriginalReviewer([*a['materials'],*[{**m,'name':'peer-'+m['name']} for m in b['materials']]],a['issuer_name']);found=r.certify(x.original._element);self.assertEqual(found[0]['review']=='independently_verified',mode=='parent_missing_period')

    def test_unproven_format_peer_cannot_be_ignored_when_total_equivalence_is_possible(self):
        for mode in ('no_hierarchy','no_closing','no_subtraction'):
            with self.subTest(mode=mode):
                x,_=fixture('correct');peer,_=fixture('correct',mode=mode);a=from_fixture(x);b=from_fixture(peer);r=v.OriginalReviewer([*a['materials'],*[{**m,'name':'peer-'+m['name']} for m in b['materials']]],a['issuer_name']);found=r.certify(x.original._element);self.assertEqual(len(found),1);self.assertNotEqual(found[0]['review'],'independently_verified')

    def test_proven_ordinary_and_explicit_total_sources_keep_real_conflicts(self):
        x,_=fixture('correct');peer,_=fixture('correct',mode='explicit_total');a=from_fixture(x);b=from_fixture(peer);r=v.OriginalReviewer([*a['materials'],*[{**m,'name':'peer-'+m['name']} for m in b['materials']]],a['issuer_name']);found=r.certify(x.original._element);self.assertEqual(len(found),1);self.assertEqual(found[0]['review'],'independent_source_conflict')

    def test_incomplete_blank_or_dash_peer_cannot_vanish(self):
        for literal in ('','—'):
            for mode in ('missing_period','parent_missing_period'):
                with self.subTest(state=literal,mode=mode):
                    x,_=fixture('correct');peer,_=fixture('correct',mode=mode);peer.source.tables[0].cell(1,1).text=literal
                    a=from_fixture(x);b=from_fixture(peer);r=v.OriginalReviewer([*a['materials'],*[{**m,'name':'peer-'+m['name']} for m in b['materials']]],a['issuer_name']);found=r.certify(x.original._element);self.assertEqual(len(found),1);self.assertEqual(found[0]['review']=='independently_verified',mode=='parent_missing_period')

    def test_source_equivalence_does_not_promote_a_target_child_to_whole(self):
        from lxml import etree as E
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x,_=fixture('correct',transform);t=x.original.tables[0];label=next(i for i,c in enumerate(t.rows[1].cells) if c.text=='营业总收入');props=E.SubElement(t.cell(1,label).paragraphs[0]._p,v.q('pPr'));E.SubElement(props,v.q('ind'),{v.q('left'):'420'});r=t.add_row();r.cells[label].text='合成业务范围';r.cells[1-label].text='';t._tbl.insert(t._tbl.index(t.rows[1]._tr),r._tr)
                s=from_fixture(x);found=[r for r in v.OriginalReviewer(s['materials'],s['issuer_name']).certify(x.original._element) if r.get('account')=='营业总收入'];self.assertEqual(len(found),1);self.assertNotEqual(found[0]['review'],'independently_verified')

    def test_equal_nonzero_indentation_still_proves_peers(self):
        from lxml import etree as E
        for flat in (False,True):
            with self.subTest(flat=flat):
                x,_=fixture('correct');t=x.source.tables[0]
                for i,label in ((1,'营业收入'),(3,'营业利润')):
                    if flat:t.cell(i,0).text=label
                    props=E.SubElement(t.cell(i,0).paragraphs[0]._p,v.q('pPr'));E.SubElement(props,v.q('ind'),{v.q('left'):'420'})
                s=from_fixture(x);found=v.OriginalReviewer(s['materials'],s['issuer_name']).certify(x.original._element);self.assertEqual(found[0]['review'],'independently_verified')

    def test_uniform_flat_account_axis_has_the_same_observed_format(self):
        x,_=fixture('correct');t=x.source.tables[0]
        for row in t.rows:
            for cell in row.cells:
                if '营业收入' in cell.text:cell.text='营业收入'
                elif '营业利润' in cell.text:cell.text='营业利润'
        s=from_fixture(x);found=v.OriginalReviewer(s['materials'],s['issuer_name']).certify(x.original._element);self.assertEqual(len(found),1);self.assertEqual(found[0]['review'],'independently_verified')

if __name__=='__main__':unittest.main()
