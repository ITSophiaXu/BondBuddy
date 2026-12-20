"""Offline checks for the real adapter; no daemon, credentials or cloud requests."""
import copy
import importlib.util
import io
import json
import subprocess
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

    def test_controller_reader_and_existing_logs_redact_config_and_common_credentials(self):
        self.compose["services"]["api"]["environment"]["DEEPSEEK_API_KEY"] = "synthetic-unlabelled-value"
        self.file.write_text(json.dumps(self.compose))
        payload = (b"network reset synthetic-unlabelled-value\\n"
                   b"password='two private words' token=synthetic-token Bearer bearer-value\\n"
                   b"https://user:password@example.invalid/path?secret=hidden\\n"
                   b"-----BEGIN OPENSSH PRIVATE KEY-----\\nprivate-key-data\\n-----END OPENSSH PRIVATE KEY-----")
        for service, relative in [("controller", "controller-diagnostics.log"), ("build", "build-logs/latest.log"), ("deploy", "last-error.json")]:
            path = self.adapter.private/relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
            public = self.adapter.diagnostic_log(service)
            self.assertIn(b"network reset", public)
            for secret in [b"synthetic-unlabelled-value", b"two private words", b"synthetic-token", b"bearer-value", b"user:password", b"private-key-data"]:
                self.assertNotIn(secret, public)
        with self.assertRaises(a.g.Rejected):
            self.adapter.diagnostic_log("private-build-errors.log")

    def test_privileged_command_failure_keeps_stderr_but_never_prints_arguments(self):
        from types import SimpleNamespace
        args = ["docker", "exec", "container", "env", "PRIVATE_TOKEN=never-print"]
        result = SimpleNamespace(returncode=3, stdout=b"private output", stderr=b"network reset")
        with patch.object(a.subprocess, "run", return_value=result):
            with self.assertRaises(a.CommandFailure) as caught:
                a.execute(args)
        self.assertEqual(caught.exception.stderr, b"network reset")
        public = a.error_diagnostic(caught.exception)
        self.assertIn(b"docker exec exited 3", public)
        self.assertIn(b"network reset", public)
        self.assertNotIn(b"never-print", public)
        self.assertNotIn(b"private output", public)

    def test_environment_overrides_are_fixed_nonsecret_and_selected_service_only(self):
        self.cfg['environment_overrides']={'api':{'BB_PDF_WORD_ENABLED':'1'}}
        target=self.adapter.override_environment(copy.deepcopy(self.compose),['web'])
        self.assertNotIn('BB_PDF_WORD_ENABLED',target['services']['api']['environment'])
        target=self.adapter.override_environment(copy.deepcopy(self.compose),['api'])
        self.assertEqual(target['services']['api']['environment']['BB_PDF_WORD_ENABLED'],'1')
        self.assertEqual(target['services']['api']['environment']['KEEP_PRIVATE_SETTING'],'synthetic')
        for overrides in [{'api':{'DEEPSEEK_API_KEY':'x'}},{'api':{'BB_PDF_WORD_OCR_ENABLED':'1'}},{'api':{'BB_PDF_WORD_ENABLED':'arbitrary'}},{'unknown':{}}]:
            self.cfg['environment_overrides']=overrides
            with self.assertRaises(a.g.Rejected):self.adapter.override_environment(copy.deepcopy(self.compose),['api'])

    def test_captcha_vision_reuses_worker_key_for_selected_consumers_and_redacts_it(self):
        self.compose['services']['worker']={'image':OLD,'environment':{'DEEPSEEK_API_KEY':'synthetic-existing-key'}}
        self.cfg['allowed_services'].append('worker')
        self.cfg['captcha_vision']={'api_url':'https://api.deepseek.com/v1/chat/completions','model':'deepseek-flash'}
        target=self.adapter.override_environment(copy.deepcopy(self.compose),['api'])
        env=target['services']['api']['environment']
        self.assertEqual(env['BB_CAPTCHA_VISION_API_KEY'],'synthetic-existing-key')
        self.assertEqual(env['BB_CAPTCHA_VISION_MODEL'],'deepseek-flash')
        self.assertEqual(env['KEEP_PRIVATE_SETTING'],'synthetic')
        self.assertNotIn('BB_CAPTCHA_VISION_MODEL',target['services']['worker']['environment'])
        self.assertNotIn('BB_CAPTCHA_VISION_MODEL',target['services']['web']['environment'])
        target=self.adapter.override_environment(copy.deepcopy(self.compose),['worker'])
        self.assertEqual(target['services']['worker']['environment']['BB_CAPTCHA_VISION_API_KEY'],'synthetic-existing-key')
        self.file.write_bytes(a.config_bytes(target))
        self.assertNotIn(b'synthetic-existing-key',a.redact_diagnostic(b'unlabelled synthetic-existing-key',self.cfg))

    def test_captcha_vision_rejects_unverified_provider_model_and_credential(self):
        good={'api_url':'https://api.deepseek.com/v1/chat/completions','model':'deepseek-flash'}
        self.compose['services']['worker']={'image':OLD,'environment':{'DEEPSEEK_API_KEY':'synthetic-existing-key'}}
        for setting in [{**good,'api_url':'https://other.invalid/v1/chat/completions'},
                        {**good,'model':'deepseek-v4-pro'},{**good,'api_key':'synthetic'}, {}]:
            self.cfg['captcha_vision']=setting
            with self.assertRaises(a.g.Rejected):self.adapter.override_environment(copy.deepcopy(self.compose),['api'])
        self.cfg['captcha_vision']=good
        for key in ['',None,'unsafe\nheader']:
            self.compose['services']['worker']['environment']['DEEPSEEK_API_KEY']=key
            with self.assertRaises(a.g.Rejected):self.adapter.override_environment(copy.deepcopy(self.compose),['api'])

    def test_ready_waits_for_transient_503_then_requires_real_ready_response(self):
        response=unittest.mock.MagicMock();response.__enter__.return_value=response;response.status=200
        response.read.return_value=b'{"status":"ready"}'
        error=a.urllib.error.HTTPError('https://test.invalid/api/v1/ready',503,'starting',{},None)
        with patch.object(a.urllib.request,'urlopen',side_effect=[error,response]) as open_url,patch.object(a.time,'sleep') as sleep:
            self.adapter.ready()
        self.assertEqual(open_url.call_count,2);sleep.assert_called_once()

    def test_persistent_unready_fails_at_deadline_without_passing(self):
        error=a.urllib.error.HTTPError('https://test.invalid/api/v1/ready',503,'starting',{},None)
        with patch.object(a.urllib.request,'urlopen',side_effect=error),patch.object(a.time,'monotonic',side_effect=[0,0,91]),patch.object(a.time,'sleep') as sleep:
            with self.assertRaises(a.g.Rejected):self.adapter.ready()
        sleep.assert_not_called()

    def test_readiness_auth_failure_is_not_retried(self):
        error=a.urllib.error.HTTPError('https://test.invalid/api/v1/ready',403,'forbidden',{},None)
        with patch.object(a.urllib.request,'urlopen',side_effect=error) as open_url,patch.object(a.time,'sleep') as sleep:
            with self.assertRaises(a.urllib.error.HTTPError):self.adapter.ready()
        self.assertEqual(open_url.call_count,1);sleep.assert_not_called()

    def test_adapter_refuses_production_even_if_called_with_a_valid_compose(self):
        with self.assertRaises(a.g.Rejected):
            a.Adapter({**self.cfg, "environment": "production"})

    def test_self_service_cannot_be_enabled_for_production_or_unknown_mode(self):
        with self.assertRaises(a.g.Rejected):
            a.self_service({"environment": "production", "deployment_mode": "merged-test"})
        with self.assertRaises(a.g.Rejected):
            a.self_service({"environment": "test", "deployment_mode": "anything"})
        self.assertFalse(a.self_service(self.cfg))

    def test_merged_test_preflight_uses_automatic_build_without_owner_quality_receipt(self):
        self.cfg["deployment_mode"] = "merged-test"
        plan = self.request["manifest"]
        a.g.atomic_json(self.adapter.private / "plans" / (a.g.digest(plan) + ".json"), plan)
        record = {"integration_tree": A, "components": {"web": NEW}, "checks": [self.adapter.check("preserved-behaviors", {"automatic": True})]}
        a.g.atomic_json(self.adapter.private / "plan-artifacts" / (a.g.digest(plan) + ".json"), record)
        # Deliberately no quality_receipts, quality_verify_command or verified_source_services.
        with patch.object(a, "execute", return_value=b"Ran 38 tests in 1.0s\n\nOK\n") as command:
            receipt = self.adapter.preflight(self.request)
        self.assertEqual(command.call_count, 1)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual({c["id"] for c in receipt["checks"]}, set(plan["required_checks"]))
        self.assertNotIn("real_model", json.dumps(receipt))

    def test_merged_test_still_rejects_build_record_for_other_artifact(self):
        self.cfg["deployment_mode"] = "merged-test"
        plan = self.request["manifest"]
        a.g.atomic_json(self.adapter.private / "plans" / (a.g.digest(plan) + ".json"), plan)
        a.g.atomic_json(self.adapter.private / "plan-artifacts" / (a.g.digest(plan) + ".json"), {"integration_tree": A, "components": {"web": OLD}, "checks": []})
        with patch.object(a, "execute", return_value=b"Ran 38 tests in 1.0s\n\nOK\n"), self.assertRaises(a.g.Rejected):
            self.adapter.preflight(self.request)

    def test_merged_test_prepare_backend_needs_no_owner_source_or_quality_registration(self):
        self.cfg.update({"deployment_mode": "merged-test", "config_path": str(self.dir / 'adapter.json'), "gate_policy": str(self.dir / 'policy.json')})
        state = {"snapshot": self.request["before"]["snapshot"], "generation": 3, "component_sources": {"web": A, "api": A}, "required_checks": ["preserved-behaviors"]}
        a.g.atomic_json(self.dir / 'state.json', state)
        a.g.atomic_json(self.dir / 'policy.json', {"lock_file": str(self.dir/'lock'), "state_file": str(self.dir/'state.json'), "integration_ref": 'refs/heads/test/staging', "required_checks": ["source-and-artifacts"]})
        def git(repo, *args):
            if args[0] == 'fetch': return ''
            if args[0] == 'show': return json.dumps({'12': A})
            return A if args[-1].endswith('^{tree}') else B
        def build(args, **kwargs):
            self.assertIn('build_candidate.py', args[1])
            a.g.atomic_json(self.adapter.private/'artifacts'/(B+'.json'), {'components': {'api': NEW}, 'runtime_sha256': {'api': '5'*64}})
            return b''
        with patch.object(self.adapter, 'snapshot', return_value=state['snapshot']), patch.object(a.g, 'git', side_effect=git), patch.object(a.g, 'validate_manifest'), patch.object(a.g, 'verify_source'), patch.object(a, 'execute', side_effect=build):
            prepared = self.adapter.prepare(B, 'api')
        self.assertEqual(prepared['services'], ['api'])
        self.assertEqual(prepared['commit'], B)

    def test_update_resolves_merged_tip_and_reuses_transactional_deploy(self):
        self.cfg.update({"deployment_mode": "merged-test", "gate_policy": str(self.dir/'policy.json')})
        a.g.atomic_json(self.dir/'policy.json', {"integration_ref": 'refs/heads/test/staging'})
        with patch.object(a.g, 'git', side_effect=['', B]), patch.object(self.adapter, 'prepare', return_value={'manifest': '/fixed/plan.json'}) as prepare, patch.object(a, 'execute', return_value=b'{"status":"deployed"}') as execute:
            result = self.adapter.update()
        prepare.assert_called_once_with(B, 'web,api')
        self.assertIn('/fixed/plan.json', execute.call_args.args[0])
        self.assertEqual(result['deployment']['status'], 'deployed')

    def test_update_requires_test_self_service_policy(self):
        with self.assertRaises(a.g.Rejected): self.adapter.update()

    def test_developer_diagnostic_log_is_fixed_path_and_bounded(self):
        path=self.adapter.private/'build-logs'/'latest.log'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'a'*200000)
        self.assertEqual(len(self.adapter.diagnostic_log('build')),128000)
        with self.assertRaises(a.g.Rejected): self.adapter.diagnostic_log('../config')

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
