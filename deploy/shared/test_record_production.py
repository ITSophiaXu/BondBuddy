import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from record_production import APPS, BRANCH, git, record, remote


class ProductionHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        git("init", "-q", "-b", "main")
        git("config", "user.name", "Release Test")
        git("config", "user.email", "release@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("config", "tag.gpgsign", "false")
        git("init", "--bare", "-q", "remote.git")
        git("remote", "add", "origin", str(Path("remote.git").resolve()))
        git("commit", "--allow-empty", "-qm", "before")
        self.old = git("rev-parse", "HEAD")
        git("tag", "-a", "v1.0.0", "-m", "old")
        git("commit", "--allow-empty", "-qm", "after")
        self.new = git("rev-parse", "HEAD")
        git("push", "-q", "origin", self.old + ":" + BRANCH, "main", "refs/tags/v1.0.0")
        sources = {app: self.old if app == "worker" else self.new for app in APPS}
        snapshot = {"components": {app: "sha256:" + "a" * 64 for app in APPS}}
        state = dict(environment="production", integration_commit=self.new,
                     integration_tree=git("rev-parse", "HEAD^{tree}"), component_sources=sources,
                     component_provenance={k: {"commit": v} for k, v in sources.items()}, snapshot=snapshot)
        raw = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
        self.status = dict(environment="production", state=state, state_sha256=hashlib.sha256(raw).hexdigest(),
                           actual_snapshot=snapshot, pending=False, runtime_matches_registry=True)

    def publish(self, **updates):
        with contextlib.redirect_stdout(io.StringIO()):
            record("v1.0.0", "v1.0.1", self.new, {**self.status, **updates}, True)

    def test_preview_and_publish(self):
        before = remote()
        with contextlib.redirect_stdout(io.StringIO()):
            record("v1.0.0", "v1.0.1", self.new, self.status)
        self.assertEqual(remote(), before)
        self.publish()
        refs = remote()
        self.assertEqual(refs[BRANCH], self.new)
        self.assertEqual(refs["refs/tags/v1.0.1^{}"], self.new)
        self.assertEqual(refs["refs/tags/v1.0.0"], before["refs/tags/v1.0.0"])
        self.assertIn("worker " + self.old, git("cat-file", "-p", refs["refs/tags/v1.0.1"]))
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.publish()

    def test_reject_drift_and_nonproduction(self):
        before = remote()
        for change in [dict(environment="test"), dict(pending=True), dict(runtime_matches_registry=False),
                       dict(actual_snapshot={}), dict(state_sha256="stale")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.publish(**change)
        self.assertEqual(remote(), before)

    def test_tag_rejection_is_atomic(self):
        hook = Path("remote.git/hooks/update")
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b'#!/bin/sh\n[ "$1" != refs/tags/v1.0.1 ]\n')
        hook.chmod(0o755)
        before = remote()
        with self.assertRaises(subprocess.CalledProcessError):
            self.publish()
        self.assertEqual(remote(), before)

    def test_detect_incomplete_remote_change(self):
        before = remote()
        after = {**before, BRANCH: self.new}

        def fail_push(*args, **kwargs):
            if args[0] == "push":
                raise subprocess.CalledProcessError(1, "git push")
            return git(*args, **kwargs)

        with patch("record_production.remote", side_effect=[before, after]), \
             patch("record_production.git", side_effect=fail_push), \
             self.assertRaisesRegex(ValueError, "reconcile"):
            self.publish()

    def test_tag_reuse_and_wrong_candidate(self):
        git("push", "-q", "origin", self.old + ":refs/tags/v1.0.1")
        with self.assertRaisesRegex(ValueError, "already"):
            self.publish()
        with self.assertRaisesRegex(ValueError, "Wrong release commit"):
            record("v1.0.0", "v1.0.2", self.old, self.status, True)
        self.assertEqual(remote()[BRANCH], self.old)
