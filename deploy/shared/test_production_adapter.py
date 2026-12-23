"""No servers, credentials or external providers required."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import production_adapter as prod
import production_inventory as inv
import gate as g
from test_gate import Fixture, gate as fixture_gate


def report(role, number):
    keys = {inv.component(role, k) for k in inv.ROLES[role][1]}
    items = dict(components={k: "sha256:" + "a" * 64 for k in keys},
                 configs={k: "b" * 64 for k in keys},
                 runtime_sha256={k: "c" * 64 for k in keys & inv.APPS})
    if role == "main":
        items["schema_sha256"] = "d" * 64
    for k in keys & {"web", "worker", "api"}:
        items["components"][k] = "sha256:" + number * 64
    return items


class ProductionPair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.old, self.new = [{k: report(k, n) for k in inv.ROLES} for n in ("1", "2")]
        before = {"environment": "production", "snapshot": inv.combine(**self.old)}
        plan = {"environment": "production", "integration_commit": "a" * 40, "integration_tree": "b" * 40,
                "expected_state_sha256": g.digest(before), "snapshot": inv.combine(**self.new),
                "required_checks": ["pdf-word-electronic"]}
        self.req = g.Gate.request(None, "1" * 32, plan, before)
        self.record = {"old": self.old, "new": self.new, "manifest_sha256": g.digest(plan),
                       "commit": plan["integration_commit"], "tree": plan["integration_tree"]}
        self.cfg = {"private": str(self.root), "batches": str(self.root)}
        self.folder = self.root / g.digest(plan)
        g.atomic_json(self.folder / "batch.json", self.record)

    def test_both_hosts_and_both_egress_components(self):
        snap = inv.combine(**self.old)
        self.assertEqual(len(snap["components"]), 12)
        self.assertEqual(set(snap["runtime_sha256"]), inv.APPS)
        self.assertTrue({"egress", "execution-egress"} <= snap["components"].keys())
        prod.validate_pair(self.old, self.new, self.req)

    def test_missing_worker_or_runtime_rejected(self):
        for section in ("runtime_sha256", "configs", "components"):
            altered = copy.deepcopy(self.old)
            del altered["execution"][section]["worker"]
            with self.assertRaises(ValueError):
                inv.combine(**altered)

    def test_unrelated_service_config_drift(self):
        self.new["main"]["configs"]["ops"] = "f" * 64
        self.req["manifest"]["snapshot"] = inv.combine(**self.new)
        with self.assertRaises(g.Rejected):
            prod.validate_pair(self.old, self.new, self.req)

    def test_reject_mutation_without_matching_pending(self):
        path = self.root / "pending.json"
        g.atomic_json(path, dict(self.req, stage="prepared"))
        prod.check_pending(path, "drain", self.req)
        with self.assertRaises(g.Rejected):
            prod.check_pending(path, "apply", self.req)
        with self.assertRaises(g.Rejected):
            prod.check_pending(path, "drain", dict(self.req, transaction_id="2" * 32))

    def test_candidate_tampering(self):
        self.req["manifest"]["integration_tree"] = "e" * 40
        with self.assertRaises(g.Rejected):
            prod.seal(self.cfg, self.req)

    def test_no_switch_on_unreviewed_schema(self):
        self.req["manifest"]["snapshot"]["schema_sha256"] = "e" * 64
        with self.assertRaises(g.Rejected):
            prod.migration_sql(self.folder, self.record, self.req)

    def test_sql_approval_covers_exact_bytes(self):
        self.req["manifest"]["snapshot"]["schema_sha256"] = "e" * 64
        hashes = {}
        for name in prod.MIGRATIONS:
            g.atomic_json(self.folder / name, {})
            hashes[name] = prod.sha(self.folder / name)
        self.record.update(migrations=hashes, backward_compatible=True)
        sql = prod.migration_sql(self.folder, self.record, self.req)
        self.assertTrue(sql.startswith("BEGIN;") and sql.endswith("COMMIT;"))
        self.assertLess(sql.index("0191"), sql.index("0192"))
        g.atomic_json(self.folder / prod.MIGRATIONS[0], {"changed": True})
        with self.assertRaises(g.Rejected):
            prod.migration_sql(self.folder, self.record, self.req)

    @patch.object(prod, "quiet")
    @patch.object(inv, "inventory")
    @patch.object(prod, "peer_approval")
    @patch.object(prod, "switch")
    def test_peer_replay_wrong_session_and_rollback(self, switch, approve, inventory, quiet):
        inventory.return_value = self.old["execution"]
        send = lambda name: prod.peer(self.cfg, name, self.req, None)
        send("drain")
        with self.assertRaises(g.Rejected):
            prod.peer(self.cfg, "apply", dict(self.req, transaction_id="2" * 32), None)
        send("apply")
        with self.assertRaises(g.Rejected):
            send("apply")
        send("rollback")
        self.assertEqual([x.args[-1] for x in switch.call_args_list], [False, True])
        self.assertEqual(approve.call_count, 2)
        with self.assertRaises(g.Rejected):
            send("drain")

    def test_cannot_launch_foreign_operation(self):
        with self.assertRaises((OSError, g.Rejected)):
            prod.peer(self.cfg, "exec", self.req, None)

    @patch.object(prod, "run")
    def test_ocr_cannot_be_enabled_in_electronic_batch(self, run):
        image = self.new["execution"]["components"]["worker"]
        run.return_value = image.encode()
        path = self.folder / "worker.new.json"
        g.atomic_json(path, {"services": {"worker": {"image": image, "environment": {
            "BB_PDF_WORD_ENABLED": "1", "BB_PDF_WORD_OCR_ENABLED": "1"}}}})
        self.record["compose"] = {"new": {"worker": prod.sha(path)}}
        log = self.folder / "worker.build.log"
        g.atomic_json(log, {"test": True})
        g.atomic_json(self.folder / "worker.build.json", dict(
            commit=self.record["commit"], tree=self.record["tree"], image=image, runtime_sha256="c" * 64,
            component="worker", manifest_sha256=self.req["manifest_sha256"], log_sha256=prod.sha(log)))
        with self.assertRaisesRegex(g.Rejected, "Electronic-only"):
            prod.only_role("execution", self.req, self.record, self.folder, False)

    def test_real_gate_compatible_recovery_and_wrong_hash(self):
        for allow, correct in ((True, True), (False, True), (True, False)):
            with self.subTest(allow=allow, correct=correct), tempfile.TemporaryDirectory() as d:
                f = Fixture(d, "production")
                f.policy["reviewed_additive_recovery"] = allow
                f.plan["snapshot"]["schema_sha256"] = "7" * 64
                f.fail_health_once = True

                def hook(policy, name, request):
                    result = f.hook(policy, name, request)
                    if name == "rollback":
                        f.actual["schema_sha256"] = "7" * 64
                        result.update(retained_schema_sha256="7" * 64 if correct else "8" * 64,
                                      manifest_sha256=g.digest(f.plan))
                    return result

                gate = fixture_gate.Gate(f.policy, hook, lambda *_: None)
                f.approve()
                with self.assertRaises(fixture_gate.Rejected):
                    gate.deploy(f.plan)
                self.assertIn("rollback", f.calls)
                self.assertEqual(gate.pending_path.exists(), not (allow and correct))
                if allow and correct:
                    state = g.read_json(gate.state_path)
                    self.assertEqual(state["snapshot"]["schema_sha256"], "7" * 64)
                    self.assertEqual(state["component_sources"], f.state["component_sources"])
