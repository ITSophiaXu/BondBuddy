"""Synthetic acceptance tests for numeric evidence identity and displayed precision."""
import unittest
from number_support import build_numeric_context, numeric_row, numeric_output


def fact(label, value, location, **changes):
    return dict(dict(label=label, value=value, location=location, subject="entity A", period="2024-12-31", basis="consolidated", unit="元"), **changes)


class NumberSupportTests(unittest.TestCase):
    def test_identity_precision_and_unit(self):
        demand = fact("货币资金", "1.23", "target/t1/r3/c2", unit="万元")
        source = fact("货币资金", "12349", "source/t3/r4/c1")
        ctx = build_numeric_context([source])
        result = numeric_row(demand, {}, ctx)
        self.assertEqual("A1", result["class"])
        self.assertIn(source["location"], str(result["evidence"]))
        self.assertEqual("A4", numeric_row({**demand, "value": "1.24"}, {}, ctx)["class"])

    def test_cross_identity_and_multiple_bases(self):
        demand = fact("存货", "17", "target/t2/r1/c2")
        source = fact("存货", "17", "source/t1/r4/c1", basis="parent")
        decoy = fact("货币资金", "17", "source/t1/r5/c1")
        ctx = build_numeric_context([source, decoy])
        self.assertNotIn(numeric_row(demand, {}, ctx)["class"], ("A1", "A2"))
        multiple = build_numeric_context([source, {**source, "basis":"consolidated", "value":"18", "location":"source/t2/r4/c1"}])
        self.assertEqual("A5", numeric_row({**demand, "basis":""}, {}, multiple)["class"])

    def test_registered_formula_trace_and_coincidence(self):
        left = fact("资产", "42", "material/t2/r1/c1")
        right = fact("负债", "19", "material/t2/r2/c1")
        demand = fact("净资产", "23", "target/t1/r1/c2")
        rule = {"label":"净资产", "op":"difference", "inputs":[{"label":"资产"}, {"label":"负债"}]}
        result = numeric_row(demand, {}, build_numeric_context([left, right], formulas=[rule]))
        self.assertEqual("A2", result["class"])
        for item in (left, right):
            self.assertIn(item["location"], str(result["evidence"]))
        self.assertEqual("A3", numeric_row(demand, {}, build_numeric_context([left, right]))["class"])

    def test_actual_deletion_and_output_evidence(self):
        demand = fact("货币资金", "11", "target/t1/r1/c1")
        source = fact("货币资金", "12", "material/t3/r1/c1")
        ctx = build_numeric_context([source])
        self.assertEqual("B1", numeric_output({**demand, "value":"12"}, {}, ctx)["class"])
        self.assertEqual("B2", numeric_output(demand, {}, ctx)["class"])
        self.assertEqual("B4", numeric_output({**demand, "required_financial":True, "deleted":True}, {}, ctx)["class"])

    def test_r2_display_value_uses_the_stated_unit(self):
        from number_support import _native_context
        context = build_numeric_context([])
        draft = {"value":"12349", "unit":"万元", "display_value":"1.2349", "decimal_places":4,
                 "gold_locator":{"part":"word/document.xml","table":0,"row":1,"cell":1}}
        self.assertEqual("1.2349", _native_context(draft, {}, context, "target")["value"])

    def test_verified_ratio_retains_exact_fraction_and_locations(self):
        from number_support import _core_value
        target = fact("流动比率","2.33","target/c3",unit="TIMES")
        checked = {"consolidated.current_assets":fact("流动资产合计","7","source/c1",unit="CNY"),
                   "consolidated.current_liabilities":fact("流动负债合计","3","source/c2",unit="CNY")}
        metric = {"formula":{"source_expression":"流动资产合计/流动负债合计", "expr":"current_assets/current_liabilities"}, "expected":{"unit":"TIMES"}}
        val, tag, details = _core_value({},metric,checked,target)
        self.assertEqual("A2",tag)
        self.assertEqual("2.33",format(val,".2f"))
        self.assertIn("source/c2",str(details))

    def test_unidentified_target_requires_review(self):
        demand = fact("非固定科目", "5", "target/r2", subject="", period="")
        self.assertEqual("A5",numeric_row(demand,{},build_numeric_context([]))["class"])
        self.assertEqual("A5",numeric_row({**demand,"value":None},{},build_numeric_context([]))["class"])

    def test_stale_output_observation_is_flagged(self):
        ctx = build_numeric_context([])
        loc = {"part":"main","table":0,"row":1,"cell":1}
        cell = {"locator":loc, "text":"14", "unit":"CNY"}
        ctx["output_doc"] = {("main",0,1,1):({"caption":"", "unit":"CNY"}, {"label":"货币资金","cells":[cell]}, {"header":"", "unit":"CNY"},"")}
        got = numeric_output({"output_locator":loc,"unit":"CNY","value":"16"}, {}, ctx)
        self.assertEqual("B5",got["class"])
        self.assertEqual("output_observation_mismatch",got["evidence"]["reason"])
        got = numeric_output({"output_locator":{**loc,"row":3},"unit":"CNY","value":"16"}, {}, ctx)
        self.assertEqual("output_location_or_amount_unresolved",got["evidence"]["reason"])

    def test_scoped_note_reads_only_defined_period_with_identity(self):
        from scripts.eval.evidence.numeric_notes import supplement_notes
        root = "合并财务报表项目注释"
        loc = {"part":"main","table":0,"row":1,"cell":1}
        para = lambda order,text,section: {"order":order,"text":text,"section":section}
        table = {"order":4,"title":"","caption":"","section":[root,"货币资金"],"columns":[{"index":1,"header":"期末余额"}],
                 "rows":[{"label":"合计","is_header":False,"cells":[{"col_start":1,"text":"11","locator":loc}]}]}
        doc = {"paragraphs":[para(0,"甲乙有限公司财务报表附注",[]),para(1,root,[root]),
                            para(2,"以下资产负债表项目‘期末’指2024年12月31日数据，金额单位为人民币元。",[root])],"tables":[table]}
        records = supplement_notes(doc,"hash")
        self.assertEqual(1,len(records))
        self.assertEqual("货币资金",records[0]["label"])
        self.assertEqual({"end":"2024-12-31"},records[0]["period"])
        self.assertEqual("consolidated",records[0]["scope"])
        self.assertEqual("甲乙有限公司",records[0]["entity"])
        self.assertEqual([],supplement_notes(dict(doc,tables=[dict(table,section=["其他章节","货币资金"])]),"hash"))

    def test_unscoped_same_row_amount_stays_pending(self):
        demand = fact("融资支出","1.20","target/r3",unit="万元")
        ambiguous = fact("其他融资支出","12000","input/sheet!D8",unit="元",basis=None,
                         subject=None,period=None, label_location="input/sheet!A8")
        ctx = build_numeric_context([])
        ctx["unscoped_rows"] = [ambiguous]
        got = numeric_row(demand,{},ctx)
        self.assertEqual("A5",got["class"])
        self.assertIn("input/sheet!A8",str(got["evidence"]))
        different = numeric_row(dict(demand,value="2.20"),{},ctx)
        self.assertEqual("A3",different["class"])
        self.assertIn("input/sheet!A8",str(different["evidence"]))

    def test_leading_print_marker_preserves_raw_account_and_qualifiers(self):
        demand = fact("融资支出","1.20","target/r3",unit="万元")
        marked = fact("    ＊融资支出","12000","input/sheet!D8",unit="元")
        result = numeric_row(demand,{},build_numeric_context([marked]))
        self.assertEqual("A1",result["class"])
        self.assertEqual(marked["label"],result["evidence"]["sources"][0]["label"])
        other = dict(marked,label="  ＊其他融资支出")
        self.assertNotEqual("A1",numeric_row(demand,{},build_numeric_context([other]))["class"])
