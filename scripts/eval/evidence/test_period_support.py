from unittest import TestCase

from scripts.eval.scorers.update import align

from scripts.eval.evidence.period_support import period_row, prepare_period_amounts

PART = "word/document.xml"
PERIOD = {"end": "2025-09-30"}
DIGEST = "1" * 64
PARA = {"part": PART, "paragraph": 4}


def amount(iid, loc, *, period=PERIOD, source_period=PERIOD, source_owner="主体甲", tag="A1"):
    target = {"location": loc, "value": "37", "unit": "万元", "period": period,
              "subject": "主体甲", "basis": "consolidated", "label": "资产总额"}
    ref = {"material_sha256": DIGEST, "location": "Sheet1!C4", "value": "370000",
           "unit": "CNY", "period": source_period, "subject": source_owner,
           "basis": "consolidated", "label": "资产总额"}
    return {"item_id": iid, "class": tag, "evidence": {"target": target, "sources": [ref]}}


def frozen():
    return {"id": "P", "kind": "period_expr", "dimension": "number", "expect": "change",
            "anchor": {"section": [], "old_paragraph": 3, "ordinal": 1},
            "new": {"period": PERIOD}, "history": False}


def context(doc):
    return {"target_doc": doc, "material_receipts": {DIGEST: {"role": "interimFinancial"}}}


class PeriodSupport(TestCase):
    def example(self, text="截至2025年9月30日，公司合并资产总额为37万元。"):
        period = align.periods.scan_periods(text, glossary_terms=[])[0]
        v = text.index("37")
        loc = dict(PARA, start=period["start"], end=period["end"])
        amount_loc = dict(PARA, start=v, end=v+len("37万元"))
        node = {"locator": PARA, "text": text, "section": []}
        return loc, amount_loc, context({(PART, 4): node})

    def test_exact_paragraph_occurrence_and_registered_source(self):
        loc, amt, ctx = self.example()
        # A normal frozen row has no amount or unit in "new".
        ctx["aligned_items"] = {"P": {"gold_locator": loc, "period": PERIOD}}
        ctx["alignment_input"] = ({}, {}, "2025-09-30")
        result = period_row({"item_id": "P"}, frozen(), ctx, prepare_period_amounts([amount("N", amt)]))
        self.assertEqual(result["class"], "A1")
        self.assertEqual(result["evidence"]["bound_amounts"][0]["item_id"], "N")
        self.assertEqual(result["evidence"]["sources"][0]["location"], "Sheet1!C4")
        self.assertEqual(result["evidence"]["target"]["location"], loc)

    def test_wrong_owner_period_wrong_paragraph_and_unverified_receipt(self):
        loc, amt, ctx = self.example()
        for row in [amount("X", dict(amt, paragraph=3)), amount("X", amt, source_owner="主体乙"),
                    amount("X", amt, source_period={"end": "2025-06-30"}),
                    amount("X", amt, period={"start":"2025-01-01", **PERIOD}), amount("X", amt, tag="A5")]:
            with self.subTest(row=row):
                r = period_row({"gold_locator":loc}, frozen(), ctx, prepare_period_amounts([row]))
                self.assertEqual(r["class"], "A5-身份")
                self.assertTrue(r["evidence"]["reason"])
        ctx["material_receipts"] = {}
        self.assertEqual(period_row({"gold_locator":loc}, frozen(), ctx, prepare_period_amounts([amount("N",amt)]))["class"], "A5-身份")

    def test_repeated_same_period_in_two_sentences_and_subject_clause(self):
        loc, amt, ctx = self.example("截至2025年9月30日。2025年9月30日，公司合并资产总额37万元。")
        self.assertEqual(period_row({"gold_locator":loc}, frozen(), ctx, prepare_period_amounts([amount("N",amt)]))["class"], "A5-身份")
        loc, amt, ctx = self.example("主体乙截至2025年9月30日，主体甲的资产总额37万元。")
        self.assertEqual(period_row({"gold_locator":loc}, frozen(), ctx, prepare_period_amounts([amount("N",amt)]))["class"], "A5-身份")


    def test_explicit_series_binds_the_corresponding_number_by_order(self):
        text = "2024年9月30日、2025年9月30日，发行人合并资产总额分别为19万元、37万元。"
        dates = align.periods.scan_periods(text, glossary_terms=[])
        correct, wrong = text.index("37"), text.index("19")
        loc = dict(PARA, start=dates[1]["start"], end=dates[1]["end"])
        ctx = context({(PART, 4): {"text":text,"locator":PARA,"section":[]}})
        def result(start):
            amounts = prepare_period_amounts([amount("N",dict(PARA,start=start,end=start+4))])
            return period_row({"gold_locator":loc},frozen(),ctx,amounts)
        self.assertEqual(result(correct)["class"], "A1")
        self.assertEqual(result(wrong)["class"], "A5-身份")

    def test_header_date_binds_its_own_physical_column_only(self):
        def physical(row, col):
            return {"part":PART, "table":3, "row":row, "cell":col}
        loc = physical(1,2)
        header = {"locator":loc, "text":"2025年9月30日", "col_start":1, "col_span":1}
        hrow = {"is_header":True, "cells":[header]}
        col = {"index":1,"header":"2025年9月30日","period":PERIOD,"periods":[PERIOD]}
        column_other = {**col,"index":2}
        table = {"locator":{"part":PART,"table":3}}
        node = {(PART,3,1,2):(table,hrow,col,""),
                (PART,3,2,2):(table,{"is_header":False},col,""),
                (PART,3,2,3):(table,{"is_header":False},column_other,"")}
        ctx=context(node)
        self.assertEqual(period_row({"gold_locator":loc},frozen(),ctx,prepare_period_amounts([amount("N",physical(2,2))]))["class"],"A1")
        self.assertEqual(period_row({"gold_locator":loc},frozen(),ctx,prepare_period_amounts([amount("N",physical(2,3))]))["class"],"A5-身份")
