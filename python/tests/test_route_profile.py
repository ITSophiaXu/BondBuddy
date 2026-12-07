import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docx import Document

from bondbuddy_file_authoring.direct_prepare import prepare


class RouteProfileTests(unittest.TestCase):
    def test_prepare_uses_effective_route_and_persists_tier_basis(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            (root / "materials").mkdir()
            doc = Document()
            doc.add_paragraph("财务会计信息")
            source = root / "materials/base.docx"
            doc.save(source)
            data = {"baseline_path": "materials/base.docx", "baseline_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "revision_author": "样例作者", "materials": [{"path": "materials/base.docx", "editing_baseline": True,
                    "source_information": {"relation": "same_issuer"}}], "source_reporting_periods": [{"end": "2032-03-31"}],
                    "target": {"issuer_name": "集团样例", "details": {"target_reporting_periods": [{"end": "2032-06-30"}]}}}
            (root / "input.json").write_text(json.dumps(data), encoding="utf-8")
            settings = {"BB_DIRECT_ROUTE_PROFILE": "1", "BB_CODEX_PROVIDER": "copilot_enterprise",
                        "BB_CODEX_MODEL": "gpt-6-sol", "BB_DIRECT_EST_BASE": "320",
                        "BB_DIRECT_EST_ITEM": "0", "BB_DIRECT_EST_TABLE": "0", "BB_DIRECT_STEP_SECONDS": ""}
            for effort, basis in (("max", "measured"), ("high", "fallback_slowest")):
                with self.subTest(effort=effort), patch.dict(os.environ, {**settings, "BB_CODEX_REASONING_EFFORT": effort}):
                    meta = prepare(root)["complexity"]
                    self.assertEqual(meta["tier"], "T2")
                    self.assertEqual((meta["tier_basis"], meta["step_seconds"]), (basis, 7.4))
                    profile = json.loads((root / "scratch/direct-profile.json").read_bytes())
                    self.assertEqual(profile["complexity"], meta)

    def test_capacity_rounding_and_unknown_routes(self):
        from bondbuddy_file_authoring.route_profile import route_profile
        route = "copilot/gpt-6-sol"
        for all_items, high, tier in ((341, 284, "T1"), (342, 284, "T2"), (341, 285, "T2"),
                                      (545, 454, "T2"), (546, 454, "T3"), (545, 455, "T3")):
            self.assertEqual(route_profile(route, "max", all_items, high)["tier"], tier)
        unknown = route_profile("another/route", "max", 342, 0)
        self.assertEqual((unknown["tier"], unknown["tier_basis"]), ("T2", "fallback_slowest"))

    def test_only_recent_distinct_matching_observations_can_correct_by_type(self):
        from bondbuddy_file_authoring.route_profile import route_profile
        route, effort = "copilot/gpt-6-sol", "max"
        def observation(i, requests=18, selected=effort):
            return {"run_id": str(i), "route": route, "reasoning_effort": selected,
                    "by_type": {"period_text": {"requests_per_resolved_item": requests / 10}}}
        def score(history):
            return route_profile(route, effort, 300, 150, {"period_text": 200, "stale_table": 80},
                                 {"period_text": 100}, {"period_text": 1, "stale_table": 4}, history)
        runs = [observation(i) for i in range(5)]
        result = score(runs)
        self.assertEqual((460, 230), (result["est_requests"], result["est_requests_high"]))
        self.assertEqual(result["calibration_by_type"], {"period_text": 1.8})
        self.assertEqual(score(runs[:4] + [observation(7, selected="low")])["est_requests"], 300)
        self.assertEqual(score(runs[:4] + [runs[3]])["est_requests"], 300)
        self.assertEqual(score([observation(i, 13) for i in range(5)])["est_requests"], 300)
        self.assertEqual(score([observation(i, 7) for i in range(5)])["est_requests"], 300)
        self.assertEqual(score([observation(i, 5) for i in range(5)])["est_requests"], 200)
        # Inputs are newest-first as returned by the completed-run store.
        self.assertEqual(score(runs + [observation(6, 8), observation(7, 8), observation(8, 8)])["est_requests"], 460)
