"""PR1: byte equality against the immutable pre-refactor source.

No customer input or expected financial value is embedded in this test.
For source archives set FC_LEGACY_SOURCE to a private copy of that Git blob.
"""
import copy
from datetime import datetime, timezone
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from .fixtures import generate, mechanisms, TRANSFORMS

REFERENCE = 'ada18d0de58387eb3100b7f73c3416a56f6f0c70'


class FrozenClock:
    @classmethod
    def now(cls, tz=None):
        return datetime(2000, 1, 1, tzinfo=timezone.utc)


def load_reference():
    if path := os.environ.get('FC_LEGACY_SOURCE'):
        source = Path(path).read_bytes()
    else:
        source = subprocess.check_output(['git', 'show', REFERENCE+':python/bondbuddy_file_authoring/financial_occurrences.py'])
    with tempfile.TemporaryDirectory() as td:
        path = Path(td)/'reference.py'; path.write_bytes(source)
        name = 'bondbuddy_file_authoring._pr1_reference'
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec); sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def outputs(engine, fixture, parts):
    from bondbuddy_file_authoring.word_patch import serialized
    root = copy.deepcopy(fixture.original._element)
    layouts = [{'file': 'original.docx', 'blocks': engine.layout_document(root.body)},
               {'file': 'notes.docx', 'financial': True, 'blocks': engine.layout_document(fixture.source._element.body)}]
    plan = engine.build_plan(copy.deepcopy(fixture.data), layouts)
    before = engine.audit(plan, engine.layout_document(root.body))
    with patch('bondbuddy_file_authoring.word_patch.datetime', FrozenClock):
        report = engine.repair_document(root, plan, 'Synthetic regression')
    output = BytesIO()
    with ZipFile(output, 'w') as package:
        for info, raw in parts:
            package.writestr(info, serialized(root) if info.filename == 'word/document.xml' else raw)
    encode = lambda x: json.dumps(x, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return encode(plan), encode(before), encode(report), output.getvalue()


class RefactorEquivalenceTests(unittest.TestCase):
    def test_all_fixtures_json_and_docx_byte_equal(self):
        from bondbuddy_file_authoring import financial_occurrences as current
        old = load_reference()
        generated = [(tr, mode, generate(transform=tr, case=mode, stable=353 if tr == 'identity' and mode == 'correct' else 0))
                     for tr in TRANSFORMS for mode in ('update', 'correct', 'missing', 'ambiguous')]
        generated += [(f.root_cause, mode, f) for mode in ('update', 'correct', 'missing', 'ambiguous') for f in mechanisms(case=mode)]
        for transform, mode, fixture in generated:
            with self.subTest(transform=transform, mode=mode):
                original = BytesIO(); fixture.original.save(original)
                with ZipFile(original) as z: parts = [(info, z.read(info.filename)) for info in z.infolist()]
                before, after = outputs(old, fixture, parts), outputs(current, fixture, parts)
                self.assertEqual(len(before), 4)
                for kind, a, b in zip(('plan', 'audit', 'repair', 'docx'), before, after):
                    self.assertTrue(a == b, kind+' bytes differ')

    def test_model_workspace_copy_can_build_plan(self):
        import bondbuddy_file_authoring.financial_occurrences as facade
        source = Path(facade.__file__).parent
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ('financial_occurrences.py', 'word_patch.py', 'direct_batch.py'):
                shutil.copyfile(source/name, root/name)
            shutil.copytree(source/'financial', root/'financial', ignore=shutil.ignore_patterns('__pycache__'))
            fixture = generate(case='update')
            fixture.save(root)
            data = {**fixture.data, 'knowledge': [], 'materials': [
                {'path': 'original.docx', 'role': 'reference'},
                {'path': 'notes.docx', 'role': 'notes'},
                {'path': 'statements.xlsx', 'role': 'financial'}]}
            (root/'input.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            result = subprocess.run([sys.executable, '-c',
                'from pathlib import Path; import direct_batch; import json; '
                'direct_batch.index(Path.cwd()); '
                'plan=json.loads(Path("scratch/.host-financial-occurrences.json").read_text(encoding="utf-8")); '
                'assert plan["version"] == "financial-occurrences-v1"; assert len(plan["positions"]) > 0'],
                cwd=root, env={**os.environ, 'PYTHONPATH': str(root)}, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
