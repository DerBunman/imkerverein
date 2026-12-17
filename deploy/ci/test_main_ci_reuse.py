"""The main-branch CI reuse gate must fail closed on every mismatch."""
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from main_ci_reuse import (
    WORKFLOW_PATH,
    GitHubAPI,
    MainCIReuseEvidence,
    ProofUnavailable,
    can_reuse_main_push,
    should_skip_main_ci,
    write_pr_proof,
)

BASE = "a" * 40
HEAD = "b" * 40
MERGE = "c" * 40
TREE = "d" * 40
WORKFLOW_ID = 123
PR_NUMBER = 186
PROOF = {"pr_number": PR_NUMBER, "base_ref": "main", "base_sha": BASE,
         "head_sha": HEAD, "tree_sha": TREE, "run_id": 100,
         "run_attempt": 1, "workflow_id": WORKFLOW_ID}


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
        "pull_requests": [],
    }]
    return event, merge, parent, pull_requests, runs


def reuse(parts, proof=None):
    event, merge, parent, pull_requests, runs = parts
    return can_reuse_main_push(MainCIReuseEvidence(
        event=event,
        merged_commit=merge,
        parent_commit=parent,
        pull_requests=pull_requests,
        workflow_runs=runs,
        workflow_id=WORKFLOW_ID,
        proof=PROOF.copy() if proof is None else proof,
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
                "total_count": 1,
            },
        }

    def get(self, path):
        return self.responses[path]

    def artifact_proof(self, run_id, attempt):
        if (run_id, attempt) != (100, 1):
            raise ProofUnavailable
        return PROOF.copy()


