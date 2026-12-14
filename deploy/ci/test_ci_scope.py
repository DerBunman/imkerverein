import subprocess
import unittest
from unittest.mock import patch

from ci_scope import classify_candidate, classify_paths

BASE = "a" * 40
HEAD = "b" * 40


class ScopeTests(unittest.TestCase):
    def test_docs(self):
        self.assertEqual(classify_paths(["README.md", "docs/ROADMAP.md"]), "docs")

    def test_application(self):
        self.assertEqual(classify_paths([
            "docs/ROADMAP.md", "src/accounts/models.py", "src/accounts/migrations/0002_role.py",
            "src/config/urls.py", "tests/integration/test_roles.py",
        ]), "fast")

    def test_infrastructure_and_unknown(self):
        for path in (
            "Dockerfile", "deploy/images/caddy.Dockerfile", "compose.yaml",
            "compose.production.yaml", "uv.lock", "pyproject.toml", ".python-version",
            ".github/workflows/ci.yml", "src/config/settings.py", "src/config/settings_dev.py",
            "src/config/settings_test.py", "src/config/wsgi.py", "src/package.json",
            "renovate.json", "deploy/ci/vulnerability-scope.json", "AGENTS.md", "unknown",
        ):
            with self.subTest(path=path):
                self.assertEqual(classify_paths(["src/accounts/models.py", path]), "full")

    def test_manual_and_missing_base_force_full(self):
        for base, head, force in (
            (BASE, HEAD, "true"), ("", HEAD, "false"), (BASE, "", "false"),
            (BASE, HEAD, ""), ("0" * 40, HEAD, "false"),
        ):
            with self.subTest(base=base, head=head, force=force):
                if base == "0" * 40:
                    with patch("ci_scope.git", side_effect=subprocess.CalledProcessError(1, "git")):
                        self.assertEqual(classify_candidate(base, head, force), "full")
                else:
                    self.assertEqual(classify_candidate(base, head, force), "full")

    @patch("ci_scope.git")
    def test_exact_candidate_and_rename_old_path(self, git):
        git.side_effect = [
            HEAD.encode(), HEAD.encode(), b"",
            b"Dockerfile\0docs/old-dockerfile.md\0",
        ]
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")
        git.assert_called_with(
            "diff", "--name-only", "--no-renames", "-z", BASE, HEAD, "--"
        )

    @patch("ci_scope.git")
    def test_head_mismatch_and_unavailable_base(self, git):
        git.side_effect = [BASE.encode(), HEAD.encode()]
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")
        git.side_effect = subprocess.CalledProcessError(128, "git")
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")


if __name__ == "__main__":
    unittest.main()
