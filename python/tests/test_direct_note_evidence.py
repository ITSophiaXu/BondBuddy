import unittest
from bondbuddy_file_authoring.direct_evidence import amount_notes, obligations


class NoteEvidenceTests(unittest.TestCase):
    def test_conflicting_relative_period_needs_independent_proof(self):
        table={"material":"m1","loc":"m1/t/2","period":"2032-09-30","declared_flow_period":"2032-06-30",
               "period_conflict":True,"account":"其他收益","unit":"元","scope":"合并","issuer_verified":True,
               "rows":[["项目","本期金额","2032年1-9月"],["财政补助","113","211"]]}
        relative,dated=list(amount_notes(table))
        self.assertIsNone(relative["period"])
        self.assertEqual(dated["period"],"2032-09-30")

    def test_local_control_and_municipal_primary_business_both_required(self):
        p=[{"loc":"p1","text":"发行人是由示例市人民政府批准设立的国有控股公司。"},
           {"loc":"p2","text":"公司作为当地市政基础设施建设的主要承担者，负责道路工程建设。"}]
        empty={"records":[],"note_records":[]}
        self.assertEqual(obligations(p,empty,"SSE","2032-09-30")["applicable"],"proven")
        for pars,venue in [(p[:1],"SSE"),(p[1:],"SSE"),(p,None),(p,"SZSE")]:
            self.assertNotEqual(obligations(pars,empty,venue,"2032-09-30")["applicable"],"proven")
