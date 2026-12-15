"""Synthetic counterexamples for #1815: source literals are not target identities."""
import copy
import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial_consistency import inspect_output
from bondbuddy_file_authoring.financial_safety import repair_with_evidence
from bondbuddy_file_authoring.word_patch import q, Patcher, paragraph_text, serialized


def table(doc, rows):
    t=doc.add_table(rows=len(rows),cols=len(rows[0]))
    for row,values in zip(t.rows,rows):
        for cell,value in zip(row.cells,values):cell.text=value
    return t


def amount(root, ti, ri, ci):
    t=root.find(q("body")).findall(q("tbl"))[ti]
    return paragraph_text(t.findall(q("tr"))[ri].findall(q("tc"))[ci].find(q("p")))


def fixture(unit="万元", year=2027):
    issuer="合成范围验证有限公司"
    old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
    old.add_paragraph("发行人合并资产负债表 单位："+unit)
    headers=["项目",f"{year}年9月末",f"{year-1}年末"]
    main=[headers,["资产总计","1000.00","1000.00"],["货币资金","50.00","40.00"],
          ["短期借款","60.00","20.00"],["应付票据","90.00","80.00"],
          ["负债合计","150.00","100.00"],["所有者权益合计","850.00","900.00"]]
    table(old,main)
    old.add_paragraph("1、短期借款");old.add_paragraph("1、应付票据")
    old.add_paragraph("报告期末，发行人应付票据全部为承兑汇票。")
    old.add_paragraph("报告期各期末，发行人短期借款按信用、保证及抵押借款分类列示。")
    old.add_paragraph("单位："+unit)
    table(old,[["借款类别",*headers[1:]], ["信用借款","10.00","5.00"],
               ["保证借款","20.00","5.00"],["抵押借款","30.00","10.00"],["合计","60.00","20.00"]])
    old.add_paragraph("六、受限资产情况");old.add_paragraph("单位："+unit)
    table(old,[["项目",headers[1],"受限原因"],["货币资金","10.00","银行承兑汇票保证金"],
               ["货币资金","0.01","诉讼冻结"],["无形资产—土地使用权","15.00","抵押"],["合计","25.01","—"]])
    source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位："+unit);table(source,main)
    data={"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":f"{year}-09-30"},{"end":f"{year-1}-12-31"}]}},
          "source_reporting_periods":[{"end":f"{year}-09-30"},{"end":f"{year-1}-12-31"}]}
    layouts=[{"file":"old","blocks":f.layout_document(old._element.body)},
             {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}]
    return old,f.build_plan(data,layouts)


