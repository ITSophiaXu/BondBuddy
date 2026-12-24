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

    def test_previous_profile_must_match_before_overlay(self):
        with patch.object(scope, "git") as git:
            for role in scope.EXPECTED:
                with self.assertRaisesRegex(ValueError, "Previous electronic"):
                    scope.reviewed_delta(role, "a" * 40, None, scope.EXPECTED[role])
            git.assert_not_called()

    def test_reject_unreviewed_file_in_either_role(self):
        for role, (_, _, blob) in scope.UPDATES.items():
            with patch.object(scope, "git"), patch.object(scope, "put") as put, \
                    patch.object(scope, "oid", side_effect=[blob, "0" * 40]):
                with self.assertRaisesRegex(ValueError, "Unreviewed release file"):
                    scope.reviewed_delta(role, "a" * 40, None, scope.PREVIOUS[role])
                put.assert_not_called()

    def test_each_role_only_adds_its_reviewed_file(self):
        for role, (path, feature, blob) in scope.UPDATES.items():
            for tree, delta, failure in (
                (scope.EXPECTED[role], path, None),
                (scope.PREVIOUS[role], path, "Unexpected release tree"),
                (scope.EXPECTED[role], path + "\nother", "Unexpected release delta"),
            ):
                outputs = [b"", b"reviewed bytes", tree.encode(), delta.encode()]
                with patch.object(scope, "git", side_effect=outputs) as git, \
                        patch.object(scope, "put") as put, patch.object(scope, "oid", return_value=blob):
                    args = role, "a" * 40, "index", scope.PREVIOUS[role]
                    if failure:
                        with self.assertRaisesRegex(ValueError, failure):
                            scope.reviewed_delta(*args)
                    else:
                        self.assertEqual(scope.reviewed_delta(*args), tree)
                        git.assert_any_call("merge-base", "--is-ancestor", feature, "a" * 40)
                        put.assert_called_once_with("index", path, b"reviewed bytes")
