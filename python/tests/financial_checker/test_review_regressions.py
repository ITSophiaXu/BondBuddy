"""Review-A probes frozen before repair; derived from failed identity handoffs."""
import copy,unittest
from .fixtures import generate
from bondbuddy_file_authoring import financial_occurrences as f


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


if __name__=='__main__':unittest.main()
