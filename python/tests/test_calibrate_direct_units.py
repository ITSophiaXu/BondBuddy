import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

import r0_synthetic_fixture as fixture

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
import calibrate_direct_units as gate


class StandardGateTest(unittest.TestCase):
    def test_partial_loss_of_audit_disclosure_blocks_restoration(self):
        before = "材料包括2030年度经审计的财务报告以及2031年1-6月未经审计的财务报告。"
        after = "材料包括2030年度经审计的财务报告以及2031年1-9月财务报表及附注。该期审计状态待核实。"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in (("base.docx", before), ("std.docx", after)):
                with patch.object(fixture, "body", return_value=fixture.p(fixture.r(text))):
                    fixture.write_docx(root / name)
            case = root / "case.json"
            case.write_text(json.dumps({"baseline": "base.docx", "standard": "std.docx"}), encoding="utf-8")
            report = gate.calibrate(case)
            lost = [hit["value"] for hit in report["hits"] if hit["kind"] == "audit_qualification"]
            self.assertEqual(["2031年1-6月未经审计的财务报告"], lost)
            self.assertEqual("list_only", gate.decision([report]))

    def test_clean_standard_comparison_and_known_exception(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            old="截至2025年6月末，货币资金余额为12.30亿元，其中受限资金为2亿元。"
            new="截至2025年9月末，货币资金余额为13.50亿元。"
            for name,text in (("base.docx",old),("std.docx",new)):
                with patch.object(fixture,"body",return_value=fixture.p(fixture.r(text))):
                    fixture.write_docx(p/name)
            cfg=p/"case.json"
            cfg.write_text(json.dumps({"baseline":"base.docx","standard":"std.docx"}),encoding="utf-8")
            r=gate.calibrate(cfg)
            self.assertEqual([(h['kind'],h['value']) for h in r['hits']],[('number','2')])
            (p/"known_errors.yaml").write_text(json.dumps([{"unit":"docx/p/0#s1n2","slot_idx":2,"reason":"已核准的人工漏改"}]),encoding="utf-8")
            r=gate.calibrate(cfg)
            self.assertEqual(gate.decision([r]), "list_only")
            with patch.object(gate, "REGISTERED_CASE_COUNT", 1), patch.object(gate, "REGISTERED_COHORT_SHA256", gate.cohort_identity([r])):
                self.assertEqual(gate.decision([r]), "revert")
            self.assertEqual(len(r["known_errors"]),1)

    def test_only_zero_complete_denominator_enables_revert(self):
        for reports, expected in (([], "list_only"),([{"complete":False,"hits":[]}], "list_only"),
                                  ([{"complete":True,"hits":[{"unit":"docx/p/2#s1"}]}],"list_only"),
                                  ([{"complete":True,"hits":[]}],"list_only")):
            self.assertEqual(gate.decision(reports),expected)

    def test_checks_preserve_other_entries(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"checks.yaml"
            path.write_text('{"C3":"list_only"}',encoding="utf-8")
            gate.write_checks(path,"list_only")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),{"C3":"list_only","UNIT_DELETION":"list_only"})

    def test_only_the_complete_registered_word_pairs_can_open_checks(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            paths = []
            for n in range(6):
                d = directory / str(n)
                d.mkdir()
                with patch.object(fixture, "body", return_value=fixture.p(fixture.r(f"历史披露保留{n}。"))):
                    fixture.write_docx(d / "gold.docx")
                cfg = d / "case.json"
                cfg.write_text(json.dumps({"case": f"case-{n}", "baseline": "gold.docx", "standard": "gold.docx"}))
                paths.append(cfg)
            reports = [gate.calibrate(cfg) for cfg in paths]
            checks = directory / "checks.yaml"
            checks.write_text('{"C3":"list_only","UNIT_DELETION":"list_only"}')
            with patch.object(gate, "REGISTERED_COHORT_SHA256", gate.cohort_identity(reports)):
                self.assertEqual(gate.write_checks(checks, list(reversed(paths)))["mode"], "revert")
                for invalid in (reports[:-1], [*reports[:-1], reports[0]],
                                [*reports[:-1], {**reports[-1], "case": "unknown"}],
                                [*reports[:-1], {**reports[-1], "baseline_sha256": "0"*64}],
                                [*reports[:-1], {**reports[-1], "standard_sha256": "1"*64}],
                                [*reports[:-1], {**reports[-1], "registered_exceptions": [["docx/p/0", None, "new"]]}],
                                [*reports[:-1], {**reports[-1], "periods":[["2020-12-31"], ["2025-12-31"]]}],
                                [*reports[:-1], {**reports[-1], "complete": False}],
                                [*reports[:-1], {**reports[-1], "hits": [{"unit":"docx/p/1#s2"}]}]):
                    self.assertEqual(gate.decision(invalid), "list_only")
                with patch.object(fixture, "body", return_value=fixture.p(fixture.r("替换后的文件。"))):
                    fixture.write_docx(paths[-1].parent / "gold.docx")
                self.assertEqual(gate.write_checks(checks, paths)["mode"], "list_only")
                self.assertEqual(json.loads(checks.read_text()), {"C3":"list_only", "UNIT_DELETION":"list_only"})

    def test_unaligned_substantive_source_block_is_not_a_complete_comparison(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root)
            first = fixture.p(fixture.r("持有人会议需要审议本次议案。"))
            second = fixture.p(fixture.r("基金管理人披露独立风险事项。"))
            for name, body in (("original.docx", first + second), ("gold.docx", first)):
                with patch.object(fixture, "body", return_value=body):
                    fixture.write_docx(d / name)
            cfg = d / "case.json"
            cfg.write_text(json.dumps({"case":"incomplete","baseline":"original.docx","standard":"gold.docx"}))
            report = gate.calibrate(cfg)
            self.assertEqual(report["unaligned_content"], ["docx/p/1"])
            self.assertFalse(report["complete"])
            with patch.object(gate, "REGISTERED_CASE_COUNT", 1), patch.object(gate, "REGISTERED_COHORT_SHA256",gate.cohort_identity([report])):
                self.assertEqual(gate.decision([report]), "list_only")

    def test_partial_or_fabricated_golden_cohort_cannot_persist_revert(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            path = p / "checks.yaml"
            path.write_text('{"C3":"list_only","UNIT_DELETION":"list_only"}', encoding="utf-8")
            for name in ("only.docx", "same.docx"):
                with patch.object(fixture, "body", return_value=fixture.p(fixture.r("历史披露保留。"))):
                    fixture.write_docx(p / name)
            cfg = p / "case.json"
            cfg.write_text(json.dumps({"case": "unregistered", "baseline": "only.docx", "standard": "same.docx"}),
                           encoding="utf-8")
            with patch.object(sys, "argv", ["calibrate", "--case", str(cfg), "--report", str(p / "report.json"),
                                            "--checks", str(path)]):
                gate.main()
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["UNIT_DELETION"], "list_only")
            clean = gate.calibrate(cfg)
            self.assertEqual(gate.decision([clean] * 6), "list_only")
            with self.assertRaises((ValueError, TypeError)):
                gate.write_checks(path, "revert")

    def test_case_specific_reason_required_for_known_error(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"known_errors.yaml"
            path.write_text('[{"unit":"docx/p/1#s2","reason":"已核对人工漏改"}]',encoding="utf-8")
            self.assertIn(("docx/p/1#s2", None),gate.known_errors(path))
            path.write_text('[{"unit":"docx/p/1#s2","check":"OTHER","reason":"另一个检查的例外"}]', encoding="utf-8")
            self.assertEqual({}, gate.known_errors(path))
            path.write_text('[{"unit":"docx/p/1#s2","reason":""}]',encoding="utf-8")
            with self.assertRaises(ValueError):
                gate.known_errors(path)
