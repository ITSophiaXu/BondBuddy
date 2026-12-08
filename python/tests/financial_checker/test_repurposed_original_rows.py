"""Prospective next-class tests only; no implementation or real data."""
import copy,unittest
from decimal import Decimal
from financial_checker.test_original_retention import prepared,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f,direct_financial_review as v
from bondbuddy_file_authoring.word_patch import Patcher,serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


def fixture(transform='identity',case='update'):
    x,col,amount,_,original,sources=prepared(transform,'complete',case!='correct')
    name=f.table_layout(x.source.tables[0]._tbl)[1][1-col]['text'];new='新增'+name
    if case!='correct':
        node=x.original.tables[0].cell(1,1-col).paragraphs[0]._p
        Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),new)
        x.source.tables[0].cell(1,1-col).text=new;x.source.tables[0].cell(1,col).text=str(amount*2)
    if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if case=='ambiguous':
        from docx.table import Table
        clone=copy.deepcopy(x.source.tables[0]._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        Table(clone,x.source._body).cell(1,col).text=str(amount*3)
    plan=f.build_plan(x.data,[{'file':'original.docx','blocks':f.layout_document(original.find(f.q('body')))},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}])
    sources.update(from_fixture(x))
    return x,col,amount,plan,original,sources,name,new


class RepurposedOriginalRowTests(unittest.TestCase):
    def test_stronger_source_and_original_proof_is_required(self):
        for transform in ('identity','columns','unit'):
            for mode in ('no_original','other_author','original_refuted','unknown_new_scope'):
                with self.subTest(transform=transform,mode=mode):
                    x,col,amount,plan,original,sources,name,new=fixture(transform)
                    if mode=='no_original':sources.pop('baseline')
                    elif mode=='other_author':
                        for node in x.original.tables[0].cell(1,1-col)._tc.iter():
                            if node.tag in (f.q('ins'),f.q('del')):node.set(f.q('author'),'Another synthetic author')
                    elif mode=='original_refuted':
                        row=x.source.tables[0].add_row();row.cells[1-col].text=name;row.cells[col].text=str(amount*3)
                    else:x.source.paragraphs[-1].text=x.source.paragraphs[-1].text.replace('合并','母公司')
                    sources.update(from_fixture(x))
                    if mode=='original_refuted':
                        reader=v.OriginalReviewer(sources['materials'],sources['issuer_name'])
                        records=reader.observations(original,include_empty=True)
                        self.assertTrue(any(reader.verdict(r)=='independent_value_mismatch' for r in records))
                    before=serialized(x.original._element)
                    f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(before,serialized(x.original._element))

    def test_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,col,amount,plan,original,sources,name,new=fixture(transform,case)
                    before=serialized(x.original._element)
                    reader=v.OriginalReviewer(sources['materials'],sources['issuer_name'],sources.get('baseline_periods',[]))
                    certified=reader.certify(x.original._element)
                    if case=='update':self.assertTrue(any(r['review']=='independently_verified' for r in certified))
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    rows=f.table_layout(x.original.tables[0]._tbl)
                    original_rows=[r for r in rows[1:] if r[1-col]['text']==name]
                    if case=='update':
                        self.assertEqual(len(original_rows),1)
                        self.assertEqual(f.decimal(original_rows[0][col]['text']),amount)
                        current=[r for r in rows[1:] if r[1-col]['text']==new]
                        self.assertEqual(len(current),1);self.assertEqual(f.decimal(current[0][col]['text']),amount*2)
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    else:self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(saved,serialized(x.original._element))


if __name__=='__main__':unittest.main()
