"""C8 tests first: unnamed financial tables need unique structural purpose.

Origin: C6's missing baseline-correction funnel finds numeric observations in
financial chapters skipped solely because an independent caption is absent.
No observed client text or numeric answer is encoded in these probes.
"""
import copy,unittest
from decimal import Decimal
from io import BytesIO
from .fixtures import TRANSFORMS
from .test_original_retention import prepared,AUTHOR
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import Patcher,serialized


def unnamed(transform='identity',case='missing',chapter='financial',changed=True):
    x,col,amount,plan,original,sources=prepared(transform,case,False)
    x.original.paragraphs[-1].text='单位：'+('亿元' if transform=='unit' else '万元')
    x.original.paragraphs[-1].insert_paragraph_before('第一节 财务会计信息' if chapter=='financial' else '第一节 业务介绍')
    dummy=x.original.add_table(rows=1,cols=1);dummy.cell(0,0).text='无金额的结构说明';x.original.paragraphs[-1]._p.addprevious(dummy._tbl)
    original=copy.deepcopy(x.original._element);stream=BytesIO();x.original.save(stream)
    sources['baseline']={'name':'original.docx','content':stream.getvalue()}
    node=x.original.tables[-1].cell(1,col).paragraphs[0]._p
    if changed:Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),format(amount*2,'f'))
    if case=='complete':
        x.source.tables[0].cell(1,col).text=format(amount*2,'f');sources.update(from_fixture(x))
    return x,col,amount,plan,original,sources


class UnnamedFinancialTablesTests(unittest.TestCase):
    def test_four_scenarios_and_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,col,amount,plan,original,sources=unnamed(transform,'ambiguous' if case=='ambiguous' else 'missing',changed=case!='correct')
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    actual=Decimal(f.table_layout(x.original.tables[-1]._tbl)[1][col]['text'].replace(',',''))
                    self.assertEqual(actual,amount)
                    self.assertNotIn(b'bb-original-table-block',serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    if case!='correct':
                        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    again=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(again,serialized(x.original._element))

    def test_unnamed_tables_outside_financial_purpose_and_changed_labels_stay_pending(self):
        for mode in ('nonfinancial','label','missing_unit','missing_period'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources=unnamed(chapter='business' if mode=='nonfinancial' else 'financial')
                if mode=='label':
                    node=x.original.tables[-1].cell(1,1-col).paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),'不同合成概念')
                elif mode in ('missing_unit','missing_period'):
                    # No model revision may create the missing evidence.
                    from zipfile import ZipFile
                    if mode=='missing_unit':
                        for root in (original,x.original._element):
                            for n in root.iter(f.q('t')):
                                if n.text and n.text.startswith('单位：'):n.text='未声明单位'
                    else:
                        for root in (original,x.original._element):
                            node=root.find(f.q('body')).findall(f.q('tbl'))[-1].findall(f.q('tr'))[0].findall(f.q('tc'))[col]
                            for n in node.iter(f.q('t')):n.text='未声明期间'
                    dest=BytesIO()
                    with ZipFile(BytesIO(sources['baseline']['content'])) as src,ZipFile(dest,'w') as out:
                        for name in src.namelist():out.writestr(name,serialized(original) if name=='word/document.xml' else src.read(name))
                    sources['baseline']['content']=dest.getvalue()
                current=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                self.assertEqual(current,serialized(x.original._element));self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_duplicate_unnamed_tables_cannot_bind_by_document_order(self):
        x,col,amount,plan,original,sources=unnamed()
        for root in (original,x.original._element):
            body=root.find(f.q('body'));table=body.findall(f.q('tbl'))[-1];body.append(copy.deepcopy(table))
        from zipfile import ZipFile
        dest=BytesIO()
        with ZipFile(BytesIO(sources['baseline']['content'])) as src,ZipFile(dest,'w') as out:
            for name in src.namelist():out.writestr(name,serialized(original) if name=='word/document.xml' else src.read(name))
        sources['baseline']['content']=dest.getvalue();current=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element));self.assertEqual(report.get('original_retention',{}).get('restored',0),0)


    def test_an_unrelated_tracked_row_rename_cannot_unbind_a_proven_original_table(self):
        x,col,amount,plan,original,sources=unnamed()
        table=x.original.tables[-1];cells=table.add_row().cells
        cells[1-col].text='另一合成概念';cells[col].text='17'
        # Freeze the entire true rejection view before the unrelated row rename.
        original=resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)
        from zipfile import ZipFile
        dest=BytesIO()
        with ZipFile(BytesIO(sources['baseline']['content'])) as src,ZipFile(dest,'w') as out:
            for name in src.namelist():out.writestr(name,serialized(original) if name=='word/document.xml' else src.read(name))
        sources['baseline']['content']=dest.getvalue()
        node=cells[1-col].paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),'改称的合成概念')
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        actual=Decimal(f.table_layout(x.original.tables[-1]._tbl)[1][col]['text'].replace(',',''))
        self.assertEqual(actual,amount)
        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
        self.assertIn('改称的合成概念',f.table_layout(x.original.tables[-1]._tbl)[2][1-col]['text'])
