"""Offline adversarial checks for authenticated CI delivery; no SSH, daemon or model."""
import copy
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("candidate", Path(__file__).with_name("ci_candidate.py"))
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
A, B = "a" * 40, "b" * 40


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.payload = self.root / "payload"
        self.payload.mkdir()
        (self.payload / "runtime.tar").write_bytes(b"synthetic immutable runtime")
        for name, count in [("direct.json", 12), ("authoring.json", 9)]:
            (self.payload / name).write_text(json.dumps({"stats": {"expected": count, "unexpected": 0, "flaky": 0, "skipped": 0}}))
        self.meta = {"schema_version": "bondbuddy-test-ci-v2", "environment": "test", "ref": "refs/heads/test/staging",
                     "commit": A, "tree": B, "package_lock_sha256": "c" * 64, "platform": "linux", "arch": "x64",
                     "node_major": 22, "run_id": "123", "files": {name: c.sha(self.payload / name) for name in c.FILES - {"candidate.json"}}}
        self.save()
        self.config = {"environment": "test", "deployment_mode": "merged-test", "ci_candidates_required": True,
                       "private_directory": str(self.root / "private"), "repository": "fixed-repo",
                       "gate_policy": str(self.root / "policy.json")}
        c.g.atomic_json(self.root / "policy.json", {"integration_ref": "refs/heads/test/staging"})

    def save(self):
        (self.payload / "candidate.json").write_text(json.dumps(self.meta))

    def bundle(self, extra=None):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w") as archive:
            for name in sorted(c.FILES):
                archive.add(self.payload / name, arcname=name)
            if extra:
                member = tarfile.TarInfo(extra)
                member.size = 1
                archive.addfile(member, io.BytesIO(b"x"))
        output.seek(0)
        return output

    def git(self, repo, *args):
        if args[0] == "ls-remote":
            return A + "\trefs/heads/test/staging"
        if args[0] == "fetch":
            self.assertIn("--no-write-fetch-head", args)
            return ""
        if args[0] == "rev-parse":
            return B
        raise AssertionError(args)

    def publish(self):
        with patch.object(c.g, "git", side_effect=self.git), patch.object(c.g, "ancestor", return_value=True):
            return c.ingest(self.config, self.bundle())

    def test_pack_checks_compiled_outputs_and_preserves_fixed_runtime_paths(self):
        source=self.root/"source";source.mkdir()
        for name in c.PREFIXES:
            path=source/name
            if name.endswith(".json"):
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"{}")
            else:path.mkdir(parents=True,exist_ok=True)
        for name in ["apps/api/dist/server.js","apps/worker/dist/runtime.js","apps/web/dist/index.html"]:
            path=source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"compiled")
        output=self.root/"packed"
        previous=Path.cwd()
        # A sudo/runuser caller can inherit an owner-only home directory.
        if not os.access(previous, os.X_OK):
            previous=Path(tempfile.gettempdir())
        try:
            os.chdir(source)
            with patch.object(c.sys,"platform","linux"), patch.dict(os.environ,{"GITHUB_REF":"refs/heads/test/staging","GITHUB_EVENT_NAME":"push","GITHUB_RUN_ID":"123"}), patch.object(c.subprocess,"check_output",return_value="v22.1.0"), patch.object(c.g,"git",side_effect=[A,B]):
                c.pack(output,self.payload/"direct.json",self.payload/"authoring.json")
        finally:os.chdir(previous)
        meta,checks=c.validate(output)
        self.assertEqual(meta["commit"],A)
        self.assertEqual(checks[0]["tests"],21)
        with tarfile.open(output/"runtime.tar") as archive:
            self.assertIn("apps/worker/dist/runtime.js",archive.getnames())
            self.assertIn("knowledge",archive.getnames())

    @unittest.skipUnless(os.name == "posix", "Linux-only forced receiver")
    def test_staged_copy_is_sealed_then_validated_and_symlinks_never_followed(self):
        stage=self.root/"stage";stage.mkdir()
        for name in c.FILES:shutil.copyfile(self.payload/name,stage/name)
        with patch.object(c,"STAGING",stage), patch.object(c.g,"git",side_effect=self.git), patch.object(c.g,"ancestor",return_value=True):
            result=c.ingest_staged(self.config)
        self.assertEqual(result["browser_tests"],21)
        (stage/"runtime.tar").unlink();(stage/"runtime.tar").symlink_to(self.payload/"runtime.tar")
        with patch.object(c,"STAGING",stage), self.assertRaises(OSError):c.ingest_staged(self.config)

    def test_runtime_tar_is_stable_when_only_input_mtimes_change(self):
        source=self.root/"stable";source.mkdir()
        for name in c.PREFIXES:
            path=source/name
            if name.endswith(".json"):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"{}")
            else:path.mkdir(parents=True,exist_ok=True)
        a,b=self.root/"a.tar",self.root/"b.tar";c.runtime_archive(a,source)
        for path in source.rglob("*"):os.utime(path,(12345,12345))
        c.runtime_archive(b,source)
        self.assertEqual(c.sha(a),c.sha(b))

    def test_exact_commit_candidate_is_loaded_and_retries_are_idempotent(self):
        for unused in range(2):
            receipt = self.publish()
            self.assertEqual(receipt["browser_tests"], 21)
            loaded = c.load(self.config, A, B, "c" * 64)
            self.assertEqual(loaded["metadata"]["run_id"], "123")
            self.assertEqual(loaded["checks"][0]["passed"], 21)
        with self.assertRaises(c.g.Rejected):
            c.load(self.config, "d" * 40, B, "c" * 64)

    def test_other_tree_dependency_or_corrupted_artifact_never_reuses_receipt(self):
        self.publish()
        for tree, lock in [("d" * 40, "c" * 64), (B, "e" * 64)]:
            with self.assertRaises(c.g.Rejected):
                c.load(self.config, A, tree, lock)
        loaded = c.load(self.config, A, B, "c" * 64)
        (loaded["directory"] / "runtime.tar").write_bytes(b"tampered")
        with self.assertRaises(c.g.Rejected):
            c.load(self.config, A, B, "c" * 64)

    def test_non_test_non_merged_and_partial_or_traversal_uploads_are_rejected(self):
        for cfg in [{**self.config, "environment": "production"}, {**self.config, "deployment_mode": "verified-release"}]:
            with self.assertRaises(c.g.Rejected):
                c.ingest(cfg, self.bundle())
        for extra in ["../../escape", "/etc/sudoers", "candidate.json"]:
            with self.assertRaises(c.g.Rejected):
                c.ingest(self.config, self.bundle(extra))
        with self.assertRaises((c.g.Rejected, tarfile.ReadError)):
            c.ingest(self.config, io.BytesIO(b"incomplete"))
        self.assertFalse((Path(self.config["private_directory"]) / "ci-candidates" / A / "ready.json").exists())

    def test_upload_and_report_limits_apply_before_marking_ready(self):
        with patch.object(c, "MAX_BUNDLE", 100), self.assertRaises(c.g.Rejected):
            c.ingest(self.config, self.bundle())
        for key in ["unexpected", "flaky", "skipped"]:
            stats = {"expected": 12, "unexpected": 0, "flaky": 0, "skipped": 0}
            stats[key] = 1
            (self.payload / "direct.json").write_text(json.dumps({"stats": stats}))
            self.meta["files"]["direct.json"] = c.sha(self.payload / "direct.json")
            self.save()
            with self.assertRaises(c.g.Rejected):
                c.validate(self.payload)

    def test_source_not_in_shared_branch_is_rejected_without_ready_marker(self):
        with patch.object(c.g, "git", side_effect=self.git), patch.object(c.g, "ancestor", return_value=False), self.assertRaises(c.g.Rejected):
            c.ingest(self.config, self.bundle())
        self.assertFalse((Path(self.config["private_directory"]) / "ci-candidates" / A / "ready.json").exists())

    def test_missing_ci_and_strict_release_policy_cannot_fall_back_to_skipping_regressions(self):
        with self.assertRaisesRegex(c.g.Rejected, "wait for Shared deployment safeguards"):
            c.load(self.config, A, B, "c" * 64)
        with self.assertRaises(c.g.Rejected):
            c.load({**self.config, "environment": "production"}, A, B, "c" * 64)
        self.assertIsNone(c.load({**self.config, "ci_candidates_required": False}, A, B, "c" * 64))


if __name__ == "__main__":
    unittest.main()
