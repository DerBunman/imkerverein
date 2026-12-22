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


class InputError(ValueError):
    pass


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_list(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(_nonempty_string(item) for item in value)
    )


def _read_text(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except (OSError, UnicodeError) as error:
        raise InputError(f"Cannot read {path}: {error}") from error
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{path} exceeds the bounded size")
    return data


def _parse_date(value: Any) -> datetime.date:
    if not isinstance(value, str) or DATE.fullmatch(value) is None:
        raise InputError("Exception expiry must use YYYY-MM-DD")
    try:
        return datetime.date.fromisoformat(value)
    except ValueError as error:
        raise InputError("Exception expiry is not a valid date") from error


def load_exceptions(path: Path, today: datetime.date) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Load exact, active exceptions; malformed, duplicate or expired entries fail closed."""
    try:
        document = json.loads(_read_text(path))
    except json.JSONDecodeError as error:
        raise InputError(f"Invalid exception JSON: {error}") from error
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
            raise InputError(f"Exception {entry['id']} expired on {entry['expires']}")
        key = (entry["id"], entry["package"], entry["version"])
        if key in active:
            raise InputError(f"Duplicate exception for {key}")
        active[key] = entry
    return active


def load_report(path: Path) -> list[dict[str, Any]]:
    """Validate pip-audit JSON strictly; malformed reports are scanner errors."""
    try:
        document = json.loads(_read_text(path))
    except json.JSONDecodeError as error:
        raise InputError(f"Invalid pip-audit JSON: {error}") from error
    if not isinstance(document, dict) or "dependencies" not in document:
        raise InputError("pip-audit report must contain dependencies")
    dependencies = document["dependencies"]
    if not isinstance(dependencies, list):
        raise InputError("dependencies must be a list")
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            raise InputError("Invalid dependency record")
        if not _nonempty_string(dependency.get("name")) or not _nonempty_string(dependency.get("version")):
            raise InputError("Dependency name and version must be nonempty strings")
        vulns = dependency.get("vulns")
        if not isinstance(vulns, list):
            raise InputError("Dependency vulns must be a list")
        for vulnerability in vulns:
            if not isinstance(vulnerability, dict) or not _nonempty_string(vulnerability.get("id")):
                raise InputError("Vulnerability record needs a nonempty id")
            fix_versions = vulnerability.get("fix_versions", [])
            aliases = vulnerability.get("aliases", [])
            if not isinstance(fix_versions, list) or not all(isinstance(v, str) for v in fix_versions):
                raise InputError("Vulnerability fix_versions must be a string list")
            if not isinstance(aliases, list) or not all(isinstance(v, str) for v in aliases):
                raise InputError("Vulnerability aliases must be a string list")
    return dependencies


def findings(dependencies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for dependency in dependencies:
        for vulnerability in dependency["vulns"]:
            result.append({
                "package": dependency["name"],
                "version": dependency["version"],
                "id": vulnerability["id"],
                "fix_versions": vulnerability.get("fix_versions", []),
                "aliases": vulnerability.get("aliases", []),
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
        lines.append("pip-audit finding " + json.dumps(finding, ensure_ascii=True, sort_keys=True))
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
            lines.append(
                "pip-audit rejected finding "
                + json.dumps(finding, ensure_ascii=True, sort_keys=True)
            )
            continue
        lines.append(
            f"pip-audit accepted owner exception for {finding['id']} until "
            f"{exception['expires']} owner={json.dumps(exception['owner'], ensure_ascii=True)}"
        )
        lines.append(
            "pip-audit exception evidence "
            + json.dumps(exception["evidence"], ensure_ascii=True)
        )
    return allowed, lines


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--exceptions", type=Path, required=True)
    parser.add_argument("--audit-exit", type=int, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    try:
        exceptions = load_exceptions(args.exceptions, today)
        dependencies = load_report(args.report)
    except InputError as error:
        print(f"::error::pip-audit gate rejected input: {json.dumps(str(error), ensure_ascii=True)}")
        return 1
    allowed, lines = evaluate(dependencies, exceptions, args.audit_exit)
    for line in lines:
        print(line)
    if not allowed:
        print("::error::pip-audit gate failed closed")
        return 1
    print("pip-audit gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
