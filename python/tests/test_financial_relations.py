import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial_relations import introduced_violations,table_equations


def table(rows):
    doc=Document();doc.add_paragraph("发行人其他应收款款项性质 单位：万元")
    result=doc.add_table(rows=len(rows),cols=len(rows[0]))
    for row,values in zip(result.rows,rows):
        for cell,value in zip(row.cells,values):cell.text=value
    return f.layout_document(doc._element.body)[-1]


class IndependentFinancialRelationTests(unittest.TestCase):
    def test_complete_detail_sum_is_independent_of_expected(self):
        before=table([["项目","2035年9月末"],["押金","6.00"],["保证金","4.00"],["合计","10.00"]])
        after=table([["项目","2035年9月末"],["押金","6.00"],["保证金","5.00"],["合计","10.00"]])
        failures,count=introduced_violations(before,after,f)
        self.assertGreater(count,0);self.assertEqual(failures[0]["equation"],"breakdown_sum")

    def test_blank_or_dash_cannot_erase_a_previously_checkable_relation(self):
        before=table([["项目","2035年9月末"],["押金","6"],["保证金","4"],["合计","10"]])
        for token in ["","—"]:
            after=table([["项目","2035年9月末"],["押金","6"],["保证金",token],["合计","10"]])
            self.assertTrue(any(v.get("reason")=="financial_equation_lost" for v in introduced_violations(before,after,f)[0]))

    def test_included_children_are_not_added_twice(self):
        observed=table([["项目","2035年9月末"],["押金","6"],["其中：保证金","2"],["备用金","4"],["合计","10"]])
        self.assertTrue(all(v["passed"] for v in table_equations(observed,f).values()))
