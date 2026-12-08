"""C7 tests-first: accepted financial semantics retain raw XML coordinates.

Origin: C6 diagnosis found independent accepted-view row/block indexes used
against the original tracked document after structural deletions.
"""
import copy,unittest
from decimal import Decimal
from lxml import etree as E
from .fixtures import TRANSFORMS
from .test_statement_item_identity import probe,locked
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import scan,OriginalReviewer
from bondbuddy_file_authoring.word_patch import serialized,Patcher

AUTHOR='Synthetic physical observations'


def deleted(node,kind):
    if kind=='p':
        props=node.find(f.q('pPr'))
        if props is None:props=E.Element(f.q('pPr'));node.insert(0,props)
        run=E.SubElement(props,f.q('rPr'));E.SubElement(run,f.q('del'),{f.q('author'):AUTHOR,f.q('id'):'501'})
    else:
        props=node.find(f.q('trPr'))
        if props is None:props=E.Element(f.q('trPr'));node.insert(0,props)
        E.SubElement(props,f.q('del'),{f.q('author'):AUTHOR,f.q('id'):'502'})


def setup(transform,case,kind):
    x,col,name,amount,before=probe('balance',transform,case)
    if kind=='row':
        table=x.original.tables[0];extra=table.add_row();extra.cells[1-col].text='项目';extra.cells[col].text='' # deleted repeated-label/spacer row, not a monetary header
        table._tbl.insert(table._tbl.index(table.rows[1]._tr),extra._tr)
    elif kind=='table':
        table=x.original.add_table(rows=1,cols=1);table.cell(0,0).text='合成已删除表格'
        body=x.original._element.body;body.insert(body.index(x.original.paragraphs[-1]._p),table._tbl)
    plan=locked(x)
    if kind=='paragraph':deleted(x.original.paragraphs[0]._p,'p')
    elif kind=='row':deleted(x.original.tables[0].rows[1]._tr,'row')
    else:deleted(x.original.tables[0].rows[0]._tr,'row')
    return x,col,name,amount,before,plan


class PhysicalObservationTests(unittest.TestCase):
    def test_four_cases_and_transformations_keep_raw_coordinates_after_deletions(self):
        for kind in ('paragraph','row','table'):
            for transform in TRANSFORMS:
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(kind=kind,transform=transform,case=case):
                        x,col,name,amount,before,plan=setup(transform,case,kind)
                        body=x.original._element.body
                        target=next(t for t in x.original.tables if any(name in c.text for row in t.rows for c in row.cells))
                        raw_block=body.index(target._tbl)
                        raw_row=next(i for i,row in enumerate(target.rows) if name in row.cells[1-col].text)
                        saved=serialized(x.original._element)
                        records=[r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r.get('account')==name]
                        self.assertEqual(len(records),1)
                        self.assertEqual((records[0]['block'],records[0]['row'],records[0]['cell']),(raw_block,raw_row,col))
                        self.assertEqual(saved,serialized(x.original._element),'scanning must not add markers to the real document')
                        report=f.repair_document(x.original._element,plan,AUTHOR,from_fixture(x))
                        target=x.original._element.body[raw_block]
                        actual=Decimal(f.paragraph_text(target.findall(f.q('tr'))[raw_row].findall(f.q('tc'))[col].find(f.q('p'))).replace(',',''))
                        self.assertEqual(actual,amount if case in ('update','correct') else before)
                        if case=='update':self.assertTrue(any(g['status']=='committed' for g in report['groups']))

    def test_a_deleted_financial_predecessor_does_not_redirect_independent_review(self):
        x,col,name,amount,before,plan=setup('identity','update','row')
        x.original.tables[0].rows[1].cells[1-col].text='合成已删除财务类别'
        candidate=copy.deepcopy(x.original._element);body=candidate.find(f.q('body'))
        block=next(i for i,n in enumerate(body) if n.tag==f.q('tbl'))
        node=body[block].findall(f.q('tr'))[2].findall(f.q('tc'))[col].find(f.q('p'))
        Patcher(candidate,True,AUTHOR).patch(node,f.paragraph_text(node),format(amount,'f'))
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        passed,reason,count=reviewer.check(x.original._element,candidate,{block})
        self.assertTrue(passed)
        self.assertEqual(count,1)

    def test_wrong_value_after_a_deleted_prefix_is_rejected_at_its_real_block(self):
        x,col,name,amount,before,plan=setup('identity','correct','paragraph')
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        candidate=copy.deepcopy(x.original._element);body=candidate.find(f.q('body'))
        block=next(i for i,n in enumerate(body) if n.tag==f.q('tbl'))
        node=body[block].findall(f.q('tr'))[1].findall(f.q('tc'))[col].find(f.q('p'))
        Patcher(candidate,True,AUTHOR).patch(node,f.paragraph_text(node),format(amount*3,'f'))
        passed,reason,count=reviewer.check(x.original._element,candidate,{block})
        self.assertFalse(passed)
        self.assertEqual(reason,'independent_value_mismatch')

    def test_model_supplied_coordinate_markers_never_override_physical_nodes(self):
        x,col,name,amount,before,plan=setup('identity','correct','row')
        for node in x.original._element.iter():node.set('{urn:bondbuddy:independent-physical-origin}block','0');node.set('{urn:bondbuddy:independent-physical-origin}row','0');node.set('{urn:bondbuddy:independent-physical-origin}cell','0')
        record=next(r for r in scan(x.original._element,x.data['target']['issuer_name'],target=True) if r.get('account')==name)
        self.assertEqual((record['block'],record['row'],record['cell']),(x.original._element.body.index(x.original.tables[0]._tbl),2,col))


if __name__=='__main__':unittest.main()
