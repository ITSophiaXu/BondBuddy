import json
import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f


class FinancialIdentityTests(unittest.TestCase):
    def test_prose_uses_net_identity_before_resolving_sources_and_current_asset_ratio(self):
        issuer="合成运输有限公司";old=Document();old.add_paragraph(issuer);old.add_paragraph("第五节 财务信息")
        old.add_paragraph("2034年末，发行人其他应收款为80.00万元，占流动资产的40.00%。")
        source=Document();source.add_paragraph(issuer)
        for title,rows in [("发行人合并资产负债表 单位：万元",[["项目","2035年9月末"],["其他应收款","90.00"],["流动资产合计","200.00"]]),
                           ("发行人其他应收款款项性质 单位：万元",[["项目","2035年9月末"],["其他应收款","120.00"]]),
                           ("发行人其他应收款前五名 单位：万元",[["项目","2035年9月末"],["其他应收款","30.00"]])]:
            source.add_paragraph(title);table=source.add_table(rows=len(rows),cols=2)
            for row,values in zip(table.rows,rows):
                for cell,text in zip(row.cells,values):cell.text=text
        plan=f.build_plan({"baseline_path":"old","source_reporting_periods":[{"end":"2034-12-31"}],
            "target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"}]}}},
            [{"file":"old","blocks":f.layout_document(old._element.body)},{"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        prose=[p for p in plan["positions"] if p["kind"]=="prose"]
        self.assertEqual(len(prose),2);self.assertEqual(float(prose[0]["expected"]),900000);self.assertEqual(float(prose[1]["expected"]),45)
        self.assertEqual(prose[1]["account"],"其他应收款/占流动资产合计比例")
        report=f.repair_document(old._element,plan,"Synthetic");self.assertEqual(report["correct"],2)
        text=f.paragraph_text(old._element.body.findall(f.q("p"))[-1]);self.assertIn("2035年9月末",text);self.assertIn("45.00%",text)

    def test_equal_replacement_does_not_claim_a_write(self):
        doc=Document();node=doc.add_paragraph("已核对的文字")._element
        self.assertFalse(f.try_replace(node,"已核对的文字","已核对的文字",f.Patcher(doc._element,True,"Synthetic"),"Synthetic"))

    def test_explicit_currencies_are_not_interchangeable(self):
        yuan=f.fact_basis({"title":"应收账款 人民币万元"},"客户甲","客户甲")
        dollars=f.fact_basis({"title":"应收账款 万美元"},"客户甲","客户甲")
        self.assertFalse(f.same_basis(yuan,dollars))
        key=("consolidated","2038-09-30","客户甲")
        self.assertIsNone(f.unique_fact({key:[{"value":"10","basis":dollars,"priority":100}]},(*key,None,"元",yuan)))
        mixed=f.fact_basis({"title":"人民币及美元余额"},"客户甲","客户甲")
        self.assertFalse(f.same_basis(mixed,mixed))
        self.assertEqual(f.fact_basis({"title":"人民币及美元余额"},"客户甲","客户甲","美元账面余额")["currency"],"USD")

    def test_counterparty_rows_follow_names_through_reordering_and_json_plan(self):
        issuer="合成通用制造有限公司"
        def document(period,rows,merged=False):
            doc=Document();doc.add_paragraph(issuer);doc.add_paragraph("第五节 财务信息")
            doc.add_paragraph("发行人合并关联方往来余额 单位：万元")
            table=doc.add_table(rows=len(rows)+1,cols=3)
            for cell,text in zip(table.rows[0].cells,["会计科目","关联方名称",period]):cell.text=text
            for row,values in zip(table.rows[1:],rows):
                for cell,text in zip(row.cells,values):cell.text=text
            if merged:table.cell(1,0).merge(table.cell(2,0)).text="其他应收款"
            return doc
        old=document("2037年末",[["其他应收款","对手乙","20.00"],["其他应收款","对手甲","10.00"]],True)
        source=document("2038年9月末",[["其他应收款","对手甲","13.00"],["其他应收款","对手乙","27.00"]],True)
        plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2038-09-30"}]}}},
            [{"file":"old","blocks":f.layout_document(old._element.body)},
             {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        plan=json.loads(json.dumps(plan))
        rows=[p for p in plan["positions"] if p["kind"]=="cell"]
        self.assertEqual(len(rows),2)
        expected={p["basis"]["qualifiers"][0][1]:p["expected"] for p in rows}
        self.assertEqual({name:float(value) for name,value in expected.items()},{"对手甲":130000,"对手乙":270000})
        report=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(report["correct"],2)
        self.assertEqual([f.paragraph_text(row.cells[2]._tc.find(f.q("p"))) for row in old.tables[0].rows[1:]],["27.00","13.00"])
        self.assertFalse(f.repair_document(old._element,plan,"Synthetic")["corrected"])

    def test_unknown_counterparty_cannot_match_another_unknown_row(self):
        basis=f.fact_basis({"title":"关联方往来"},"其他应收款","其他应收款")
        basis["qualifiers"]=[["counterparty","unresolved"]]
        self.assertFalse(f.same_basis(basis,basis))
        key=("consolidated","2038-09-30","其他应收款")
        self.assertIsNone(f.unique_fact({key:[{"value":"10","basis":basis,"priority":100}]},(*key,None,"元",basis)))

    def test_same_row_gross_allowance_and_net_have_distinct_requirements(self):
        issuer="合成制造有限公司"
        def document(period,values):
            doc=Document();doc.add_paragraph(issuer);doc.add_paragraph("第五节 财务信息");doc.add_paragraph("发行人合并应收账款明细 单位：万元")
            table=doc.add_table(rows=4,cols=4)
            table.cell(0,0).text="项目";table.cell(0,1).merge(table.cell(0,3)).text=period
            for cell,text in zip(table.rows[1].cells,["项目","账面余额","坏账准备","账面价值"]):cell.text=text
            for row,label in [(2,"客户甲"),(3,"合计")]:
                table.cell(row,0).text=label
                for cell,text in zip(table.rows[row].cells[1:],values):cell.text=text
            return doc
        old=document("2034年末",["12.00","2.00","10.00"]);source=document("2035年9月末",["15.00","3.00","12.00"])
        data={"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":"2035-09-30"}]}}}
        plan=f.build_plan(data,[{"file":"old","blocks":f.layout_document(old._element.body)},
                               {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
        self.assertEqual(len(plan["positions"]),6)
        self.assertEqual(len({p["id"] for p in plan["positions"]}),6)
        self.assertEqual({p["basis"]["measure"] for p in plan["positions"]},{"gross","allowance","net"})
        report=f.repair_document(old._element,plan,"Synthetic")
        self.assertEqual(report["correct"],6);self.assertEqual(report["wrong"],0)
        self.assertEqual([f.paragraph_text(cell._tc.find(f.q("p"))) for cell in old.tables[0].rows[2].cells[1:]],["15.00","3.00","12.00"])
        # A model changing the gross header to net cannot turn the gross
        # requirement into a second net column merely by retaining the number.
        old.tables[0].cell(1,1).text="账面价值"
        check=f.audit(plan,f.layout_document(old._element.body))
        self.assertGreater(check["unresolved"]+check["uncovered"],0)

    def test_equal_values_do_not_merge_known_distinct_bases(self):
        for qualifier in ["有息债务", "受限资产", "融资租赁", "长期应付款（不含专项）", "长期应付款（含专项）"]:
            with self.subTest(qualifier=qualifier):
                whole=f.fact_basis({"title":"长期应付款"},"长期应付款","长期应付款")
                subset=f.fact_basis({"title":qualifier},"长期应付款","长期应付款")
                key=("consolidated","2031-09-30","长期应付款")
                facts={key:[{"value":"123","priority":100,"basis":whole},
                            {"value":"123","priority":50,"basis":subset}]}
                self.assertIsNone(f.unique_fact(facts,key))
                self.assertEqual(f.unique_fact(facts,(*key,None,"元",subset))["basis"],subset)

    def test_unknown_identity_cannot_select_known_basis(self):
        key=("parent","2032-03-31","其他应收款")
        facts={key:[{"value":"3","priority":100,"basis":{"measure":"net","range":"whole","parent":"","role":"total"}}]}
        self.assertIsNone(f.unique_fact(facts,(*key,None,"元",{})))

    def test_gross_note_and_net_statement_are_bound_separately(self):
        for issuer,period,unit,scale in [("合成甲制造有限公司","2030年9月末","元",1),("合成乙服务有限公司","2033年3月末","万元",10000)]:
            with self.subTest(issuer=issuer):
                def document(net,gross):
                    doc=Document();doc.add_paragraph(issuer);doc.add_paragraph("第五节 财务信息")
                    for title,rows in [("发行人合并资产负债表",[("资产总计",200),("其他应收款",net)]),
                                       ("发行人其他应收款款项性质",[("其他应收款",gross)])]:
                        doc.add_paragraph(title+" 单位："+unit)
                        table=doc.add_table(rows=len(rows)+1,cols=2)
                        for row,values in zip(table.rows,[["项目",period],*[[k,str(v)] for k,v in rows]]):
                            for cell,value in zip(row.cells,values):cell.text=value
                    return doc
                old=document(80,100);source=document(90,120)
                end=f.periods(period)[0]["end"]
                plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":issuer,"details":{"target_reporting_periods":[{"end":end}]}}},
                    [{"file":"old","blocks":f.layout_document(old._element.body)},
                     {"file":"source","financial":True,"blocks":f.layout_document(source._element.body)}])
                values={p["basis"]["measure"]:p["expected"] for p in plan["positions"] if p["account"]=="其他应收款"}
                self.assertEqual(float(values["net"]),90*scale)
                self.assertEqual(float(values["gross"]),120*scale)
                result=f.repair_document(old._element,plan,"Synthetic")
                self.assertEqual(result["wrong"],0)
                self.assertEqual(result["unresolved"],0)
