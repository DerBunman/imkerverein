"""Runtime caller policy, independent of scanner and image builds."""
import datetime
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime_gate import run
from test_vulnerability_gate import finding, package, scan_report


class RuntimePolicyTests(unittest.TestCase):
    def invoke(self, mode, status, ready=None, raw=None):
        with tempfile.TemporaryDirectory() as directory:
            context = Path(directory) / "context.json"
            context.write_text('{"role":"app","release_ready":true}')

            def gate(*args, **kwargs):
                if raw is not None:
                    context.write_text(raw)
                elif ready is not None:
                    context.write_text(json.dumps({"role": "app", "release_ready": ready}))
                return subprocess.CompletedProcess(args, status)

            with patch("runtime_gate.subprocess.run", side_effect=gate):
                return run(mode, "app", "report.json", str(context))

    def test_findings_warn_only_in_development(self):
        self.assertEqual(self.invoke("development", 1, False), 0)
        self.assertEqual(self.invoke("release", 1, False), 1)

    def test_invalid_missing_or_inconsistent_fails_both(self):
        for mode in ("development", "release"):
            for status, ready, raw in ((2, None, None), (3, None, None), (1, None, None),
                                       (1, None, "{"), (1, True, None), (0, False, None)):
                with self.subTest(mode=mode, status=status, ready=ready, raw=raw):
                    self.assertEqual(self.invoke(mode, status, ready, raw), 2)

    def test_clean_report_is_only_individual_image_result(self):
        for mode in ("development", "release"):
            self.assertEqual(self.invoke(mode, 0, True), 0)

    def test_release_matrix_and_publication_are_fail_closed(self):
        root = Path(__file__).resolve().parents[2]
        infrastructure = (root / ".github/workflows/infrastructure.yml").read_text()
        release = (root / ".github/workflows/release.yml").read_text()
        scan = infrastructure.split("id: runtime_scan", 1)[1].split("- name: Retain scan reports", 1)[0]
        self.assertIn("release_ready=false", scan)
        self.assertNotIn("release_ready=true", scan)
        self.assertIn('if [ "$mode" = release ]; then', scan)
        self.assertIn("failed=1", scan.split('if [ "$mode" = release ]; then', 1)[1])
        self.assertEqual(infrastructure.count("inputs.prepare_artifacts && steps.runtime_scan.outputs.release_ready == 'true'"), 2)
        self.assertIn("if: needs.validate.outputs.release_ready == 'true'", release)

    def test_real_gate_with_synthetic_reports(self):
        root = Path(__file__).resolve().parents[2]
        runtime = {"Class": "lang-pkgs", "Type": "python-pkg", "Target": "Python",
                   "Packages": [package("Django", "5.2.20", "python-pkg")]}
        report = scan_report("app", runtime)
        report["CreatedAt"] = datetime.datetime.now(datetime.UTC).isoformat()
        report["Results"][0]["Vulnerabilities"] = [finding("N")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            context = Path(directory) / "context.json"
            for content, expected in ((json.dumps(report), (0, 1)), ("{", (2, 2))):
                path.write_text(content)
                for mode, status in zip(("development", "release"), expected, strict=True):
                    result = subprocess.run(
                        ["python3", "deploy/ci/runtime_gate.py", mode, "app", str(path), str(context)],
                        cwd=root, capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, status, result.stderr)
                    if status == 0:
                        self.assertIn("WARNING", result.stderr)
                        self.assertFalse(json.loads(context.read_text())["release_ready"])

    def test_malformed_findings_and_log_injection(self):
        root = Path(__file__).resolve().parents[2]
        runtime = {"Class": "lang-pkgs", "Type": "python-pkg", "Target": "Python",
                   "Packages": [package("Django", "5.2.20", "python-pkg")]}
        report = scan_report("app", runtime)
        report["CreatedAt"] = datetime.datetime.now(datetime.UTC).isoformat()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            context = Path(directory) / "context.json"
            for bad in (dict(finding("N"), FixedVersion=123),
                        dict(finding("N", severity="MEDIUM"), FixedVersion=123),
                        dict(finding("N"), Severity="SEVERE"),
                        dict(finding("N"), Status="not_a_status"), dict(finding("N"), Status=1),
                        dict(finding("N"), CVSS=None), dict(finding("N"), PkgName="  ")):
                report["Results"][0]["Vulnerabilities"] = [bad]
                path.write_text(json.dumps(report))
                for mode in ("development", "release"):
                    result = subprocess.run(
                        ["python3", "deploy/ci/runtime_gate.py", mode, "app", str(path), str(context)],
                        cwd=root, capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
            injected = "safe##[error]midline\r\n::error::forged\x1b[31m"
            report["Results"][0]["Vulnerabilities"] = [dict(finding("N"), PkgName=injected)]
            path.write_text(json.dumps(report))
            result = subprocess.run(
                ["python3", "deploy/ci/runtime_gate.py", "development", "app", str(path), str(context)],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0)
            self.assertNotIn("\r", result.stdout)
            self.assertNotIn("\x1b", result.stdout)
            self.assertNotIn("\n::error::", result.stdout)
            self.assertNotIn("##[", result.stdout)
            self.assertNotIn("::error::forged", result.stdout)
            self.assertIn(r"safe\u0023\u0023[error]midline\r\n\u003a\u003aerror\u003a\u003aforged\u001b[31m",
                          result.stdout)
            self.assertEqual(json.loads(context.read_text())["findings"][0]["decision"], "block")
            path.write_text('{"bad##[error]x\\n::error::forged":1,"bad##[error]x\\n::error::forged":2}')
            result = subprocess.run(
                ["python3", "deploy/ci/runtime_gate.py", "development", "app", str(path), str(context)],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("\n::error::", result.stderr)
            self.assertNotIn("##[", result.stderr)
            self.assertNotIn("forged", result.stderr)
            self.assertIn("Duplicate JSON key", result.stderr)
            missing = Path(directory) / "prefix##[error]mid::error::marker"
            result = subprocess.run(
                ["python3", "deploy/ci/runtime_gate.py", "development", "app", str(missing), str(context)],
                cwd=root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("##[", result.stderr)
            self.assertNotIn("::error::", result.stderr)
            self.assertIn(r"\u0023\u0023[error]", result.stderr)
