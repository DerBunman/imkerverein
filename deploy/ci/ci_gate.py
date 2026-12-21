"""Fail-closed aggregation of required CI job results for branch protection."""
from __future__ import annotations

import os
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


@dataclass(frozen=True)
class GateResults:
    event_name: str
    ref: str
    reuse_result: str
    reuse_output: str
    checks_result: str
    checks_mode: str
    infrastructure_result: str


def gate_passes(results: GateResults) -> bool:
    """Accept only an exact main reuse proof or a complete successful CI path."""
    if results.event_name == "push" and results.ref == "refs/heads/main":
        if results.reuse_result != "success" or results.reuse_output not in ("true", "false"):
            return False
        if results.reuse_output == "true":
            return (
                results.checks_result == "skipped"
                and results.checks_mode == ""
                and results.infrastructure_result == "skipped"
            )
    elif results.reuse_result != "skipped" or results.reuse_output != "":
        return False

    expected_infrastructure = EXPECTED_INFRASTRUCTURE.get(results.checks_mode)
    return (
        expected_infrastructure is not None
        and results.checks_result == "success"
        and results.infrastructure_result == expected_infrastructure
    )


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
