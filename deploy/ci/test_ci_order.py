"""Guard early security checks and full-suite execution on successful preflight."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ChecksOrderTests(unittest.TestCase):
    def test_caddy_apk_upgrade_is_not_reused_from_build_cache(self):
        dockerfile = (ROOT / "deploy/images/caddy.Dockerfile").read_text()
        local_dev = (ROOT / "deploy/dev/dev.sh").read_text()
        infrastructure = (ROOT / ".github/workflows/infrastructure.yml").read_text()
        self.assertIn("AS caddy-runtime", dockerfile)
        self.assertIn("RUN apk upgrade --no-cache", dockerfile)
        self.assertEqual(local_dev.count("--no-cache-filter caddy-runtime"), 2)
        self.assertIn("--no-cache-filter caddy-runtime", infrastructure)

    def test_expensive_work_follows_early_checks(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertIn("main_ci_reuse", workflow)
        self.assertIn("deploy/ci/main_ci_reuse.py", workflow)
        self.assertIn("needs.main_ci_reuse.outputs.reuse != 'true'", workflow)
        self.assertIn("needs.main_ci_reuse.result == 'skipped'", workflow)
        self.assertIn("pull-requests: read", workflow)
        self.assertIn("actions: read", workflow)
        infrastructure = workflow.split("  infrastructure:\n", 1)[1]
        condition = infrastructure.split("    uses:", 1)[0]
        self.assertIn("always()", condition)
        self.assertIn("!cancelled()", condition)
        self.assertIn("needs.checks.result == 'success'", condition)
        self.assertIn("needs.checks.outputs.mode == 'full'", condition)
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
        proof_steps = workflow.split("      - name: Create PR CI identity proof\n", 1)[1]
        proof_step = proof_steps.split("      - name: Upload PR CI identity proof\n", 1)[0]
        upload_step = proof_steps.split("      - name: Upload PR CI identity proof\n", 1)[1]
        upload_step = upload_step.split("      - name: Log in to Docker Hub", 1)[0]
        checks_steps = workflow.split("      - name: Classify exact candidate changes\n", 1)[1]
        self.assertIn("id: pr_proof", proof_step)
        self.assertIn("continue-on-error: true", proof_step)
        self.assertIn('rm -f -- "$RUNNER_TEMP/proof.json"', proof_step)
        self.assertIn("steps.pr_proof.outcome == 'success'", upload_step)
        self.assertIn("continue-on-error: true", upload_step)
        self.assertNotIn("continue-on-error", checks_steps)

    def test_pip_audit_gate_is_fail_closed_and_wired(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        dev = (ROOT / "deploy/dev/dev.sh").read_text()
        audit_step = workflow.split("      - name: Audit locked Python dependencies\n", 1)[1]
        audit_step = audit_step.split("      - name: Install system PDF validator\n", 1)[0]
        workflow_mktemp = 'audit_dir="$(mktemp -d "$RUNNER_TEMP/pip-audit.XXXXXX")"'
        trap = "trap 'rm -rf \"$audit_dir\"' EXIT"
        self.assertEqual(audit_step.count("mktemp -d"), 1)
        self.assertIn(workflow_mktemp, audit_step)
        self.assertIn(trap, audit_step)
        self.assertLess(audit_step.index(workflow_mktemp), audit_step.index(trap))
        self.assertLess(audit_step.index(trap), audit_step.index("pip-audit --requirement"))
        self.assertIn('--format json --output "$audit_dir/pip-audit.json"', audit_step)
        self.assertIn('head -c 1048576 >"$audit_dir/pip-audit.log"', audit_step)
        self.assertIn('>"$audit_dir/pip-audit.status"', audit_step)
        self.assertIn('status="$(cat "$audit_dir/pip-audit.status")"', audit_step)
        self.assertIn("python3 deploy/ci/pip_audit_gate.py", audit_step)
        self.assertIn("--exceptions deploy/ci/pip_audit_exceptions.json", audit_step)
        self.assertIn('--report "$audit_dir/pip-audit.json"', audit_step)
        self.assertIn('--scanner-log "$audit_dir/pip-audit.log"', audit_step)
        self.assertIn('--audit-exit "$status"', audit_step)
        for fixed in (
            "$RUNNER_TEMP/pip-audit.json",
            "$RUNNER_TEMP/pip-audit.status",
            "$RUNNER_TEMP/pip-audit.log",
        ):
            self.assertNotIn(fixed, workflow)

        inner_dev = dev.split("--entrypoint sh imkerverein-app:dev -ec '", 1)[1]
        inner_dev = inner_dev.split("\n    '", 1)[0]
        inner_dev = inner_dev.replace("'\\''", "'")
        dev_mktemp = 'audit_dir="$(mktemp -d /tmp/pip-audit.XXXXXX)"'
        self.assertEqual(inner_dev.count("mktemp -d"), 1)
        self.assertIn(dev_mktemp, inner_dev)
        self.assertIn(trap, inner_dev)
        self.assertLess(inner_dev.index(dev_mktemp), inner_dev.index(trap))
        self.assertLess(inner_dev.index(trap), inner_dev.index("pip-audit --requirement"))
        self.assertIn("pip_audit_gate.py:/tmp/pip_audit_gate.py:ro", dev)
        self.assertIn("pip_audit_exceptions.json:/tmp/pip_audit_exceptions.json:ro", dev)
        self.assertIn('--format json --output "$audit_dir/pip-audit.json"', inner_dev)
        self.assertIn('head -c 1048576 >"$audit_dir/pip-audit.log"', inner_dev)
        self.assertIn('>"$audit_dir/pip-audit.status"', inner_dev)
        self.assertIn('status="$(cat "$audit_dir/pip-audit.status")"', inner_dev)
        self.assertIn("python /tmp/pip_audit_gate.py", inner_dev)
        self.assertIn('--report "$audit_dir/pip-audit.json"', inner_dev)
        self.assertIn('--scanner-log "$audit_dir/pip-audit.log"', inner_dev)
        for fixed in ("/tmp/pip-audit.json", "/tmp/pip-audit.status", "/tmp/pip-audit.log"):
            self.assertNotIn(fixed, dev)


if __name__ == "__main__":
    unittest.main()
