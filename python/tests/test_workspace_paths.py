import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from bondbuddy_file_authoring import direct_batch
from bondbuddy_file_authoring.workspace_paths import WorkspacePathError, material_index, resolve_input


def link_dir(target: Path, link: Path):
    """Directory link as the host creates it (junction on Windows, symlink elsewhere)."""
    if sys.platform == 'win32':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class SharedWorkspacePathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='bb-wsp-')).resolve()
        self.shared = self.tmp / 'run-1' / 'shared'
        (self.shared / 'materials').mkdir(parents=True)
        (self.shared / 'knowledge').mkdir()
        (self.shared / 'financial').mkdir()
        (self.shared / 'materials' / 'm0.txt').write_text('shared input', encoding='utf-8')
        self.cwd = self.tmp / 'run-1' / 'tasks' / 'attempt-1' / 'cwd'
        (self.cwd / 'scratch').mkdir(parents=True)
        for name in ('materials', 'knowledge'):
            link_dir(self.shared / name, self.cwd / name)
        self.manifest = {'version': 'run-workspace-v1',
                         'links': {n: str(self.shared / n) for n in ('materials', 'knowledge')},
                         'read_roots': [str(self.shared)]}
        (self.cwd / '.workspace.json').write_text(json.dumps(self.manifest), encoding='utf-8')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_declared_link_reaches_the_shared_file(self):
        path = resolve_input(self.cwd, 'materials/m0.txt')
        self.assertEqual(path, self.shared / 'materials' / 'm0.txt')
        self.assertEqual(direct_batch._workspace_path(self.cwd, 'materials/m0.txt'), path)

    def test_own_files_keep_the_old_rule(self):
        (self.cwd / 'scratch' / 'own.json').write_text('{}', encoding='utf-8')
        self.assertEqual(resolve_input(self.cwd, 'scratch/own.json'), self.cwd / 'scratch' / 'own.json')
        for bad in ('../x', 'materials/../input.json', '/etc/passwd', 'materials\\m0.txt', 'materials//m0.txt', ''):
            with self.assertRaises(WorkspacePathError, msg=bad):
                resolve_input(self.cwd, bad)

    def test_redirected_or_undeclared_links_are_rejected(self):
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        (elsewhere / 'secret.txt').write_text('secret', encoding='utf-8')
        link_dir(elsewhere, self.cwd / 'scratch' / 'other')            # undeclared link inside cwd
        with self.assertRaises(WorkspacePathError):
            resolve_input(self.cwd, 'scratch/other/secret.txt')
        os.rmdir(self.cwd / 'materials') if sys.platform == 'win32' else os.unlink(self.cwd / 'materials')
        link_dir(elsewhere, self.cwd / 'materials')                     # declared name, wrong target
        with self.assertRaises(WorkspacePathError):
            resolve_input(self.cwd, 'materials/secret.txt')

    def test_declarations_outside_the_read_roots_are_rejected(self):
        self.manifest['links']['materials'] = str(self.tmp)
        (self.cwd / '.workspace.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        with self.assertRaises(WorkspacePathError):
            resolve_input(self.cwd, 'materials/m0.txt')

    def test_legacy_cwd_without_manifest(self):
        legacy = self.tmp / 'legacy'
        (legacy / 'materials').mkdir(parents=True)
        (legacy / 'materials' / 'm0.txt').write_text('legacy', encoding='utf-8')
        self.assertEqual(resolve_input(legacy, 'materials/m0.txt'), legacy.resolve() / 'materials' / 'm0.txt')

    def test_material_index_prefers_the_task_copy_then_the_shared_index(self):
        self.assertEqual(material_index(self.cwd), self.cwd / 'scratch' / 'direct-material-index.jsonl')
        shared_index = self.shared / 'financial' / 'direct-material-index.jsonl'
        shared_index.write_text('{}\n', encoding='utf-8')
        self.manifest['material_index'] = str(shared_index)
        (self.cwd / '.workspace.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        self.assertEqual(material_index(self.cwd), shared_index)
        own = self.cwd / 'scratch' / 'direct-material-index.jsonl'
        own.write_text('{}\n', encoding='utf-8')
        self.assertEqual(material_index(self.cwd), own)


if __name__ == '__main__':
    unittest.main()
