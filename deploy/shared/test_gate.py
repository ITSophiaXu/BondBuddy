"""Offline deployment failure drills; no Docker, cloud, credentials or model calls."""
import copy
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("shared_gate", Path(__file__).with_name("gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
A, B, TREE = "a" * 40, "b" * 40, "c" * 40
H = "1" * 64


class Fixture:
    def __init__(self, directory, environment="test"):
        self.dir = Path(directory)
        self.state = {"schema_version": gate.VERSION, "environment": environment, "generation": 4,
                      "integration_commit": A, "integration_tree": TREE,
                      "component_sources": {"web": A, "api": A}, "included_prs": {"2077": A},
                      "required_checks": ["direct-start"],
                      "snapshot": {"components": {"web": "sha256:" + "2" * 64, "api": "sha256:" + "3" * 64},
                                   "config_sha256": "4" * 64, "schema_sha256": "5" * 64}}
        self.plan = {"schema_version": gate.VERSION, "environment": environment, "expected_generation": 4,
                     "expected_state_sha256": gate.digest(self.state), "integration_ref": gate.REFS[environment],
                     "integration_commit": B, "integration_tree": TREE, "included_prs": {"2077": A, "2060": B},
                     "component_sources": {"web": B, "api": A}, "required_checks": ["direct-start"],
                     "snapshot": copy.deepcopy(self.state["snapshot"])}
        self.plan["snapshot"]["components"]["web"] = "sha256:" + "6" * 64
        self.plan["snapshot"]["config_sha256"] = "7" * 64
        self.policy = {"environment": environment, "integration_ref": gate.REFS[environment], "repository": str(self.dir),
                       "state_file": str(self.dir / "current.json"), "lock_file": str(self.dir / "deployment.lock"),
                       "journal_directory": str(self.dir / "journal"), "required_checks": ["direct-start"],
                       "approvals_directory": str(self.dir / "approvals"), "hooks": {}}
        gate.atomic_json(self.policy["state_file"], self.state)
        self.actual = copy.deepcopy(self.state["snapshot"])
        self.calls = []
        self.fail = None
        self.fail_health_once = False
        self.bad_receipt = None
        self.bad_backup = False
        self.crash_apply = False
        self.receipt_override = None
        self.drift_during_drain = False

    def receipt(self, plan):
        return {"status": "passed", "integration_commit": plan["integration_commit"], "integration_tree": plan["integration_tree"],
                "manifest_sha256": gate.digest(plan), "checks": [{"id": name, "status": "passed", "tests": 2, "passed": 2,
                  "failed": 0, "skipped": 0, "cancelled": 0, "todo": 0, "evidence_sha256": H} for name in plan["required_checks"]]}

    def hook(self, policy, name, request):
        self.calls.append(name)
        if self.fail == name:
            raise gate.Rejected("Synthetic failure: " + name)
        if name == "snapshot":
            return copy.deepcopy(self.actual)
        if name == "preflight":
            value = self.receipt(request["manifest"])
            if self.bad_receipt:
                self.bad_receipt(value)
            return self.receipt_override or value
        if name == "backup":
            return {"status": "passed", "backup_sha256": H, "off_host_verified": not self.bad_backup, "restore_verified": True}
        if name == "apply":
            self.actual = copy.deepcopy(request["manifest"]["snapshot"])
            if self.crash_apply:
                raise KeyboardInterrupt("Synthetic process death after switching")
        if name == "drain" and self.drift_during_drain:
            self.actual["config_sha256"] = "9" * 64
        if name == "rollback":
            self.actual = copy.deepcopy(request["before"]["snapshot"])
        if name == "health" and self.fail_health_once:
            self.fail_health_once = False
            raise gate.Rejected("Synthetic unhealthy candidate")
        return {"status": "passed"}

    def engine(self):
        return gate.Gate(self.policy, self.hook, lambda *args: None)

    def approve(self, **overrides):
        record = {"status": "approved", "environment": "production", "manifest_sha256": gate.digest(self.plan),
                  "integration_commit": B, "user_authorization_reference": "synthetic-user-turn", "expires_at": "2099-01-01T00:00:00Z"}
        record.update(overrides)
        gate.atomic_json(Path(self.policy["approvals_directory"]) / (gate.digest(self.plan) + ".json"), record)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bb-shared-gate-")
        self.addCleanup(self.temp.cleanup)
        self.f = Fixture(self.temp.name)

    def rejected(self, message):
        with self.assertRaisesRegex(gate.Rejected, message):
            self.f.engine().deploy(self.f.plan)

    def test_success_keeps_unmodified_components_and_records_complete_inventory(self):
        result = self.f.engine().deploy(self.f.plan)
        state = gate.read_json(self.f.policy["state_file"])
        self.assertEqual(result["generation"], 5)
        self.assertEqual(state["included_prs"], self.f.plan["included_prs"])
        self.assertEqual(state["snapshot"], self.f.plan["snapshot"])
        self.assertEqual(state["component_sources"]["api"], A)
        self.assertEqual(self.f.calls, ["snapshot", "preflight", "backup", "drain", "snapshot", "apply", "health", "snapshot", "resume"])
        self.assertFalse(self.f.engine().pending_path.exists())
        self.assertEqual(len(list(Path(self.f.policy["journal_directory"]).glob("*.json"))), 1)

    def test_second_developer_cannot_publish_candidate_prepared_before_first_deployment(self):
        self.f.engine().deploy(self.f.plan)
        self.f.calls.clear()
        self.rejected("generation changed")
        self.assertEqual(self.f.calls, [])

    def test_config_or_runtime_drift_blocks_before_build_or_switch(self):
        self.f.actual["config_sha256"] = "8" * 64
        self.rejected("Runtime drift")
        self.assertEqual(self.f.calls, ["snapshot"])

    def test_omitting_an_existing_pr_is_rejected(self):
        del self.f.plan["included_prs"]["2077"]
        self.rejected("PR was omitted")

    def test_dropping_an_unchanged_service_is_rejected(self):
        del self.f.plan["snapshot"]["components"]["api"]
        self.rejected("component inventory")

    def test_runtime_file_protection_inventory_cannot_be_dropped(self):
        self.f.state["snapshot"]["runtime_sha256"] = {"web": H}
        self.f.plan["expected_state_sha256"] = gate.digest(self.f.state)
        gate.atomic_json(self.f.policy["state_file"], self.f.state)
        self.rejected("Runtime file protection")

    def test_unchanged_mixed_provenance_is_not_relabelled_as_a_clean_build(self):
        legacy = {"mode": "legacy-base-plus-overlays", "base_commit": A, "source_complete": False, "runtime_image": self.f.state["snapshot"]["components"]["api"]}
        self.f.state["component_provenance"] = {"api": legacy}
        self.f.plan["expected_state_sha256"] = gate.digest(self.f.state)
        gate.atomic_json(self.f.policy["state_file"], self.f.state)
        self.f.engine().deploy(self.f.plan)
        result = gate.read_json(self.f.policy["state_file"])
        self.assertEqual(result["component_provenance"]["api"], legacy)
        self.assertEqual(result["component_provenance"]["web"]["mode"], "integrated-build")

    def test_mutable_image_tag_is_not_an_artifact_identity(self):
        self.f.plan["snapshot"]["components"]["web"] = "bondbuddy-web:latest"
        self.rejected("immutable image")

    def test_unchanged_image_cannot_claim_new_source(self):
        self.f.plan["component_sources"]["api"] = B
        self.rejected("relabelled")

    def test_changed_component_must_be_built_from_integrated_candidate(self):
        self.f.plan["component_sources"]["web"] = A
        self.rejected("merged candidate")

    def test_previous_functional_check_cannot_be_removed(self):
        self.f.plan["required_checks"] = []
        self.rejected("cannot be removed")

    def test_forged_evidence_from_another_commit_is_rejected(self):
        self.f.bad_receipt = lambda receipt: receipt.update(integration_commit=A)
        self.rejected("exact source")
        self.assertNotIn("apply", self.f.calls)

    def test_evidence_from_another_artifact_manifest_is_rejected(self):
        self.f.bad_receipt = lambda receipt: receipt.update(manifest_sha256="0" * 64)
        self.rejected("exact source")

    def test_ancestry_passes_but_behavior_regresses_blocks_deployment(self):
        # This models #2077: a later merge retains history but restores an old implementation.
        def failed(receipt):
            receipt["checks"][0].update(status="failed", passed=1, failed=1)
        self.f.bad_receipt = failed
        self.rejected("direct-start")
        self.assertNotIn("backup", self.f.calls)
        self.assertNotIn("apply", self.f.calls)

    def test_empty_skipped_cancelled_or_todo_checks_are_not_passes(self):
        for field in ["skipped", "cancelled", "todo"]:
            receipt = self.f.receipt(self.f.plan)
            receipt["checks"][0][field] = 1
            with self.subTest(field=field), self.assertRaises(gate.Rejected):
                gate.verify_receipt(receipt, self.f.plan)
        receipt["checks"][0].update(tests=0, passed=0, skipped=0, cancelled=0, todo=0)
        with self.assertRaises(gate.Rejected):
            gate.verify_receipt(receipt, self.f.plan)

    def test_backup_without_verified_off_host_copy_blocks_before_drain(self):
        self.f.bad_backup = True
        self.rejected("backup/readback")
        self.assertNotIn("drain", self.f.calls)
        self.assertFalse(self.f.engine().pending_path.exists())

    def test_drain_failure_does_not_switch_candidate_and_reopens_verified_previous_service(self):
        self.f.fail = "drain"
        self.rejected("previous compatible runtime was restored")
        self.assertNotIn("apply", self.f.calls)
        self.assertEqual(self.f.actual, self.f.state["snapshot"])

    def test_change_outside_shared_lock_is_never_overwritten_by_automatic_or_manual_recovery(self):
        self.f.drift_during_drain = True
        self.rejected("outside the shared lock")
        self.assertNotIn("apply", self.f.calls)
        self.assertNotIn("rollback", self.f.calls)
        with self.assertRaisesRegex(gate.Rejected, "manual reconciliation"):
            self.f.engine().recover()
        self.assertEqual(self.f.actual["config_sha256"], "9" * 64)

    def test_unhealthy_candidate_restores_only_sealed_previous_runtime(self):
        self.f.fail_health_once = True
        self.rejected("previous compatible runtime was restored")
        self.assertEqual(self.f.actual, self.f.state["snapshot"])
        state = gate.read_json(self.f.policy["state_file"])
        self.assertEqual(state["integration_commit"], A)
        self.assertEqual(state["generation"], 5)
        self.assertFalse(self.f.engine().pending_path.exists())

    def test_unverified_rollback_retains_pending_and_blocks_new_deployments(self):
        self.f.fail_health_once = True
        self.f.fail = "rollback"
        self.rejected("pending state is retained")
        self.assertTrue(self.f.engine().pending_path.exists())
        self.rejected("Unfinished deployment")
        self.f.fail = None
        self.assertEqual(self.f.engine().recover()["status"], "rolled_back")

    def test_process_death_after_switch_is_recoverable_without_ancestry_downgrade_flag(self):
        self.f.crash_apply = True
        with self.assertRaises(KeyboardInterrupt):
            self.f.engine().deploy(self.f.plan)
        self.assertTrue(self.f.engine().pending_path.exists())
        self.assertEqual(self.f.engine().recover()["status"], "rolled_back")
        self.assertEqual(self.f.actual, self.f.state["snapshot"])

    def test_crash_after_registry_commit_does_not_revert_a_successful_release(self):
        tx = "synthetic-committed-transaction"
        state = {**self.f.state, "generation": 5, "integration_commit": B,
                 "snapshot": self.f.plan["snapshot"], "transaction_id": tx}
        gate.atomic_json(self.f.policy["state_file"], state)
        gate.atomic_json(self.f.engine().pending_path, {"transaction_id": tx, "manifest": self.f.plan, "before": self.f.state})
        self.f.actual = copy.deepcopy(self.f.plan["snapshot"])
        self.assertEqual(self.f.engine().recover()["status"], "committed_transaction_verified")
        self.assertNotIn("rollback", self.f.calls)
        self.assertEqual(gate.read_json(self.f.policy["state_file"]), state)

    def test_recovery_refuses_to_overwrite_a_newer_registry(self):
        gate.atomic_json(self.f.engine().pending_path, {"transaction_id": "old", "manifest": self.f.plan, "before": self.f.state})
        gate.atomic_json(self.f.policy["state_file"], {**self.f.state, "generation": 8})
        with self.assertRaisesRegex(gate.Rejected, "manual reconciliation"):
            self.f.engine().recover()
        self.assertNotIn("rollback", self.f.calls)

    def test_missing_registry_does_not_adopt_inherited_image_labels(self):
        Path(self.f.policy["state_file"]).unlink()
        with self.assertRaises(FileNotFoundError):
            self.f.engine().deploy(self.f.plan)
        self.assertEqual(self.f.calls, [])

    def test_production_uses_main_or_explicit_isolated_hotfix_policy(self):
        self.assertEqual(gate.REFS, {"production": "refs/heads/main", "test": "refs/heads/test/staging"})
        for ref in ["refs/heads/master", "refs/heads/production", "refs/heads/test/staging",
                    "refs/heads/hotfix/../main", "refs/heads/hotfix/x:refs/heads/main"]:
            self.assertFalse(gate.allowed_ref("production", ref))
        self.assertTrue(gate.allowed_ref("production", "refs/heads/hotfix/urgent-12"))
        self.assertFalse(gate.allowed_ref("test", "refs/heads/hotfix/urgent-12"))
        f = self.dir_fixture("production")
        f.plan["integration_ref"] = "refs/heads/hotfix/urgent-12"
        with self.assertRaisesRegex(gate.Rejected, "Wrong protected"):
            f.engine().deploy(f.plan)

    def test_frozen_production_and_staged_hotfix(self):
        plan = {"integration_commit": B, "integration_tree": TREE, "included_prs": {}}
        state = {"integration_commit": A}
        policy = {"environment": "production", "integration_ref": "refs/heads/main", "repository": "fixture"}

        def check(tips, merges=""):
            def answer(repo, *args):
                if args[0] == "remote":
                    return "https://github.com/ITSophiaXu/BondBuddy.git"
                if args[0] == "rev-parse":
                    return TREE if args[-1].endswith("^{tree}") else tips.pop(0)
                if args[0] == "rev-list":
                    return merges
                self.assertEqual(args[0], "fetch")
            with patch.object(gate, "git", answer), patch.object(gate, "ancestor", side_effect=lambda _, x, y: y == B):
                gate.verify_source(plan, state, policy)

        check([B, A])
        with self.assertRaisesRegex(gate.Rejected, "Reconcile"):
            check([B, B])
        policy["integration_ref"] = "refs/heads/hotfix/urgent"
        check([B, A, B])
        with self.assertRaisesRegex(gate.Rejected, "isolated"):
            check([B, A], merges=B)
        with self.assertRaisesRegex(gate.Rejected, "staging"):
            check([B, A, A])

    def test_environment_cannot_cross_from_test_to_production(self):
        self.f.plan["environment"] = "production"
        self.rejected("Environment mismatch")

    def test_full_state_digest_detects_component_metadata_changed_at_same_generation(self):
        self.f.plan["expected_state_sha256"] = "0" * 64
        self.rejected("live-state record")

    def test_policy_cannot_replace_protected_integration_ref_with_personal_branch(self):
        self.f.policy["integration_ref"] = "refs/heads/feature/personal"
        with self.assertRaisesRegex(gate.Rejected, "fixed by environment"):
            self.f.engine()

    def test_legacy_direct_mutation_needs_sealed_context_and_matching_source(self):
        pending = {"transaction_id": "test-nonce", "manifest": self.f.plan, "before": self.f.state}
        gate.atomic_json(self.f.engine().pending_path, pending)
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(gate.Rejected):
            gate.verify_entry(self.f.policy, B)
        with patch.dict(os.environ, {"BB_SHARED_DEPLOY_TRANSACTION": "test-nonce", "BB_SHARED_DEPLOY_HOOK": "apply"}, clear=True):
            gate.verify_entry(self.f.policy, B)
            with self.assertRaises(gate.Rejected):
                gate.verify_entry(self.f.policy, A)
        with patch.dict(os.environ, {"BB_SHARED_DEPLOY_TRANSACTION": "test-nonce", "BB_SHARED_DEPLOY_HOOK": "rollback"}, clear=True):
            gate.verify_entry(self.f.policy, A)

    def test_production_requires_separate_exact_batch_approval(self):
        other = self.dir_fixture("production")
        with self.assertRaises(FileNotFoundError):
            other.engine().deploy(other.plan)
        self.assertEqual(other.calls, [])
        other.approve()
        self.assertEqual(other.engine().deploy(other.plan)["status"], "passed")

    def dir_fixture(self, env):
        temp = tempfile.TemporaryDirectory(prefix="bb-prod-gate-")
        self.addCleanup(temp.cleanup)
        return Fixture(temp.name, env)

    def test_production_rejects_expired_or_different_batch_approval(self):
        f = self.dir_fixture("production")
        for values in [{"expires_at": "2000-01-01T00:00:00Z"}, {"manifest_sha256": "0" * 64},
                       {"integration_commit": A}, {"user_authorization_reference": ""}]:
            f.approve(**values)
            with self.subTest(values=values), self.assertRaises(gate.Rejected):
                gate.verify_authorization(f.plan, f.policy)

    def test_production_rechecks_withdrawn_approval_immediately_before_switch(self):
        f = self.dir_fixture("production")
        f.approve()
        original = f.hook
        def withdraw(policy, name, request):
            result = original(policy, name, request)
            if name == "drain":
                (Path(f.policy["approvals_directory"]) / (gate.digest(f.plan) + ".json")).unlink()
            return result
        with self.assertRaisesRegex(gate.Rejected, "previous compatible"):
            gate.Gate(f.policy, withdraw, lambda *args: None).deploy(f.plan)
        self.assertNotIn("apply", f.calls)
        self.assertEqual(f.actual, f.state["snapshot"])

    def test_interrupted_rollback_commit_uses_rollback_health_context(self):
        tx = "synthetic-completed-rollback"
        state = {**self.f.state, "generation": 5, "transaction_id": tx}
        gate.atomic_json(self.f.policy["state_file"], state)
        gate.atomic_json(self.f.engine().pending_path, {"transaction_id": tx, "manifest": self.f.plan, "before": self.f.state})
        original = self.f.hook
        def old_health(policy, name, request):
            if name in ("health", "resume"):
                self.assertEqual(request.get("operation"), "rollback")
            return original(policy, name, request)
        result = gate.Gate(self.f.policy, old_health, lambda *args: None).recover()
        self.assertEqual(result["status"], "committed_transaction_verified")

    def test_duplicate_json_keys_are_rejected(self):
        p = Path(self.temp.name) / "duplicate.json"
        p.write_text('{"environment":"test","environment":"production"}')
        with self.assertRaisesRegex(gate.Rejected, "Duplicate"):
            gate.read_json(p)

    def test_manifest_cannot_inject_commands_or_bypass_flags(self):
        self.f.plan["skip_checks"] = True
        self.rejected("bypass flags")

    def test_json_reader_has_a_bounded_regular_file_input(self):
        p = Path(self.temp.name) / "large.json"
        p.write_bytes(b" " * 2_000_001)
        with self.assertRaisesRegex(gate.Rejected, "too large"):
            gate.read_json(p)

    def test_snapshot_must_match_artifacts_after_switch(self):
        original = self.f.hook
        def incorrect(policy, name, request):
            result = original(policy, name, request)
            if name == "apply":
                self.f.actual["components"]["api"] = "sha256:" + "8" * 64
            return result
        with self.assertRaisesRegex(gate.Rejected, "previous compatible"):
            gate.Gate(self.f.policy, incorrect, lambda *args: None).deploy(self.f.plan)
        self.assertEqual(self.f.actual, self.f.state["snapshot"])

    def test_incompatible_forward_schema_is_not_restored_from_an_old_database(self):
        self.f.plan["snapshot"]["schema_sha256"] = "8" * 64
        self.f.fail_health_once = True
        original = self.f.hook
        def schema_cannot_go_back(policy, name, request):
            result = original(policy, name, request)
            if name == "rollback":
                self.f.actual["schema_sha256"] = "8" * 64
            return result
        with self.assertRaisesRegex(gate.Rejected, "pending state is retained"):
            gate.Gate(self.f.policy, schema_cannot_go_back, lambda *args: None).deploy(self.f.plan)
        self.assertTrue(self.f.engine().pending_path.exists())
        self.assertEqual(gate.read_json(self.f.policy["state_file"])["generation"], 4)

    def test_real_hook_process_receives_sealed_stdin_and_no_caller_model_or_runtime_options(self):
        script = Path(self.temp.name) / "synthetic_adapter.py"
        live = Path(self.temp.name) / "runtime.json"
        gate.atomic_json(live, self.f.actual)
        script.write_text('''import json,os,sys,pathlib
request=json.load(sys.stdin)
name=sys.argv[1]
assert os.environ['BB_SHARED_DEPLOY_TRANSACTION']==request['transaction_id']
assert os.environ['BB_SHARED_DEPLOY_HOOK']==name
assert 'DEEPSEEK_API_KEY' not in os.environ and 'NODE_OPTIONS' not in os.environ
p=pathlib.Path(sys.argv[2])
if name=='snapshot': result=json.loads(p.read_text())
elif name=='preflight':
 result={'status':'passed','integration_commit':request['manifest']['integration_commit'],
 'integration_tree':request['manifest']['integration_tree'],'manifest_sha256':request['manifest_sha256'],
 'checks':[{'id':'direct-start','status':'passed','tests':1,'passed':1,'failed':0,'skipped':0,'cancelled':0,'todo':0,'evidence_sha256':'1'*64}]}
elif name=='backup': result={'status':'passed','backup_sha256':'1'*64,'off_host_verified':True,'restore_verified':True}
else:
 if name=='apply': p.write_text(json.dumps(request['manifest']['snapshot']))
 if name=='rollback': p.write_text(json.dumps(request['before']['snapshot']))
 result={'status':'passed'}
print(json.dumps(result))
''', encoding="utf-8")
        self.f.policy["hooks"] = {name: [sys.executable, str(script), name, str(live)] for name in
                                  ["snapshot", "preflight", "backup", "drain", "apply", "health", "rollback", "resume"]}
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "synthetic-not-a-real-key", "NODE_OPTIONS": "synthetic"}):
            result = gate.Gate(self.f.policy, source_check=lambda *args: None).deploy(self.f.plan)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(gate.read_json(live), self.f.plan["snapshot"])

    def test_shared_lock_excludes_a_second_process(self):
        ready = Path(self.temp.name) / "ready"
        code = ("import importlib.util,pathlib,sys;"
                "s=importlib.util.spec_from_file_location('g',sys.argv[1]);g=importlib.util.module_from_spec(s);s.loader.exec_module(g);"
                "c=g.locked(sys.argv[2]);c.__enter__();pathlib.Path(sys.argv[3]).write_text('held');sys.stdin.read();c.__exit__(None,None,None)")
        child = subprocess.Popen([sys.executable, "-c", code, str(Path(gate.__file__)), self.f.policy["lock_file"], str(ready)], stdin=subprocess.PIPE)
        try:
            import time
            deadline = time.monotonic() + 10
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            self.rejected("shared lock")
            self.assertEqual(self.f.calls, [])
        finally:
            child.communicate(timeout=10)
        self.assertEqual(self.f.engine().deploy(self.f.plan)["status"], "passed")


