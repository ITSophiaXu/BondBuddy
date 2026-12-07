import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import paragraph_text


class FinancialDerivationTests(unittest.TestCase):
    def test_explicit_maturity_parts_form_lease_balance_without_special_payables(self):
        for unit,scale in [("万元",1),("元",10000)]:
            issuer="合成运输有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
            old.add_paragraph("截至2034年末，发行人融资租赁余额为10万元。")
            source=Document();source.add_paragraph(issuer)
            for title,rows in [("合并长期应付款按性质",[("融资租赁款",12),("专项应付款",3),("合计",15)]),
                               ("合并一年内到期的非流动负债",[("融资租赁款",8),("其他",2),("合计",10)])]:
                source.add_paragraph(title+" 单位："+unit);table=source.add_table(rows=4,cols=2)
                for row,values in zip(table.rows,[["项目","2035年9月末"],*[[label,str(value*scale)] for label,value in rows]]):
                    for cell,value in zip(row.cells,values):cell.text=value
            data={"baseline_path":"old","source_reporting_periods":[{"end":"2034-12-31"}],
                  "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"}]}}}
            layouts=[{"file":"old","blocks":f.layout_document(old._element.body)},{"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}]
            plan=f.build_plan(data,layouts);position=next(p for p in plan["positions"] if p["kind"]=="prose")
            self.assertEqual(position["expected"],"200000")
            result=f.repair_document(old._element,plan,"Synthetic")
            self.assertIn("20万元",paragraph_text(old.paragraphs[-1]._element));self.assertEqual(result["wrong"],0)
            # A narrower target is not automatically equivalent to the full balance.
            bad={**position,"basis":{**position["basis"],"range":"interest_bearing"}}
            _,rejected=f.independent_plan({**plan,"positions":[bad]})
            self.assertTrue(rejected)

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
