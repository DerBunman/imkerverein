"""Fail-closed aggregation of required CI job results for branch protection."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

FIELDS = {
    "event_name": "CI_EVENT_NAME",
    "ref": "CI_REF",
    "reuse_result": "MAIN_CI_REUSE_RESULT",
    "reuse_output": "MAIN_CI_REUSE_OUTPUT",
    "checks_result": "CHECKS_RESULT",
    "checks_mode": "CHECKS_MODE",
    "infrastructure_result": "INFRASTRUCTURE_RESULT",
}
EXPECTED_INFRASTRUCTURE = {
    "full": "success",
    "docs": "skipped",
    "fast": "skipped",
}
PR_REF = re.compile(r"refs/pull/[1-9][0-9]*/merge")
RELEASE_TAG_REF = re.compile(
    r"refs/tags/v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?"
)
MANUAL_REF_PREFIXES = ("refs/heads/", "refs/tags/")
_FORBIDDEN_REF_CHARS = frozenset(" ~^:?*[\\")


def _is_valid_git_refname(ref: str) -> bool:
    """Mirror the full-refname rules of git check-ref-format."""
    if (
        not ref
        or "/" not in ref
        or ref == "@"
        or ref.endswith(("/", "."))
        or ".." in ref
        or "@{" in ref
    ):
        return False
    if any(
        ord(char) < 0x20 or ord(char) == 0x7F or char in _FORBIDDEN_REF_CHARS
        for char in ref
    ):
        return False
    for component in ref.split("/"):
        if not component or component.startswith(".") or component.endswith(".lock"):
            return False
    return True


@dataclass(frozen=True)
class GateResults:
    event_name: str
    ref: str
    reuse_result: str
    reuse_output: str
    checks_result: str
    checks_mode: str
    infrastructure_result: str


def _checks_pass(results: GateResults, allowed_modes: frozenset[str]) -> bool:
    expected_infrastructure = EXPECTED_INFRASTRUCTURE.get(results.checks_mode)
    return (
        results.checks_mode in allowed_modes
        and expected_infrastructure is not None
        and results.checks_result == "success"
        and results.infrastructure_result == expected_infrastructure
    )


def _normal_skipped_preflight(results: GateResults, allowed_modes: frozenset[str]) -> bool:
    return (
        results.reuse_result == "skipped"
        and results.reuse_output == ""
        and _checks_pass(results, allowed_modes)
    )


def gate_passes(results: GateResults) -> bool:
    """Accept only an exact main reuse proof or a complete successful CI path."""
    if results.event_name == "pull_request":
        return PR_REF.fullmatch(results.ref) is not None and _normal_skipped_preflight(
            results, frozenset({"docs", "fast", "full"})
        )
    if results.event_name == "push" and results.ref == "refs/heads/main":
        if results.reuse_result != "success" or results.reuse_output not in ("true", "false"):
            return False
        if results.reuse_output == "true":
            return (
                results.checks_result == "skipped"
                and results.checks_mode == ""
                and results.infrastructure_result == "skipped"
            )
        return _checks_pass(results, frozenset({"docs", "fast", "full"}))
    if (
        results.event_name == "push"
        and RELEASE_TAG_REF.fullmatch(results.ref)
        and _is_valid_git_refname(results.ref)
    ):
        return _normal_skipped_preflight(results, frozenset({"full"}))
    if results.event_name == "workflow_dispatch":
        return (
            results.ref.startswith(MANUAL_REF_PREFIXES)
            and _is_valid_git_refname(results.ref)
            and _normal_skipped_preflight(results, frozenset({"full"}))
        )
    return False


def main() -> int:
    values = {field: os.environ.get(variable, "") for field, variable in FIELDS.items()}
    passed = gate_passes(GateResults(**values))
    detail = ", ".join(f"{field}={value!r}" for field, value in values.items())
    if not passed:
        print(f"::error::Required CI aggregate gate rejected current results: {detail}")
        return 1
    print(f"CI aggregate gate passed: {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
