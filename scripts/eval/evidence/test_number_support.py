"""Synthetic acceptance tests for numeric evidence identity and displayed precision."""
import unittest
from number_support import build_numeric_context, numeric_row, numeric_output


def fact(label, value, location, **changes):
    return dict(dict(label=label, value=value, location=location, subject="entity A", period="2024-12-31", basis="consolidated", unit="元"), **changes)


def document(cleanup, ctx, side, label, amount, basis, date, shifted=False):
    """Read a real DOCX through the --output document reader, including changed physical slots."""
    import tempfile
    from pathlib import Path
    from docx import Document
    from number_support import read_docx, _doc_index
    folder = tempfile.TemporaryDirectory()
    cleanup(folder.cleanup)
    path = Path(folder.name)/"report.docx"
    doc = Document()
    doc.add_heading("发行人财务信息",level=1)
    if shifted:
        doc.add_table(rows=1,cols=1).cell(0,0).text = "合成说明"
    doc.add_paragraph("发行人"+basis+"财务指标")
    table = doc.add_table(rows=2,cols=2)
    for cell,text in zip(table._cells,("项目",date,label,amount)):
        cell.text = text
    doc.save(path)
    view = read_docx(path)
    ctx[side+"_doc"] = _doc_index(view)
    ctx["entities"] = {"issuer":"entity A", "issuer_aliases":[], "related_allowed":[], "foreign_entities":[]}
    return view["tables"][-1]["rows"][1]["cells"][1]["locator"]


