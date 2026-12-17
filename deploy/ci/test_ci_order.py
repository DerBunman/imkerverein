"""Guard early security checks and full-suite execution on successful preflight."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ChecksOrderTests(unittest.TestCase):
    def test_expensive_work_follows_early_checks(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("main_ci_reuse", workflow)
        self.assertIn("deploy/ci/main_ci_reuse.py", workflow)
        self.assertIn("needs.main_ci_reuse.outputs.reuse != 'true'", workflow)
        self.assertIn("needs.main_ci_reuse.result == 'skipped'", workflow)
        self.assertIn("pull-requests: read", workflow)
        self.assertIn("actions: read", workflow)
        markers = (
            "Classify exact candidate changes",
            "Test CI scope and vulnerability gate",
            "Gitleaks history scan",
            "Validate Renovate configuration",
            "Install locked application and security dependencies",
            "Ruff lint",
            "Bandit static analysis",
            "Audit locked Python dependencies",
            "Install system PDF validator",
            "Start isolated PostgreSQL only for application checks",
            "Check and apply migrations to disposable CI database",
            "Validate application",
            "uv run --locked pytest -n auto --dist load",
        )
        indexes = [workflow.index(marker) for marker in markers]
        self.assertEqual(indexes, sorted(indexes))
        self.assertEqual(workflow.count("uv run --locked pytest -n auto --dist load"), 1)
        validate = workflow.split("      - name: Validate application\n", 1)[1]
        conditional = validate.split("        run: |", 1)[0]
        self.assertIn("steps.scope.outputs.mode != 'docs'", conditional)
        self.assertNotIn("always()", conditional)
        self.assertNotIn("!cancelled()", conditional)
        self.assertIn("needs: checks", workflow)
        self.assertNotIn("continue-on-error", workflow)


if __name__ == "__main__":
    unittest.main()
