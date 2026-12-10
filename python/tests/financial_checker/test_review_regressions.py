"""Review-A probes frozen before repair; derived from failed identity handoffs."""
import copy,unittest
from .fixtures import generate
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from .raw_sources import from_fixture


class ReviewRegressions(unittest.TestCase):
    def test_analysis_account_rows_preserve_statement_identity(self):
        # Origin: original 28-test regressions for composition/caption/partial bands.
        for transform in ('identity','rename','scale','half','unit','precision'):
            x=generate(transform=transform)
            layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)},
                     {'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]
            table=next(b for b in layouts[0]['blocks'] if b['kind']=='t')
            table.update(title='发行人资产构成情况',family=f.family('发行人资产构成情况'))
            locked=f.build_plan(x.data,layouts)
            ps=[p for p in locked['positions'] if p['kind']=='cell' and p['account']=='资产总计']
            self.assertTrue(ps)
            self.assertTrue(all(p['expected'] is not None for p in ps),transform)

    def test_unknown_note_measure_is_not_promoted_by_a_source_caption(self):
        # Counterexample: source note caption alone cannot prove net/gross equivalence.
        x=generate();table=next(b for b in f.layout_document(x.source._element.body) if b['kind']=='t')
        table.update(title='发行人应收账款账龄结构',family=f.family('发行人应收账款账龄结构'))
        fields=f.fields(table,source=True)
        self.assertTrue(all(p['identity']['role']=='note' for p in fields))

    def test_existing_unknown_amount_cannot_be_erased_with_an_unrelated_verified_edit(self):
        # A partial-period blank is safe only in a genuinely inserted cell.
        x=generate();doc=copy.deepcopy(x.source);table=doc.tables[0]
        unknown=table.add_row();unknown.cells[0].text='未识别口径';unknown.cells[1].text='7'
        row=next(r for r in table.rows if r.cells[0].text=='货币资金');value=row.cells[1].text;row.cells[1].text='0'
        before=copy.deepcopy(doc._element);row.cells[1].text=value;unknown.cells[1].text=''
        reviewer=OriginalReviewer(from_fixture(x)['materials'],x.data['target']['issuer_name'])
        blocks={i for i,n in enumerate(before.find(f.q('body'))) if n.tag==f.q('tbl')}
        self.assertFalse(reviewer.check(before,doc._element,blocks)[0])


if __name__=='__main__':unittest.main()
