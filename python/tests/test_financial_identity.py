import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f


class FinancialIdentityTests(unittest.TestCase):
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
