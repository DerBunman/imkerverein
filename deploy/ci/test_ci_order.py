"""Guard early security checks and full-suite execution on successful preflight."""
import json
import os
import shlex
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
    workflow = (ROOT / ".github/workflows/checks.yml").read_text()
    step = workflow.split("      - name: Audit locked Python dependencies\n", 1)[1]
    step = step.split("  frontend:\n", 1)[0]
    run_block = step.split("        run: |\n", 1)[1]
    return "\n".join(
        line[10:] if line.startswith("          ") else line
        for line in run_block.splitlines()
    )


def _extract_local_security():
    dev = (ROOT / "deploy/dev/dev.sh").read_text()
    start = dev.index("local_security() {\n")
    end = dev.index("\nlocal_images() (", start)
    return dev[start:end]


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

_MOCK_DOCKER_LOCAL = textwrap.dedent("""\
    docker_local() {
        script=""
        previous=""
        for argument in "$@"; do
            if [ "$previous" = "-ec" ]; then
                script="$argument"
            fi
            previous="$argument"
        done
        if [ -z "$script" ]; then
            return 0
        fi
        rewritten="$(printf '%s' "$script" | sed 's|/tmp/|"$AUDIT_TEST_ROOT"/|g')"
        sh -ec "$rewritten"
    }
""")