class MainCIReuseTests(unittest.TestCase):
    def test_exact_merge_tree_and_successful_same_base_pr_can_be_reused(self):
        self.assertTrue(reuse(fixtures()))

    def test_unrelated_pushes_and_non_merge_commits_always_run_ci(self):
        event, merge, parent, prs, runs = fixtures()
        event["ref"] = "refs/heads/feature"
        self.assertFalse(reuse((event, merge, parent, prs, runs)))
        event["ref"] = "refs/heads/main"
        merge["parents"] = [{"sha": BASE}]
        self.assertFalse(reuse((event, merge, parent, prs, runs)))

    def test_tree_difference_or_base_mismatch_never_reuses_pr_run(self):
        event, merge, parent, prs, runs = fixtures()
        parent["tree_sha"] = "e" * 40
        self.assertFalse(reuse((event, merge, parent, prs, runs)))
        event, merge, parent, prs, runs = fixtures()
        prs[0]["base"]["ref"] = "release"
        self.assertFalse(reuse((event, merge, parent, prs, runs)))
        event, merge, parent, prs, runs = fixtures()
        proof = dict(PROOF, base_sha="e" * 40)
        self.assertFalse(reuse((event, merge, parent, prs, runs), proof))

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
                self.assertFalse(reuse((event, merge, parent, prs, runs)))

    def test_latest_failed_or_pending_attempt_invalidates_older_success(self):
        for status, conclusion in (("completed", "failure"), ("in_progress", None),
                                   ("completed", "cancelled"), ("completed", "skipped")):
            with self.subTest(status=status, conclusion=conclusion):
                event, merge, parent, prs, runs = fixtures()
                latest = dict(runs[0], id=101, status=status, conclusion=conclusion)
                runs.append(latest)
                self.assertFalse(reuse((event, merge, parent, prs, runs)))

    def test_missing_or_ambiguous_pr_and_invalid_run_fail_closed(self):
        event, merge, parent, prs, runs = fixtures()
        self.assertFalse(reuse((event, merge, parent, [], runs)))
        event, merge, parent, prs, runs = fixtures()
        prs.append(dict(prs[0]))
        self.assertFalse(reuse((event, merge, parent, prs, runs)))
        event, merge, parent, prs, runs = fixtures()
        runs[0]["pull_requests"] = []
        self.assertTrue(reuse((event, merge, parent, prs, runs)))
        event, merge, parent, prs, runs = fixtures()
        runs[0]["id"] = "100"
        self.assertFalse(reuse((event, merge, parent, prs, runs)))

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

    def test_invalid_proof_fields_fail_closed(self):
        for key in PROOF:
            with self.subTest(key=key):
                proof = PROOF.copy()
                proof[key] = None
                self.assertFalse(reuse(fixtures(), proof))
        self.assertFalse(reuse(fixtures(), dict(PROOF, unexpected=True)))
        self.assertFalse(reuse(fixtures(), dict(PROOF, run_attempt=True)))

    def test_api_missing_proof_and_truncated_run_list_fail_closed(self):
        event, *_ = fixtures()
        api = FakeGitHubAPI()
        api.artifact_proof = lambda *args: (_ for _ in ()).throw(ProofUnavailable())
        self.assertFalse(should_skip_main_ci(event, api))
        api = FakeGitHubAPI()
        key = "actions/workflows/ci.yml/runs?head_sha=" + HEAD + "&event=pull_request&per_page=100"
        api.responses[key]["total_count"] = 2
        self.assertFalse(should_skip_main_ci(event, api))

    def test_artifact_download_is_bounded_and_unambiguous(self):
        api = GitHubAPI("https://api.github.com", "owner/repo", "test")
        artifact = {"name": "main-ci-proof-1", "id": 9, "expired": False}
        response = {"total_count": 1, "artifacts": [artifact]}
        api.get = lambda path: response
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("proof.json", json.dumps(PROOF))
        api._request = lambda path: buffer.getvalue()
        self.assertEqual(api.artifact_proof(100, 1), PROOF)
        for invalid in (
            {"total_count": 0, "artifacts": []},
            {"total_count": 2, "artifacts": [artifact, artifact]},
            {"total_count": 2, "artifacts": [artifact]},
            {"total_count": 1, "artifacts": [dict(artifact, expired=True)]},
        ):
            api.get = lambda path, value=invalid: value
            with self.assertRaises(ProofUnavailable):
                api.artifact_proof(100, 1)
        api.get = lambda path: response
        for name, content in (("../proof.json", "{}"), ("proof.json", "x" * 16385)):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(name, content)
            api._request = lambda path, value=buffer: value.getvalue()
            with self.assertRaises(ProofUnavailable):
                api.artifact_proof(100, 1)

    def test_proof_uses_event_head_not_synthetic_merge_sha(self):
        event = {"pull_request": {"number": PR_NUMBER, "base": {"ref": "main", "sha": BASE},
                                  "head": {"sha": HEAD}}}
        with tempfile.TemporaryDirectory() as directory:
            event_path = Path(directory, "event.json")
            event_path.write_text(json.dumps(event), encoding="utf-8")
            env = {"GITHUB_EVENT_PATH": str(event_path), "GITHUB_REPOSITORY": "owner/repo",
                   "GITHUB_API_URL": "https://api.github.com", "GITHUB_TOKEN": "test",
                   "GITHUB_RUN_ID": "100", "GITHUB_RUN_ATTEMPT": "1",
                   "RUNNER_TEMP": directory, "GITHUB_SHA": MERGE}
            with patch.dict(os.environ, env), patch("main_ci_reuse.GitHubAPI.get") as get:
                get.side_effect = lambda path: (
                    {"commit": {"tree": {"sha": TREE}}} if path == f"commits/{HEAD}"
                    else {"id": WORKFLOW_ID} if path == "actions/workflows/ci.yml"
                    else self.fail(f"unexpected API path: {path}")
                )
                write_pr_proof()
            self.assertEqual(json.loads(Path(directory, "proof.json").read_text()), PROOF)

    def test_duplicate_json_keys_are_rejected(self):
        api = GitHubAPI("https://api.github.com", "owner/repo", "test")
        api.get = lambda path: {"total_count": 1, "artifacts": [
            {"name": "main-ci-proof-1", "id": 9, "expired": False}]}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("proof.json", '{"run_id": 100, "run_id": 101}')
        api._request = lambda path: buffer.getvalue()
        with self.assertRaises(ValueError):
            api.artifact_proof(100, 1)


if __name__ == "__main__":
    unittest.main()
