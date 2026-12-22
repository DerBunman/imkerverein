"""Guard early security checks and full-suite execution on successful preflight."""
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _write_executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o700)


def _extract_workflow_audit_script():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    step = workflow.split("      - name: Audit locked Python dependencies\n", 1)[1]
    step = step.split("      - name: Install system PDF validator\n", 1)[0]
    run_block = step.split("        run: |\n", 1)[1]
    return "\n".join(
        line[10:] if line.startswith("          ") else line
        for line in run_block.splitlines()
    )


def _extract_dev_inner_script(temp_root):
    dev = (ROOT / "deploy/dev/dev.sh").read_text()
    inner = dev.split("--entrypoint sh imkerverein-app:dev -ec '", 1)[1]
    inner = inner.split("\n    '", 1)[0]
    inner = inner.replace("'\\''", "'")
    return inner.replace("/tmp/", f"{temp_root}/")


_FAKE_SCANNER = textwrap.dedent("""\
    #!/bin/sh
    set -e
    output=""
    previous=""
    for argument in "$@"; do
        if [ "$previous" = "--output" ]; then
            output="$argument"
        fi
        previous="$argument"
    done
    dd if=/dev/zero bs=1024 count=1100 2>/dev/null | tr '\\0' 'x' >&2
    printf '%s\\n' '{"dependencies":[{"name":"pillow","version":"13.0.0","vulns":[]}],"fixes":[]}' > "$output"
    exit 0
""")

_FAKE_UV = textwrap.dedent("""\
    #!/bin/sh
    if [ "$1" = "export" ]; then
        exit 0
    fi
    exec "$FAKE_SCANNER" "$@"
""")

_FAKE_GATE = textwrap.dedent("""\
    #!/bin/sh
    report=""
    scanner_log=""
    audit_exit=""
    previous=""
    for argument in "$@"; do
        case "$previous" in
            --report) report="$argument" ;;
            --scanner-log) scanner_log="$argument" ;;
            --audit-exit) audit_exit="$argument" ;;
        esac
        previous="$argument"
    done
    report_exists=0
    if [ -f "$report" ]; then
        report_exists=1
        cat "$report" > "${PROOF_FILE}.report"
    fi
    log_size=0
    if [ -f "$scanner_log" ]; then
        log_size="$(wc -c < "$scanner_log" | tr -d ' ')"
    fi
    printf 'report_exists=%s\\nlog_size=%s\\naudit_exit=%s\\n' "$report_exists" "$log_size" "$audit_exit" > "$PROOF_FILE"
    exit 0
""")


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
        drain = '| { head -c 1048576; cat >/dev/null; } >"$audit_dir/pip-audit.log"'
        self.assertIn(drain, audit_step)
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
        self.assertIn(drain, inner_dev)
        self.assertIn('>"$audit_dir/pip-audit.status"', inner_dev)
        self.assertIn('status="$(cat "$audit_dir/pip-audit.status")"', inner_dev)
        self.assertIn("python /tmp/pip_audit_gate.py", inner_dev)
        self.assertIn('--report "$audit_dir/pip-audit.json"', inner_dev)
        self.assertIn('--scanner-log "$audit_dir/pip-audit.log"', inner_dev)
        for fixed in ("/tmp/pip-audit.json", "/tmp/pip-audit.status", "/tmp/pip-audit.log"):
            self.assertNotIn(fixed, dev)

    def test_pip_audit_log_cap_drains_excess_output_in_both_shells(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            scanner = bin_dir / "fake-scanner"
            _write_executable(scanner, _FAKE_SCANNER)
            _write_executable(bin_dir / "uv", _FAKE_UV)
            _write_executable(bin_dir / "pip-audit", '#!/bin/sh\nexec "$FAKE_SCANNER" "$@"\n')
            _write_executable(bin_dir / "bandit", "#!/bin/sh\nexit 0\n")
            _write_executable(bin_dir / "python", _FAKE_GATE)
            _write_executable(bin_dir / "python3", _FAKE_GATE)
            runner_temp = base / "runner-temp"
            dev_root = base / "dev-root"
            runner_temp.mkdir()
            dev_root.mkdir()
            cases = (
                (
                    "workflow-bash",
                    ["bash", "-c", _extract_workflow_audit_script()],
                    runner_temp,
                ),
                (
                    "dev-sh",
                    ["sh", "-ec", _extract_dev_inner_script(dev_root)],
                    dev_root,
                ),
            )
            for name, command, run_root in cases:
                with self.subTest(shell=name):
                    proof = base / f"{name}.proof"
                    env = {
                        **os.environ,
                        "PATH": f"{bin_dir}:{os.environ['PATH']}",
                        "FAKE_SCANNER": str(scanner),
                        "PROOF_FILE": str(proof),
                        "RUNNER_TEMP": str(runner_temp),
                    }
                    result = subprocess.run(
                        command, cwd=ROOT, env=env, capture_output=True, text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
                    values = dict(
                        line.split("=", 1) for line in proof.read_text().splitlines()
                    )
                    self.assertEqual(values["report_exists"], "1")
                    self.assertEqual(values["log_size"], "1048576")
                    self.assertEqual(values["audit_exit"], "0")
                    self.assertEqual(
                        json.loads(Path(f"{proof}.report").read_text()),
                        {
                            "dependencies": [{
                                "name": "pillow", "version": "13.0.0", "vulns": [],
                            }],
                            "fixes": [],
                        },
                    )
                    self.assertEqual(list(run_root.glob("pip-audit.*")), [])


if __name__ == "__main__":
    unittest.main()
