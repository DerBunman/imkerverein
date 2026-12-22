"""Fail-closed pip-audit wrapper with narrow, expiring owner exceptions."""
from __future__ import annotations

import argparse
import datetime
import json
import re
from pathlib import Path
from typing import Any

DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MAX_FILE_BYTES = 8 * 1024 * 1024
REQUIRED_EXCEPTION_FIELDS = {
    "id", "aliases", "package", "version", "expires", "owner", "reason",
    "evidence", "review_triggers",
}
REPORT_FIELDS = {"dependencies", "fixes"}
DEPENDENCY_FIELDS = {"name", "version", "vulns"}
VULNERABILITY_FIELDS = {"id", "fix_versions", "aliases", "description"}


class InputError(ValueError):
    pass


def safe_log_value(value: Any) -> str:
    """Encode untrusted text without raw GitHub Actions command markers."""
    return (json.dumps(str(value), ensure_ascii=True)
            .replace("#", r"\u0023").replace(":", r"\u003a"))


def safe_log_json(value: Any) -> str:
    """Encode untrusted JSON data without raw GitHub Actions command markers."""
    return (json.dumps(value, ensure_ascii=True, sort_keys=True)
            .replace("#", r"\u0023").replace(":", r"\u003a"))


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(_nonempty_string(item) for item in value)
    )


def _string_items(value: Any) -> bool:
    return isinstance(value, list) and all(_nonempty_string(item) for item in value)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_json_constant(_value: str) -> Any:
    raise ValueError("Non-finite JSON number")


def _parse_json(text: str, label: str) -> Any:
    try:
        return json.loads(
            text,
            object_pairs_hook=_unique_json_object,
            parse_constant=_invalid_json_constant,
        )
    except (ValueError, RecursionError) as error:
        raise InputError(f"Invalid {label}: {error}") from error


