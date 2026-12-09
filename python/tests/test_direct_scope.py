"""Scope counterexamples and real OOXML round trips; all inputs synthetic."""
import io,json,tempfile,unittest,hashlib,re
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from docx import Document
from bondbuddy_file_authoring.direct_scope import policy,validate_operation,ScopeError,audit_document,filled
from bondbuddy_file_authoring.direct_batch import apply,index
from bondbuddy_file_authoring.check import package,stories

class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        for name in ("materials","scratch","output"): (self.root/name).mkdir()
        d=Document();d.add_heading("财务会计信息",1)
        self.old="2024年末资产100万元。2024年较2023年收入增长10%，主要系项目组核实的业务增长。"
        self.new=self.old.replace("2024年末资产100","2025年末资产120")
        d.add_paragraph(self.old);d.save(self.root/"materials/baseline.docx")
        d=Document();d.add_heading("公司甲审计报告",1)
        self.quote="2025年末资产120万元；2025年收入增长主要系新增订单。"
        d.add_paragraph(self.quote);d.save(self.root/"materials/audit.docx")
        self.data={"scope_version":"direct-update-scope-v1","baseline_path":"materials/baseline.docx","revision_author":"BondBuddy-test",
            "target":{"issuer_name":"公司甲","details":{"target_reporting_periods":[{"end":str(y)+"-12-31"} for y in (2023,2024,2025)]}},
            "scope_form_labels":{"funding_purposes":{"working_capital":"补充流动资金"},"money_units":{"yuan":{"label":"元","multiplier":"1"},"ten_thousand":{"label":"万元","multiplier":"10000"},"hundred_million":{"label":"亿元","multiplier":"100000000"}}},
            "materials":[{"material_id":"base","role":"historical","editing_baseline":True,"path":"materials/baseline.docx"},
                         {"material_id":"audit","role":"audit","path":"materials/audit.docx"}],"knowledge":[],"requirements":[]}
        self.records=[{"file":"materials/audit.docx","location":"docx/p/0","text":"公司甲审计报告"},
                      {"file":"materials/audit.docx","location":"docx/p/1","text":self.quote}]
    def op(self,**kwargs):
        op={"location":"docx/p/1","old":self.old,"new":self.new,"topic":"financial_data","reason":"new_period",
            "sources":[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":self.quote}]}
        op.update(kwargs);return op
    def fieldop(self,field,value,new):
        self.data["target"]["details"][field]=value
        return self.op(old="本期发行金额10亿元",new=new,topic="issue_terms",
            sources=[{"kind":"field","path":"target.details."+field,"quote":str(value["value"]) if isinstance(value,dict) else str(value or "")}],
            facts=[{"before":"10","after":re.search(r"金额([0-9]+)",new)[1]}])
    def test_five_financial_roles_can_append_new_analysis(self):
        self.assertEqual([r["topic_codes"] for r in policy()["rules"] if r["role"] in {"audit","financial","interimFinancial","notes","accountDetails"}],
                         [["financial_data","financial_link","financial_analysis"]]*5)
        for role in ("audit","financial","interimFinancial","notes","accountDetails"):
            self.data["materials"][1]["role"]=role
            validate_operation(self.data,self.op(new=self.old+"2025年较2024年收入增长，主要系新增订单。",topic="financial_analysis"),
                               "industry",self.old,records=self.records)
    def test_less_common_financial_account_uses_shared_catalog(self):
        from bondbuddy_file_authoring.direct_scope import financial_fact
        self.assertTrue(financial_fact("报告期商誉余额"))
        self.assertTrue(financial_fact("货币资金余额"))
        for label in ("结算备付金","代理买卖证券款","汇兑收益","收到的税费返还"):
            with self.subTest(label=label):self.assertTrue(financial_fact(label))
    def test_statement_account_cells_are_updated_without_unlocking_other_numeric_cells(self):
        # Regression from the real UI run: both labels are standard statement
        # facts, but neither happened to contain a FIN_WORDS keyword.
        doc=Document();doc.add_heading("财务会计信息",1)
        table=doc.add_table(rows=4,cols=2)
        for row,values in enumerate((("项目","2024年末"),("保险合同准备金","10.25"),
                                     ("支付的各项税费","11.25"),("工商登记编号","12.25"))):
            for col,text in enumerate(values):table.cell(row,col).text=text
        doc.save(self.root/"materials/baseline.docx")
        quote="2025年保险合同准备金20.25万元，支付的各项税费21.25万元。"
        doc=Document();doc.add_heading("公司甲审计报告",1);doc.add_paragraph(quote);doc.save(self.root/"materials/audit.docx")
        records=[self.records[0],{**self.records[1],"text":quote}]
        ops=[self.op(location=f"docx/t/1/{row}/1",old=f"{row+9}.25",new=f"{row+19}.25",
                     sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":quote}])
             for row in (1,2,3)]
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"scratch/edit-plan.json").write_text(json.dumps({"version":"direct-batch-v2","operations":ops}),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        ledger=json.loads((self.root/"output/scope-ledger.json").read_text("utf-8"))
        self.assertEqual([op["location"] for op in ledger["operations"]],["docx/t/1/1/1","docx/t/1/2/1"])
        self.assertEqual([e["code"] for e in ledger["rejected"]],["SCOPE_FINANCIAL_FACT"])
        baseline=package(self.root/"materials/baseline.docx");tracked=package(self.root/"output/tracked.docx")
        self.assertEqual(stories(tracked,False,"BondBuddy-test"),stories(baseline,True))
        self.assertEqual(audit_document(self.data,baseline,tracked,ledger,records)["status"],"passed")
    def test_multilevel_financial_headers_and_quarter_label_round_trip(self):
        doc=Document();doc.add_heading("财务会计信息",1)
        table=doc.add_table(rows=4,cols=3)
        for row,values in enumerate((("项目","2025年3月末/2025年一季度","2024年末"),
                                     ("业务板块","收入金额","占比"),("公路收费","10.25","25.00"),
                                     ("其他服务","20.25","75.00"))):
            for col,text in enumerate(values):table.cell(row,col).text=text
        doc.save(self.root/"materials/baseline.docx")
        quote="2025年1-6月公路收费收入20.50万元。"
        doc=Document();doc.add_heading("公司甲审计报告",1);doc.add_paragraph(quote);doc.save(self.root/"materials/audit.docx")
        records=[self.records[0],{**self.records[1],"text":quote}]
        source=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":quote}]
        ops=[self.op(location="docx/t/1/2/1",old="10.25",new="20.50",sources=source),
             self.op(location="docx/t/1/0/1",old="2025年3月末/2025年一季度",new="2025年6月末/2025年1-6月",
                     topic="financial_link",sources=source)]
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"scratch/edit-plan.json").write_text(json.dumps({"version":"direct-batch-v2","operations":ops}),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        ledger=json.loads((self.root/"output/scope-ledger.json").read_text("utf-8"))
        self.assertEqual(len(ledger["operations"]),2);self.assertEqual(ledger["rejected"],[])
        baseline=package(self.root/"materials/baseline.docx");tracked=package(self.root/"output/tracked.docx")
        self.assertEqual(stories(tracked,False,"BondBuddy-test"),stories(baseline,True))
        self.assertEqual(audit_document(self.data,baseline,tracked,ledger,records)["status"],"passed")
    def test_plain_numeric_cell_is_not_a_period_heading(self):
        from bondbuddy_file_authoring.direct_scope import financial_period_label
        for text in ("10001","2025","10.25","登记于2025年6月"):
            self.assertFalse(financial_period_label(text))
        for text in ("2025年一季度","2025年3月末/2025年一季度","2025年1-6月","２０２５年６月末"):
            self.assertTrue(financial_period_label(text))
        with self.assertRaisesRegex(ScopeError,"实际财务事实"):
            validate_operation(self.data,self.op(old="10001",new="10002"),"finance","工商登记编号 项目",records=self.records,financial_table=True)
    def test_large_table_audit_does_not_reread_whole_table_per_cell(self):
        from bondbuddy_file_authoring import direct_scope
        doc=Document();doc.add_heading("财务会计信息",1)
        table=doc.add_table(rows=81,cols=8)
        for col in range(8):table.cell(0,col).text="项目" if col==0 else f"202{col}年末"
        for row in range(1,81):
            for col in range(8):table.cell(row,col).text="货币资金" if col==0 else "10.25"
        doc.save(self.root/"materials/baseline.docx")
        with patch.object(direct_scope,"node_text",wraps=direct_scope.node_text) as read:
            records=direct_scope.document_records(package(self.root/"materials/baseline.docx"))
        self.assertEqual(len(records["word/document.xml"]),1+81*8)
        self.assertLess(read.call_count,10*81,"whole-table reads must scale with rows, not every cell")
    def test_financial_edit_preserves_registered_capital_in_same_paragraph(self):
        op=self.op(old="注册资本100万元，资产200万元",new="注册资本100万元，资产300万元")
        validate_operation(self.data,op,"issuer","公司基本情况",records=self.records)
    def test_other_requires_independent_content_subtype(self):
        self.data["materials"][1]["role"]="other"
        self.records[0]["text"]="公司甲担保合同";self.records[-1]["text"]="公司甲提供连带责任保证"
        op=self.op(old="担保为一般保证",new="担保为连带责任保证",topic="guarantee",
            facts=[{"before":"一般","after":"连带责任"}],
            sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":"公司甲提供连带责任保证","content_role":"guarantee"}])
        validate_operation(self.data,op,"guarantee","担保",records=self.records)
        self.records[0]["text"]="公司甲行业研究报告"
        with self.assertRaisesRegex(ScopeError,"子类型"):validate_operation(self.data,op,"guarantee","担保",records=self.records)
    def test_guarantor_material_cannot_change_issuer_financials(self):
        self.data["materials"][1]["role"]="guarantorMaterials"
        with self.assertRaisesRegex(ScopeError,"担保人资料"):validate_operation(self.data,self.op(),"finance",self.old,records=self.records)
    def test_registered_capital_is_not_unlocked_by_financial_role(self):
        op=self.op(old="注册资本100万元",new="注册资本120万元")
        with self.assertRaisesRegex(ScopeError,"非财务字段"):validate_operation(self.data,op,"issuer","公司基本情况",records=self.records)
    def test_old_analysis_is_protected_even_with_fake_correction_reason(self):
        for reason in ("new_period","correction"):
            with self.assertRaisesRegex(ScopeError,"历史比较"):
                validate_operation(self.data,self.op(new=self.new.replace("项目组核实的业务增长","公司业务扩大"),topic="financial_link",reason=reason),
                                   "finance",self.old,records=self.records)
    def test_proven_historical_correction_changes_only_supported_cause(self):
        quote="更正2024年较2023年收入增长原因：主要系新增订单。"
        self.records[-1]["text"]=quote
        old=self.old;new=old.replace("主要系项目组核实的业务增长","主要系新增订单")
        op=self.op(new=new,topic="financial_analysis",reason="correction",
            facts=[{"before":"主要系项目组核实的业务增长","after":"主要系新增订单"}],
            sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":quote}])
        validate_operation(self.data,op,"finance",old,records=self.records)
    def test_financial_analysis_cannot_replace_old_prose(self):
        with self.assertRaises(ScopeError):
            validate_operation(self.data,self.op(new="资产规模有所扩大。",topic="financial_analysis"),
                               "finance",self.old,records=self.records)
    def test_amount_field_zero_is_filled_but_other_amount_is_not_authorized(self):
        self.assertTrue(filled(0));self.assertFalse(filled("  "))
        validate_operation(self.data,self.fieldop("issuance_amount",{"value":"0","unit":"hundred_million"},"本期发行金额0亿元"),"issue","发行条款")
        with self.assertRaisesRegex(ScopeError,"新数值"):
            validate_operation(self.data,self.fieldop("issuance_amount",{"value":"10","unit":"hundred_million"},"本期发行金额20亿元"),"issue","发行条款")
        with self.assertRaises(ScopeError):
            validate_operation(self.data,self.fieldop("issuance_amount",None,"本期发行金额20亿元"),"issue","发行条款")
    def test_amount_units_can_change_without_authorizing_other_facts(self):
        op=self.fieldop("issuance_amount",{"value":"0.1","unit":"hundred_million"},"本期发行金额1000万元")
        op["facts"]=[{"before":"10亿元","after":"1000万元"}]
        validate_operation(self.data,op,"issue","发行条款")
    def test_funding_uses_require_specific_filled_member_and_use_canonical_label(self):
        self.data["target"]["details"]["funding_uses"]=[{"purpose":"working_capital","amount":None,"details":None,"target":None}]
        op=self.op(old="募集资金用于项目建设",new="募集资金用于补充流动资金",topic="fund_use",
            facts=[{"before":"项目建设","after":"补充流动资金"}],
            sources=[{"kind":"field","path":"target.details.funding_uses.0.purpose","quote":"补充流动资金"}])
        validate_operation(self.data,op,"fund_use","募集资金用途")
        op["sources"][0]["path"]="target.details.funding_uses.0.amount"
        with self.assertRaises(ScopeError):validate_operation(self.data,op,"fund_use","募集资金用途")
        op["sources"][0]["path"]="target.details.funding_uses"
        with self.assertRaises(ScopeError):validate_operation(self.data,op,"fund_use","募集资金用途")
    def test_field_cannot_invent_approval_status(self):
        op=self.fieldop("issuance_amount",{"value":"10","unit":"hundred_million"},"本期发行金额10亿元已批准")
        with self.assertRaisesRegex(ScopeError,"状态"):validate_operation(self.data,op,"issue","发行条款")
    def test_audit_nonfinancial_risk_does_not_unlock_risk_prose(self):
        op=self.op(old="公司无新增担保",new="公司提供连带责任担保",topic="guarantee")
        with self.assertRaisesRegex(ScopeError,"材料类型"):validate_operation(self.data,op,"risk","担保",records=self.records)
    def test_guarantee_contract_does_not_unlock_industry(self):
        self.data["materials"][1]["role"]="guarantee"
        self.records[-1]["text"]="公司甲提供连带责任担保";op=self.op(old="担保为一般保证",new="担保为连带责任保证",topic="guarantee",
            sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":"公司甲提供连带责任担保"}],facts=[{"before":"一般","after":"连带责任"}])
        validate_operation(self.data,op,"guarantee","担保",records=self.records)
        with self.assertRaisesRegex(ScopeError,"章节"):validate_operation(self.data,op,"industry","行业",records=self.records)
    def test_matching_fact_does_not_license_rephrasing(self):
        self.data["materials"][1]["role"]="guarantee"
        self.records[-1]["text"]="公司甲提供一般保证"
        op=self.op(old="担保方式为一般保证",new="本次采用一般保证的担保方式",topic="guarantee",
            facts=[{"before":"一般保证","after":"一般保证"}],sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":"公司甲提供一般保证"}])
        with self.assertRaisesRegex(ScopeError,"事实相同"):validate_operation(self.data,op,"guarantee","担保",records=self.records)
    def test_guarantee_fact_diff_cannot_rewrite_other_sentence(self):
        self.data["materials"][1]["role"]="guarantee";self.records[-1]["text"]="公司甲提供连带责任担保"
        op=self.op(old="担保为一般保证，项目组已完成核查",new="担保为连带责任保证，信用表现良好",
            topic="guarantee",facts=[{"before":"一般","after":"连带责任"}],
            sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":"公司甲提供连带责任担保"}])
        with self.assertRaisesRegex(ScopeError,"连带改写"):validate_operation(self.data,op,"guarantee","担保",records=self.records)
    def test_negative_user_request_does_not_grant_authority(self):
        self.data["requirements"]=["不要修改担保"]
        op=self.op(old="担保为一般保证",new="担保为连带责任保证",topic="guarantee",reason="explicit_requirement",
            sources=[{"kind":"requirement","index":0,"quote":"不要修改担保"}])
        with self.assertRaises(ScopeError):validate_operation(self.data,op,"guarantee","担保",records=self.records)
    def test_reference_and_knowledge_have_no_edit_authority(self):
        for role in ("historical","reference","other"):
            self.data["materials"][1]["role"]=role
            with self.assertRaises(ScopeError):validate_operation(self.data,self.op(),"finance",self.old,records=self.records)
        with self.assertRaises(ScopeError):validate_operation(self.data,self.op(sources=[{"kind":"knowledge","quote":"知识"}]),"finance",self.old,records=self.records)
    def test_source_quote_and_subject_are_independently_checked(self):
        with self.assertRaises(ScopeError):validate_operation(self.data,self.op(sources=[{"kind":"material","material_id":"audit","location":"docx/p/1","quote":"不存在的引文"}]),"finance",self.old,records=self.records)
        self.records[0]["text"]="其他公司审计报告"
        with self.assertRaisesRegex(ScopeError,"目标发行人"):validate_operation(self.data,self.op(),"finance",self.old,records=self.records)
    def test_batch_partial_rejection_preserves_valid_edit_and_final_audit(self):
        self.data["target"]["details"]["issuance_amount"]=None
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        bad=self.fieldop("issuance_amount",None,"本期发行金额20亿元");bad["location"]="docx/p/0";bad["old"]="财务会计信息"
        plan={"version":"direct-batch-v2","operations":[self.op(),bad]}
        (self.root/"scratch/edit-plan.json").write_text(json.dumps(plan),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        ledger=json.loads((self.root/"output/scope-ledger.json").read_text("utf-8"))
        self.assertEqual(len(ledger["operations"]),1);self.assertEqual(len(ledger["rejected"]),1)
        baseline=package(self.root/"materials/baseline.docx");tracked=package(self.root/"output/tracked.docx")
        self.assertEqual(stories(tracked,False,"BondBuddy-test"),stories(baseline,True))
        report=audit_document(self.data,baseline,tracked,ledger,self.records)
        self.assertEqual(report["status"],"passed");self.assertTrue(report["pending"])
    def test_final_document_rejects_an_unbound_script_change(self):
        d=Document(self.root/"materials/baseline.docx");d.paragraphs[1].text="财务文字被整段重写"
        d.save(self.root/"output/tracked.docx")
        report=audit_document(self.data,package(self.root/"materials/baseline.docx"),package(self.root/"output/tracked.docx"),
                              {"version":"direct-batch-v2","operations":[]},self.records)
        self.assertEqual(report["status"],"needs_confirmation")
        self.assertEqual(report["problems"][0]["code"],"SCOPE_UNBOUND_CHANGE")
    def test_unchanged_text_cannot_hide_format_rewrite(self):
        d=Document(self.root/"materials/baseline.docx");d.paragraphs[1].runs[0].bold=True
        d.save(self.root/"output/tracked.docx")
        report=audit_document(self.data,package(self.root/"materials/baseline.docx"),package(self.root/"output/tracked.docx"),
                              {"version":"direct-batch-v2","operations":[]},self.records)
        self.assertEqual(report["status"],"needs_confirmation")
        self.assertIn("SCOPE_FORMAT",[p["code"] for p in report["problems"]])
    def test_native_delivery_rejects_script_bypass_before_pagination(self):
        from bondbuddy_file_authoring.direct_delivery import deliver
        from bondbuddy_file_authoring.direct_scope import POLICY_PATH
        d=Document(self.root/"materials/baseline.docx");d.paragraphs[1].text="未经许可的整段改写";d.save(self.root/"output/tracked.docx")
        self.data["baseline_sha256"]=hashlib.sha256((self.root/"materials/baseline.docx").read_bytes()).hexdigest()
        self.data["scope_policy_sha256"]=hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest()
        for name,value in [("input.json",self.data),("ledger.json",{"version":"direct-batch-v2","operations":[]})]:
            (self.root/name).write_text(json.dumps(value),encoding="utf-8")
        (self.root/"records.jsonl").write_text("\n".join(json.dumps(r) for r in self.records),encoding="utf-8")
        with patch("bondbuddy_file_authoring.direct_delivery.render_pages") as pagination:
            with self.assertRaisesRegex(ValueError,"WORD_SCOPE_REJECTED"):
                deliver(self.root/"output/tracked.docx",self.root/"materials/baseline.docx",None,"BondBuddy-test",0.7,
                        scope_input=self.root/"input.json",scope_records=self.root/"records.jsonl",scope_ledger=self.root/"ledger.json",scope_audit=self.root/"audit.json")
            pagination.assert_not_called()
        self.assertEqual(json.loads((self.root/"audit.json").read_text("utf-8"))["status"],"needs_confirmation")
    def test_native_noop_delivery_keeps_baseline_with_mocked_pagination(self):
        from bondbuddy_file_authoring.direct_delivery import deliver
        from bondbuddy_file_authoring.direct_scope import POLICY_PATH
        self.data["baseline_sha256"]=hashlib.sha256((self.root/"materials/baseline.docx").read_bytes()).hexdigest()
        self.data["scope_policy_sha256"]=hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest()
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"scratch/edit-plan.json").write_text(json.dumps({"version":"direct-batch-v2","operations":[]}),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        (self.root/"records.jsonl").write_text("\n".join(json.dumps(r) for r in self.records),encoding="utf-8")
        with patch("bondbuddy_file_authoring.direct_delivery.render_pages",return_value=2),patch("bondbuddy_file_authoring.direct_delivery.shutil.which",return_value="synthetic-soffice"),patch("bondbuddy_file_authoring.direct_delivery.subprocess.run",return_value=SimpleNamespace(stdout="synthetic")):
            report=deliver(self.root/"output/tracked.docx",self.root/"materials/baseline.docx",None,"BondBuddy-test",0.7,
                scope_input=self.root/"input.json",scope_records=self.root/"records.jsonl",scope_ledger=self.root/"output/scope-ledger.json")
        self.assertEqual(report["scope_check"]["status"],"passed")
        self.assertEqual(report["scope_check"]["changed"],0)
    def test_native_host_financial_repair_is_checked_at_exact_positions(self):
        from zipfile import ZipFile
        from test_financial_occurrences import FinancialOccurrenceTests
        from bondbuddy_file_authoring.direct_delivery import deliver
        from bondbuddy_file_authoring.direct_scope import POLICY_PATH,document_records
        from bondbuddy_file_authoring.word_patch import serialized
        import difflib
        fixture=FinancialOccurrenceTests();tree,base,plan=fixture.fixture()
        baseline=self.root/"materials/base2.docx";tracked=self.root/"output/repaired.docx"
        def save(path,parts):
            with ZipFile(path,"w") as archive:
                for name,raw in parts.items():archive.writestr(name,raw)
        save(baseline,base);fixture.model_table_only(tree)
        model={**base,"word/document.xml":serialized(tree)};save(tracked,model)
        oldrows=document_records(base)["word/document.xml"];newrows=document_records(model)["word/document.xml"]
        ops=[]
        for oldrow,newrow in zip(oldrows,newrows):
            if oldrow["text"]==newrow["text"]:continue
            ops.append({"location":oldrow["location"],"old":oldrow["text"],"new":newrow["text"],"topic":"financial_data","reason":"new_period",
                        "sources":[{"kind":"material","material_id":"audit","location":"text/1-1","quote":"合成财务数据"}]})
        data={**self.data,"target":{"details":{}},"baseline_sha256":hashlib.sha256(baseline.read_bytes()).hexdigest(),
              "scope_policy_sha256":hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest()}
        plan["baseline_sha256"]=data["baseline_sha256"]
        for name,value in [("native-input.json",data),("native-plan.json",plan),("native-ledger.json",{"version":"direct-batch-v2","operations":ops})]:
            (self.root/name).write_text(json.dumps(value),encoding="utf-8")
        (self.root/"native-records.jsonl").write_text(json.dumps({"file":"materials/audit.docx","location":"text/1-1","text":"合成财务数据"}),encoding="utf-8")
        with patch("bondbuddy_file_authoring.direct_delivery.render_pages",return_value=3),patch("bondbuddy_file_authoring.direct_delivery.shutil.which",return_value="synthetic-soffice"),patch("bondbuddy_file_authoring.direct_delivery.subprocess.run",return_value=SimpleNamespace(stdout="synthetic")):
            report=deliver(tracked,baseline,None,"BondBuddy-test",0.7,
                financial_plan=self.root/"native-plan.json",scope_input=self.root/"native-input.json",
                scope_records=self.root/"native-records.jsonl",scope_ledger=self.root/"native-ledger.json")
        self.assertEqual(report["scope_check"]["status"],"passed")
        self.assertGreater(report["financial_check"]["corrected"],0)
        self.assertEqual(stories(package(tracked),False,"BondBuddy-test"),stories(base,True))

    def test_rejected_host_repair_is_atomic_and_coverage_is_recomputed(self):
        from bondbuddy_file_authoring.direct_delivery import deliver
        from bondbuddy_file_authoring.direct_scope import POLICY_PATH
        from bondbuddy_file_authoring.word_patch import q, Patcher, paragraph_text
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"scratch/edit-plan.json").write_text(json.dumps({"version":"direct-batch-v2","operations":[self.op()]}),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        baseline=self.root/"materials/baseline.docx";tracked=self.root/"output/tracked.docx"
        original=tracked.read_bytes()
        self.data.update(baseline_sha256=hashlib.sha256(baseline.read_bytes()).hexdigest(),
                         scope_policy_sha256=hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest())
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"records.jsonl").write_text("\n".join(json.dumps(x) for x in self.records),encoding="utf-8")
        plan={"version":"financial-occurrences-v1","baseline_sha256":self.data["baseline_sha256"],"tables":[],
              "positions":[{"id":"fixed-position","kind":"unlocated","account":"资产总计","scope":"consolidated",
                            "period":None,"expected":None,"action":"uncovered"}]}
        (self.root/"plan.json").write_text(json.dumps(plan),encoding="utf-8")
        for mode in ("unbound_text","format"):
            def unsafe_repair(root,*_args):
                p=root.find(q("body")).find(q("p"))
                if mode=="unbound_text":Patcher(root,True,"BondBuddy-test").patch(p,paragraph_text(p),"不应改写的发行计划")
                else:
                    from lxml import etree as E
                    run=p.find(q("r"));prop=run.find(q("rPr"))
                    if prop is None:prop=E.SubElement(run,q("rPr"))
                    E.SubElement(prop,q("b"))
                return {"corrected":["fixed-position"]}
            with self.subTest(mode=mode),patch("bondbuddy_file_authoring.financial_occurrences.repair_document",side_effect=unsafe_repair), \
                 patch("bondbuddy_file_authoring.direct_delivery.render_pages",return_value=3), \
                 patch("bondbuddy_file_authoring.direct_delivery.shutil.which",return_value="synthetic"), \
                 patch("bondbuddy_file_authoring.direct_delivery.subprocess.run",return_value=SimpleNamespace(stdout="synthetic")):
                report=deliver(tracked,baseline,None,"BondBuddy-test",0.7,financial_plan=self.root/"plan.json",
                    financial_audit=self.root/"finance.json",scope_input=self.root/"input.json",scope_records=self.root/"records.jsonl",
                    scope_ledger=self.root/"output/scope-ledger.json",scope_audit=self.root/"scope.json")
            self.assertEqual(tracked.read_bytes(),original)
            self.assertEqual(report["scope_check"]["status"],"passed")
            self.assertEqual(report["scope_check"]["host_repair"]["status"],"rolled_back")
            self.assertTrue(report["scope_check"]["host_repair"]["scope_check"]["problems"])
            self.assertEqual(report["financial_check"]["coverage"]["total"],1)
            self.assertEqual(report["financial_check"]["coverage"]["uncovered"],1)
            self.assertEqual(report["financial_check"]["corrected"],0)
            self.assertEqual(report["financial_check"]["status"],"not_checked")
            self.assertIn("financial_repair_scope_rolled_back",report["financial_check"]["unchecked"])

    def test_malformed_scope_ledger_reports_failure_without_crashing(self):
        parts=package(self.root/"materials/baseline.docx")
        for ledger in (None,[],{"version":"direct-batch-v2","operations":"invalid"},{"version":"direct-batch-v2","operations":[None]}):
            report=audit_document(self.data,parts,parts,ledger,self.records)
            self.assertEqual(report["status"],"needs_confirmation")
    def test_noop_has_no_manufactured_revision(self):
        (self.root/"input.json").write_text(json.dumps(self.data),encoding="utf-8")
        (self.root/"scratch/edit-plan.json").write_text(json.dumps({"version":"direct-batch-v2","operations":[]}),encoding="utf-8")
        with redirect_stdout(io.StringIO()):apply(self.root,"scratch/edit-plan.json")
        self.assertEqual(stories(package(self.root/"output/tracked.docx"),True),stories(package(self.root/"materials/baseline.docx"),True))
