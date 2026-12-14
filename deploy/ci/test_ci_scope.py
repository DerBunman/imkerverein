import subprocess
import unittest
from unittest.mock import patch

from ci_scope import classify_candidate, classify_paths, classify_raw_diff

BASE = "a" * 40
HEAD = "b" * 40


class ScopeTests(unittest.TestCase):
    def test_docs(self):
        self.assertEqual(classify_paths(["README.md", "docs/ROADMAP.md"]), "docs")

    def test_static_design(self):
        for path in ("index.html", "preview.css", "preview.js", "logo.svg", "mock.webp"):
            with self.subTest(path=path):
                self.assertEqual(classify_paths(["docs/design/" + path]), "docs")
        self.assertEqual(classify_paths(["docs/design/index.html", "src/accounts/models.py"]), "fast")
        for path in ("docs/design/build.sh", "docs/design/tool.py", "docs/design/package.json",
                     "docs/design/nested/index.html", "docs/design-other/index.html"):
            with self.subTest(path=path):
                self.assertEqual(classify_paths(["docs/design/index.html", path]), "full")

    def test_raw_diff_modes_and_deletions(self):
        def record(path, old=b"100644", new=b"100644", status=b"M"):
            return b":" + b" ".join((old, new, b"aaaaaaa", b"bbbbbbb", status)) + b"\0" + path + b"\0"

        design = b"docs/design/index.html"
        self.assertEqual(classify_raw_diff(record(design)), "docs")
        self.assertEqual(classify_raw_diff(record(design, new=b"000000", status=b"D")), "docs")
        self.assertEqual(classify_raw_diff(record(design, old=b"000000", status=b"A")), "docs")
        self.assertEqual(classify_raw_diff(record(design, new=b"100755")), "full")
        self.assertEqual(classify_raw_diff(record(design, new=b"120000", status=b"T")), "full")
        self.assertEqual(classify_raw_diff(record(design) + record(b"Dockerfile", new=b"000000", status=b"D")), "full")
        self.assertEqual(classify_raw_diff(record(design) + record(b"src/config/settings.py")), "full")
        self.assertEqual(classify_raw_diff(record(design)[:-1]), "full")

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
            b":100644 000000 aaaaaaa 0000000 D\0Dockerfile\0"
            b":000000 100644 0000000 bbbbbbb A\0docs/old-dockerfile.md\0",
        ]
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")
        git.assert_called_with(
            "diff", "--raw", "--no-renames", "-z", BASE, HEAD, "--"
        )

    @patch("ci_scope.git")
    def test_head_mismatch_and_unavailable_base(self, git):
        git.side_effect = [BASE.encode(), HEAD.encode()]
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")
        git.side_effect = subprocess.CalledProcessError(128, "git")
        self.assertEqual(classify_candidate(BASE, HEAD, "false"), "full")


if __name__ == "__main__":
    unittest.main()
