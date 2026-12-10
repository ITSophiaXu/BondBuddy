"""C24 tests-first: provenance markers must not pollute structural XML signatures.

C23 gate tracing found a false lineage veto around unchanged merged metadata.
Only synthetic documents are used; actual structural edits must still veto.
"""
import copy,unittest
from io import BytesIO
from docx import Document
from financial_checker.fixtures import TRANSFORMS
from financial_checker.raw_sources import from_fixture
from financial_checker.test_repurposed_original_rows import fixture,AUTHOR
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import signature,resolve_revisions


def merged_fixture(transform='identity',case='update'):
    x,col,amount,plan,original,sources,name,new=fixture(transform,case)
    baseline=Document(BytesIO(sources['baseline']['content']))
    for doc in (baseline,x.original,x.source):
        row=doc.tables[0].add_row();row.cells[0].merge(row.cells[1]).text='合成报表编制说明'
    stream=BytesIO();baseline.save(stream);sources['baseline']['content']=stream.getvalue();sources.update(from_fixture(x))
    return x,col,amount,plan,copy.deepcopy(baseline._element),sources,name,new


class RowOriginNamespaceTests(unittest.TestCase):
    def test_merged_metadata_row_does_not_change_whole_row_lineage(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,col,amount,plan,original,sources,name,new=merged_fixture(transform,case)
                    before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    if case=='update':
                        rows=f.table_layout(x.original.tables[0]._tbl)
                        found=[row for row in rows[1:] if len(row)>1-col and row[1-col]['text']==name]
                        self.assertEqual(len(found),1);self.assertEqual(f.decimal(found[0][col]['text']),amount)
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    else:self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    accepted=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(accepted,serialized(x.original._element))

    def test_actual_structural_changes_still_veto_history_restoration(self):
        for transform in ('identity','columns','unit'):
            for mode in ('merged_width','grid_width'):
                with self.subTest(transform=transform,mode=mode):
                    x,col,amount,plan,original,sources,name,new=merged_fixture(transform)
                    table=x.original.tables[0]._tbl
                    if mode=='merged_width':
                        table.findall(f.q('tr'))[-1].find(f.q('tc')+'/'+f.q('tcPr')+'/'+f.q('gridSpan')).set(f.q('val'),'3')
                    else:table.find(f.q('tblGrid')+'/'+f.q('gridCol')).set(f.q('w'),'1')
                    before=serialized(x.original._element)
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(report.get('original_retention',{}).get('restored',0),0)


if __name__=='__main__':unittest.main()
