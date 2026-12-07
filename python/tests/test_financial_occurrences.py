import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import q,xml,Patcher,paragraph_text,serialized
from bondbuddy_file_authoring.check import stories

class FinancialOccurrenceTests(unittest.TestCase):
    def test_poisoned_expected_cannot_overwrite_correct_source_value(self):
        root,_,plan=self.fixture();self.model_table_only(root)
        position=next(p for p in plan["positions"] if p["account"]=="货币资金" and p["period"]=="2025-06-30")
        position["expected"]="987654321"
        report=f.repair_document(root,plan,"BondBuddy-test")
        self.assertTrue(report["write_guard"]["rejected"])
        text="\n".join(paragraph_text(p) for p in root.iter(q("p")))
        self.assertNotIn("98,765",text)
        self.assertIn("30.00",text)
        self.assertEqual(position["expected"],"987654321")  # frozen plan unchanged

    def test_new_relation_failure_rolls_back_only_affected_block(self):
        from unittest.mock import patch
        root,_,plan=self.fixture();self.model_table_only(root)
        original=f._repair_document
        def faulty(candidate,locked,author,*initial):
            report=original(candidate,locked,author,*initial)
            cell=candidate.find(q("body")).find(q("tbl")).findall(q("tr"))[1].findall(q("tc"))[1]
            p=cell.find(q("p"));patcher=Patcher(candidate,True,author)
            f.try_replace(p,paragraph_text(p),"999.00",patcher,author)
            return report
        with patch.object(f,"_repair_document",faulty):report=f.repair_document(root,plan,"BondBuddy-test")
        self.assertTrue(report["write_guard"]["rolled_back_blocks"])
        text="\n".join(paragraph_text(p) for p in root.iter(q("p")))
        self.assertIn("100.00万元",text)  # independent prose repair survives
        self.assertNotIn("999.00",text)

    def fixture(self):
        issuer="锦禾机械制造有限公司"
        old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("发行人合并资产负债表 单位：万元")
        table=old.add_table(rows=5,cols=3)
        values=[["项目","2024年末","2023年末"],["资产总计","50.00","40.00"],
                ["货币资金","20.00","10.00"],["负债合计","20.00","15.00"],["所有者权益合计","30.00","25.00"]]
        for row,data in zip(table.rows,values):
            for cell,value in zip(row.cells,data):cell.text=value
        old.add_paragraph("截至2024年末，发行人合并资产总计为50.00万元，负债合计为20.00万元。")
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：元")
        t=source.add_table(rows=6,cols=3)
        values=[["项目","2025年6月末","2024年末"],["资产总计","1000000.00","500000.00"],
                ["货币资金","300000.00","200000.00"],["递延所得税负债","50000.00","0.00"],
                ["负债合计","500000.00","200000.00"],["所有者权益合计","500000.00","300000.00"]]
        for row,data in zip(t.rows,values):
            for cell,value in zip(row.cells,data):cell.text=value
        data={"input_hash":"locked","baseline_path":"old.docx","target":{"issuer_name":issuer,
              "details":{"target_reporting_periods":[{"end":"2025-06-30"},{"end":"2024-12-31"}]}},
              "source_reporting_periods":[{"end":"2024-12-31"},{"end":"2023-12-31"}]}
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"old.docx";old.save(p)
            base={n:z.read(n) for z in [ZipFile(p)] for n in z.namelist()}
        root=xml(base["word/document.xml"]);body=root.find(q("body"))
        layouts=[{"file":"old.docx","financial":False,"headers":"","blocks":f.layout_document(body)},
                 {"file":"financial.docx","financial":True,"headers":"","blocks":f.layout_document(source._element.body)}]
        plan=f.build_plan(data,layouts)
        return root,base,plan

    def model_table_only(self, root):
        patcher=Patcher(root,True,"BondBuddy-test")
        table=root.find(q("body")).find(q("tbl"))
        values=[["项目","2025年6月末","2024年末"],["资产总计","100.00","50.00"],
                ["货币资金","30.00","20.00"],["负债合计","50.00","20.00"],["所有者权益合计","50.00","30.00"]]
        for row,vs in zip(table.findall(q("tr")),values):
            for cell,value in zip(row.findall(q("tc")),vs):
                p=cell.find(q("p"));patcher.patch(p,paragraph_text(p),value)
        return root

    def test_unchanged_prose_is_in_frozen_denominator_and_detected(self):
        root,_,plan=self.fixture();self.model_table_only(root)
        report=f.audit(plan,f.layout_document(root.find(q("body"))))
        ps=[p for p in report["positions"] if p["kind"]=="prose"]
        self.assertEqual(len(ps),2)
        self.assertTrue(all(p["verdict"]=="missing" for p in ps))
        self.assertEqual(report["total"],len(plan["positions"]))

    def test_missing_new_account_expected_before_model_inserts_it(self):
        _,_,plan=self.fixture()
        self.assertTrue(any(p["action"]=="insert" and p["account"]=="递延所得税负债" for p in plan["positions"]))

    def test_repair_prose_and_new_row_preserves_rejection(self):
        root,base,plan=self.fixture();self.model_table_only(root)
        report=f.repair_document(root,plan,"BondBuddy-test")
        self.assertEqual(report["missing"],0)
        self.assertEqual(report["wrong"],0)
        self.assertEqual(report["total"],len(plan["positions"]))
        final={**base,"word/document.xml":serialized(root)}
        self.assertEqual(stories(final,False,"BondBuddy-test"),stories(base,True))
        self.assertIn("100.00万元",paragraph_text(root.find(q("body"))[-2]))

    def test_missing_paragraph_is_uncovered_not_removed_from_denominator(self):
        root,_,plan=self.fixture();body=root.find(q("body"))
        for node in list(body):
            if node.tag==q("p") and "资产总计为" in paragraph_text(node):body.remove(node)
        report=f.audit(plan,f.layout_document(body))
        self.assertEqual(report["total"],len(plan["positions"]))
        self.assertEqual(sum(p["verdict"]=="uncovered" for p in report["positions"] if p["kind"]=="prose"),2)

    def test_statement_account_aliases_preserve_distinct_concepts(self):
        self.assertNotEqual(f.account("营业总收入"),f.account("营业收入"))
        self.assertNotEqual(f.account("营业总成本"),f.account("营业成本"))
        self.assertEqual(f.account("1.归属于母公司所有者的净利润（净亏损以“-”号填列）"),"归属于母公司所有者的净利润")

    def test_project_specific_quick_ratio_uses_actual_formula(self):
        facts={("consolidated","2025-06-30",k):[{"value":str(v),"priority":100,"source":"a","location":"x"}]
               for k,v in [("流动资产合计",100),("存货",20),("预付款项",10),("流动负债合计",50)]}
        key=("consolidated","2025-06-30","速动比率")
        a=f.formula_fact(facts,key,["速动比率=(流动资产合计-存货)/流动负债合计"])
        b=f.formula_fact(facts,key,["速动比率=(流动资产合计-存货-预付款项)/流动负债合计"])
        self.assertEqual(a["value"],"1.6");self.assertEqual(b["value"],"1.4")

    def test_untrusted_formula_is_not_executed(self):
        self.assertIsNone(f.formula_fact({},("consolidated","2025-06-30","EBITDA"),["EBITDA=__import__('os').system('x')"]))

    def test_shared_unit_keeps_each_original_position(self):
        values=f.prose_amounts("2023年、2024年末，营业收入分别为10.00、20.00万元。")
        self.assertEqual(len(values),2)
        self.assertEqual([x["unit"] for x in values],["万元","万元"])

    def test_zero_dash_blank_are_distinct(self):
        self.assertEqual(f.decimal("0.00"),0)
        self.assertIsNone(f.decimal("—"));self.assertIsNone(f.decimal(""))

    def test_correct_table_does_not_cover_a_different_prose_occurrence(self):
        root,_,plan=self.fixture();self.model_table_only(root)
        report=f.audit(plan,f.layout_document(root.find(q("body"))))
        self.assertTrue(any(p["verdict"]=="correct" for p in report["positions"] if p["kind"]=="cell"))
        self.assertTrue(all(p["verdict"]!="correct" for p in report["positions"] if p["kind"]=="prose"))


    def test_explicit_day_is_not_moved_to_month_end(self):
        self.assertEqual(f.periods("截至2025年6月15日")[0]["end"],"2025-06-15")
        self.assertEqual(f.periods("2025年6月31日"),[])
        self.assertEqual(f.periods("2025年4—6月")[0]["start"],"2025-04-01")

    def test_equivalent_decimal_sources_are_not_conflicts(self):
        key=("consolidated","2025-06-30","资产总计")
        facts={key:[{"value":"0","priority":100},{"value":"0.00","priority":100}]}
        self.assertIsNotNone(f.unique_fact(facts,key))
        facts[key].append({"value":"1","priority":100})
        self.assertIsNone(f.unique_fact(facts,key))

    def test_conflicting_literals_cannot_be_bypassed_by_formula(self):
        key=("consolidated","2025-06-30","资产负债率")
        facts={key:[{"value":"10","priority":100},{"value":"20","priority":100}]}
        self.assertIsNone(f.formula_fact(facts,key,["资产负债率=10"]))

    def test_quarter_and_half_year_sources_are_distinct(self):
        key=("consolidated","2025-06-30","营业收入")
        facts={key:[{"value":"50","priority":100,"start":"2025-04-01"}]}
        self.assertIsNone(f.unique_fact(facts,key))
        self.assertEqual(f.unique_fact(facts,(*key,"2025-04-01"))["value"],"50")
        facts[key].append({"value":"100","priority":100,"start":"2025-01-01"})
        self.assertEqual(f.unique_fact(facts,key)["value"],"100")

    def test_explicit_percent_formula_is_not_scaled_twice(self):
        key=("consolidated","2025-06-30","资产负债率")
        self.assertEqual(f.formula_fact({},key,["资产负债率=2/4×100%"])["value"],"50.0")
        self.assertEqual(f.formula_fact({},key,["资产负债率=2/4"])["value"],"50.0")

    def test_group_headings_do_not_become_duplicate_financial_facts(self):
        doc=Document();t=doc.add_table(rows=3,cols=2)
        for row,vs in zip(t.rows,[["项目","2025年6月末"],["所有者权益（或股东权益）：",""],["所有者权益合计","100.00"]]):
            for cell,v in zip(row.cells,vs):cell.text=v
        layout={"family":"balance","scope":"consolidated","rows":f.table_layout(t._element)}
        fs=f.fields(layout,default_scope="consolidated",default_unit="万元")
        self.assertEqual(len(fs),1)
        self.assertEqual(fs[0]["value"],"1000000.00")

    def test_original_cost_amortization_and_book_value_do_not_share_a_key(self):
        doc=Document();t=doc.add_table(rows=7,cols=2)
        rows=[["项目","2025年6月末"],["一、原价合计","100"],["其中：软件","100"],
              ["二、累计摊销额合计","20"],["其中：软件","20"],["四、账面价值合计","80"],["其中：软件","80"]]
        for row,vs in zip(t.rows,rows):
            for cell,v in zip(row.cells,vs):cell.text=v
        fs=f.fields({"family":"无形资产","scope":"consolidated","rows":f.table_layout(t._element)},default_unit="元")
        self.assertEqual([x["account"] for x in fs if "软件" in x["account"]],
                         ["无形资产/软件/原价","无形资产/软件/累计摊销","无形资产/软件"])

    def test_parent_company_reference_does_not_borrow_issuer_facts(self):
        root,_,plan=self.fixture()
        data={"baseline_path":"old","materials":[{"path":"old","source_information":{"relation":"parent"}}]}
        result=f.build_plan(data,[{"file":"old","financial":False,"blocks":f.layout_document(root.find(q("body")))}])
        self.assertEqual(result["positions"],[])
        self.assertIn("reference_issuer_financial_inventory_unconfirmed",result["unresolved"])

    def test_mixed_existing_revisions_are_rebuilt_without_nesting(self):
        doc=Document();p=doc.add_paragraph("发行人资产总计为100万元。")._element
        root=doc._element;patcher=Patcher(root,True,"BondBuddy-test")
        patcher.patch(p,paragraph_text(p),"发行人资产总计为120万元。")
        f.replace_text(p,paragraph_text(p),"发行人资产总计为150万元。",patcher,"BondBuddy-test")
        final=root.find(q("body")).find(q("p"))
        self.assertIn("150",paragraph_text(final))
        from bondbuddy_file_authoring.check import resolve_revisions
        rejected=copy.deepcopy(root);resolve_revisions(rejected,False,"BondBuddy-test")
        self.assertEqual(paragraph_text(rejected.find(q("body")).find(q("p"))),"发行人资产总计为100万元。")
        self.assertFalse(any(n.find(".//"+q("ins")) is not None for n in final.iter(q("ins"))))

    def test_historical_fact_with_explicit_prior_period_is_retained(self):
        root,base,plan=self.fixture()
        # The fixture's 2024 values remain a historical table column while the
        # latest narrative references move. Test a genuinely historical citation.
        doc=Document();doc.add_paragraph("第五节 财务信息")
        doc.add_paragraph("2023年末，发行人资产总计为40.00万元。")
        data={"baseline_path":"old","source_reporting_periods":[{"end":"2024-12-31"}],
              "target":{"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}}
        locked=f.build_plan(data,[{"file":"old","financial":False,"blocks":f.layout_document(doc._element.body)}])
        p=locked["positions"][0]
        self.assertEqual(p["action"],"retain");self.assertEqual(p["period"],"2023-12-31")
        self.assertEqual(f.audit(locked,f.layout_document(doc._element.body))["correct"],1)

    def test_missing_period_or_unit_is_uncovered(self):
        doc=Document();doc.add_paragraph("第五节 财务信息")
        doc.add_paragraph("发行人合并资产负债表")
        t=doc.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="报告期末"
        t.cell(1,0).text="资产总计";t.cell(1,1).text="100.00"
        data={"baseline_path":"old","target":{"issuer_name":"合成"}}
        locked=f.build_plan(data,[{"file":"old","financial":False,"blocks":f.layout_document(doc._element.body)}])
        report=f.audit(locked,f.layout_document(doc._element.body))
        self.assertGreater(report["total"],0);self.assertGreater(report["uncovered"],0)
        self.assertEqual(f.summary(report)["status"],"not_checked")

    def test_numeric_row_labels_do_not_become_narrative_aliases(self):
        doc=Document();doc.add_paragraph("第五节 财务信息")
        doc.add_paragraph("发行人其他应收款明细 单位：万元")
        t=doc.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="2024年末"
        t.cell(1,0).text="1234";t.cell(1,1).text="12"
        doc.add_paragraph("发行人资产总计为1234万元。")
        locked=f.build_plan({"baseline_path":"old"},[{"file":"old","financial":False,"blocks":f.layout_document(doc._element.body)}])
        self.assertFalse(any(x["account"]=="1234" for x in locked["positions"]))



    def test_lost_financial_clause_is_restored_without_replacing_other_prose(self):
        root,base,plan=self.fixture();body=root.find(q("body"))
        node=next(n for n in body if n.tag==q("p") and "资产总计为" in paragraph_text(n))
        old=paragraph_text(node);prefixed="1、"+old
        Patcher(root,False).patch(node,old,prefixed)
        base["word/document.xml"]=serialized(root)
        for p in plan["positions"]:
            if p["kind"]=="prose":
                p["text"]=prefixed;p["span"]=[x+2 for x in p["span"]]
        Patcher(root,True,"BondBuddy-test").patch(node,prefixed,"1、发行人资产总计及负债合计的变化仍需关注，偿债安排应结合项目回款。")
        report=f.repair_document(root,plan,"BondBuddy-test")
        self.assertEqual(report["wrong"],0);self.assertEqual(report["missing"],0)
        text=paragraph_text(next(n for n in root.find(q("body")) if n.tag==q("p") and paragraph_text(n).startswith("1、")))
        self.assertIn("偿债安排应结合项目回款",text);self.assertIn("100.00万元",text)
        self.assertEqual(stories({**base,"word/document.xml":serialized(root)},False,"BondBuddy-test"),stories(base,True))

    def test_row_unit_overrides_the_table_unit(self):
        doc=Document();table=doc.add_table(rows=3,cols=2)
        for row,values in zip(table.rows,[["项目","2025年6月末"],["全部债务（亿元）","1.23"],["流动比率（倍）","2.1"]]):
            for c,v in zip(row.cells,values):c.text=v
        items=f.fields({"family":"metrics","scope":"consolidated","rows":f.table_layout(table._element)},default_unit="万元")
        self.assertEqual(items[0]["unit"],"亿元");self.assertEqual(items[0]["value"],"123000000.00")
        self.assertEqual(items[1]["unit"],"倍")

    def test_latest_explicit_unit_wins(self):
        self.assertEqual(f.unit("旧表单位：万元 新表单位：元"),"元")



    def test_second_scope_header_does_not_overwrite_the_initial_period(self):
        def c(text,col,span=1):return {"text":text,"col":col,"span":span,"row":0,"cell":col,"vmerge":None}
        table={"scope":"consolidated","rows":[[c("项目",0),c("期末余额",1,2),c("期初余额",3,2)],
              [c("",0),c("合并",1),c("公司",2),c("合并",3),c("公司",4)],
              [c("资产总计",0),c("100",1),c("80",2),c("90",3),c("70",4)]]}
        cols,_=f.numeric_columns(table,"2025-12-31","consolidated","元")
        self.assertEqual(cols[1]["period"],"2025-12-31");self.assertEqual(cols[2]["scope"],"parent")
        self.assertEqual(cols[3]["period"],"2024-12-31");self.assertEqual(cols[4]["scope"],"parent")

    def test_impairment_and_depreciation_net_values_remain_distinct(self):
        doc=Document();t=doc.add_table(rows=5,cols=2)
        for row,vs in zip(t.rows,[["项目","2025年6月末"],["三、固定资产账面净值合计","100"],
                                ["机器设备","100"],["五、固定资产账面价值合计","80"],["机器设备","80"]]):
            for cell,v in zip(row.cells,vs):cell.text=v
        values=f.fields({"family":"固定资产","scope":"consolidated","rows":f.table_layout(t._element)},default_unit="元")
        machines=[x for x in values if "机器设备" in x["account"]]
        self.assertEqual([x["account"] for x in machines],["固定资产/机器设备/折旧后净值","固定资产/机器设备"])
        self.assertEqual([x["value"] for x in machines],["100","80"])

    def test_aggregate_in_rewritten_prose_is_not_a_subcategory_reference(self):
        refs=f.narrative_references("原稿2024年末土地使用权；截至2025年6月末，合并无形资产为100.00万元。",["无形资产/土地使用权"])
        self.assertEqual(refs[0]["account"],"无形资产")

    def test_period_render_preserves_quarter_start_and_explicit_day(self):
        self.assertEqual(f.period_text("2025-06-30",True,"2025-04-01"),"2025年4—6月")
        self.assertEqual(f.period_text("2025-06-15"),"2025年6月15日")

    def test_repeated_numbered_paragraphs_are_checked_separately(self):
        root,base,plan=self.fixture();body=root.find(q("body"))
        node=next(n for n in body if n.tag==q("p") and "资产总计为" in paragraph_text(n))
        bi=list(body).index(node);old=paragraph_text(node)
        Patcher(root,False).patch(node,old,"1、"+old)
        other=copy.deepcopy(node);Patcher(root,False).patch(other,paragraph_text(other),"2、"+old)
        body.insert(bi+1,other)
        originals=[x for x in plan["positions"] if x["kind"]=="prose"]
        for x in originals:
            x["text"]="1、"+old;x["span"]=[v+2 for v in x["span"]]
        for x in originals:
            y=copy.deepcopy(x);y["id"]=x["id"]+":second";y["block"]=bi+1;y["text"]="2、"+old
            plan["positions"].append(y)
        self.model_table_only(root)
        report=f.audit(plan,f.layout_document(body))
        refs=[x for x in report["positions"] if x["kind"]=="prose"]
        self.assertEqual(len(refs),4);self.assertTrue(all(x["verdict"]=="missing" for x in refs))
        repaired=f.repair_document(root,plan,"BondBuddy-test")
        self.assertTrue(all(x["verdict"]=="correct" for x in repaired["positions"] if x["kind"]=="prose"))



    def test_total_revenue_mapping_requires_an_explicit_main_statement_total(self):
        def make(financial_component=False):
            issuer="合成装备公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
            old.add_paragraph("发行人合并利润表 单位：万元")
            t=old.add_table(rows=3,cols=2)
            for row,vs in zip(t.rows,[["项目","2024年度"],["一、营业总收入","20"],["其中：营业收入","18"]]):
                for c,v in zip(row.cells,vs):c.text=v
            source=Document();source.add_paragraph(issuer);source.add_paragraph("合并利润表 单位：元");source.add_paragraph("2025年1—6月")
            rows=[["项目","本期金额"],["一、营业收入","100000"]]
            if financial_component:rows.append(["手续费及佣金收入","1000"])
            rows.append(["减：营业成本","50000"])
            t=source.add_table(rows=len(rows),cols=2)
            for row,vs in zip(t.rows,rows):
                for c,v in zip(row.cells,vs):c.text=v
            data={"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}}
            return f.build_plan(data,[{"file":"old","financial":False,"blocks":f.layout_document(old._element.body)},
                {"file":"source","financial":True,"headers":"","blocks":f.layout_document(source._element.body)}])
        mapped=make()
        total=next(x for x in mapped["positions"] if x["account"]=="营业总收入")
        component=next(x for x in mapped["positions"] if x["account"]=="营业收入")
        self.assertEqual(total["expected"],"100000");self.assertEqual(total["source"]["mapping"],"explicit_main_statement_revenue_total")
        self.assertEqual(component["action"],"unresolved")
        ambiguous=make(True)
        self.assertIsNone(next(x for x in ambiguous["positions"] if x["account"]=="营业总收入")["expected"])

    def test_midyear_flow_heading_does_not_pollute_annual_comparative_start(self):
        doc=Document();doc.add_paragraph("合成公司");doc.add_paragraph("合并利润表 单位：元");doc.add_paragraph("2025年4—6月")
        t=doc.add_table(rows=2,cols=3)
        for row,vs in zip(t.rows,[["项目","2025年4—6月","2024年度"],["一、营业收入","30","100"]]):
            for c,v in zip(row.cells,vs):c.text=v
        facts,issues=f.source_facts([{"file":"source","financial":True,"headers":"","blocks":f.layout_document(doc._element.body)}],{"target":{"issuer_name":"合成公司"}})
        self.assertFalse(issues)
        self.assertEqual(f.unique_fact(facts,("consolidated","2024-12-31","营业收入"))["value"],"100")
        self.assertIsNone(f.unique_fact(facts,("consolidated","2025-06-30","营业收入")))
        self.assertEqual(f.unique_fact(facts,("consolidated","2025-06-30","营业收入","2025-04-01"))["value"],"30")


    def test_auxiliary_financial_reference_is_uncovered_in_the_fixed_denominator(self):
        doc=Document();doc.add_paragraph("第五节 财务信息")
        plan=f.build_plan({"baseline_path":"old"},[{"file":"old","financial":False,"blocks":f.layout_document(doc._element.body),
            "auxiliary":[{"part":"word/footnotes.xml","text":"截至2024年末，发行人资产总计为100.00万元。"}]}])
        report=f.audit(plan,f.layout_document(doc._element.body))
        self.assertEqual(report["total"],1);self.assertEqual(report["uncovered"],1)
        self.assertEqual(f.summary(report)["status"],"not_checked")


    def test_delta_subset_and_constraint_are_not_replaced_with_current_totals(self):
        issuer="合成公司"
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：元")
        t=source.add_table(rows=4,cols=3)
        for row,vs in zip(t.rows,[["项目","2025年6月末","2024年末"],["资产总计","1000000","900000"],
                                ["负债合计","500000","450000"],["其他应收款","300000","200000"]]):
            for c,v in zip(row.cells,vs):c.text=v
        def locked(text):
            old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息");old.add_paragraph(text)
            return f.build_plan({"baseline_path":"old","source_reporting_periods":[{"end":"2024-12-31"}],
                "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}},
                [{"file":"old","financial":False,"blocks":f.layout_document(old._element.body)},
                 {"file":"source","financial":True,"headers":"","blocks":f.layout_document(source._element.body)}])
        for text in ["截至2024年末，发行人资产总计增加了10.00万元。",
                     "截至2024年末，发行人五年以上其他应收款为10.00万元。"]:
            p=locked(text)["positions"][0]
            self.assertEqual(p["action"],"unresolved");self.assertIsNone(p["expected"])
        constraint=locked("截至2024年末，发行人资产负债率不得超过75.00%。")["positions"][0]
        self.assertEqual(constraint["action"],"retain");self.assertEqual(constraint["expected"],"75.00")
        self.assertEqual(constraint["period"],"2024-12-31")

    def test_unresolved_ratio_column_is_not_dropped_from_coverage(self):
        doc=Document();doc.add_paragraph("第五节 财务信息");doc.add_paragraph("发行人资产结构 单位：万元")
        t=doc.add_table(rows=2,cols=3)
        for row,vs in zip(t.rows,[["项目","2024年末","同比变化（%）"],["资产总计","100.00","5.00"]]):
            for c,v in zip(row.cells,vs):c.text=v
        plan=f.build_plan({"baseline_path":"old"},[{"file":"old","financial":False,"blocks":f.layout_document(doc._element.body)}])
        self.assertEqual(len(plan["positions"]),2)
        report=f.audit(plan,f.layout_document(doc._element.body))
        self.assertEqual(report["uncovered"],1);self.assertEqual(f.summary(report)["status"],"not_checked")

    def test_main_statement_unknown_account_keeps_matching_source_identity(self):
        doc=Document();t=doc.add_table(rows=2,cols=2)
        t.cell(0,0).text="项目";t.cell(0,1).text="2025年1—6月"
        t.cell(1,0).text="收到的其他与经营活动有关的现金";t.cell(1,1).text="20"
        table={"family":"cash","scope":"consolidated","rows":f.table_layout(t._element)}
        old=f.fields(table,default_unit="元",source=False);source=f.fields(table,default_unit="元",source=True)
        self.assertEqual(old[0]["account"],source[0]["account"])
        self.assertEqual(old[0]["account"],"收到其他与经营活动有关的现金")
        self.assertEqual(old[0]["statement_use"],"cash")

    def test_new_standard_line_is_expected_even_if_it_was_previously_nonzero(self):
        issuer="合成公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("发行人合并资产负债表 单位：元")
        t=old.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="2024年末"
        t.cell(1,0).text="资产总计";t.cell(1,1).text="1000"
        source=Document();source.add_paragraph(issuer);source.add_paragraph("合并资产负债表 单位：元")
        t=source.add_table(rows=3,cols=3)
        for row,vs in zip(t.rows,[["项目","2025年6月末","2024年末"],["资产总计","2000","1000"],["递延所得税负债","50","30"]]):
            for c,v in zip(row.cells,vs):c.text=v
        plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}},
            [{"file":"old","financial":False,"blocks":f.layout_document(old._element.body)},
             {"file":"source","financial":True,"headers":"","blocks":f.layout_document(source._element.body)}])
        self.assertTrue(any(x["account"]=="递延所得税负债" and x["action"]=="insert" for x in plan["positions"]))

    def test_a_different_repeated_source_header_cannot_reuse_old_periods(self):
        doc=Document();t=doc.add_table(rows=4,cols=2)
        for row,vs in zip(t.rows,[["项目","2025年1—6月"],["营业收入","100"],
                                ["项目","2025年4—6月"],["净利润","10"]]):
            for c,v in zip(row.cells,vs):c.text=v
        table={"family":"income","scope":"consolidated","rows":f.table_layout(t._element)}
        values=f.fields(table,default_unit="元",source=True)
        self.assertEqual([x["account"] for x in values],["营业收入"])
        self.assertTrue(table["_unresolved_sections"])



    def test_combined_scope_table_checks_each_scope_independently(self):
        issuer="启林实业有限公司"
        def doc(values):
            d=Document();d.add_paragraph(issuer);d.add_paragraph("第五节 财务信息")
            d.add_paragraph("发行人合并及母公司资产负债表 单位：万元")
            t=d.add_table(rows=4,cols=5)
            rows=[["项目","2025年末","","2024年末",""],
                  ["项目","合并","母公司","合并","母公司"],
                  ["资产总计",*values],["负债合计","10","5","8","4"]]
            for row,vs in zip(t.rows,rows):
                for c,v in zip(row.cells,vs):c.text=v
            t.cell(0,1).merge(t.cell(0,2));t.cell(0,3).merge(t.cell(0,4))
            return d
        baseline=doc(["100","40","80","30"])
        source=doc(["120","45","80","30"])
        data={"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2025-12-31"},{"end":"2024-12-31"}]}}}
        plan=f.build_plan(data,[{"file":"old","blocks":f.layout_document(baseline._element.body)},
                              {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        ps=[p for p in plan["positions"] if p["account"]=="资产总计"]
        self.assertEqual(len(ps),4);self.assertEqual(len({p["id"] for p in ps}),4)
        report=f.repair_document(baseline._element,plan,"BondBuddy-test")
        checked=[p for p in report["positions"] if p["account"]=="资产总计"]
        self.assertTrue(all(p["verdict"]=="correct" for p in checked))
        self.assertEqual([p["expected"] for p in ps if p["period"]=="2025-12-31"],["1200000","450000"])

    def test_blank_retention_does_not_accept_a_dash(self):
        root,_,plan=self.fixture()
        p=next(p for p in plan["positions"] if p["kind"]=="cell" and p["account"]=="货币资金" and p["period"]=="2024-12-31")
        p.update(expected=None,action="retain",old={"text":""})
        cell=root.find(q("body")).find(q("tbl")).findall(q("tr"))[2].findall(q("tc"))[1]
        Patcher(root,False).patch(cell.find(q("p")),paragraph_text(cell.find(q("p"))),"—")
        report=f.audit(plan,f.layout_document(root.find(q("body"))))
        self.assertEqual(next(x for x in report["positions"] if x["id"]==p["id"])["verdict"],"wrong")


    def test_metrics_do_not_inherit_preceding_parent_statement_scope(self):
        d=Document();d.add_paragraph("第五节 财务信息");d.add_paragraph("母公司现金流量表")
        d.add_table(rows=1,cols=1).cell(0,0).text="项目"
        d.add_paragraph("（四）财务数据和财务指标情况")
        d.add_paragraph("表：发行人主要财务指标情况 单位：万元")
        t=d.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="2025年末/2025年度"
        t.cell(1,0).text="资产总计";t.cell(1,1).text="100"
        blocks=f.layout_document(d._element.body);last=blocks[-1]
        self.assertEqual(last["scope"],"consolidated")
        self.assertEqual(f.fields(last,default_unit="万元")[0]["period"],"2025-12-31")

    def test_hypothetical_balance_sheet_is_not_updated_as_actual(self):
        self.assertEqual(f.family("假设本期债券募集资金全部计入资产负债表"),"proforma")


    def test_two_baseline_tables_cannot_patch_one_result_table(self):
        root,_,plan=self.fixture()
        plan["tables"].append({**plan["tables"][0],"id":999})
        matched,_=f.select_tables(plan,f.layout_document(root.find(q("body"))))
        self.assertIsNone(matched[0]);self.assertIsNone(matched[999])

    def test_unsafe_local_edit_does_not_discard_other_financial_repairs(self):
        root,_,plan=self.fixture();self.model_table_only(root)
        node=root.find(q("body")).find(q("tbl")).findall(q("tr"))[2].findall(q("tc"))[1].find(q("p"))
        # This amount belongs to a different author's unresolved revision.
        for n in node.iter():
            if n.tag in {q("ins"),q("del")}:n.set(q("author"),"Other-author")
        p=next(p for p in plan["positions"] if p["account"]=="货币资金" and p["period"]=="2025-06-30")
        p["expected"]="900000"
        report=f.repair_document(root,plan,"BondBuddy-test")
        self.assertTrue(all(p["verdict"]=="correct" for p in report["positions"] if p["kind"]=="prose"))
        self.assertTrue(any(p["reason"]=="independent_source_disagrees" for p in report["write_guard"]["rejected"]))
        self.assertIn("30.00",paragraph_text(node))


    def test_industry_investment_is_not_issuer_fixed_assets(self):
        d=Document();d.add_paragraph("第五节 财务信息")
        d.add_paragraph("2024年，全国铁路完成固定资产投资8,506亿元。")
        plan=f.build_plan({"baseline_path":"old","target":{"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}},
                         [{"file":"old","blocks":f.layout_document(d._element.body)}])
        self.assertEqual(plan["positions"][0]["action"],"retain")
        self.assertEqual(plan["positions"][0]["period"],"2024-12-31")
        self.assertEqual(f.audit(plan,f.layout_document(d._element.body))["correct"],1)

    def test_unknown_narrative_subaccount_is_not_replaced_with_total(self):
        d=Document();d.add_paragraph("第五节 财务信息")
        d.add_paragraph("2024年末，其他应收账款为100万元。")
        plan=f.build_plan({"baseline_path":"old"},[{"file":"old","blocks":f.layout_document(d._element.body)}])
        self.assertEqual(plan["positions"][0]["action"],"unresolved")


    def test_continued_statement_keeps_local_units_and_statement_identity(self):
        issuer="启林实业有限公司";d=Document();d.add_paragraph(issuer)
        d.add_paragraph("合并资产负债表 单位：元")
        for rows in [[["项目","2025年末"],["资产总计","1000000"]],
                     [["项目","2025年末"],["负债合计","400000"],["所有者权益合计","600000"]]]:
            t=d.add_table(rows=len(rows),cols=2)
            for row,vs in zip(t.rows,rows):
                for c,v in zip(row.cells,vs):c.text=v
        d.add_paragraph("附注金额单位：万元")
        facts,_=f.source_facts([{"file":"a","financial":True,"blocks":f.layout_document(d._element.body)}],{"target":{"issuer_name":issuer}})
        got=f.unique_fact(facts,("consolidated","2025-12-31","负债合计"))
        self.assertEqual(got["value"],"400000");self.assertEqual(got["family"],"balance")

    def test_composition_percentage_never_uses_amount_as_percentage(self):
        root,_,_=self.fixture();d=Document();d.add_paragraph("第五节 财务信息")
        d.add_paragraph("发行人非流动负债结构 单位：万元")
        t=d.add_table(rows=4,cols=3)
        for row,vs in zip(t.rows,[["项目","2025年6月末","2025年6月末"],["项目","金额","比例"],["应付债券","10.00","50.00"],["非流动负债合计","20.00","100.00"]]):
            for c,v in zip(row.cells,vs):c.text=v
        source=Document();source.add_paragraph("启林实业有限公司");source.add_paragraph("合并资产负债表 单位：元")
        st=source.add_table(rows=4,cols=2)
        for row,vs in zip(st.rows,[["项目","2025年6月末"],["资产总计","1000000"],["应付债券","100000"],["非流动负债合计","200000"]]):
            for c,v in zip(row.cells,vs):c.text=v
        plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":"启林实业有限公司","details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}},
                         [{"file":"old","blocks":f.layout_document(d._element.body)},
                          {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        p=next(p for p in plan["positions"] if p["account"]=="应付债券" and p["unit"]=="%")
        self.assertEqual(p["expected"],"50.0")


    def test_changed_financial_concept_is_uncovered_instead_of_duplicated(self):
        d=Document();d.add_paragraph("第五节 财务信息");d.add_paragraph("发行人合并利润表 单位：万元")
        t=d.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="2025年6月末"
        t.cell(1,0).text="营业收入";t.cell(1,1).text="100"
        plan={"version":f.VERSION,"tables":[{"id":0,"family":"income","scope":"consolidated","unit":"万元","title":"发行人合并利润表","labels":["营业收入"],"periods":["2025-06-30"]}],
              "positions":[{"id":"a","kind":"cell","table":0,"account":"营业总收入","scope":"consolidated","unit":"万元","period":"2025-06-30","expected":"1000000","action":"update","precision":2,
                            "source":{"original_label":"营业收入","mapping":"explicit_main_statement_revenue_total"}}],"unresolved":[]}
        plan["positions"].append({**plan["positions"][0],"id":"historical","period":"2024-12-31","action":"retain","source":None})
        report=f.repair_document(d._element,plan,"BondBuddy-test")
        # A legacy hand-written plan without source evidence cannot authorize a
        # write. Its unsupported update is explicit; the retained row is unlocated.
        self.assertEqual(report["uncovered"],1);self.assertEqual(report["unresolved"],1)
        self.assertEqual(report["missing"],0)
        self.assertEqual(len(d.tables[0].rows),2)


    def test_blank_old_cell_is_not_evidence_for_a_new_period(self):
        d=Document();d.add_paragraph("第五节 财务信息");d.add_paragraph("发行人合并资产负债表 单位：万元")
        t=d.add_table(rows=2,cols=2);t.cell(0,0).text="项目";t.cell(0,1).text="2024年末"
        t.cell(1,0).text="递延收益";t.cell(1,1).text="—"
        plan=f.build_plan({"baseline_path":"old","target":{"details":{"target_reporting_periods":[{"end":"2025-06-30"}]}}},
                         [{"file":"old","blocks":f.layout_document(d._element.body)}])
        self.assertEqual(plan["positions"][0]["action"],"retain_absence")
        report=f.audit(plan,f.layout_document(d._element.body))
        self.assertEqual(report["correct"],0);self.assertEqual(report["unresolved"],1)

if __name__=="__main__":unittest.main()
