import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import paragraph_text


class FinancialDerivationTests(unittest.TestCase):
    def test_change_and_share_have_different_definitions(self):
        self.assertEqual(f.calculate_relation("difference",[160,80]),80)
        self.assertEqual(f.calculate_relation("growth",[160,80]),100)
        self.assertEqual(f.calculate_relation("share",[80,160]),50)
        self.assertEqual(f.calculate_relation("decrease",[60,80]),20)
        for base in [0,-80]:self.assertIsNone(f.calculate_relation("growth",[160,base]))
        self.assertIsNone(f.calculate_relation("share",[80,0]))

    def test_mixed_measurements_and_duplicate_members_are_rejected(self):
        basis=f.fact_basis({"family":"balance"},"长期借款","长期借款")
        a=("consolidated","2035-09-30","长期借款",None,"元",basis)
        b=("consolidated","2034-12-31","长期借款",None,"元",{**basis,"range":"interest_bearing"})
        facts={a[:3]:[{"value":"160","priority":100,"basis":a[5]}],b[:3]:[{"value":"80","priority":100,"basis":b[5]}]}
        self.assertIsNone(f.derived_fact(facts,"growth",[a,b]))
        self.assertIsNone(f.derived_fact(facts,"sum",[a,a]))

    def test_narrative_amount_and_rate_are_separate_sourced_requirements(self):
        issuer="合成运输有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("截至2035年6月末，发行人长期借款为100万元，较上年末增加20万元，增幅为25%。")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：万元")
        table=source.add_table(rows=3,cols=3)
        for row,values in zip(table.rows,[["项目","2035年9月末","2034年末"],["资产总计","500","300"],["长期借款","160","80"]]):
            for cell,value in zip(row.cells,values):cell.text=value
        plan=f.build_plan({"baseline_path":"old","source_reporting_periods":[{"end":"2035-06-30"},{"end":"2034-12-31"}],
             "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"},{"end":"2034-12-31"}]}}},
             [{"file":"old","blocks":f.layout_document(old._element.body)},{"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        derived={p["metric_type"]:p for p in plan["positions"] if p.get("metric_type") in {"difference","growth"}}
        self.assertEqual(set(derived),{"difference","growth"})
        self.assertEqual(derived["difference"]["expected"],"800000")
        self.assertEqual(derived["growth"]["expected"],"100")
        report=f.repair_document(old._element,plan,"Synthetic")
        text=paragraph_text(old.paragraphs[-1]._element)
        self.assertIn("增加80万元",text);self.assertIn("增幅为100%",text)
        self.assertEqual(report["wrong"],0)
        derived["growth"]["expected"]="999"
        _,rejected=f.independent_plan(plan)
        self.assertTrue(any(r["reason"]=="independent_derivation_disagrees" for r in rejected))
