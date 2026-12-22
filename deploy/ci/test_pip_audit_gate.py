"""The pip-audit gate must report everything and only accept exact active exceptions."""
import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from pip_audit_gate import evaluate, load_exceptions, load_report, main

ROOT = Path(__file__).resolve().parents[2]
TODAY = datetime.date(2026, 12, 22)


def dependency(name="pillow", version="13.0.0", vulns=None):
    return {"name": name, "version": version, "vulns": vulns or []}


def vulnerability(vuln_id="CVE-2026-137940", fix_versions=None, aliases=None):
    return {
        "id": vuln_id,
        "fix_versions": fix_versions or [],
        "aliases": aliases or ["GHSA-rr9w-vmjp-9cg9"],
    }


def exception(**overrides):
    values = {
        "id": "CVE-2026-137940",
        "aliases": ["GHSA-rr9w-vmjp-9cg9"],
        "package": "pillow",
        "version": "13.0.0",
        "expires": "2027-02-28",
        "owner": "project owner",
        "reason": "Synthetic test exception.",
        "evidence": ["https://example.invalid/advisory"],
        "review_triggers": "Reassess when the dependency changes.",
    }
    values.update(overrides)
    return values


class TempJSON:
    def __init__(self, document):
        self.document = document
        self.directory = None
        self.path = None

    def __enter__(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "data.json"
        self.path.write_text(json.dumps(self.document), encoding="utf-8")
        return self.path

    def __exit__(self, *args):
        self.directory.cleanup()


class PipAuditGateTests(unittest.TestCase):
    def test_repository_exception_file_is_exact_and_active(self):
        exceptions = load_exceptions(ROOT / "deploy/ci/pip_audit_exceptions.json", TODAY)
        self.assertEqual(
            list(exceptions),
            [("CVE-2026-137940", "pillow", "13.0.0")],
        )
        entry = exceptions[("CVE-2026-137940", "pillow", "13.0.0")]
        self.assertEqual(entry["expires"], "2027-02-28")
        self.assertEqual(entry["owner"], "project owner")

    def test_clean_report_passes(self):
        allowed, lines = evaluate([dependency()], {}, 0)
        self.assertTrue(allowed)
        self.assertIn("pip-audit findings=0 exit_code=0", lines[0])

    def test_exact_active_exception_passes_and_prints_finding(self):
        active = {("CVE-2026-137940", "pillow", "13.0.0"): exception()}
        allowed, lines = evaluate(
            [dependency(vulns=[vulnerability()])], active, 1,
        )
        self.assertTrue(allowed)
        output = "\n".join(lines)
        self.assertIn('"id": "CVE-2026-137940"', output)
        self.assertIn('"fix_versions": []', output)
        self.assertIn('"aliases": ["GHSA-rr9w-vmjp-9cg9"]', output)
        self.assertIn("accepted owner exception", output)
        self.assertIn("2027-02-28", output)
        self.assertIn("https://example.invalid/advisory", output)

    def test_unmatched_or_mismatched_findings_fail_closed(self):
        active = {("CVE-2026-137940", "pillow", "13.0.0"): exception()}
        cases = (
            dependency(name="other", version="1.0.0", vulns=[vulnerability()]),
            dependency(version="13.0.1", vulns=[vulnerability()]),
            dependency(vulns=[vulnerability(vuln_id="CVE-2099-0001")]),
            dependency(vulns=[vulnerability(), vulnerability(vuln_id="CVE-2099-0001")]),
        )
        for deps in cases:
            with self.subTest(deps=deps):
                allowed, lines = evaluate([deps], active, 1)
                self.assertFalse(allowed)
                self.assertIn("rejected", "\n".join(lines))

    def test_exit_code_and_report_inconsistencies_fail_closed(self):
        active = {("CVE-2026-137940", "pillow", "13.0.0"): exception()}
        for deps, audit_exit in (
            ([dependency(vulns=[vulnerability()])], 0),
            ([dependency()], 1),
            ([dependency(vulns=[vulnerability()])], 2),
            ([dependency(vulns=[vulnerability()])], -1),
        ):
            with self.subTest(deps=deps, audit_exit=audit_exit):
                allowed, _ = evaluate(deps, active, audit_exit)
                self.assertFalse(allowed)

    def test_exception_validation_rejects_expired_duplicate_or_malformed_entries(self):
        cases = (
            {"exceptions": [exception(expires="2026-12-21")]},
            {"exceptions": [exception(), exception()]},
            {"exceptions": [exception(expires="2027-2-28")]},
            {"exceptions": [exception(aliases=[])]},
            {"exceptions": [exception(evidence=[""])]},
            {"exceptions": [{key: value for key, value in exception().items() if key != "review_triggers"}]},
            {"exceptions": [exception(), "unexpected"]},
            {"exceptions": "not-a-list"},
            {"other": []},
        )
        for document in cases:
            with self.subTest(document=document):
                with TempJSON(document) as path:
                    with self.assertRaises(ValueError):
                        load_exceptions(path, TODAY)

    def test_expiry_is_inclusive_until_end_date(self):
        with TempJSON({"exceptions": [exception(expires="2027-02-28")]}) as path:
            self.assertEqual(
                list(load_exceptions(path, datetime.date(2027, 2, 28))),
                [("CVE-2026-137940", "pillow", "13.0.0")],
            )
        with TempJSON({"exceptions": [exception(expires="2027-02-28")]}) as path:
            with self.assertRaises(ValueError):
                load_exceptions(path, datetime.date(2027, 3, 1))

    def test_report_validation_rejects_malformed_documents(self):
        cases = (
            {},
            {"dependencies": "not-a-list"},
            {"dependencies": ["not-a-dict"]},
            {"dependencies": [{"name": "", "version": "1.0", "vulns": []}]},
            {"dependencies": [{"name": "x", "version": "1.0", "vulns": "bad"}]},
            {"dependencies": [{"name": "x", "version": "1.0", "vulns": [{"id": ""}]}]},
            {"dependencies": [{"name": "x", "version": "1.0", "vulns": [
                {"id": "CVE-1", "aliases": "bad"}
            ]}]},
        )
        for document in cases:
            with self.subTest(document=document):
                with TempJSON(document) as path:
                    with self.assertRaises(ValueError):
                        load_report(path)

    def test_missing_or_invalid_files_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "missing.json"
            exceptions = Path(directory) / "missing-exceptions.json"
            output = io.StringIO()
            with redirect_stdout(output):
                code = main([
                    "--report", str(report),
                    "--exceptions", str(exceptions),
                    "--audit-exit", "0",
                ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output.getvalue())

    def test_cli_exit_codes_propagate(self):
        script = Path(__file__).with_name("pip_audit_gate.py")
        with TempJSON({"dependencies": [dependency(vulns=[vulnerability()])]}) as report:
            with TempJSON({"exceptions": [exception()]}) as exceptions:
                passed = subprocess.run(
                    [
                        sys.executable, str(script), "--report", str(report),
                        "--exceptions", str(exceptions), "--audit-exit", "1",
                    ],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(passed.returncode, 0, passed.stderr)
        with TempJSON({"dependencies": [dependency(vulns=[vulnerability()])]}) as report:
            with TempJSON({"exceptions": []}) as exceptions:
                rejected = subprocess.run(
                    [
                        sys.executable, str(script), "--report", str(report),
                        "--exceptions", str(exceptions), "--audit-exit", "1",
                    ],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(rejected.returncode, 1, rejected.stderr)
                self.assertIn("CVE-2026-137940", rejected.stdout)


if __name__ == "__main__":
    unittest.main()
