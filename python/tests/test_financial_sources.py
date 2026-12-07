import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f


def add_table(doc,rows):
    table=doc.add_table(rows=len(rows),cols=len(rows[0]))
    for row,values in zip(table.rows,rows):
        for cell,value in zip(row.cells,values):cell.text=value
    return table


class FinancialSourceTests(unittest.TestCase):
    def test_value_states_do_not_guess_zero(self):
        self.assertEqual([f.value_state(t) for t in ["0.00","","—","未识别","-3.1"]],
                         ["zero","blank","dash","unparsed","value"])

    def test_technical_family_is_separate_from_concept(self):
        for prefix in ["balance","income","cash","analysis:附注明细"]:
            self.assertEqual(f.canonical_concept(prefix+"/应收股利"),"应收股利")
        self.assertEqual(f.canonical_concept("无形资产/土地使用权/原价"),"无形资产/土地使用权/原价")

    def test_explicit_continuation_keeps_measurement_section(self):
        for account in ["土地使用权","软件"]:
            doc=Document();doc.add_paragraph("发行人无形资产 单位：元")
            add_table(doc,[["项目","2031年9月末"],["一、原价合计","120"],["其中："+account,"120"],["四、账面价值合计","100"]])
            doc.add_paragraph("续表")
            add_table(doc,[["其中："+account,"100"]])
            blocks=f.layout_document(doc._element.body)
            table=blocks[-1]
            self.assertIn("continuation_of",table)
            rows=f.fields(table,default_scope="consolidated",default_unit="元")
            self.assertEqual(rows[0]["account"],"无形资产/"+account)
            self.assertEqual(rows[0]["value"],"100")
            self.assertNotEqual(rows[0]["basis"]["measure"],"original")

    def test_new_heading_ends_continuation(self):
        doc=Document();doc.add_paragraph("发行人无形资产 单位：元")
        add_table(doc,[["项目","2031年9月末"],["原价合计","120"]])
        doc.add_paragraph("一、另一项业务")
        add_table(doc,[["项目","2032年3月末"],["金额","50"]])
        self.assertNotIn("continuation_of",f.layout_document(doc._element.body)[-1])
