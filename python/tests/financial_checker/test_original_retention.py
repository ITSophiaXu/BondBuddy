"""C6 tests-first: preserve immutable originals when model numeric edits lack evidence.

Origin: B/C5 tracing separates unsupported model edits from source-backed updates.
This exercises original retention, not certification of an unknown financial fact.
"""
import copy,unittest
from decimal import Decimal
from io import BytesIO
from .fixtures import TRANSFORMS
from .raw_sources import from_fixture
from .test_statement_item_identity import probe,locked
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import Patcher,serialized

AUTHOR='Synthetic retention'


def prepared(transform='identity',source_case='missing',changed=True):
    x,numeric,name,amount,before=probe('balance',transform,'correct')
    if source_case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if source_case=='ambiguous':
        from docx.table import Table
        clone=copy.deepcopy(x.source.tables[0]._tbl)
        x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        Table(clone,x.source._body).cell(1,numeric).text=format(amount*3,'f')
    plan=locked(x)
    original=copy.deepcopy(x.original._element)
    stream=BytesIO();x.original.save(stream)
    sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
    if changed:
        node=x.original.tables[0].cell(1,numeric).paragraphs[0]._p
        Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),format(amount*2,'f'))
    return x,numeric,amount,plan,original,sources


class OriginalRetentionTests(unittest.TestCase):
    def test_unsubstantiated_model_edits_restore_originals_but_remain_pending(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    # No newer evidence in update/missing. The model's numeric
                    # alteration must not silently replace the immutable original.
                    x,col,amount,plan,original,sources=prepared(transform,'ambiguous' if case=='ambiguous' else 'missing',case!='correct')
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                    self.assertEqual(actual,amount)
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    if case!='correct':
                        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)
                        self.assertTrue(report['unresolved'] or report['uncovered'])
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    again=serialized(x.original._element)
                    f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(again,serialized(x.original._element))

    def test_source_verified_model_update_is_kept_even_when_primary_plan_is_incomplete(self):
        x,col,amount,plan,original,sources=prepared(source_case='complete')
        # Model edit really agrees with the raw source. A source-aware verifier
        # must preserve it even if a stale primary plan says unknown.
        x.source.tables[0].cell(1,col).text=format(amount*2,'f')
        sources.update(from_fixture(x))
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',','')),amount*2)
        self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_changed_period_or_label_and_other_author_cannot_be_restored_by_location(self):
        for mode in ('period','label','author','no_immutable_original','invalid_label'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources=prepared()
                if mode=='period':
                    node=x.original.tables[0].cell(0,col).paragraphs[0]._p
                    text=f.paragraph_text(node);year=int(x.data['target']['details']['target_reporting_periods'][0]['end'][:4])
                    Patcher(x.original._element,True,AUTHOR).patch(node,text,text.replace(str(year),str(year+1)))
                elif mode=='label':
                    node=x.original.tables[0].cell(1,1-col).paragraphs[0]._p
                    Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),'另一合成概念')
                elif mode=='author':
                    for n in x.original._element.iter():
                        if n.tag in (f.q('ins'),f.q('del')):n.set(f.q('author'),'Other author')
                elif mode=='no_immutable_original':sources.pop('baseline')
                else:
                    # A punctuation marker is not a financial row concept.
                    for root in (original,x.original._element):
                        cell=root.find(f.q('body')).find(f.q('tbl')).findall(f.q('tr'))[1].findall(f.q('tc'))[1-col]
                        cell.find(f.q('p')).find(f.q('r')).find(f.q('t')).text='-'
                    from docx import Document
                    doc=Document();doc._element.getparent() if doc._element.getparent() is not None else None
                    # Retain exact original package formatting when replacing text.
                    from zipfile import ZipFile
                    src=sources['baseline']['content'];out=BytesIO()
                    with ZipFile(BytesIO(src)) as z,ZipFile(out,'w') as dest:
                        for name in z.namelist():dest.writestr(name,serialized(original) if name=='word/document.xml' else z.read(name))
                    sources['baseline']['content']=out.getvalue()
                current=serialized(x.original._element)
                report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                self.assertEqual(current,serialized(x.original._element))
                self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_a_forged_original_or_untracked_mutation_never_authorizes_retention(self):
        x,col,amount,plan,original,sources=prepared()
        x.original.tables[0].cell(0,1-col).text='未跟踪的表头更改'
        current=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element))
        self.assertEqual(report.get('original_retention',{}).get('restored',0),0)


if __name__=='__main__':unittest.main()
