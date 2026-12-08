"""Prove the published scorer version and the identity of the executing worktree."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.eval.scorers.update.config import SCORER_VERSION

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "scripts/eval/scorer-versions.json"
V11 = "eval-update-scorer-11"
FROZEN = "b07bfdc5173b6ddd9d1b3ce31b2873d716f31def83ce59189508f9462ee39e4c"


class CodeProvenanceTests(unittest.TestCase):
    def test_published_version_requires_its_own_registered_fingerprint(self):
        from scripts.eval.lib.code_provenance import code_fingerprint, check_version

        registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        self.assertEqual(registry[V11], FROZEN)
        check_version(V11, FROZEN, registry)
        with self.assertRaises(ValueError):
            check_version(V11, "0" * 64, registry)
        with self.assertRaises(ValueError):
            check_version("eval-update-scorer-12", FROZEN, registry)
        check_version("eval-update-scorer-12-dev", "0" * 64, registry)
        check_version(SCORER_VERSION, code_fingerprint(ROOT), registry)

    def test_fingerprint_covers_all_five_paths_and_real_worktree_bytes(self):
        from scripts.eval.lib.code_provenance import code_fingerprint, code_provenance

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)
            def put(name, data):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                return path

            git("init", "-q")
            git("config", "core.autocrlf", "false")
            paths = ["scripts/eval/" + suffix for suffix in (
                "score.mjs", "lib/sample.mjs", "scorers/update/sample.py", "expect/freeze.py", "core/data.json")]
            for name in paths:
                put(name, b"example\n")
            for name in ("lib/README.md", "lib/tests/unit.py", "core/fixtures/data.json",
                         "scorers/update/sample.test.mjs", "expect/test_freeze.py"):
                put("scripts/eval/" + name, b"excluded\n")
            git("add", ".")
            git("-c", "user.name=Eval Test", "-c", "user.email=eval@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic scoring tree")
            digest = hashlib.sha256(b"example\n").hexdigest()
            manifest = "".join(f"{digest}  {name}\n" for name in sorted(paths))
            expected = hashlib.sha256(manifest.encode("utf-8")).hexdigest()
            clean = code_provenance(root)
            self.assertEqual(clean["code_fingerprint"], expected)
            self.assertEqual(clean["git_commit"], git("rev-parse", "HEAD").decode().strip())
            self.assertIs(clean["worktree_clean"], True)
            put(paths[0], b"example\r\n")
            put("scripts/eval/lib/README.md", b"updated documentation\n")
            dirty = code_provenance(root)
            self.assertIs(dirty["worktree_clean"], False)
            self.assertEqual(dirty["code_fingerprint"], expected)
            for name in ("lib/editor-backup.mjs~", "core/diagnostic.log", "expect/.DS_Store"):
                put("scripts/eval/" + name, b"unrelated local file\n")
            self.assertEqual(code_fingerprint(root), expected)
            for name in paths:
                with self.subTest(path=name):
                    put(name, b"changed locally\n")
                    self.assertNotEqual(code_fingerprint(root), expected)
                    put(name, b"example\n")
            extra = put("scripts/eval/lib/new.py", b"example\n")
            self.assertNotEqual(code_fingerprint(root), expected)
            extra.unlink()
            git("mv", paths[1], "scripts/eval/lib/renamed.mjs")
            self.assertNotEqual(code_fingerprint(root), expected)