def _build_dev_harness():
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        f"ROOT={shlex.quote(str(ROOT))}\n"
        + _MOCK_DOCKER_LOCAL
        + "local_gitleaks() { :; }\n"
        + _extract_local_security()
        + "\nlocal_security\n"
    )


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
        checks = (ROOT / ".github/workflows/checks.yml").read_text()
        self.assertIn("main_ci_reuse", workflow)
        self.assertIn("deploy/ci/main_ci_reuse.py", workflow)
        self.assertIn("needs.main_ci_reuse.outputs.reuse != 'true'", workflow)
        self.assertIn("needs.main_ci_reuse.result == 'skipped'", workflow)
        self.assertIn("pull-requests: read", workflow)
        self.assertIn("actions: read", workflow)
        self.assertIn("uses: ./.github/workflows/checks.yml", workflow)
        self.assertIn("needs: scope", workflow)
        self.assertIn("mode: ${{ needs.scope.outputs.mode }}", workflow)
        infrastructure = workflow.split("  infrastructure:\n", 1)[1]
        condition = infrastructure.split("    uses:", 1)[0]
        self.assertIn("always()", condition)
        self.assertIn("!cancelled()", condition)
        self.assertIn("needs.scope.result == 'success'", condition)
        self.assertIn("needs.scope.outputs.mode == 'full'", condition)
        self.assertNotIn("needs.checks", workflow.split("  gate:\n", 1)[0])
        self.assertIn("  scope:\n", workflow)
        for job in ("gitleaks", "renovate", "lint", "static-analysis",
                    "dependency-audit", "frontend", "tests"):
            self.assertIn(f"  {job}:\n", checks)
        self.assertNotIn("  scope:\n", checks)
        markers = (
            "Classify exact candidate changes",
            "Test CI scope and repository policy",
        )
        scope_job = workflow.split("  scope:\n", 1)[1].split("  checks:\n", 1)[0]
        indexes = [scope_job.index(marker) for marker in markers]
        self.assertEqual(indexes, sorted(indexes))
        self.assertIn("Gitleaks history scan", checks)
        self.assertIn("Validate Renovate configuration", checks)
        self.assertIn("uv run --locked ruff check .", checks)
        self.assertIn("bandit -r src", checks)
        self.assertIn("python3 deploy/ci/pip_audit_gate.py", checks)
        self.assertEqual(checks.count("uv run --locked pytest -n auto --dist load"), 1)
        tests_job = checks.split("  tests:\n", 1)[1]
        tests_header = tests_job.split("    strategy:", 1)[0]
        self.assertNotIn("needs:", tests_header)
        self.assertIn("if: ${{ inputs.mode != 'docs' }}", tests_header)
        self.assertIn("runner: ubuntu-24.04", tests_job)
        self.assertIn("runner: ubuntu-24.04-arm", tests_job)
        validate = tests_job.split("      - name: Validate application\n", 1)[1]
        conditional = validate.split("        run: |", 1)[0]
        self.assertNotIn("if:", conditional)

    def test_pr_proof_steps_are_bound_to_scope_job(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        scope_job = workflow.split("  scope:\n", 1)[1].split("  checks:\n", 1)[0]
        proof_step = scope_job.split("      - name: Create PR CI identity proof\n", 1)[1]
        proof_step = proof_step.split("      - name: Upload PR CI identity proof\n", 1)[0]
        upload_step = scope_job.split("      - name: Upload PR CI identity proof\n", 1)[1]
        upload_step = upload_step.split("      - name: Classify exact candidate changes", 1)[0]
        classifies = scope_job.split("      - name: Classify exact candidate changes\n", 1)[1]
        self.assertIn("id: pr_proof", proof_step)
        self.assertIn("continue-on-error: true", proof_step)
        self.assertIn('rm -f -- "$RUNNER_TEMP/proof.json"', proof_step)
        self.assertIn("steps.pr_proof.outcome == 'success'", upload_step)
        self.assertIn("continue-on-error: true", upload_step)
        self.assertNotIn("continue-on-error", classifies)

    def test_pip_audit_gate_is_fail_closed_and_wired(self):
        workflow = (ROOT / ".github/workflows/checks.yml").read_text()
        dev = (ROOT / "deploy/dev/dev.sh").read_text()
        audit_step = workflow.split("      - name: Audit locked Python dependencies\n", 1)[1]
        audit_step = audit_step.split("  frontend:\n", 1)[0]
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

        local_security = _extract_local_security()
        dev_mktemp = 'audit_dir="$(mktemp -d /tmp/pip-audit.XXXXXX)"'
        dev_trap = "trap '\\''rm -rf \"$audit_dir\"'\\'' EXIT"
        self.assertEqual(local_security.count("mktemp -d"), 1)
        self.assertIn(dev_mktemp, local_security)
        self.assertIn(dev_trap, local_security)
        self.assertLess(local_security.index(dev_mktemp), local_security.index(dev_trap))
        self.assertLess(local_security.index(dev_trap), local_security.index("pip-audit --requirement"))
        self.assertIn("pip_audit_gate.py:/tmp/pip_audit_gate.py:ro", local_security)
        self.assertIn("pip_audit_exceptions.json:/tmp/pip_audit_exceptions.json:ro", local_security)
        self.assertIn('--format json --output "$audit_dir/pip-audit.json"', local_security)
        self.assertIn(drain, local_security)
        self.assertIn('>"$audit_dir/pip-audit.status"', local_security)
        self.assertIn('printf "%s\\n" "$code" >"$audit_dir/pip-audit.status"', local_security)
        self.assertNotIn("printf '%s\\n' \"$code\"", local_security)
        self.assertIn('status="$(cat "$audit_dir/pip-audit.status")"', local_security)
        self.assertIn("python /tmp/pip_audit_gate.py", local_security)
        self.assertIn('--report "$audit_dir/pip-audit.json"', local_security)
        self.assertIn('--scanner-log "$audit_dir/pip-audit.log"', local_security)
        for fixed in ("/tmp/pip-audit.json", "/tmp/pip-audit.status", "/tmp/pip-audit.log"):
            self.assertNotIn(fixed, dev)

    def test_pip_audit_log_cap_drains_excess_output_in_both_shells(self):
        with tempfile.TemporaryDirectory(prefix="pip audit ") as directory:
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
            runner_temp = base / "runner temp with spaces"
            dev_root = base / "dev audit root with spaces"
            runner_temp.mkdir()
            dev_root.mkdir()
            dev_harness = base / "dev-local-security.sh"
            _write_executable(dev_harness, _build_dev_harness())
            cases = (
                (
                    "workflow-bash",
                    ["bash", "-c", _extract_workflow_audit_script()],
                    runner_temp,
                    {},
                ),
                (
                    "dev-outer-sh",
                    ["sh", "-eu", str(dev_harness)],
                    dev_root,
                    {"AUDIT_TEST_ROOT": str(dev_root)},
                ),
            )
            for name, command, run_root, extra_env in cases:
                with self.subTest(shell=name):
                    proof = base / f"{name}.proof"
                    env = {
                        **os.environ,
                        "PATH": f"{bin_dir}:{os.environ['PATH']}",
                        "FAKE_SCANNER": str(scanner),
                        "PROOF_FILE": str(proof),
                        "RUNNER_TEMP": str(runner_temp),
                        **extra_env,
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

    def test_required_aggregate_gate_runs_without_repeating_tests(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text()
        gate = workflow.split("  gate:\n", 1)[1]
        condition = gate.split("    runs-on:", 1)[0]
        self.assertIn("needs: [main_ci_reuse, scope, checks, infrastructure]", condition)
        self.assertIn("if: ${{ always() }}", condition)
        self.assertNotIn("!cancelled()", condition)
        self.assertIn("deploy/ci/ci_gate.py", gate)
        verify = gate.split("      - name: Verify aggregate CI results\n", 1)[1]
        verify_condition = verify.split("        env:", 1)[0]
        self.assertIn("if: ${{ always() }}", verify_condition)
        self.assertIn("python3 deploy/ci/ci_gate.py", verify)
        for binding in (
            "CI_EVENT_NAME: ${{ github.event_name }}",
            "CI_REF: ${{ github.ref }}",
            "MAIN_CI_REUSE_RESULT: ${{ needs.main_ci_reuse.result }}",
            "MAIN_CI_REUSE_OUTPUT: ${{ needs.main_ci_reuse.outputs.reuse }}",
            "CHECKS_RESULT: ${{ needs.checks.result }}",
            "CHECKS_MODE: ${{ needs.scope.outputs.mode }}",
            "INFRASTRUCTURE_RESULT: ${{ needs.infrastructure.result }}",
        ):
            self.assertIn(binding, gate)
        self.assertIn("python3 deploy/ci/ci_gate.py", gate)
        for forbidden in ("pytest", "make test", "docker ", "uv run"):
            self.assertNotIn(forbidden, gate)

    def test_native_multiarch_workflows_without_emulation(self):
        checks = (ROOT / ".github/workflows/checks.yml").read_text()
        infrastructure = (ROOT / ".github/workflows/infrastructure.yml").read_text()
        release = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertIn('archive="$RUNNER_TEMP/scan/${IMAGE_ROLE}.tar"', infrastructure)
        self.assertIn('--input "/scan/${IMAGE_ROLE}.tar" --format cyclonedx', infrastructure)
        self.assertIn('validate_runtime_sbom.py "$IMAGE_ROLE"', infrastructure)
        self.assertIn('--input "/scan/${IMAGE_ROLE}.tar" --scanners vuln', infrastructure)
        combined = "\n".join((checks, infrastructure, release)).lower()
        self.assertNotIn("qemu", combined)
        self.assertNotIn("platforms: linux/amd64,linux/arm64", combined)
        self.assertIn("ubuntu-24.04-arm", checks)
        self.assertIn("ubuntu-24.04-arm", infrastructure)
        for role in ("app", "postgres", "caddy"):
            self.assertIn(f"image: {role}", infrastructure)
        self.assertGreaterEqual(infrastructure.count("arch: amd64"), 4)
        self.assertEqual(infrastructure.count("arch: amd64"), infrastructure.count("arch: arm64"))
        self.assertIn("actions/cache/save@", infrastructure)
        self.assertIn("actions/cache/restore@", infrastructure)
        for key_part in ("matrix.arch", "matrix.image", "github.sha", "github.run_id"):
            self.assertIn(key_part, infrastructure)
        self.assertIn("docker buildx imagetools create", release)
        self.assertIn("docker buildx imagetools inspect --raw", release)
        self.assertIn('["amd64","arm64"]', release)
        self.assertIn("needs.validate.outputs.release_ready == 'true'", release)
        self.assertNotIn("DOCKERHUB", checks + infrastructure + release + (ROOT / ".github/workflows/ci.yml").read_text())


if __name__ == "__main__":
    unittest.main()
