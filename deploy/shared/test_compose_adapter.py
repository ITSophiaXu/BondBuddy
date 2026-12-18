"""Offline checks for the real adapter; no daemon, credentials or cloud requests."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("compose_adapter", Path(__file__).with_name("compose_adapter.py"))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
A, B = "a" * 40, "b" * 40
OLD, NEW = "sha256:" + "1" * 64, "sha256:" + "2" * 64


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bb-adapter-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.compose = {"name": "bb-test", "services": {
            "web": {"image": OLD, "environment": {"BB_RELEASE_SHA": A}},
            "api": {"image": OLD, "environment": {"BB_ALLOWED_ORIGIN": "https://test.invalid", "KEEP_PRIVATE_SETTING": "synthetic"}}}}
        self.raw = json.dumps(self.compose, separators=(", ", ": ")).encode()  # Deliberately not canonical.
        self.file = self.dir / "compose.json"
        self.file.write_bytes(self.raw)
        self.cfg = {"environment": "test", "compose_file": str(self.file), "private_directory": str(self.dir / "private"),
                    "repository": str(self.dir), "container_prefix": "bb-test-", "project": "bb-test", "origin": "https://test.invalid",
                    "runtime_paths": {"web": ["/usr/share/nginx/html"]}, "admission_marker": str(self.dir / "draining"),
                    "self_test_command": ["/fixed/self-tests"], "minimum_gate_tests": 38, "allowed_services": ["web", "api"]}
        self.adapter = a.Adapter(self.cfg)
        before = {"components": {"web": OLD, "api": OLD}, "config_sha256": a.sha(self.raw), "schema_sha256": "3" * 64,
                  "runtime_sha256": {"web": "4" * 64}}
        target = copy.deepcopy(self.compose)
        target["services"]["web"]["image"] = NEW
        target["services"]["web"]["environment"]["BB_RELEASE_SHA"] = B
        after = copy.deepcopy(before)
        after["components"]["web"] = NEW
        after["config_sha256"] = a.sha(a.config_bytes(target))
        self.request = {"transaction_id": "synthetic", "manifest": {"integration_commit": B, "integration_tree": A,
                        "snapshot": after, "required_checks": ["gate-regressions", "preserved-behaviors", "source-and-artifacts", "release-quality-policy"]},
                        "before": {"snapshot": before}}

    def test_adapter_refuses_production_even_if_called_with_a_valid_compose(self):
        with self.assertRaises(a.g.Rejected):
            a.Adapter({**self.cfg, "environment": "production"})

    def test_apply_and_rollback_preserve_exact_original_configuration_bytes(self):
        with patch.object(self.adapter, "schema_hash", return_value="3" * 64), patch.object(a, "execute", return_value=b"") as commands:
            self.adapter.switch(self.request)
            changed = a.g.read_json(self.file)
            self.assertEqual(changed["services"]["web"]["image"], NEW)
            self.assertEqual(changed["services"]["api"], self.compose["services"]["api"])
            self.adapter.switch(self.request, rollback=True)
        self.assertEqual(self.file.read_bytes(), self.raw)
        self.assertEqual(sum("up" in args.args[0] for args in commands.call_args_list), 2)

    def test_busy_drain_recovery_resumes_without_needing_a_switch_backup(self):
        with patch.object(self.adapter, "sql", return_value="1"):
            with self.assertRaises(a.g.Rejected): self.adapter.drain(self.request)
        self.assertTrue(Path(self.cfg["admission_marker"]).exists())
        with patch.object(self.adapter, "schema_hash", return_value="3" * 64), patch.object(self.adapter, "snapshot", return_value=self.request["before"]["snapshot"]):
            self.assertEqual(self.adapter.switch(self.request, rollback=True)["scope"], "no-switch-occurred")
        with patch.object(self.adapter, "ready"):
            self.adapter.resume(self.request)
        self.assertFalse(Path(self.cfg["admission_marker"]).exists())
        self.assertEqual(self.file.read_bytes(), self.raw)

    def test_admission_marker_of_a_different_transaction_is_not_removed(self):
        marker = Path(self.cfg["admission_marker"])
        marker.write_text("another-transaction")
        with patch.object(self.adapter, "ready"), self.assertRaises(a.g.Rejected):
            self.adapter.resume(self.request)
        self.assertTrue(marker.exists())

    def test_schema_incompatibility_never_runs_compose_or_restores_database(self):
        with patch.object(self.adapter, "schema_hash", return_value="9" * 64), patch.object(a, "execute") as command:
            with self.assertRaises(a.g.Rejected): self.adapter.switch(self.request)
        command.assert_not_called()
        self.assertEqual(self.file.read_bytes(), self.raw)

    def test_configuration_not_in_manifest_is_not_written(self):
        self.request["manifest"]["snapshot"]["config_sha256"] = "0" * 64
        with patch.object(self.adapter, "schema_hash", return_value="3" * 64), patch.object(a, "execute") as command:
            with self.assertRaises(a.g.Rejected): self.adapter.switch(self.request)
        command.assert_not_called()
        self.assertEqual(self.file.read_bytes(), self.raw)

    def test_runtime_drift_before_any_switch_is_not_overwritten(self):
        with patch.object(self.adapter, "schema_hash", return_value="3" * 64), patch.object(self.adapter, "snapshot", return_value={}):
            with self.assertRaisesRegex(a.g.Rejected, "do not overwrite"):
                self.adapter.switch(self.request, rollback=True)

    def test_infrastructure_noop_does_not_issue_a_fake_application_quality_receipt(self):
        self.request["manifest"]["snapshot"] = copy.deepcopy(self.request["before"]["snapshot"])
        plan = self.request["manifest"]
        a.g.atomic_json(self.adapter.private / "plans" / (a.g.digest(plan) + ".json"), plan)
        with patch.object(a, "execute", return_value=b"Ran 38 tests in 1.0s\n\nOK\n") as command:
            receipt = self.adapter.preflight(self.request)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(command.call_count, 1)
        self.assertNotIn("real_model", json.dumps(receipt))
        self.assertEqual({c["id"] for c in receipt["checks"]}, set(plan["required_checks"]))

    def test_uploaded_manifest_is_not_a_trusted_build_record(self):
        with patch.object(a, "execute") as command:
            with self.assertRaises(FileNotFoundError): self.adapter.preflight(self.request)
        command.assert_not_called()

    def test_changed_artifacts_require_a_controller_owned_build_attestation(self):
        plan = self.request["manifest"]
        a.g.atomic_json(self.adapter.private / "plans" / (a.g.digest(plan) + ".json"), plan)
        with patch.object(a, "execute", return_value=b"Ran 38 tests in 1.0s\n\nOK\n"):
            with self.assertRaises(FileNotFoundError): self.adapter.preflight(self.request)

    def test_runtime_fingerprint_detects_changes_but_ignores_cache_and_timestamps(self):
        class FakeProcess:
            def __init__(self, data): self.stdout, self.stderr, self.returncode = io.BytesIO(data), io.BytesIO(), 0
            def wait(self, **kwargs): return 0
            def poll(self): return 0
        def archive(content, timestamp, cache):
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode="w") as tar:
                for name, value in [("app/main.js", content), ("app/__pycache__/x.pyc", cache)]:
                    info = tarfile.TarInfo(name); info.size = len(value); info.mode = 0o644; info.mtime = timestamp
                    tar.addfile(info, io.BytesIO(value))
            return out.getvalue()
        values = []
        for data in [archive(b"new behavior", 10, b"a"), archive(b"new behavior", 20, b"b"), archive(b"old behavior restored", 20, b"b")]:
            with patch.object(a.subprocess, "Popen", return_value=FakeProcess(data)):
                values.append(self.adapter.runtime_hash("synthetic-container", ["/app"]))
        self.assertEqual(values[0], values[1])
        self.assertNotEqual(values[0], values[2])


if __name__ == "__main__": unittest.main(verbosity=2)
