"""Evidence classification and identity boundaries for the second review."""
import unittest

from number_support import build_numeric_context, numeric_row
from test_number_support import fact


class NumericReviewTests(unittest.TestCase):
    def test_missing_fields_and_qualifier_are_explicit(self):
        target = fact("存货", "18", "target", subject=None, basis=None, period=None, qualifier="净额")
        got = numeric_row(target, {}, build_numeric_context([]))
        self.assertEqual("A5-身份", got["class"])
        self.assertEqual({"subject", "basis", "period", "qualifier"}, set(got["evidence"]["missing_identity"]))

    def test_actual_different_basis_candidates_and_missing_scope(self):
        target = fact("存货", "18", "target", basis=None)
        a = fact("存货", "18", "A!B5", material_sha256="a"*64)
        b = fact("存货", "21", "B!C6", basis="parent", material_sha256="b"*64)
        for decoy in (dict(b, period="2023-12-31"), dict(b, subject="entity B"), dict(b, value="18")):
            answer = numeric_row(target, {}, build_numeric_context([a, decoy]))
            self.assertEqual("A5-身份", answer["class"])
        answer = numeric_row(target, {}, build_numeric_context([a, b]))
        self.assertEqual("A5", answer["class"])
        self.assertEqual({"A!B5", "B!C6"}, {c["location"] for c in answer["evidence"]["candidates"]})

    def test_partial_same_row_evidence_is_a_candidate_even_with_unresolved_basis(self):
        a = fact("流动资产", "51", "target", basis=None)
        source = fact("其他流动资产", "51", "balance!B4", material_sha256="e"*64,
                      label_location="balance!A4")
        ctx = build_numeric_context([])
        ctx["unscoped_rows"] = [source]
        observed = numeric_row(a, {}, ctx)
        self.assertEqual("A1-候选", observed["class"])
        self.assertEqual("balance!B4", observed["evidence"]["candidates"][0]["location"])
        ctx["unscoped_rows"] = [dict(source, period="2023-12-31")]
        self.assertEqual("A5-身份", numeric_row(a, {}, ctx)["class"])
        ctx["unscoped_rows"] = [dict(source, unit=None)]
        self.assertEqual("A5-身份", numeric_row(a, {}, ctx)["class"])

    def test_same_identity_bound_formula_rejects_cross_subject_or_scope_overrides(self):
        demand = fact("净资产", "16", "target")
        left = fact("资产", "21", "A!B4")
        for override in ({"subject":"entity B"}, {"basis":"parent"}):
            right = fact("负债", "5", "A!B5", **override)
            rule = {"label":"净资产", "op":"difference",
                    "inputs":[{"label":"资产"}, {"label":"负债", **override}]}
            answer = numeric_row(demand, {}, build_numeric_context([left, right], formulas=[rule]))
            self.assertNotEqual("A2", answer["class"])

    def test_target_glossary_row_unit_and_section_source(self):
        loc = {"part":"main", "table":0, "row":2, "cell":1}
        table = {"section":["母公司财务报表"], "caption":"", "unit":None}
        row = {"label":"货币资金（万元）", "cells":[{"locator":loc, "text":"1.20", "col_start":1}]}
        col = {"index":1, "header":"报告期末", "header_parts":["报告期末"]}
        source = fact("货币资金", "12000", "A!B4", basis="parent", period={"end":"2024-12-31"})
        ctx = build_numeric_context([source])
        ctx["entities"]={"issuer":"entity A"}
        ctx["target_doc"]={("main",0,2,1):(table,row,col,"")}
        ctx["target_glossary"]={"报告期末":"2024年12月31日"}
        got=numeric_row({"gold_locator":loc}, {}, ctx)
        self.assertEqual("A1",got["class"])
        for k,v in (("unit","CNY_10K"),("basis","parent"),("period",{"end":"2024-12-31"})):
            self.assertEqual(v,got["evidence"]["target"][k])

    def test_target_narrative_uses_one_sentence_and_no_other_sentence_date(self):
        loc={"part":"main","paragraph":0}
        source=fact("货币资金", "12", "A!B4", period={"end":"2024-12-31"})
        for phrase,wanted in (("截至2024年12月31日，发行人合并货币资金为12元。","A1"),
                              ("截至2024年12月31日。发行人合并货币资金为12元。","A5-身份")):
            ctx=build_numeric_context([source])
            ctx["entities"]={"issuer":"entity A"}
            ctx["target_doc"]={("main",0):{"text":phrase,"section":["发行人财务信息"]}}
            start=phrase.index("12元")
            got=numeric_row({"gold_locator":dict(loc,start=start,end=start+3)}, {}, ctx)
            self.assertEqual(wanted,got["class"])

    def test_frozen_metric_cannot_cross_target_subject_or_basis(self):
        target=fact("货币资金","11","target",basis="parent")
        source=fact("货币资金","11","A!C5",material_sha256="e"*64)
        pos={"anchor":{"row_label":"货币资金","column":{"period":target["period"]}},
             "metric_scope":"consolidated","pos_id":"p5"}
        from number_support import _assess
        ctx=build_numeric_context([source])
        for overridden in (target,dict(target,basis="consolidated",subject="entity B")):
            result=_assess(overridden,ctx,[(pos,{"key":"consolidated.cash"},{"source":source})])
            self.assertNotIn(result["class"],("A1","A2"))

    def test_cash_flow_aliases_preserve_flow_type_and_direction(self):
        def answer(target_label, source_label):
            source=fact(source_label,"7","worksheet!C10",statement="cashflow")
            target=fact(target_label,"7","document",statement="cashflow")
            return numeric_row(target,{},build_numeric_context([source]))["class"]
        for title,source in (
            ("支付给职工以及为职工支付的现金","支付给职工及为职工支付的现金"),
            ("取得借款所收到的现金","取得借款收到的现金"),
            ("投资活动产生的现金流出小计","投资活动现金流出小计"),
            ("收到税费返还","收到的税费返还"),
            ("支付的其他与投资活动有关的现金","支付其他与投资活动有关的现金"),
            ("处置长期资产所收回的现金净额","处置长期资产收回的现金净额"),
            ("偿还债务所支付的现金","偿还债务支付的现金"),
            ("取得投资收益所收到的现金","取得投资收益收到的现金"),
        ):
            self.assertEqual("A1",answer(title,source))
        for title,source in (
            ("投资活动现金流入小计","投资活动现金流出小计"),
            ("筹资活动现金流入小计","经营活动现金流入小计"),
            ("购买商品支付的现金","购买商品收到的现金"),
            ("收到的其他与投资活动有关的现金","收到与投资活动有关的现金"),
            ("收到的税费返还","支付的税费返还"),
            ("投资支付的现金等其他现金流出","投资支付的现金"),
            ("购建长期资产所支付的现金净额","购建长期资产所支付的现金"),
        ):
            self.assertNotEqual("A1",answer(title,source))

    def test_document_basis_declaration_is_limited_to_issuer_financial_disclosures(self):
        from number_support import _apply_financial_basis,_declared_financial_basis
        p={"text":"本报告若无特别说明，财务指标均按合并口径列示。","locator":{"paragraph":2}}
        decl=_declared_financial_basis({"paragraphs":[p]})
        fact1=fact("货币资金","7","sheet!C3")
        ctx=build_numeric_context([fact1])
        ctx["target_basis_declaration"]=decl
        target=dict(fact1,basis=None)
        _apply_financial_basis(target,ctx,"target",["财务信息","资产分析"])
        self.assertEqual("consolidated",target["basis"])
        self.assertEqual(p["locator"],target["identity_evidence"]["basis_declaration"]["location"])
        for labels in (["工程明细"], ["财务信息","增信机构财务指标"], ["财务信息","备考分析"]):
            item=dict(fact1,basis=None)
            _apply_financial_basis(item,ctx,"target",labels)
            self.assertIsNone(item["basis"])
        self.assertIsNone(_declared_financial_basis({"paragraphs":[dict(p,text="该子公司财务指标均按合并口径列示。")]}))
        conflicting=dict(p,text=p["text"].replace("合并","母公司"))
        self.assertIsNone(_declared_financial_basis({"paragraphs":[p,conflicting]}))

    def test_candidate_rows_exclude_index_cells_and_parallel_accounts(self):
        from unittest.mock import patch
        from number_support import _spreadsheet_candidates, sources
        workbook=[("statement",[(1,{"A":"项目","B":"行次","C":"期末金额","D":"项目","E":"期末金额"}),
                                 (3,{"A":"其他应付款","B":"15","C":"#REF!","D":"其他应收款","E":"15"})],set())]
        header={"unit":"CNY","columns":{"C":{"end":"2024-12-31"},"E":{"end":"2024-12-31"}}}
        with patch.object(sources,"_workbook",return_value=workbook), patch.object(sources,"_table_meta",return_value=header):
            rows=list(_spreadsheet_candidates(b"fixture","a"*64))
        self.assertEqual(["statement!E3"],[r["location"] for r in rows if r["label"]=="其他应收款" and r["value"] is not None])
        self.assertFalse(any(r["label"]=="其他应付款" and r["value"] is not None for r in rows))

    def test_spanned_header_uses_physical_measure_for_mixed_declared_units(self):
        from number_support import _doc_index,_physical_amount
        def c(row,index,col,text,span=1):
            return dict(text=text,col_start=col,col_span=span,locator={"part":"main","table":0,"row":row,"cell":index})
        a,b=c(2,1,1,"12.40"),c(2,2,2,"8.30")
        t={"order":0,"locator":{"part":"main","table":0},"section":["财务信息"],"title":"",
           "caption":"单位：万元、%","rows":[
               {"label":"项目","is_header":True,"cells":[c(0,0,0,"项目"),c(0,1,1,"2024年度",2)]},
               {"label":"毛利润","is_header":False,"cells":[c(1,0,1,"毛利润"),c(1,1,2,"毛利率")]},
               {"label":"业务甲","is_header":False,"cells":[c(2,0,0,"业务甲"),a,b]}],
           "columns":[{"index":1,"header":"2024年度"},{"index":2,"header":"2024年度"}]}
        ctx=build_numeric_context([])
        ctx["target_doc"]=_doc_index({"tables":[t],"paragraphs":[]})
        for item,unit in ((a,"CNY_10K"),(b,"PERCENT")):
            amount=_physical_amount(item["locator"],ctx,"target")
            self.assertEqual(unit,amount["unit"])
        t["rows"][1]["cells"][0]["text"]="项目分类"
        ctx["target_doc"]=_doc_index({"tables":[t],"paragraphs":[]})
        self.assertIsNone(_physical_amount(a["locator"],ctx,"target")["unit"])

    def test_area_in_mixed_unit_table_is_not_a_currency(self):
        from scripts.eval.evidence.numeric_table import unit
        table={"caption":"单位：万元、㎡","unit":None}
        self.assertEqual("㎡",unit(table,{"label":"项目一"},{"header":"用地面积","header_parts":["用地面积"]},{}, ""))
        self.assertEqual("CNY_10K",unit(table,{"label":"项目一"},{"header":"土地原价","header_parts":["土地原价"]},{}, ""))
        self.assertIsNone(unit(table,{"label":"项目一"},{"header":"其他","header_parts":["其他"]},{}, ""))

    def test_dash_in_a_ratio_column_is_not_a_physical_zero(self):
        from number_support import _physical_amount
        loc={"part":"main","table":0,"row":2,"cell":1}
        cell={"text":"-","locator":loc}
        for unit,expected in (("TIMES",None),("PERCENT",None),("CNY_10K","0")):
            ctx={"target_doc":{("main",0,2,1):({"unit":unit},{"label":"甲","cells":[cell]},
                                                {"header":"","unit":unit},"")}}
            amount=_physical_amount(loc,ctx,"target")
            self.assertEqual(expected,amount["value"] if amount else None)

    def test_comparative_delta_and_narrower_financial_account_are_not_statement_balances(self):
        for phrase in ("截至2024年12月31日，发行人合并货币资金较年初增多12元。",
                       "截至2024年12月31日，发行人合并货币资金融资租赁余额为12元。"):
            ctx=build_numeric_context([fact("货币资金","66","sheet!C4",period={"end":"2024-12-31"})])
            start=phrase.index("12元")
            loc={"part":"main","paragraph":0,"start":start,"end":start+3}
            ctx["entities"]={"issuer":"entity A"}
            ctx["target_doc"]={("main",0):{"text":phrase,"section":["发行人财务信息"]}}
            got=numeric_row({"gold_locator":loc}, {}, ctx)
            self.assertEqual("A5-身份",got["class"])
            self.assertIn("qualifier",got["evidence"]["missing_identity"])

    def test_interest_bearing_subset_table_cannot_refute_full_debt(self):
        loc={"part":"main","table":0,"row":1,"cell":1}
        row={"label":"非流动负债","cells":[{"locator":loc,"text":"10元","col_start":1}]}
        table={"caption":"发行人合并有息负债总体情况","section":["财务信息"]}
        column={"index":1,"header":"2024年12月31日 / 金额"}
        ctx=build_numeric_context([fact("非流动负债","80","A!C5",period={"end":"2024-12-31"})])
        ctx["entities"]={"issuer":"entity A"}
        ctx["target_doc"]={("main",0,1,1):(table,row,column,table["caption"])}
        result=numeric_row({"gold_locator":loc},{},ctx)
        self.assertEqual("A5-身份",result["class"])
        self.assertIn("qualifier",result["evidence"]["missing_identity"])

    def test_word_partial_account_needs_a_printed_label_cell(self):
        from number_support import _word_candidates
        a={"part":"main","table":1,"row":3,"cell":0}
        b=dict(a,cell=1)
        table={"unit":"CNY","columns":[{"index":1,"unit":"CNY"}],
               "rows":[{"label":"其他应收款","cells":[{"col_start":0,"text":"旁注","locator":a},
                         {"col_start":1,"text":"16","locator":b}]}]}
        self.assertEqual([],list(_word_candidates({"tables":[table]},"a"*64)))
        table["rows"][0]["cells"][0]["text"]="其他应收款"
        proof=list(_word_candidates({"tables":[table]},"a"*64))
        self.assertEqual((a,b),(proof[0]["label_location"],proof[0]["location"]))

    def test_explicit_deduction_does_not_bind_amount_to_its_last_operand(self):
        text = "截至2024年12月31日，发行人扣除货币资金和存货后的流动资产余额为12元。"
        ctx=build_numeric_context([fact("存货","6","S1!C4",period={"end":"2024-12-31"}),
                                   fact("存货","12","S2!C4",basis="parent",period={"end":"2024-12-31"})])
        start=text.index("12元")
        loc={"part":"main","paragraph":0,"start":start,"end":start+3}
        ctx["entities"]={"issuer":"entity A"}
        ctx["target_doc"]={("main",0):{"text":text,"section":["发行人财务信息"]}}
        result=numeric_row({"gold_locator":loc},{},ctx)
        self.assertEqual("A5-身份",result["class"])
        self.assertIn("qualifier",result["evidence"]["missing_identity"])
        self.assertNotEqual("存货",result["evidence"]["target"].get("label"))

    def test_plan_currency_and_postal_code_keep_their_printed_dimensions(self):
        from scripts.eval.evidence.numeric_table import unit
        from number_support import _native_context
        tab={"caption":"单位：亿元、万平方米"}
        col={"header":"未来投资计划","header_parts":["未来投资计划"]}
        self.assertEqual("CNY_100M",unit(tab,{"label":"合计"},col,{}, ""))
        loc={"part":"main","table":0,"row":1,"cell":1}
        row={"label":"邮政编码","cells":[{"text":"001122","locator":loc}]}
        ctx=build_numeric_context([])
        ctx["target_doc"]={("main",0,1,1):({"section":[]},row,{},"")}
        t=_native_context({"gold_locator":loc},{},ctx,"target")
        self.assertIsNone(t["value"])
        self.assertEqual("printed_postal_identifier",t["read_reason"])

    def test_following_deduction_keeps_explicit_single_issuer_reporting_basis(self):
        mid = "，其中存货为22元，扣除货币资金和存货后的流动资产余额为12元。"
        ctx=build_numeric_context([fact("存货","6","S1!C4",period={"end":"2024-12-31"})])
        ctx["entities"]={"issuer":"entity A"}
        for intro,basis in (("公司合并财务报表口径下流动资产余额为60元","consolidated"),
                            ("公司合并或母公司财务报表口径下流动资产余额为60元",None)):
            text="截至2024年12月31日，"+intro+mid
            start=text.index("12元")
            loc={"part":"main","paragraph":0,"start":start,"end":start+3}
            ctx["target_doc"]={("main",0):{"text":text,"section":["财务信息"]}}
            result=numeric_row({"gold_locator":loc},{},ctx)
            self.assertEqual("A5-身份",result["class"])
            self.assertEqual(basis,result["evidence"]["target"].get("basis"))

    def test_dedicated_periods_below_a_spanned_plan_measure_are_year_headers(self):
        from scripts.eval.evidence.numeric_table import columns
        from number_support import _header_period
        def c(start,text,width=1):return {"col_start":start,"col_span":width,"text":text}
        table={"columns":[],"rows":[{"is_header":True,"cells":[c(0,"项目"),c(1,"未来投资计划",2)]},
                {"is_header":False,"cells":[c(1,"2026年"),c(2,"2027年")]},
                {"is_header":False,"cells":[c(0,"项目甲"),c(1,"3.2"),c(2,"4.3")]}]}
        values=columns(table,{})
        self.assertEqual("2026-12-31",_header_period(values[1],{})["end"])
        self.assertEqual("2027-12-31",_header_period(values[2],{})["end"])

    def test_registered_source_and_formula_require_the_entire_material_period(self):
        from number_support import _assess
        anchor={"start":"2024-01-01","end":"2024-09-30"}
        quarter=dict(anchor,start="2024-07-01")
        point={"end":anchor["end"]}
        ctx=build_numeric_context([])
        def assess(want,period,label,metric,records,unit="CNY"):
            target=fact(label,want,"target",period=period,unit=unit)
            pos={"anchor":{"row_label":label,"period":period},"metric_scope":"consolidated","pos_id":"P1"}
            return _assess(target,ctx,[(pos,metric,records)])["class"]
        value=fact("营业收入","7","source/c1",unit="CNY",period=anchor,statement="income_statement")
        metric={"key":"consolidated.operating_revenue","period_kind":"flow"}
        self.assertEqual("A1",assess("7",anchor,"营业收入",metric,{"source":value}))
        for invalid in (quarter,point):
            self.assertNotEqual("A1",assess("7",anchor,"营业收入",metric,{"source":dict(value,period=invalid)}))
        stock=fact("资产总计","7","source/c1",period=point,statement="balance_sheet")
        self.assertEqual("A1",assess("7",point,"资产总计",{"key":"consolidated.total_assets","period_kind":"stock"},{"source":stock}))
        self.assertEqual("A1",assess("7",anchor,"资产总计",{"key":"consolidated.total_assets","period_kind":"stock"},{"source":stock}))
        self.assertNotEqual("A1",assess("7",point,"营业收入",metric,{"source":dict(value,period=point)}))
        ratio={"key":"consolidated.gross_margin","period_kind":"flow","expected":{"unit":"PERCENT"},
               "formula":{"source_expression":"(营业收入-营业成本)/营业收入","expr":"gross margin"}}
        parts={"consolidated.operating_revenue":dict(value,value="10"),
               "consolidated.operating_cost":dict(value,label="营业成本",value="7")}
        self.assertEqual("A2",assess("30",anchor,"毛利率",ratio,parts,"PERCENT"))
        for invalid in (quarter,point):
            wrong={**parts,"consolidated.operating_cost":dict(parts["consolidated.operating_cost"],period=invalid)}
            self.assertNotEqual("A2",assess("30",anchor,"毛利率",ratio,wrong,"PERCENT"))

    def test_output_registered_formula_rejects_same_end_shorter_material_flow(self):
        from number_support import numeric_output,_site
        from test_number_support import document
        ctx=build_numeric_context([])
        label="毛利率"
        a=document(self.addCleanup,ctx,"target",label,"30.00%","合并","2024年1-9月")
        b=document(self.addCleanup,ctx,"output",label,"30.00%","合并","2024年1-9月",shifted=True)
        span={"start":"2024-01-01","end":"2024-09-30"}
        p={"pos_id":"P","anchor":{"row_label":label,"column":{"period":span}},"metric_scope":"consolidated"}
        m={"key":"consolidated.gross_margin","period_kind":"flow","expected":{"unit":"PERCENT"},
           "formula":{"source_expression":"(营业收入-营业成本)/营业收入","expr":"gross margin"}}
        def component(label,val,loc):
            return fact(label,val,loc,period=span,unit="CNY",material_sha256="b"*64,statement="income_statement")
        parts={"consolidated.operating_revenue":component("营业收入","10","S!A1"),
               "consolidated.operating_cost":component("营业成本","7","S!A2")}
        ctx["positions"]={_site(a):[(p,m,parts)]}
        req={"target_row":{"gold_locator":a},"output_locator":b,"unit":"PERCENT","value":"30","decimal_places":2}
        self.assertEqual("B1",numeric_output(req,{},ctx)["class"])
        parts["consolidated.operating_cost"]=dict(parts["consolidated.operating_cost"],period=dict(span,start="2024-07-01"))
        self.assertNotEqual("B1",numeric_output(req,{},ctx)["class"])

    def test_printed_row_column_unit_conflict_survives_table_default_and_frozen_slot(self):
        from number_support import numeric_output,_site
        from scripts.eval.evidence.numeric_table import unit
        loc={"part":"main","table":0,"row":1,"cell":1}
        cell={"text":"2.00","locator":loc,"col_start":1}
        table={"caption":"单位：万元","section":["发行人合并财务报表"],"unit":"CNY_10K"}
        row={"label":"货币资金（万元）","cells":[cell]}
        col={"header":"2024年12月31日 / 金额（亿元）","unit":"CNY_10K","period":{"end":"2024-12-31"}}
        self.assertIsNone(unit(table,row,col,cell,table["caption"]))
        for header in ("金额（人民币万元）","金额(万元)"):
            self.assertEqual("CNY_10K",unit(table,row,dict(col,header=header),cell,""))
        self.assertEqual("PERCENT",unit(table,{"label":"份额（％）"},{"header":"比例 (%)"},cell,""))
        self.assertEqual("㎡",unit(table,{"label":"面积（平方米）"},{"header":"面积（㎡）"},cell,""))
        self.assertIsNone(unit(table,{"label":"面积（万平方米）"},{"header":"面积（㎡）"},cell,""))
        source=fact("货币资金","20000","S!D4",period=col["period"],material_sha256="c"*64)
        ctx=build_numeric_context([source])
        ctx["entities"]={"issuer":"entity A"}
        view={_site(loc):(table,row,col,table["caption"])}
        ctx["target_doc"]=ctx["output_doc"]=view
        ctx["positions"]={_site(loc):[({"pos_id":"P","metric_scope":"consolidated",
                                        "anchor":{"row_label":row["label"],"column":{"period":col["period"]}},
                                        "gold_number":{"value":"2","decimal_places":2,"unit":"CNY_10K"}},
                                       {"key":"consolidated.cash"},{"source":source})]}
        for printed in ("2.00","2.00万元"):
            cell["text"]=printed
            got=numeric_row({"gold_locator":loc,"unit":"CNY_10K"}, {},ctx)
            self.assertEqual("A5-身份",got["class"])
            self.assertIn("unit",got["evidence"]["missing_identity"])
            self.assertEqual("conflicting_printed_table_units",got["evidence"]["read_reason"])
            self.assertEqual("unassessed",numeric_output({"output_locator":loc,"unit":"CNY_10K","value":"2","decimal_places":2},{},ctx)["class"])
