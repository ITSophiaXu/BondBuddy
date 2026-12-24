"""Exercise untrusted archive boundaries and non-empty behavior evidence offline."""
import importlib.util
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
import subprocess
import sys
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('builder', Path(__file__).with_name('build_candidate.py'))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


class BuilderTests(unittest.TestCase):
    def test_prepared_images_are_bound_to_service_tree_payload_and_current_base(self):
        import json
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            config={"private_directory":temporary}
            data={"files":{"runtime.tar":"c"*64}}
            value={"packaging_version":3,"commit":"a"*40,"tree":"b"*40,"service":"worker","base_image":"sha256:"+"1"*64,
                   "image":"sha256:"+"2"*64,"runtime_sha256":"3"*64,"ci_runtime_sha256":"c"*64}
            b.g.atomic_json(b.image_cache_path(config,"a"*40,"worker"),value)
            with patch.object(b,"execute",return_value=json.dumps([{"Id":value["image"]}]).encode()):
                for base in [value["base_image"],value["image"]]:
                    self.assertIsNotNone(b.cached_image(config,"a"*40,"b"*40,"worker",base,data))
                self.assertIsNone(b.cached_image(config,"a"*40,"b"*40,"worker","sha256:"+"4"*64,data))
                self.assertIsNone(b.cached_image(config,"a"*40,"d"*40,"worker",value["base_image"],data))
                self.assertIsNone(b.cached_image(config,"a"*40,"b"*40,"worker",value["base_image"],{"files":{"runtime.tar":"e"*64}}))
                self.assertIsNone(b.cached_image(config,"a"*40,"b"*40,"api",value["base_image"],data))
            legacy=dict(value);legacy.pop("packaging_version")
            b.g.atomic_json(b.image_cache_path(config,"a"*40,"worker"),legacy)
            self.assertIsNone(b.cached_image(config,"a"*40,"b"*40,"worker",value["base_image"],data))
            b.g.atomic_json(b.image_cache_path(config,"a"*40,"worker"),value)
            missing=b.a.CommandFailure(["docker"],SimpleNamespace(returncode=1,stdout=b"",stderr=b"missing"))
            with patch.object(b,"execute",side_effect=missing):
                self.assertIsNone(b.cached_image(config,"a"*40,"b"*40,"worker",value["base_image"],data))

    def test_fast_mode_does_not_rebuild_or_unpack_when_ci_images_are_not_ready(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            config={"private_directory":temporary,"ci_require_prepared_images":True}
            candidate={"metadata":{"run_id":"123","files":{"runtime.tar":"c"*64}}}
            adapter=SimpleNamespace(images=lambda:{"worker":{"image":"sha256:"+"1"*64}})
            with patch.object(b,"safe_extract") as unpack,patch.object(b,"package_image") as package,self.assertRaisesRegex(b.g.Rejected,"wait for or rerun"):
                b.build_ci(config,"a"*40,["worker"],adapter,"b"*40,candidate)
            unpack.assert_not_called();package.assert_not_called()

    def test_wait_for_ci_policy_message_remains_developer_readable_across_modules(self):
        with tempfile.TemporaryDirectory() as temporary:
            config={"environment":"test","deployment_mode":"merged-test","ci_candidates_required":True,
                    "allowed_services":["worker"],"private_directory":temporary,"repository":"fixed",
                    "toolchain_metadata":"/fixed/toolchain.json"}
            message="Merged test CI package is not ready; wait for Shared deployment safeguards"
            meta={"platform":"linux","arch":"x64","package_lock_sha256":"c"*64}
            with patch.object(b.a,"Adapter"), patch.object(b,"execute",return_value=("b"*40).encode()), patch.object(b.g,"read_json",return_value=meta), patch.object(b.ci,"load",side_effect=b.ci.g.Rejected(message)):
                with self.assertRaisesRegex(b.g.Rejected,"wait for Shared"):
                    b.build(config,"a"*40,["worker"])
            self.assertIn(message.encode(),(Path(temporary)/"build-logs/latest.log").read_bytes())

    def test_ci_runtime_reuse_does_not_run_npm_archive_or_browser_again(self):
        from types import SimpleNamespace
        import json
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root/"ci"; payload.mkdir()
            source = root/"runtime"; source.mkdir()
            for name in b.ci.PREFIXES:
                path = source/name
                if name.endswith(".json"):
                    path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b"{}")
                else:
                    path.mkdir(parents=True, exist_ok=True)
            for name in ["apps/api/dist/server.js", "apps/worker/dist/runtime.js", "apps/web/dist/index.html"]:
                path=source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"compiled")
            b.ci.runtime_archive(payload/"runtime.tar",source)
            meta={"run_id":"123","package_lock_sha256":b.a.sha(b"{}"),"files":{"runtime.tar":b.ci.sha(payload/"runtime.tar")}}
            candidate={"directory":payload,"metadata":meta,"checks":[b.browser_check({"stats":{"expected":21,"unexpected":0,"flaky":0,"skipped":0}},21)]}
            adapter=SimpleNamespace(images=lambda:{"worker":{"image":"sha256:"+"1"*64}})
            def package_image(adapter,commit,service,context,current):
                if os.name=="posix":
                    self.assertEqual(((context/"overlay/package.json").stat().st_mode & 0o777),0o644)
                    self.assertEqual(((context/"overlay").stat().st_mode & 0o777),0o755)
                    for directory in (context/"overlay").rglob("*"):
                        if directory.is_dir() and not directory.is_symlink():
                            self.assertEqual(directory.stat().st_mode & 0o777,0o755,str(directory))
                return "sha256:"+"2"*64,"3"*64
            previous_mask=os.umask(0o077)
            try:
                with patch.object(b,"package_image",side_effect=package_image) as package, patch.object(b,"build_step") as compile_step, patch.object(b,"archive_command") as archive:
                    record=b.build_ci({"private_directory":temporary},"a"*40,["worker"],adapter,"b"*40,candidate)
            finally:os.umask(previous_mask)
            compile_step.assert_not_called();archive.assert_not_called()
            self.assertEqual(package.call_count,1)
            self.assertEqual(record["ci_provenance"]["run_id"],"123")
            self.assertEqual(record["components"],{"worker":"sha256:"+"2"*64})
            self.assertTrue((root/"artifacts"/("a"*40+".json")).is_file())
            with patch.object(b,"package_image") as package, patch.object(b,"safe_extract") as unpack, patch.object(b,"execute",return_value=json.dumps([{"Id":"sha256:"+"2"*64}]).encode()):
                reused=b.build_ci({"private_directory":temporary,"ci_require_prepared_images":True},"a"*40,["worker"],adapter,"b"*40,candidate)
            package.assert_not_called();unpack.assert_not_called()
            self.assertTrue(reused["ci_provenance"]["reused_prepared_images"])


    def test_backend_source_excludes_generated_evidence_but_retains_runtime_knowledge(self):
        paths=['package.json','package-lock.json','apps/api/src/server.ts','apps/worker/src/runtime.ts',
               'apps/web/src/main.ts','apps/web/scripts/pack-integrity-extension.mjs','extensions/integrity/content.js',
               'knowledge/nafmii/originals/regulation.pdf','knowledge/exchange-bonds/verification/source.pdf',
               'docs/large.png','evidence/large.png','tests/samples/large.docx','apps/web/test-evidence/large.png','apps/web/ux-evidence/large.png']
        selected=b.source_paths(paths,False)
        self.assertEqual(selected,paths[:9])
        self.assertEqual(b.source_paths(paths,True),paths[:7])

    def test_source_fetch_timeout_is_visible_even_before_npm_and_archived(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = {"private_directory": temporary, "SYNTHETIC_TOKEN": "private-value"}
            args = ["git", "-C", "/private/source", "fetch", "origin", "--stdin"]
            error = subprocess.TimeoutExpired(args, 300, stderr=b"network interrupted private-value")
            def source_fetch(*unused):
                return b.execute(args, b"a" * 40 + b"\\n", timeout=300)
            with patch.object(b, "_build", side_effect=source_fetch), patch.object(b.a, "execute", side_effect=error):
                with self.assertRaises(subprocess.TimeoutExpired):
                    b.build(config, "a" * 40, ["worker"])
            root = Path(temporary)
            public = (root/"build-logs/latest.log").read_bytes()
            self.assertIn(b"START git fetch source_objects=1 timeout=300s", public)
            self.assertIn(b"git fetch timed out after 300s", public)
            self.assertIn(b"network interrupted", public)
            self.assertNotIn(b"private-value", public)
            self.assertEqual(public, (root/"build-logs"/("a"*40+".log")).read_bytes())
            self.assertIn(b"timed out after 300s", (root/"controller-diagnostics.log").read_bytes())
            self.assertIn(b"private-value", (root/"private-build-errors.log").read_bytes())
            self.assertIsNone(b._diagnostics)
            if sys.platform != "win32":
                self.assertEqual((root/"private-build-errors.log").stat().st_mode & 0o777, 0o600)

    def test_failure_during_initial_validation_replaces_stale_success_log(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/"build-logs").mkdir()
            (root/"build-logs/latest.log").write_bytes(b"old successful build")
            with patch.object(b, "_build", side_effect=ValueError("private configuration")):
                with self.assertRaises(ValueError):
                    b.build({"private_directory": temporary}, "b"*40, ["worker"])
            public = (root/"build-logs/latest.log").read_bytes()
            self.assertIn(b"ValueError", public)
            self.assertNotIn(b"old successful", public)
            self.assertNotIn(b"private configuration", public)

    def test_docker_packaging_failure_preserves_exit_code_and_redacted_stderr(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            args = ["docker", "build", "--network", "none", "/private/context"]
            result = SimpleNamespace(returncode=17, stdout=b"", stderr=b"synthetic COPY failed; API_KEY=example-private")
            error = b.a.CommandFailure(args, result)
            with patch.object(b, "_build", side_effect=error), self.assertRaises(b.a.CommandFailure):
                b.build({"private_directory": temporary}, "c"*40, ["worker"])
            public = (Path(temporary)/"build-logs/latest.log").read_bytes()
            self.assertIn(b"docker build exited 17", public)
            self.assertIn(b"synthetic COPY failed", public)
            self.assertNotIn(b"example-private", public)

    def test_failed_build_output_is_available_to_developer_without_admin(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            log=Path(temporary)/'build.log'
            result=SimpleNamespace(returncode=1,stdout=b'compiling\n',stderr=b'synthetic type error\n')
            with patch.object(b.subprocess,'run',return_value=result), self.assertRaisesRegex(b.g.Rejected,'logs build'):
                b.build_step(['fixed-build'],log,10)
            self.assertIn(b'synthetic type error',log.read_bytes())

    def test_build_timeout_preserves_diagnostics(self):
        with tempfile.TemporaryDirectory() as temporary:
            log=Path(temporary)/'build.log'
            with patch.object(b.subprocess,'run',side_effect=subprocess.TimeoutExpired(['fixed'],10,output=b'partial output')), self.assertRaises(b.g.Rejected):
                b.build_step(['fixed'],log,10)
            self.assertIn(b'partial output',log.read_bytes())
            self.assertIn(b'timed out',log.read_bytes())

    def test_partial_clone_archive_does_not_fetch_excluded_missing_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode().strip()
            git('init'); git('config', 'user.email', 'synthetic@example.invalid'); git('config', 'user.name', 'Synthetic')
            (root/'package.json').write_text('{}'); (root/'package-lock.json').write_text('{"lockfileVersion":3}')
            (root/'docs').mkdir(); (root/'docs'/'excluded.txt').write_text('Historical evidence only')
            git('add', '.'); git('commit', '-m', 'synthetic context')
            commit = git('rev-parse', 'HEAD')
            oid = git('rev-parse', 'HEAD:docs/excluded.txt')
            blob = root/'.git'/'objects'/oid[:2]/oid[2:]
            blob.chmod(0o600); blob.unlink()
            git('config', 'remote.origin.url', str(root/'unavailable-origin'))
            git('config', 'remote.origin.promisor', 'true')
            command = b.archive_command(str(root), commit, True, root/'view.git')
            result = subprocess.run(command, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            with tarfile.open(fileobj=io.BytesIO(result.stdout)) as tar:
                self.assertEqual(sorted(tar.getnames()), ['package-lock.json', 'package.json'])

    def test_only_selected_missing_blob_is_fetched_into_the_object_store(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode().strip()
            git('init'); git('config', 'user.email', 'synthetic@example.invalid'); git('config', 'user.name', 'Synthetic')
            (root/'package.json').write_text('{}'); (root/'package-lock.json').write_text('{"lockfileVersion":3}')
            (root/'docs').mkdir(); (root/'docs'/'excluded.txt').write_text('Historical evidence only')
            git('add', '.'); git('commit', '-m', 'synthetic selected fetch')
            commit = git('rev-parse', 'HEAD')
            git('clone', '--bare', str(root), str(root/'upstream.git'))
            package = git('rev-parse', 'HEAD:package.json')
            evidence = git('rev-parse', 'HEAD:docs/excluded.txt')
            for oid in [package, evidence]:
                blob = root/'.git'/'objects'/oid[:2]/oid[2:]; blob.chmod(0o600); blob.unlink()
            git('config', 'remote.origin.url', str(root/'upstream.git'))
            git('config', 'remote.origin.promisor', 'true')
            command = b.archive_command(str(root), commit, True, root/'view.git')
            result = subprocess.run(command, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            missing = subprocess.check_output(['git', '--git-dir', str(root/'view.git'), 'cat-file', '--batch-check'], input=(evidence+'\n').encode())
            self.assertIn(b' missing', missing)

    def test_large_producer_stderr_does_not_deadlock_archive_stream(self):
        original = subprocess.Popen
        def launch(args, **kwargs):
            if args[0] == 'docker':
                args = [sys.executable, '-c', "import sys; assert sys.stdin.buffer.read()==b'x'*1048576"]
            return original(args, **kwargs)
        with patch.object(b.subprocess, 'Popen', side_effect=launch):
            b.pipe_to_container([sys.executable, '-c', "import sys; sys.stderr.buffer.write(b'e'*1048576); sys.stdout.buffer.write(b'x'*1048576)"], 'synthetic')

    def test_web_context_keeps_code_styles_extension_and_behavior_fixtures(self):
        code = ['package.json', 'package-lock.json', 'apps/web/src/main.ts',
                'apps/web/tests/integrity-direct-start.spec.ts', 'apps/browser-extension/background.js',
                'packages/contracts/src/index.ts', 'product-prototype/public/styles.css',
                'apps/worker/src/stage.ts', 'knowledge/nafmii/drafts/policy.json']
        archives = ['docs/old.pdf', 'evidence/screenshot.png', 'tests/samples/customer.pdf',
                    'apps/web/test-evidence/old.png', 'apps/web/ux-evidence/old.webm',
                    'knowledge/nafmii/originals/reference.pdf']
        self.assertEqual(b.source_paths(code + archives, True), code)
        self.assertEqual(b.source_paths(code + archives, False), code + archives[-1:])

    def test_incomplete_source_context_is_rejected(self):
        for paths in [[], ['apps/web/src/main.ts'], ['package.json']]:
            with self.assertRaises(b.g.Rejected): b.source_paths(paths, True)

    def unpack(self, name, kind=None, link=None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'build.tar'
            with tarfile.open(archive, 'w') as tar:
                item = tarfile.TarInfo(name)
                if kind:
                    item.type = kind
                    item.linkname = link or ''
                    tar.addfile(item)
                else:
                    item.size = 4
                    tar.addfile(item, io.BytesIO(b'code'))
            b.safe_extract(archive, root / 'output', ['apps/web/dist'])
            if not kind:
                self.assertEqual((root / 'output' / name).read_bytes(), b'code')

    def test_build_output_is_extracted_under_expected_prefix(self):
        self.unpack('apps/web/dist/index.html')

    def test_parent_traversal_absolute_and_other_component_outputs_are_rejected(self):
        for name in ['apps/web/dist/../../../../escape', '/apps/web/dist/x', 'etc/sudoers', 'apps/api/dist/index.js']:
            with self.subTest(name=name), self.assertRaises(b.g.Rejected):
                self.unpack(name)

    def test_link_cannot_escape_host_build_context(self):
        with self.assertRaises((b.g.Rejected, tarfile.FilterError)):
            self.unpack('apps/web/dist/escape', tarfile.SYMTYPE, '/etc')

    def test_special_device_and_hardlink_are_rejected(self):
        for kind in [tarfile.CHRTYPE, tarfile.FIFOTYPE, tarfile.LNKTYPE]:
            with self.subTest(kind=kind), self.assertRaises(b.g.Rejected):
                self.unpack('apps/web/dist/device', kind, '/etc/passwd')

    def test_empty_skipped_failed_flaky_or_missing_browser_summaries_do_not_pass(self):
        valid = {'expected': 12, 'unexpected': 0, 'flaky': 0, 'skipped': 0}
        self.assertEqual(b.browser_check({'stats': valid}, 12)['tests'], 12)
        for stats in [{}, {**valid, 'expected': 0}, {**valid, 'expected': True},
                      *[{**valid, key: 1} for key in ['unexpected', 'flaky', 'skipped']]]:
            with self.subTest(stats=stats), self.assertRaises(b.g.Rejected):
                b.browser_check({'stats': stats}, 12)


if __name__ == '__main__': unittest.main()
