"""Synthetic source identities; no issuer names or values from client files."""
import copy
import unittest
from docx import Document
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.financial_safety import correction_evidence
from bondbuddy_file_authoring.financial_consistency import source_conflicts
from bondbuddy_file_authoring.word_patch import q, Patcher, paragraph_text

ISSUER="合成口径测试有限公司"
PERIOD="2026-06-30"


def statement(doc, title, values=None, refs=False):
    doc.add_paragraph(title)
    doc.add_paragraph("编制单位："+ISSUER)
    doc.add_paragraph("金额单位：人民币元")
    rows=values or [["资产总计","900"],["货币资金","300"],["负债合计","400"],["所有者权益合计","500"]]
    table=doc.add_table(rows=len(rows)+1,cols=3 if refs else 2)
    header=["项目","注释","2026年6月末"] if refs else ["项目","2026年6月末"]
    for cell,text in zip(table.rows[0].cells,header):cell.text=text
    for n,(row,values) in enumerate(zip(table.rows[1:],rows),1):
        texts=[values[0],"十三、"+str(n),values[1]] if refs else values
        for cell,text in zip(row.cells,texts):cell.text=text
    return table


def source(doc):
    return {"file":"source.docx","financial":True,"blocks":f.layout_document(doc._element.body)}


def facts(doc):
    return f.source_facts([source(doc)],{"target":{"issuer_name":ISSUER}})


def records(doc):
    fs,unknown=facts(doc)
    return [{"scope":s,"period":p,"account":a,**v} for (s,p,a),vs in fs.items() for v in vs],unknown


class SourceScopeTests(unittest.TestCase):
    def doc(self):
        d=Document();d.add_paragraph(ISSUER+"合并及母公司财务报表");return d

    def mixed(self):
        d=self.doc();statement(d,"合并资产负债表")
        statement(d,"资产负债表",[["资产总计","700"],["货币资金","100"]],True)
        statement(d,"现金流量表",[["经营活动产生的现金流量净额","20"]])
        d.add_paragraph("十三、母公司财务报表主要项目注释")
        return d

    def test_unqualified_parent_uses_numbered_notes_not_report_default(self):
        rs,_=records(self.mixed())
        self.assertEqual({(r["scope"],r["value"]) for r in rs if r["account"]=="资产总计"},{("consolidated","900"),("parent","700")})
        parent=next(r for r in rs if r["scope"]=="parent" and r["account"]=="资产总计")
        self.assertEqual(parent["scope_proof"]["kind"],"note_references")
        self.assertEqual(source_conflicts({"source_facts":rs}),[])

    def test_cash_statement_inherits_only_proven_parent_group(self):
        rs,_=records(self.mixed())
        cash=next(r for r in rs if r["account"]=="经营活动产生的现金流量净额")
        self.assertEqual(cash["scope"],"parent")
        self.assertEqual(cash["scope_proof"]["kind"],"statement_group")

    def test_report_wide_consolidation_prose_does_not_authorize_scope(self):
        d=self.doc();d.add_paragraph("合并财务报表范围包括多家子公司。")
        statement(d,"资产负债表")
        rs,unknown=records(d);self.assertEqual(rs,[])
        self.assertTrue(any("scope_unresolved" in x for x in unknown))

    def test_unqualified_after_consolidated_is_not_assumed_parent(self):
        d=self.doc();statement(d,"合并资产负债表");statement(d,"资产负债表",[["资产总计","700"]])
        rs,_=records(d);self.assertEqual({r["scope"] for r in rs},{"consolidated"})
        self.assertFalse(any(r["value"]=="700" for r in rs))

    def test_single_note_reference_is_insufficient(self):
        d=self.doc();statement(d,"资产负债表",[["资产总计","700"]],True)
        d.add_paragraph("十三、母公司财务报表主要项目注释")
        self.assertEqual(records(d)[0],[])

    def test_conflicting_note_sections_remain_unknown(self):
        d=self.doc();statement(d,"资产负债表",refs=True)
        d.add_paragraph("十三、母公司财务报表主要项目注释")
        d.add_paragraph("十三、合并财务报表主要项目注释")
        self.assertEqual(records(d)[0],[])

    def test_explicit_title_disagreeing_with_note_references_is_not_trusted(self):
        d=self.doc();statement(d,"合并资产负债表",refs=True)
        d.add_paragraph("十三、母公司财务报表主要项目注释")
        self.assertEqual(records(d)[0],[])

    def test_new_section_stops_parent_group(self):
        d=self.doc();statement(d,"母公司资产负债表")
        d.add_paragraph("六、其他财务资料");statement(d,"现金流量表",[["经营活动产生的现金流量净额","20"]])
        rs,_=records(d);self.assertFalse(any(r["account"]=="经营活动产生的现金流量净额" for r in rs))

    def test_foreign_compiler_cannot_borrow_issuer_scope(self):
        d=self.doc();statement(d,"母公司资产负债表")
        t=statement(d,"现金流量表",[["经营活动产生的现金流量净额","20"]])
        # Replace the compiler immediately before this second table.
        ps=d.paragraphs;ps[-2].text="编制单位：其他合成有限公司"
        rs,_=records(d);self.assertFalse(any(r["account"]=="经营活动产生的现金流量净额" for r in rs))

    def test_owner_equity_account_is_not_parent_scope_evidence(self):
        self.assertIsNone(f.scope("归属于母公司所有者权益合计"))
        d=self.doc();statement(d,"资产负债表",[["归属于母公司所有者权益合计","700"],["资产总计","900"]])
        self.assertEqual(records(d)[0],[])

    def test_existing_model_amount_with_unknown_scope_source_is_preserved(self):
        old=self.doc();old.add_paragraph("第五节 财务信息");statement(old,"发行人合并资产负债表")
        src=self.doc();statement(src,"资产负债表",[["资产总计","1200"]]);src.add_paragraph("合并财务报表范围包括多家子公司。")
        plan=f.build_plan({"baseline_path":"old","target":{"issuer_name":ISSUER,"details":{"target_reporting_periods":[{"end":PERIOD}]}},"source_reporting_periods":[{"end":PERIOD}]},[{"file":"old","blocks":f.layout_document(old._element.body)},source(src)])
        base=copy.deepcopy(old._element);p=old.tables[0].cell(1,1)._tc.find(q("p"))
        Patcher(old._element,True,"Test").patch(p,"900","1100")
        report=f.repair_document(old._element,plan,"Test",base)
        self.assertEqual(paragraph_text(p),"1100");self.assertEqual(report["corrected"],[])

    def test_legacy_scope_label_alone_cannot_authorize_writeback(self):
        d=self.doc();statement(d,"合并资产负债表");rs,_=records(d);fact=next(r for r in rs if r["account"]=="资产总计")
        pos={"action":"update","source":fact,"scope":fact["scope"],"period":PERIOD,"account":fact["account"],"expected":fact["value"]}
        self.assertTrue(correction_evidence({"source_facts":rs},pos)[0])
        for r in rs:r.pop("scope_proof",None)
        self.assertEqual(correction_evidence({"source_facts":rs},pos),(False,"financial_source_scope_unverified"))

    def test_genuine_same_scope_source_conflict_is_retained(self):
        d=self.doc();statement(d,"合并资产负债表");statement(d,"合并资产负债表",[["资产总计","1200"]])
        rs,_=records(d);self.assertEqual(len(source_conflicts({"source_facts":rs})),1)


if __name__=="__main__":unittest.main()
