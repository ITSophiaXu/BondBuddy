"""Exercise untrusted archive boundaries and non-empty behavior evidence offline."""
import importlib.util
import io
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
        self.assertEqual(b.source_paths(code + archives, False), code + archives)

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