def narrative(cleanup, ctx, text, token):
    import tempfile
    from pathlib import Path
    from docx import Document
    from number_support import read_docx, _doc_index
    folder=tempfile.TemporaryDirectory()
    cleanup(folder.cleanup)
    path=Path(folder.name)/"report.docx"
    doc=Document()
    doc.add_heading("发行人财务信息",level=1)
    doc.add_paragraph(text)
    doc.save(path)
    view=read_docx(path)
    ctx["output_doc"]=_doc_index(view)
    ctx["entities"]={"issuer":"entity A", "issuer_aliases":[], "related_allowed":[], "foreign_entities":[]}
    start=text.index(token)
    return dict(view["paragraphs"][-1]["locator"],start=start,end=start+len(token))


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
        rule["definition"] = {"locator":"rules/section1"}
        explained = numeric_row(demand,{},build_numeric_context([left,right],formulas=[rule]))
        self.assertEqual(rule["definition"],explained["evidence"]["definition"])
        for item in (left, right):
            self.assertIn(item["location"], str(result["evidence"]))
        self.assertEqual("A3", numeric_row(demand, {}, build_numeric_context([left, right]))["class"])

    def test_actual_deletion_and_output_evidence(self):
        demand = fact("货币资金", "11", "target/t1/r1/c1")
        source = fact("货币资金", "12", "material/t3/r1/c1")
        ctx = build_numeric_context([source])
        for output, verdict in (("12","B1"), ("11","B2")):
            loc = document(self.addCleanup,ctx,"output","货币资金",output+"元","合并","2024年12月31日")
            request = {"output_locator":loc,"value":output,"unit":"CNY","decimal_places":0}
            self.assertEqual(verdict,numeric_output(request,{},ctx)["class"])
        handle = {"part":"main","table":0,"row":1,"cell":1}
        deletion = {"required_financial":True,"deleted":True,"observation":{"actual":"deleted"}}
        self.assertEqual("B4", numeric_output(dict(deletion,old_locator=handle), {}, ctx)["class"])
        self.assertEqual("unassessed", numeric_output(deletion, {}, ctx)["class"])
        self.assertEqual("unassessed", numeric_output(dict(deletion,old_locator=handle,physical_observation=False), {}, ctx)["class"])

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
        self.assertEqual("A5-身份",numeric_row(demand,{},build_numeric_context([]))["class"])
        self.assertEqual("A5-身份",numeric_row({**demand,"value":None},{},build_numeric_context([]))["class"])

    def test_stale_output_observation_is_flagged(self):
        ctx = build_numeric_context([])
        loc = {"part":"main","table":0,"row":1,"cell":1}
        cell = {"locator":loc, "text":"14", "unit":"CNY"}
        ctx["output_doc"] = {("main",0,1,1):({"caption":"", "unit":"CNY"}, {"label":"货币资金","cells":[cell]}, {"header":"", "unit":"CNY"},"")}
        got = numeric_output({"output_locator":loc,"unit":"CNY","value":"16"}, {}, ctx)
        self.assertEqual("unassessed",got["class"])
        self.assertTrue(got["needs_review"])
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
        self.assertEqual("A1-候选",got["class"])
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

    def test_output_scope_disagreement_needs_two_material_witnesses(self):
        main = fact("货币资金","10","material/one",unit="CNY",material_sha256="a"*64)
        other = fact("货币资金","11","material/two",unit="CNY",basis="parent",material_sha256="b"*64)
        ctx = build_numeric_context([main,other])
        a = document(self.addCleanup,ctx,"target","货币资金","10元","合并","2024年12月31日")
        b = document(self.addCleanup,ctx,"output","货币资金","11元","母公司","2024年12月31日")
        req = {"target_row":{"gold_locator":a,"unit":"CNY","display_value":"10"},
               "output_locator":b,"unit":"CNY","value":"11","decimal_places":0}
        got = numeric_output(req,{},ctx)
        self.assertEqual("B5",got["class"])
        self.assertEqual("material/one",got["evidence"]["target_basis"]["sources"][0]["location"])
        self.assertEqual("material/two",got["evidence"]["output_basis"]["sources"][0]["location"])
        # A disclosure with no clear scope must remain open with zero or one witnessed basis.
        b = document(self.addCleanup,ctx,"output","货币资金","11元","","2024年12月31日")
        for single in ([],[main],[other],[main,dict(other,period="2023-12-31")]):
            ctx["buckets"] = build_numeric_context(single)["buckets"]
            result = numeric_output(dict(req,output_locator=b),{},ctx)
            self.assertEqual("unassessed",result["class"])
            self.assertTrue(result["needs_review"])
        ctx["output_doc"] = {}
        self.assertEqual("unassessed",numeric_output(req,{},ctx)["class"])

    def test_output_recalculates_registered_formula_at_identical_disclosure(self):
        ctx = build_numeric_context([])
        a = document(self.addCleanup,ctx,"target","流动比率","2.00倍","合并","2024年12月31日")
        parts = {"consolidated.current_assets":fact("流动资产合计","7","source/c1",unit="CNY",material_sha256="a"*64),
                 "consolidated.current_liabilities":fact("流动负债合计","3","source/c2",unit="CNY",material_sha256="a"*64)}
        pos = {"pos_id":"P1","anchor":{"row_label":"流动比率","column":{"period":{"end":"2024-12-31"}}},
               "metric_scope":"consolidated"}
        metric = {"key":"consolidated.current_ratio","expected":{"unit":"TIMES"},
                  "formula":{"source_expression":"流动资产合计/流动负债合计","expr":"current_assets/current_liabilities"}}
        ctx["positions"][(a["part"],a["table"],a["row"],a["cell"])] = [(pos,metric,parts)]
        req = {"target_row":{"gold_locator":a,"unit":"TIMES","display_value":"2.00"},
               "unit":"TIMES","value":"2.33","decimal_places":2}
        b = document(self.addCleanup,ctx,"output","流动比率","2.33倍","合并","2024年12月31日",shifted=True)
        self.assertNotEqual(a,b)
        got = numeric_output(dict(req,output_locator=b),{},ctx)
        self.assertEqual("B1",got["class"])
        self.assertIn("source/c1",str(got["evidence"]["inputs"]))
        self.assertIn("source/c2",str(got["evidence"]["inputs"]))
        wrong = document(self.addCleanup,ctx,"output","流动比率","2.33倍","合并","2023年12月31日",shifted=True)
        self.assertNotEqual("B1", numeric_output(dict(req,output_locator=wrong),{},ctx)["class"])

    def test_output_column_date_cannot_be_inherited_from_frozen(self):
        ctx = build_numeric_context([fact("货币资金","10","material/one",unit="CNY")])
        frozen = {"anchor":{"row_label":"货币资金","column":{"header":"2024年12月31日","period":{"end":"2024-12-31"}}}}
        for header,verdict in (("2024年12月31日","B1"),("披露金额","unassessed"),("2023年12月31日","B3")):
            with self.subTest(header=header):
                loc = document(self.addCleanup,ctx,"output","货币资金","10元","合并",header)
                result = numeric_output({"output_locator":loc,"source_anchor":frozen["anchor"],"unit":"CNY","value":"10"},frozen,ctx)
                self.assertEqual(verdict,result["class"])

    def test_output_narrative_uses_actual_account_and_date(self):
        ctx=build_numeric_context([fact("资产总额","10","material/asset",unit="CNY"),
                                   fact("负债总额","8","material/debt",unit="CNY")])
        frozen={"anchor":{"metric_label":"资产总额","period":{"end":"2024-12-31"}}}
        rows=(("截至2024年12月31日，发行人合并负债总额为10元。","B2","负债总额"),
              ("截至2023年12月31日，发行人合并资产总额为10元。","B3","资产总额"),
              ("发行人合并资产总额为10元。","unassessed",None),
              ("2023年12月31日、2024年12月31日，发行人合并资产总额为10元。","unassessed",None),
              ("2023年12月31日，2024年12月31日发行人合并资产总额为10元。","unassessed",None),
              ("发行人合并资产总额为10元，下一报告期始于2024年12月31日。","unassessed",None),
              ("2023年12月31日发行人合并资产总额为8元，2024年12月31日发行人合并资产总额为10元。","B1","资产总额"),
              ("2024年12月31日。发行人合并资产总额为10元。","unassessed",None))
        for text,verdict,label in rows:
            with self.subTest(text=text):
                loc=narrative(self.addCleanup,ctx,text,"10元")
                got=numeric_output({"output_locator":loc,"unit":"CNY","value":"10","source_anchor":frozen["anchor"]},frozen,ctx)
                self.assertEqual(verdict,got["class"])
                if label:
                    self.assertEqual(label,got["evidence"]["target"]["label"])

    def test_output_narrative_period_series_binds_each_value_by_position(self):
        ctx=build_numeric_context([fact("资产总额","8","material/first",unit="CNY",period="2023-12-31"),
                                   fact("资产总额","10","material/second",unit="CNY")])
        frozen={"anchor":{"metric_label":"资产总额","period":{"end":"2024-12-31"}}}
        text="2023年12月31日、2024年12月31日，发行人合并资产总额分别为8元、10元。"
        for token,source in (("8","material/first"),("10","material/second")):
            with self.subTest(token=token):
                loc=narrative(self.addCleanup,ctx,text,token+"元")
                got=numeric_output({"output_locator":loc,"unit":"CNY","value":token},frozen,ctx)
                self.assertEqual("B1",got["class"])
                self.assertEqual(source,got["evidence"]["sources"][0]["location"])