class TargetIdentityTests(unittest.TestCase):
    def test_correct_loan_totals_and_restricted_parts_are_not_overwritten(self):
        for unit,year in [("元",2023),("万元",2027),("亿元",2029)]:
            with self.subTest(unit=unit,year=year):
                doc,plan=fixture(unit,year);base=copy.deepcopy(doc._element)
                report=f.repair_document(doc._element,plan,"Test",base)
                self.assertEqual(amount(doc._element,1,4,1),"60.00")
                self.assertEqual(amount(doc._element,1,4,2),"20.00")
                self.assertEqual(amount(doc._element,2,1,1),"10.00")
                self.assertEqual(amount(doc._element,2,2,1),"0.01")
                self.assertFalse(report["changes"])

    def test_loan_total_is_bound_to_nearest_explicit_borrowing_evidence(self):
        doc,plan=fixture()
        totals=[p for p in plan["positions"] if p.get("old",{}).get("row")==4 and p.get("kind")=="cell" and p.get("table")==1]
        self.assertEqual({p["account"] for p in totals},{"短期借款"})

    def test_restricted_identity_keeps_reason_and_never_uses_main_cash(self):
        doc,plan=fixture()
        parts=[p for p in plan["positions"] if p.get("old",{}).get("label")=="货币资金" and p.get("table")==2]
        self.assertEqual(len(parts),2)
        self.assertEqual(len({p["account"] for p in parts}),2)
        self.assertTrue(all(p["account"].startswith("restricted/") and not p["source"] for p in parts))

    def test_wrong_unrestricted_main_amount_still_corrects_automatically(self):
        doc,plan=fixture();base=copy.deepcopy(doc._element)
        p=doc._element.find(q("body")).find(q("tbl")).findall(q("tr"))[2].findall(q("tc"))[1].find(q("p"))
        Patcher(doc._element,True,"Test").patch(p,"50.00","7.00")
        f.repair_document(doc._element,plan,"Test",base)
        self.assertEqual(amount(doc._element,0,2,1),"50.00")

    def test_independent_detail_check_detects_loan_and_restricted_sum_errors(self):
        doc,plan=fixture()
        doc.tables[1].cell(4,1).text="90.00"
        doc.tables[2].cell(1,1).text="50.00"
        doc.tables[2].cell(2,1).text="50.00"
        issues=inspect_output(doc._element,plan)["issues"]
        sums=[i for i in issues if i["code"]=="FINANCIAL_DETAIL_SUM_MISMATCH"]
        self.assertEqual(len(sums),2)

    def test_incomplete_or_overlapping_detail_is_not_forced_to_balance(self):
        doc,plan=fixture();doc.tables[1].cell(2,1).text="—"
        doc.tables[2].cell(1,0).text="其中：货币资金"
        doc.tables[2].cell(2,1).text="50.00"
        issues=inspect_output(doc._element,plan)["issues"]
        self.assertFalse(any(i["code"]=="FINANCIAL_DETAIL_SUM_MISMATCH" for i in issues))

    def test_independent_sum_rolls_back_bad_group_without_discarding_other_fix(self):
        doc,plan=fixture();base=copy.deepcopy(doc._element)
        # Exercise the backstop even if a future repair implementation bypasses identity protection.
        loan=next(p for p in plan["positions"] if p["kind"]=="cell" and p.get("table")==1 and (p.get("old") or {}).get("row")==4 and p["period"]=="2027-09-30")
        cash=next(p for p in plan["positions"] if p["kind"]=="cell" and p["account"]=="货币资金" and p["period"]=="2027-09-30")
        def buggy(root,safe,author):
            ids=[]
            for pos,ti,ri,value in [(loan,1,4,"90.00"),(cash,0,2,"51.00")]:
                if next(p for p in safe["positions"] if p["id"]==pos["id"]).get("expected") is None:continue
                p=root.find(q("body")).findall(q("tbl"))[ti].findall(q("tr"))[ri].findall(q("tc"))[1].find(q("p"))
                Patcher(root,True,author).patch(p,paragraph_text(p),value);ids.append(pos["id"])
            return {"corrected":ids}
        report=repair_with_evidence(doc._element,plan,"Test",base,buggy)
        self.assertEqual(amount(doc._element,1,4,1),"60.00")
        self.assertEqual(amount(doc._element,0,2,1),"51.00")
        self.assertIn(loan["id"],report["rolled_back"])
        self.assertNotIn(cash["id"],report["rolled_back"])

    def test_ambiguous_borrowing_scope_cannot_reuse_stale_note_caption(self):
        doc,_=fixture()
        for p in doc.paragraphs:
            if "短期借款按" in p.text:p.text="发行人短期借款及长期借款分类如下。"
        blocks=f.layout_document(doc._element.body)
        t=[b for b in blocks if b["kind"]=="t"][1]
        self.assertIsNone(f.aggregate_account(t))
        self.assertFalse(any(x["account"] in {"短期借款","长期借款","应付票据"} for x in f.fields(t,default_scope="consolidated",default_unit="万元")))

    def test_intervening_other_subject_stops_old_borrowing_heading(self):
        doc,_=fixture()
        for p in list(doc.paragraphs):
            if "短期借款按" in p.text:p._element.getparent().remove(p._element)
        t=[b for b in f.layout_document(doc._element.body) if b["kind"]=="t"][1]
        self.assertIsNone(f.aggregate_account(t))

    def test_explicit_loan_total_with_wrong_model_value_is_corrected(self):
        doc,plan=fixture();base=copy.deepcopy(doc._element)
        p=doc._element.find(q("body")).findall(q("tbl"))[1].findall(q("tr"))[4].findall(q("tc"))[1].find(q("p"))
        Patcher(doc._element,True,"Test").patch(p,"60.00","9.00")
        f.repair_document(doc._element,plan,"Test",base)
        self.assertEqual(amount(doc._element,1,4,1),"60.00")

    def test_source_and_target_restricted_keys_match_by_reason_not_row_order(self):
        doc,_=fixture();t=[b for b in f.layout_document(doc._element.body) if b["kind"]=="t"][2]
        target=f.fields(copy.deepcopy(t),default_scope="consolidated",default_unit="万元")
        source=f.fields(copy.deepcopy(t),default_scope="consolidated",default_unit="万元",source=True)
        key=lambda x:x["account"].split("/")[1:2]+[x["label"]]
        self.assertEqual({tuple(key(x)) for x in target},{tuple(key(x)) for x in source})
        self.assertTrue(all(x["account"].startswith("restricted/") for x in target+source))

    def test_duplicate_or_unknown_restriction_rows_are_not_treated_as_complete(self):
        doc,plan=fixture()
        doc.tables[2].cell(2,2).text="银行承兑汇票保证金"
        doc.tables[2].cell(1,1).text="50.00"
        self.assertFalse(any(i["code"]=="FINANCIAL_DETAIL_SUM_MISMATCH" for i in inspect_output(doc._element,plan)["issues"]))

    def test_second_check_preserves_bytes_and_rejection(self):
        doc,plan=fixture();base=copy.deepcopy(doc._element)
        f.repair_document(doc._element,plan,"Test",base);first=serialized(doc._element)
        report=f.repair_document(doc._element,plan,"Test",base)
        self.assertEqual(report["corrected"],[]);self.assertEqual(serialized(doc._element),first)
        from bondbuddy_file_authoring.check import resolve_revisions,signature
        reject=copy.deepcopy(doc._element);resolve_revisions(reject,False,"Test")
        self.assertEqual(signature(reject),signature(base))

if __name__=="__main__":unittest.main()