def _read_bytes(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise InputError(f"Cannot read {path}: {error}") from error
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{path} exceeds the bounded size")
    return data


def _read_text(path: Path) -> str:
    data = _read_bytes(path)
    try:
        return data.decode("utf-8")
    except UnicodeError as error:
        raise InputError(f"Cannot decode {path}: {error}") from error


def _read_scanner_log(path: Path) -> str:
    """Read bounded scanner diagnostics, tolerating truncation or invalid UTF-8."""
    return _read_bytes(path).decode("utf-8", errors="replace")


def _parse_date(value: Any) -> datetime.date:
    if not isinstance(value, str) or DATE.fullmatch(value) is None:
        raise InputError("Exception expiry must use YYYY-MM-DD")
    try:
        return datetime.date.fromisoformat(value)
    except ValueError as error:
        raise InputError("Exception expiry is not a valid date") from error


def load_exceptions(path: Path, today: datetime.date) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Load exact, active exceptions; malformed, duplicate or expired entries fail closed."""
    document = _parse_json(_read_text(path), "exception JSON")
    if not isinstance(document, dict) or set(document) != {"exceptions"}:
        raise InputError("Exception document must contain only an exceptions list")
    entries = document["exceptions"]
    if not isinstance(entries, list):
        raise InputError("exceptions must be a list")
    active: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != REQUIRED_EXCEPTION_FIELDS:
            raise InputError("Exception entry has missing or unexpected fields")
        if not all(_nonempty_string(entry[field]) for field in (
            "id", "package", "version", "owner", "reason", "review_triggers",
        )):
            raise InputError("Exception fields must be nonempty strings")
        if not _string_list(entry["aliases"]) or not _string_list(entry["evidence"]):
            raise InputError("Exception aliases and evidence must be nonempty string lists")
        expires = _parse_date(entry["expires"])
        if expires < today:
            raise InputError("Exception has expired")
        key = (entry["id"], entry["package"], entry["version"])
        if key in active:
            raise InputError("Duplicate exception entry")
        active[key] = entry
    return active


def load_report(path: Path) -> list[dict[str, Any]]:
    """Validate the pinned pip-audit 2.10.1 JSON report strictly."""
    document = _parse_json(_read_text(path), "pip-audit JSON")
    if not isinstance(document, dict) or set(document) != REPORT_FIELDS:
        raise InputError("pip-audit report must contain exactly dependencies and fixes")
    dependencies = document["dependencies"]
    fixes = document["fixes"]
    if not isinstance(dependencies, list) or not dependencies:
        raise InputError("pip-audit dependencies must be a nonempty list")
    if not isinstance(fixes, list) or fixes:
        raise InputError("pip-audit fixes must be an empty list")
    for dependency in dependencies:
        if not isinstance(dependency, dict) or set(dependency) != DEPENDENCY_FIELDS:
            raise InputError("Invalid or skipped dependency record")
        if not _nonempty_string(dependency["name"]) or not _nonempty_string(dependency["version"]):
            raise InputError("Dependency name and version must be nonempty strings")
        vulns = dependency["vulns"]
        if not isinstance(vulns, list):
            raise InputError("Dependency vulns must be a list")
        for vulnerability in vulns:
            if not isinstance(vulnerability, dict) or set(vulnerability) != VULNERABILITY_FIELDS:
                raise InputError("Invalid vulnerability record")
            if not _nonempty_string(vulnerability["id"]):
                raise InputError("Vulnerability record needs a nonempty id")
            if not _string_items(vulnerability["fix_versions"]):
                raise InputError("Vulnerability fix_versions must be a string list")
            if not _string_items(vulnerability["aliases"]):
                raise InputError("Vulnerability aliases must be a string list")
            if not isinstance(vulnerability["description"], str):
                raise InputError("Vulnerability description must be a string")
    return dependencies


def findings(dependencies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for dependency in dependencies:
        for vulnerability in dependency["vulns"]:
            result.append({
                "package": dependency["name"],
                "version": dependency["version"],
                "id": vulnerability["id"],
                "fix_versions": vulnerability["fix_versions"],
                "aliases": vulnerability["aliases"],
                "description": vulnerability["description"],
            })
    return result


def evaluate(
    dependencies: list[dict[str, Any]],
    exceptions: dict[tuple[str, str, str], dict[str, Any]],
    audit_exit: int,
) -> tuple[bool, list[str]]:
    """Return acceptance and safe log lines; every finding stays visible."""
    observed = findings(dependencies)
    lines = [f"pip-audit findings={len(observed)} exit_code={audit_exit}"]
    for finding in observed:
        lines.append("pip-audit finding " + safe_log_json(finding))
    if audit_exit not in (0, 1):
        lines.append(f"pip-audit scanner failed with exit code {audit_exit}")
        return False, lines
    if audit_exit == 0 and observed:
        lines.append("pip-audit exit code 0 contradicts reported findings")
        return False, lines
    if audit_exit == 1 and not observed:
        lines.append("pip-audit exit code 1 without a reported finding")
        return False, lines
    allowed = True
    for finding in observed:
        key = (finding["id"], finding["package"], finding["version"])
        exception = exceptions.get(key)
        if exception is None:
            allowed = False
            lines.append("pip-audit rejected finding " + safe_log_json(finding))
            continue
        lines.append(
            "pip-audit accepted owner exception for "
            + safe_log_value(finding["id"])
            + " until "
            + safe_log_value(exception["expires"])
            + " owner="
            + safe_log_value(exception["owner"])
        )
        lines.append("pip-audit exception details " + safe_log_json(exception))
    return allowed, lines


def print_scanner_log(scanner_log: str) -> None:
    """Print captured scanner diagnostics with command markers neutralized."""
    if not scanner_log:
        print("pip-audit scanner log empty")
        return
    for line in scanner_log.splitlines():
        print("pip-audit scanner log " + safe_log_value(line))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--exceptions", type=Path, required=True)
    parser.add_argument("--scanner-log", type=Path, required=True)
    parser.add_argument("--audit-exit", type=int, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    scanner_failed = False
    try:
        scanner_log = _read_scanner_log(args.scanner_log)
    except InputError as error:
        scanner_failed = True
        scanner_log = ""
        print("::error::pip-audit gate rejected scanner log " + safe_log_value(error))
    if not scanner_failed:
        print_scanner_log(scanner_log)
    try:
        exceptions = load_exceptions(args.exceptions, today)
        dependencies = load_report(args.report)
    except InputError as error:
        print("::error::pip-audit gate rejected input " + safe_log_value(error))
        return 1
    allowed, lines = evaluate(dependencies, exceptions, args.audit_exit)
    for line in lines:
        print(line)
    if not allowed or scanner_failed:
        print("::error::pip-audit gate failed closed")
        return 1
    print("pip-audit gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
