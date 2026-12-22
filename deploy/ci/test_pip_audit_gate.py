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
SCRIPT = Path(__file__).with_name("pip_audit_gate.py")


def dependency(name="pillow", version="13.0.0", vulns=None):
    return {"name": name, "version": version, "vulns": [] if vulns is None else vulns}


def vulnerability(
    vuln_id="CVE-2026-137940",
    fix_versions=None,
    aliases=None,
    description="Synthetic advisory description.",
):
    return {
        "id": vuln_id,
        "fix_versions": [] if fix_versions is None else fix_versions,
        "aliases": ["GHSA-rr9w-vmjp-9cg9"] if aliases is None else aliases,
        "description": description,
    }


def report(*dependencies):
    return {"dependencies": list(dependencies), "fixes": []}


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
    def __init__(self, document=None, *, text=None):
        self.document = document
        self.text = text
        self.directory = None
        self.path = None

    def __enter__(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "data.json"
        if self.text is not None:
            self.path.write_text(self.text, encoding="utf-8")
        else:
            self.path.write_text(json.dumps(self.document), encoding="utf-8")
        return self.path

    def __exit__(self, *args):
        self.directory.cleanup()


def run_main(arguments):
    output = io.StringIO()
    with redirect_stdout(output):
        code = main(arguments)
    return code, output.getvalue()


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

    def test_valid_report_uses_pinned_pip_audit_shape(self):
        document = report(
            dependency(),
            dependency(vulns=[vulnerability(fix_versions=["13.0.1"])]),
        )
        with TempJSON(document) as path:
            self.assertEqual(load_report(path), document["dependencies"])

    def test_exact_active_exception_passes_and_prints_finding(self):
        active = {("CVE-2026-137940", "pillow", "13.0.0"): exception()}
        allowed, lines = evaluate(
            [dependency(vulns=[vulnerability(fix_versions=["13.0.1"])])],
            active, 1,
        )
        self.assertTrue(allowed)
        output = "\n".join(lines)
        for expected in (
            "CVE-2026-137940",
            "GHSA-rr9w-vmjp-9cg9",
            "13.0.1",
            "Synthetic advisory description.",
            "accepted owner exception",
            "2027-02-28",
            "example.invalid/advisory",
        ):
            self.assertIn(expected, output)
        self.assertNotIn("#", output)
        self.assertNotIn("::", output)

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
            {"exceptions": [{key: value for key, value in exception().items()
                             if key != "review_triggers"}]},
            {"exceptions": [exception(), "unexpected"]},
            {"exceptions": "not-a-list"},
            {"other": []},
        )
        for document in cases:
            with self.subTest(document=document):
                with TempJSON(document) as path:
                    with self.assertRaises(ValueError):
                        load_exceptions(path, TODAY)

    def test_exception_json_rejects_duplicate_keys_and_non_finite_constants(self):
        valid = json.dumps({"exceptions": [exception()]})
        cases = (
            valid.replace('"exceptions":', '"exceptions": [], "exceptions":'),
            valid.replace('"id":', '"id": "forged", "id":'),
            '{"exceptions": [NaN]}',
            '{"exceptions": [Infinity]}',
            '{"exceptions": [{"expires": -Infinity}]}',
        )
        for text in cases:
            with self.subTest(text=text), TempJSON(text=text) as path:
                with self.assertRaisesRegex(
                    ValueError, "Duplicate JSON key|Non-finite JSON number",
                ):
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
            {"dependencies": [dependency()]},
            report(),
            {
                "dependencies": [dependency()], "fixes": [], "extra": True,
            },
            {"dependencies": [dependency()], "fixes": "not-a-list"},
            {"dependencies": [dependency()], "fixes": [{"name": "pillow"}]},
            {"dependencies": "not-a-list", "fixes": []},
            {"dependencies": ["not-a-dict"], "fixes": []},
            {"dependencies": [{"name": "pillow", "skip_reason": "not audited"}], "fixes": []},
            report({"name": "", "version": "1.0", "vulns": []}),
            report({"name": "x", "version": "", "vulns": []}),
            report({"name": "x", "version": "1.0"}),
            report({"name": "x", "version": "1.0", "vulns": "bad"}),
            report({"name": "x", "version": "1.0", "vulns": [], "extra": True}),
            report(dependency(vulns=["not-a-dict"])),
            report(dependency(vulns=[{
                "id": "", "fix_versions": [], "aliases": [], "description": "",
            }])),
            report(dependency(vulns=[{
                "id": "CVE-1", "aliases": [], "description": "",
            }])),
            report(dependency(vulns=[{
                "id": "CVE-1", "fix_versions": [], "description": "",
            }])),
            report(dependency(vulns=[{
                "id": "CVE-1", "fix_versions": [], "aliases": [],
            }])),
            report(dependency(vulns=[vulnerability(aliases="bad")])),
            report(dependency(vulns=[vulnerability(fix_versions=[1])])),
            report(dependency(vulns=[vulnerability(description=None)])),
            report(dependency(vulns=[dict(vulnerability(), extra="x")])),
            report(dependency(vulns=[vulnerability(fix_versions=[""])])),
            report(dependency(vulns=[vulnerability(aliases=[""])])),
        )
        for document in cases:
            with self.subTest(document=document):
                with TempJSON(document) as path:
                    with self.assertRaises(ValueError):
                        load_report(path)

    def test_report_validation_rejects_skipped_dependency_beside_resolved_one(self):
        document = report(
            dependency(),
            {"name": "pillow", "skip_reason": "Dependency not found on PyPI"},
        )
        with TempJSON(document) as path:
            with self.assertRaisesRegex(ValueError, "skipped dependency"):
                load_report(path)

    def test_report_json_rejects_duplicate_keys_and_non_finite_constants(self):
        valid = json.dumps(report(dependency(vulns=[vulnerability()])))
        cases = (
            valid.replace('"dependencies":', '"dependencies": [], "dependencies":'),
            valid.replace('"id":', '"id": "forged", "id":'),
            valid.replace('"fixes": []', '"fixes": NaN'),
            valid.replace('"version": "13.0.0"', '"version": Infinity'),
        )
        for text in cases:
            with self.subTest(text=text), TempJSON(text=text) as path:
                with self.assertRaisesRegex(
                    ValueError, "Duplicate JSON key|Non-finite JSON number",
                ):
                    load_report(path)

    def test_missing_or_invalid_files_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("", encoding="utf-8")
            code, output = run_main([
                "--report", str(base / "missing.json"),
                "--exceptions", str(base / "missing-exceptions.json"),
                "--scanner-log", str(scanner_log),
                "--audit-exit", "0",
            ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output)
            self.assertIn("::error::", output)
            self.assertNotIn("#", output)

    def test_missing_report_with_valid_exceptions_fails_closed_safely(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            missing = base / "missing::set-env name=X::bad#::error::forged.json"
            scanner_log = base / "scanner.log"
            scanner_log.write_text("No known vulnerabilities found\n", encoding="utf-8")
            with TempJSON({"exceptions": [exception()]}) as exceptions_path:
                code, output = run_main([
                    "--report", str(missing),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output)
            self.assertIn("scanner log", output)
            self.assertEqual(output.count("::error::"), 1)
            self.assertNotIn("::set-env", output)
            self.assertNotIn("::bad", output)
            self.assertNotIn("#", output)
            self.assertIn(r"\u003a\u003aset-env", output)
            self.assertIn(r"\u0023", output)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("", encoding="utf-8")
            with TempJSON(report(dependency())) as report_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(base / "missing-exceptions.json"),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output)

    def test_fatal_scanner_exit_without_report_fails_even_with_valid_exceptions(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("fatal scanner error\n", encoding="utf-8")
            with TempJSON({"exceptions": [exception()]}) as exceptions_path:
                code, output = run_main([
                    "--report", str(base / "missing.json"),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "1",
                ])
        self.assertEqual(code, 1)
        self.assertIn("rejected input", output)
        self.assertIn("fatal scanner error", output)
        self.assertIn("::error::", output)

    def test_truncated_multibyte_scanner_log_does_not_reject_valid_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_bytes("diagnostic ä".encode("utf-8")[:-1])
            with TempJSON(report(dependency())) as report_path, \
                    TempJSON({"exceptions": []}) as exceptions_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
        self.assertEqual(code, 0)
        self.assertIn("pip-audit gate passed", output)
        self.assertIn("diagnostic", output)
        self.assertIn(r"\ufffd", output)
        self.assertNotIn("::", output)
        self.assertNotIn("#", output)

    def test_invalid_utf8_scanner_log_is_safely_neutralized(self):
        scanner_bytes = b"bad \xff\xfe ::set-env name=X::bad\n#::error::forged\n"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_bytes(scanner_bytes)
            with TempJSON(report(dependency())) as report_path, \
                    TempJSON({"exceptions": []}) as exceptions_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
        self.assertEqual(code, 0)
        self.assertIn("set-env name=X", output)
        self.assertIn(r"\ufffd", output)
        self.assertNotIn("::set-env", output)
        self.assertNotIn("::error::", output)
        self.assertNotIn("#", output)
        self.assertNotIn("::", output)

    def test_invalid_utf8_report_and_exceptions_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("", encoding="utf-8")
            invalid_report = base / "invalid-report.json"
            invalid_report.write_bytes(b'{"dependencies": [\xff], "fixes": []}')
            invalid_exceptions = base / "invalid-exceptions.json"
            invalid_exceptions.write_bytes(b"\xff")
            with self.assertRaises(ValueError):
                load_report(invalid_report)
            with self.assertRaises(ValueError):
                load_exceptions(invalid_exceptions, TODAY)
            with TempJSON({"exceptions": [exception()]}) as exceptions_path:
                code, output = run_main([
                    "--report", str(invalid_report),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output)
            self.assertIn("Cannot decode", output)
            with TempJSON(report(dependency())) as report_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(invalid_exceptions),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
            self.assertEqual(code, 1)
            self.assertIn("rejected input", output)
            self.assertIn("Cannot decode", output)

    def test_scanner_diagnostics_are_logged_without_raw_command_markers(self):
        markers = (
            "::set-env name=X::bad",
            "::add-mask::bad",
            "#legacy ##[error]forged",
            "::error::forged",
            "\x1b[31mred",
        )
        scanner_text = "Startup diagnostic\n" + "\n".join(markers) + "\n"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text(scanner_text, encoding="utf-8")
            with TempJSON(report(dependency())) as report_path, \
                    TempJSON({"exceptions": []}) as exceptions_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
        self.assertEqual(code, 0)
        self.assertIn("Startup diagnostic", output)
        self.assertIn("set-env name=X", output)
        self.assertIn("add-mask", output)
        self.assertIn(r"\u003a\u003aset-env", output)
        self.assertIn(r"\u0023legacy", output)
        self.assertNotIn("::set-env", output)
        self.assertNotIn("::add-mask", output)
        self.assertNotIn("::error::", output)
        self.assertNotIn("##[", output)
        self.assertNotIn("#", output)
        self.assertNotIn("\x1b", output)

    def test_scanner_diagnostics_remain_visible_when_report_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text(
                "scanner failure\n::set-env name=X::bad\n#::error::forged\n",
                encoding="utf-8",
            )
            with TempJSON({"exceptions": [exception()]}) as exceptions_path:
                code, output = run_main([
                    "--report", str(base / "missing.json"),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "2",
                ])
        self.assertEqual(code, 1)
        self.assertIn("scanner failure", output)
        self.assertIn("set-env name=X", output)
        self.assertEqual(output.count("::error::"), 1)
        self.assertNotIn("::set-env", output)
        self.assertNotIn("#", output)
        self.assertIn(r"\u003a\u003aset-env", output)

    def test_finding_and_exception_data_never_emit_raw_markers(self):
        markers = (
            "::set-env name=X::bad",
            "::add-mask::bad",
            "#",
            "::error::forged",
            "##[error]x",
        )
        bad = " ".join(markers)
        finding_vuln = vulnerability(
            fix_versions=["13.0.1" + bad],
            aliases=["GHSA-rr9w-vmjp-9cg9" + bad],
            description=bad,
        )
        active = {
            ("CVE-2026-137940", "pillow", "13.0.0"): exception(
                owner="owner " + bad,
                reason="reason " + bad,
                evidence=["https://example.invalid/" + bad],
                review_triggers="triggers " + bad,
            ),
        }
        allowed, lines = evaluate(
            [dependency(vulns=[finding_vuln])], active, 1,
        )
        output = "\n".join(lines)
        self.assertTrue(allowed)
        self.assertIn("CVE-2026-137940", output)
        self.assertIn("set-env name=X", output)
        self.assertIn("reason", output)
        self.assertIn("triggers", output)
        self.assertNotIn("#", output)
        self.assertNotIn("::", output)
        self.assertNotIn("::error::", output)
        self.assertNotIn("\x1b", output)

    def test_rejected_finding_data_never_emits_raw_markers(self):
        bad = "::set-env name=X::bad#::error::forged"
        allowed, lines = evaluate(
            [dependency(name="other" + bad, version="1.0" + bad, vulns=[
                vulnerability(vuln_id="CVE-" + bad, description=bad),
            ])],
            {}, 1,
        )
        output = "\n".join(lines)
        self.assertFalse(allowed)
        self.assertIn("rejected finding", output)
        self.assertIn("set-env name=X", output)
        self.assertNotIn("#", output)
        self.assertNotIn("::", output)

    def test_cli_sanitizes_accepted_finding_and_exception_data(self):
        bad = "::set-env name=X::bad # ::error::forged ##[error]x"
        document = report(dependency(vulns=[vulnerability(
            fix_versions=["13.0.1" + bad],
            aliases=["GHSA-rr9w-vmjp-9cg9" + bad],
            description=bad,
        )]))
        active = {"exceptions": [exception(
            aliases=["GHSA-rr9w-vmjp-9cg9" + bad],
            owner="owner " + bad,
            reason="reason " + bad,
            evidence=["https://example.invalid/" + bad],
            review_triggers="triggers " + bad,
        )]}
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("No known vulnerabilities found\n", encoding="utf-8")
            with TempJSON(document) as report_path, \
                    TempJSON(active) as exceptions_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "1",
                ])
        self.assertEqual(code, 0)
        self.assertIn("set-env name=X", output)
        self.assertIn("reason", output)
        self.assertIn("triggers", output)
        self.assertNotIn("#", output)
        self.assertNotIn("::", output)
        self.assertNotIn("\x1b", output)

    def test_exception_error_text_is_sanitized(self):
        bad_id = "CVE-::set-env name=X::bad#::error::"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            scanner_log = base / "scanner.log"
            scanner_log.write_text("", encoding="utf-8")
            with TempJSON({"exceptions": [
                exception(id=bad_id), exception(id=bad_id),
            ]}) as exceptions_path, TempJSON(report(dependency())) as report_path:
                code, output = run_main([
                    "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log),
                    "--audit-exit", "0",
                ])
        self.assertEqual(code, 1)
        self.assertIn("rejected input", output)
        self.assertIn("Duplicate exception entry", output)
        self.assertEqual(output.count("::error::"), 1)
        self.assertNotIn("#", output)
        self.assertNotIn("::set-env", output)
        self.assertNotIn("set-env", output)

    def test_cli_exit_codes_propagate(self):
        with TempJSON(report(dependency(vulns=[vulnerability()]))) as report_path, \
                TempJSON({"exceptions": [exception()]}) as exceptions_path, \
                TempJSON(text="No known vulnerabilities found\n") as scanner_log:
            passed = subprocess.run(
                [
                    sys.executable, str(SCRIPT), "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log), "--audit-exit", "1",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertIn("pip-audit gate passed", passed.stdout)
        with TempJSON(report(dependency(vulns=[vulnerability()]))) as report_path, \
                TempJSON({"exceptions": []}) as exceptions_path, \
                TempJSON(text="diagnostic\n::set-env name=X::bad\n") as scanner_log:
            rejected = subprocess.run(
                [
                    sys.executable, str(SCRIPT), "--report", str(report_path),
                    "--exceptions", str(exceptions_path),
                    "--scanner-log", str(scanner_log), "--audit-exit", "1",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(rejected.returncode, 1, rejected.stderr)
            self.assertIn("CVE-2026-137940", rejected.stdout)
            self.assertIn("set-env name=X", rejected.stdout)
            self.assertNotIn("::set-env", rejected.stdout)
            self.assertIn(r"\u003a\u003aset-env", rejected.stdout)


if __name__ == "__main__":
    unittest.main()
