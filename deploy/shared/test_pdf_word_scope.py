"""Release profile checks that also run in a shallow PR checkout."""
from pathlib import Path
import unittest
from unittest.mock import patch

import pdf_word_scope as scope


class PdfWordScope(unittest.TestCase):
    def test_preview_does_not_follow_mutable_branch(self):
        with patch.object(scope, "git") as git:
            for name in ("main", "HEAD", "test/staging", "v2.4.1", "a" * 39):
                with self.assertRaises(ValueError):
                    scope.materialize("main", name)
            git.assert_not_called()

    def test_prior_worker_and_main_must_match(self):
        for bad in ("wrong base", "worker moved"):
            def resolve(ref):
                if ref == "a" * 40 + "^{commit}":
                    return "a" * 40
                return scope.MAIN if bad == "worker moved" else scope.WORKER
            with patch.object(scope, "oid", resolve), self.assertRaisesRegex(ValueError, "baseline"):
                scope.materialize("worker", "a" * 40)

    def test_profile_and_app_boundary(self):
        root = Path(__file__).resolve().parents[2]
        self.assertIn("= false;", (root / scope.PROFILE).read_text(encoding="utf-8"))
        self.assertIn("= true;", (root / scope.ELECTRONIC).read_text(encoding="utf-8"))
        for path in scope.BOTH + scope.WEB:
            self.assertIn("PDF_WORD_ELECTRONIC_ONLY", (root / path).read_text(encoding="utf-8"))
        text = (root / "apps/worker/src/pdf-word.ts").read_text(encoding="utf-8")
        self.assertLess(text.index("if(PDF_WORD_ELECTRONIC_ONLY)"), text.index("await recognizePdfPage("))
        self.assertEqual(len(set([*scope.CHECKED.values(), *scope.EXPECTED.values()])), 4)