class RealGitTests(unittest.TestCase):
    def test_reachable_personal_branch_is_not_a_merged_integration_tip(self):
        with tempfile.TemporaryDirectory(prefix="bb-source-gate-") as temp:
            repo = Path(temp)
            def git(*args):
                return gate.git(repo, *args)
            git("init", "--initial-branch=main")
            git("config", "user.name", "Synthetic test")
            git("config", "user.email", "synthetic@example.invalid")
            f = repo / "feature.txt"
            f.write_text("new behavior")
            git("add", ".")
            git("commit", "-m", "merged baseline")
            before = git("rev-parse", "HEAD")
            git("branch", "test/staging")
            f.write_text("old behavior restored despite retained ancestry")
            git("commit", "-am", "later semantic regression")
            target = git("rev-parse", "HEAD")
            self.assertTrue(gate.ancestor(repo, before, target))
            git("remote", "add", "origin", "https://github.com/ITSophiaXu/BondBuddy.git")
            # Fetch is intercepted to the local integration branch; ancestry/tree are real Git.
            real = gate.git
            def local_fetch(repository, *args):
                if args[0] == "fetch":
                    (repo / ".git/FETCH_HEAD").write_text(before + "\t\tlocal protected integration\n")
                    return ""
                return real(repository, *args)
            plan = {"integration_commit": target, "integration_tree": git("rev-parse", "HEAD^{tree}"), "included_prs": {"1": target}}
            state = {"integration_commit": before, "included_prs": {"1": before}}
            policy = {"repository": str(repo), "integration_ref": "refs/heads/test/staging"}
            with patch.object(gate, "git", local_fetch), self.assertRaisesRegex(gate.Rejected, "merge before deploying"):
                gate.verify_source(plan, state, policy)
            git("branch", "-f", "test/staging", target)
            def fetched_target(repository, *args):
                if args[0] == "fetch":
                    (repo / ".git/FETCH_HEAD").write_text(target + "\t\tlocal protected integration\n")
                    return ""
                return real(repository, *args)
            with patch.object(gate, "git", fetched_target):
                gate.verify_source(plan, state, policy)
            # Source ancestry passes here; the functional test must still reject this behavior.
            self.assertEqual(git("show", target + ":feature.txt"), "old behavior restored despite retained ancestry")


if __name__ == "__main__":
    unittest.main(verbosity=2)
