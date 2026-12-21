"""The aggregate required-check gate must fail closed on unexpected results."""
import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from ci_gate import FIELDS, GateResults, gate_passes, main


def result(**overrides):
    values = {
        "event_name": "pull_request",
        "ref": "refs/pull/1/merge",
        "reuse_result": "skipped",
        "reuse_output": "",
        "checks_result": "success",
        "checks_mode": "full",
        "infrastructure_result": "success",
    }
    values.update(overrides)
    return gate_passes(GateResults(**values))


class CIGateTests(unittest.TestCase):
    def test_normal_pr_and_manual_paths_follow_checks_and_mode(self):
        for mode, infrastructure in (
            ("full", "success"),
            ("docs", "skipped"),
            ("fast", "skipped"),
        ):
            with self.subTest(mode=mode, infrastructure=infrastructure):
                self.assertTrue(result(checks_mode=mode, infrastructure_result=infrastructure))

    def test_full_mode_requires_successful_infrastructure(self):
        for infrastructure in ("failure", "cancelled", "skipped", "pending", ""):
            with self.subTest(infrastructure=infrastructure):
                self.assertFalse(result(infrastructure_result=infrastructure))

    def test_docs_and_fast_require_skipped_infrastructure(self):
        for mode in ("docs", "fast"):
            for infrastructure in ("success", "failure", "cancelled", "pending", ""):
                with self.subTest(mode=mode, infrastructure=infrastructure):
                    self.assertFalse(
                        result(checks_mode=mode, infrastructure_result=infrastructure)
                    )

    def test_checks_must_succeed_before_any_acceptance(self):
        for checks in ("failure", "cancelled", "skipped", "pending", ""):
            with self.subTest(checks=checks):
                self.assertFalse(result(checks_result=checks))
                self.assertFalse(result(checks_result=checks, infrastructure_result="success"))

    def test_unknown_mode_and_malformed_gate_inputs_fail_closed(self):
        for mode in ("", "unknown", "FULL"):
            with self.subTest(mode=mode):
                self.assertFalse(result(checks_mode=mode))
        self.assertFalse(result(checks_mode="full", infrastructure_result=""))

    def test_exact_main_reuse_skips_checks_and_infrastructure(self):
        self.assertTrue(
            result(
                event_name="push",
                ref="refs/heads/main",
                reuse_result="success",
                reuse_output="true",
                checks_result="skipped",
                checks_mode="",
                infrastructure_result="skipped",
            )
        )

    def test_reuse_true_requires_exact_event_ref_and_skipped_jobs(self):
        exact = {
            "event_name": "push",
            "ref": "refs/heads/main",
            "reuse_result": "success",
            "reuse_output": "true",
            "checks_result": "skipped",
            "checks_mode": "",
            "infrastructure_result": "skipped",
        }
        for changes in (
            {"event_name": "pull_request"},
            {"event_name": "workflow_dispatch"},
            {"event_name": "workflow_call"},
            {"ref": "refs/heads/feature"},
            {"ref": "refs/tags/v1.0.0"},
            {"reuse_result": "failure"},
            {"reuse_result": "skipped"},
            {"reuse_result": "cancelled"},
            {"reuse_output": "false"},
            {"reuse_output": ""},
            {"reuse_output": "TRUE"},
            {"checks_result": "success"},
            {"checks_result": "failure"},
            {"checks_mode": "full"},
            {"infrastructure_result": "success"},
            {"infrastructure_result": "failure"},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(result(**{**exact, **changes}))

    def test_main_push_without_reuse_runs_and_requires_normal_ci(self):
        self.assertTrue(
            result(
                event_name="push",
                ref="refs/heads/main",
                reuse_result="success",
                reuse_output="false",
                checks_result="success",
                checks_mode="full",
                infrastructure_result="success",
            )
        )
        self.assertTrue(
            result(
                event_name="push",
                ref="refs/heads/main",
                reuse_result="success",
                reuse_output="false",
                checks_result="success",
                checks_mode="docs",
                infrastructure_result="skipped",
            )
        )
        for changes in (
            {"reuse_result": "failure"},
            {"reuse_result": "skipped"},
            {"reuse_output": ""},
            {"reuse_output": "maybe"},
            {"checks_result": "skipped"},
            {"checks_mode": "full", "infrastructure_result": "skipped"},
            {"checks_mode": "docs", "infrastructure_result": "success"},
        ):
            with self.subTest(changes=changes):
                base = {
                    "event_name": "push",
                    "ref": "refs/heads/main",
                    "reuse_result": "success",
                    "reuse_output": "false",
                    "checks_result": "success",
                    "checks_mode": "full",
                    "infrastructure_result": "success",
                }
                self.assertFalse(result(**{**base, **changes}))

    def test_other_events_require_skipped_preflight_without_output(self):
        for changes in (
            {"reuse_result": "success"},
            {"reuse_result": "failure"},
            {"reuse_result": "cancelled"},
            {"reuse_result": "skipped", "reuse_output": "false"},
            {"reuse_result": "skipped", "reuse_output": "true"},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(result(**changes))

    def test_main_returns_success_or_failure_from_environment(self):
        env = {
            "CI_EVENT_NAME": "pull_request",
            "CI_REF": "refs/pull/1/merge",
            "MAIN_CI_REUSE_RESULT": "skipped",
            "MAIN_CI_REUSE_OUTPUT": "",
            "CHECKS_RESULT": "success",
            "CHECKS_MODE": "full",
            "INFRASTRUCTURE_RESULT": "success",
        }
        output = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(output):
            self.assertEqual(main(), 0)
        self.assertIn("CI aggregate gate passed", output.getvalue())

        env["INFRASTRUCTURE_RESULT"] = "skipped"
        output = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(output):
            self.assertEqual(main(), 1)
        self.assertIn("Required CI aggregate gate rejected", output.getvalue())

        missing = {variable: "" for variable in FIELDS.values()}
        with patch.dict(os.environ, missing, clear=False), redirect_stdout(io.StringIO()):
            self.assertEqual(main(), 1)


if __name__ == "__main__":
    unittest.main()
