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
    def test_duplicate_current_columns_do_not_choose_a_history_cell(self):
        from io import BytesIO
        from docx import Document
        x,col,amount,plan,original,sources,name,new=fixture()
        baseline=Document(BytesIO(sources['baseline']['content']))
        end=x.data['target']['details']['target_reporting_periods'][0]['end']
        prior=str(int(end[:4])-1)+end[4:]
        header=x.original.tables[0].cell(0,col).text
        for doc in (baseline,x.original,x.source):
            table=doc.tables[0];table.add_column(table.columns[-1].width)
            table.cell(0,2).text=prior;table.cell(1,2).text=str(amount)
        for ri,value in ((0,header),(1,str(amount*2))):
            p=x.original.tables[0].cell(ri,2).paragraphs[0]._p
            Patcher(x.original._element,True,AUTHOR).patch(p,f.paragraph_text(p),value)
            x.source.tables[0].cell(ri,2).text=value
        stream=BytesIO();baseline.save(stream);sources['baseline']['content']=stream.getvalue();sources.update(from_fixture(x))
        before=serialized(x.original._element)
        f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(before,serialized(x.original._element))

    def test_unmatched_period_is_pending_and_never_uses_the_new_account_value(self):
        from io import BytesIO
        from docx import Document
        x,col,amount,plan,original,sources,name,new=fixture()
        baseline=Document(BytesIO(sources['baseline']['content']))
        end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4])
        old_period=str(year-1)+end[4:];new_period=str(year+1)+end[4:]
        for doc in (baseline,x.original,x.source):
            table=doc.tables[0];table.add_column(table.columns[-1].width)
            table.cell(0,2).text=old_period
            table.cell(1,2).text=str(amount*4)
        for ri,value in ((0,new_period),(1,str(amount*8))):
            p=x.original.tables[0].cell(ri,2).paragraphs[0]._p
            Patcher(x.original._element,True,AUTHOR).patch(p,f.paragraph_text(p),value)
            x.source.tables[0].cell(ri,2).text=value
        stream=BytesIO();baseline.save(stream);sources['baseline']['content']=stream.getvalue()
        original=copy.deepcopy(baseline._element);sources.update(from_fixture(x))
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        rows=f.table_layout(x.original.tables[0]._tbl)
        restored=[row for row in rows[1:] if row[0]['text']==name]
        self.assertEqual(len(restored),1)
        self.assertEqual(f.decimal(restored[0][col]['text']),amount)
        self.assertEqual(restored[0][2]['text'],'待核')
        self.assertNotEqual(f.summary(report)['status'],'passed')
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
        saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(saved,serialized(x.original._element))

    def test_independent_reviewer_rejects_tampered_restoration(self):
        from unittest.mock import patch
        for mode in ('value','label','author','source','untracked_original'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources,name,new=fixture()
                before=serialized(x.original._element)
                # Mutate the proposal between planning and the independent
                # transaction review. The planner's claim grants no authority.
                from bondbuddy_file_authoring import direct_financial_rows as rows
                prepare=rows.prepare
                def tamper(left,right,reviewer,author):
                    result=prepare(left,right,reviewer,author)
                    self.assertTrue(result)
                    table=right.find(f.q('body')).find(f.q('tbl'))
                    inserted=next(row for row in table.findall(f.q('tr')) if row.find(f.q('trPr')+'/'+f.q('ins')) is not None)
                    if mode=='author':inserted.find(f.q('trPr')+'/'+f.q('ins')).set(f.q('author'),'Another synthetic author')
                    elif mode=='source':
                        for record in reviewer.index.values():
                            for item in record:item['value']*=Decimal(7)
                    elif mode=='untracked_original':
                        reviewer.retention_original.find(f.q('body')).find(f.q('tbl')).findall(f.q('tr'))[1].findall(f.q('tc'))[col].find(f.q('p')).find(f.q('r')).find(f.q('t')).text='1'
                    else:
                        cell=inserted.findall(f.q('tc'))[col if mode=='value' else 1-col]
                        p=cell.find(f.q('p'))
                        text=list(p.iter(f.q('t')))
                        self.assertTrue(text)
                        for node in text:node.text=''
                        text[0].text=str(amount*7) if mode=='value' else '无关合成概念'
                    return result
                with patch.object(rows,'prepare',tamper):f.repair_document(x.original._element,plan,AUTHOR,sources)
                self.assertEqual(before,serialized(x.original._element))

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
