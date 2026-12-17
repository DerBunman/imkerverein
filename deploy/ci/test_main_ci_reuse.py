"""The main-branch CI reuse gate must fail closed on every mismatch."""
import unittest

from main_ci_reuse import (
    WORKFLOW_PATH,
    MainCIReuseEvidence,
    can_reuse_main_push,
    should_skip_main_ci,
)

BASE = "a" * 40
HEAD = "b" * 40
MERGE = "c" * 40
TREE = "d" * 40
WORKFLOW_ID = 123
PR_NUMBER = 186


def fixtures():
    event = {"ref": "refs/heads/main", "before": BASE, "after": MERGE}
    merge = {
        "sha": MERGE,
        "parents": [{"sha": BASE}, {"sha": HEAD}],
        "tree_sha": TREE,
    }
    parent = {"tree_sha": TREE}
    pull_requests = [{
        "number": PR_NUMBER,
        "state": "closed",
        "merged_at": "2026-12-17T15:00:00Z",
        "merge_commit_sha": MERGE,
        "base": {"ref": "main", "sha": BASE},
        "head": {"sha": HEAD},
    }]
    runs = [{
        "id": 100,
        "run_attempt": 1,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "workflow_id": WORKFLOW_ID,
        "path": WORKFLOW_PATH,
        "head_sha": HEAD,
        "pull_requests": [{
            "number": PR_NUMBER,
            "base": {"ref": "main", "sha": BASE},
            "head": {"sha": HEAD},
        }],
    }]
    return event, merge, parent, pull_requests, runs


def reuse(event, merge, parent, pull_requests, runs):
    return can_reuse_main_push(MainCIReuseEvidence(
        event=event,
        merged_commit=merge,
        parent_commit=parent,
        pull_requests=pull_requests,
        workflow_runs=runs,
        workflow_id=WORKFLOW_ID,
    ))


class FakeGitHubAPI:
    def __init__(self):
        self.responses = {
            f"commits/{MERGE}": {
                "sha": MERGE,
                "parents": [{"sha": BASE}, {"sha": HEAD}],
                "commit": {"tree": {"sha": TREE}},
            },
            f"commits/{HEAD}": {"commit": {"tree": {"sha": TREE}}},
            "actions/workflows/ci.yml": {"id": WORKFLOW_ID},
            f"commits/{MERGE}/pulls?per_page=100": [fixtures()[3][0]],
        "actions/workflows/ci.yml/runs?head_sha=" + HEAD
            + "&event=pull_request&per_page=100": {
                "workflow_runs": fixtures()[4],
            },
        }

    def get(self, path):
        return self.responses[path]


class MainCIReuseTests(unittest.TestCase):
    def test_exact_merge_tree_and_successful_same_base_pr_can_be_reused(self):
        self.assertTrue(reuse(*fixtures()))

    def test_unrelated_pushes_and_non_merge_commits_always_run_ci(self):
        event, merge, parent, prs, runs = fixtures()
        event["ref"] = "refs/heads/feature"
        self.assertFalse(reuse(event, merge, parent, prs, runs))
        event["ref"] = "refs/heads/main"
        merge["parents"] = [{"sha": BASE}]
        self.assertFalse(reuse(event, merge, parent, prs, runs))

    def test_tree_difference_or_base_mismatch_never_reuses_pr_run(self):
        event, merge, parent, prs, runs = fixtures()
        parent["tree_sha"] = "e" * 40
        self.assertFalse(reuse(event, merge, parent, prs, runs))
        event, merge, parent, prs, runs = fixtures()
        prs[0]["base"]["ref"] = "release"
        self.assertFalse(reuse(event, merge, parent, prs, runs))
        event, merge, parent, prs, runs = fixtures()
        runs[0]["pull_requests"][0]["base"]["sha"] = "e" * 40
        self.assertFalse(reuse(event, merge, parent, prs, runs))

    def test_cancelled_failed_dispatch_stale_or_other_workflow_run_never_reuses(self):
        for field, value in (
            ("status", "in_progress"),
            ("conclusion", "cancelled"),
            ("event", "workflow_dispatch"),
            ("workflow_id", WORKFLOW_ID + 1),
            ("path", "other.yml"),
            ("head_sha", BASE),
        ):
            with self.subTest(field=field):
                event, merge, parent, prs, runs = fixtures()
                runs[0][field] = value
                self.assertFalse(reuse(event, merge, parent, prs, runs))

    def test_latest_failed_or_pending_attempt_invalidates_older_success(self):
        for status, conclusion in (("completed", "failure"), ("in_progress", None),
                                   ("completed", "cancelled"), ("completed", "skipped")):
            with self.subTest(status=status, conclusion=conclusion):
                event, merge, parent, prs, runs = fixtures()
                latest = dict(runs[0], id=101, status=status, conclusion=conclusion)
                runs.append(latest)
                self.assertFalse(reuse(event, merge, parent, prs, runs))

    def test_missing_or_ambiguous_pr_and_missing_run_association_fail_closed(self):
        event, merge, parent, prs, runs = fixtures()
        self.assertFalse(reuse(event, merge, parent, [], runs))
        event, merge, parent, prs, runs = fixtures()
        prs.append(dict(prs[0]))
        self.assertFalse(reuse(event, merge, parent, prs, runs))
        event, merge, parent, prs, runs = fixtures()
        runs[0]["pull_requests"] = []
        self.assertFalse(reuse(event, merge, parent, prs, runs))
        event, merge, parent, prs, runs = fixtures()
        runs[0]["id"] = "100"
        self.assertFalse(reuse(event, merge, parent, prs, runs))

    def test_api_proof_reuses_only_exact_candidate_and_fails_closed_on_api_errors(self):
        event, *_ = fixtures()
        api = FakeGitHubAPI()
        # GitHub may update the PR's live base SHA after merge; the successful
        # workflow run's event snapshot remains the proof of the original base.
        api.responses[f"commits/{MERGE}/pulls?per_page=100"][0]["base"]["sha"] = MERGE
        self.assertTrue(should_skip_main_ci(event, api))
        event["ref"] = "refs/heads/feature"
        self.assertFalse(should_skip_main_ci(event, api))
        event["ref"] = "refs/heads/main"

        class UnavailableAPI:
            def get(self, path):
                raise OSError("temporary API failure")

        self.assertFalse(should_skip_main_ci(event, UnavailableAPI()))


if __name__ == "__main__":
    unittest.main()
