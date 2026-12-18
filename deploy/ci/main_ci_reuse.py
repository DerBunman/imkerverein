"""Fail-closed proof that a main merge commit is already covered by its PR CI."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
WORKFLOW_PATH = ".github/workflows/ci.yml"
MERGE_PARENT_COUNT = 2
ARTIFACT_PREFIX = "main-ci-proof-"
MAX_PROOF_BYTES = 16384


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _tree_sha(commit: dict[str, Any]) -> str | None:
    commit_data = commit.get("commit")
    tree = commit_data.get("tree") if isinstance(commit_data, dict) else None
    value = tree.get("sha") if isinstance(tree, dict) else None
    return value if _is_sha(value) else None


def _exact_parent_shas(commit: dict[str, Any]) -> tuple[str, str] | None:
    parents = commit.get("parents")
    if not isinstance(parents, list) or len(parents) != MERGE_PARENT_COUNT:
        return None
    shas = [parent.get("sha") if isinstance(parent, dict) else None for parent in parents]
    if not all(_is_sha(sha) for sha in shas):
        return None
    return shas[0], shas[1]


@dataclass(frozen=True)
class MainCIReuseEvidence:
    event: dict[str, Any]
    merged_commit: dict[str, Any]
    parent_commit: dict[str, Any]
    checkout_commit: dict[str, Any]
    pull_requests: list[dict[str, Any]]
    workflow_runs: list[dict[str, Any]]
    workflow_id: int
    proof: dict[str, Any]


def _parent_shas(evidence: MainCIReuseEvidence) -> tuple[str, str] | None:
    return _exact_parent_shas(evidence.merged_commit)


def _trees_match(evidence: MainCIReuseEvidence) -> bool:
    merge_tree = evidence.merged_commit.get("tree_sha")
    head_tree = evidence.parent_commit.get("tree_sha")
    return _is_sha(merge_tree) and merge_tree == head_tree


def _checkout_matches_pr(
    proof: dict[str, Any], commit: dict[str, Any], base_sha: str, head_sha: str,
    merge_tree_sha: str,
) -> bool:
    parents = proof.get("checkout_parents")
    api_parent_shas = _exact_parent_shas(commit)
    return (
        _is_sha(proof.get("checkout_sha"))
        and commit.get("sha") == proof.get("checkout_sha")
        and _is_sha(proof.get("checkout_tree_sha"))
        and parents == [base_sha, head_sha]
        and proof.get("checkout_tree_sha") == merge_tree_sha
        and _tree_sha(commit) == merge_tree_sha
        and api_parent_shas == (base_sha, head_sha)
    )


def _pr_matches_merge(
    pr: dict[str, Any], commit_sha: str, head_sha: str,
) -> bool:
    base = pr.get("base")
    head = pr.get("head")
    return bool(
        pr.get("merged_at")
        and pr.get("merge_commit_sha") == commit_sha
        and pr.get("state") == "closed"
        and isinstance(base, dict)
        and base.get("ref") == "main"
        and isinstance(head, dict)
        and head.get("sha") == head_sha
    )


def _matching_pr_number(evidence: MainCIReuseEvidence, head_sha: str) -> int | None:
    commit_sha = evidence.event.get("after")
    matching = [
        pr
        for pr in evidence.pull_requests
        if isinstance(pr, dict) and _pr_matches_merge(pr, commit_sha, head_sha)
    ]
    if len(matching) != 1:
        return None
    number = matching[0].get("number")
    return number if type(number) is int else None


def _latest_pr_run_succeeded(
    evidence: MainCIReuseEvidence, pr_number: int, base_sha: str, head_sha: str,
) -> bool:
    matching = [
        run
        for run in evidence.workflow_runs
        if isinstance(run, dict)
        and type(run.get("id")) is int
        and type(run.get("run_attempt")) is int
        and run.get("event") == "pull_request"
        and run.get("workflow_id") == evidence.workflow_id
        and run.get("path") == WORKFLOW_PATH
        and run.get("head_sha") == head_sha
    ]
    if not matching:
        return False
    latest = max(matching, key=lambda run: (run["id"], run["run_attempt"]))
    expected = {
        "pr_number": pr_number, "base_sha": base_sha, "head_sha": head_sha,
        "tree_sha": evidence.parent_commit.get("tree_sha"),
        "checkout_sha": evidence.proof.get("checkout_sha"),
        "checkout_tree_sha": evidence.proof.get("checkout_tree_sha"),
        "checkout_parents": evidence.proof.get("checkout_parents"),
        "run_id": latest["id"], "run_attempt": latest["run_attempt"],
        "workflow_id": evidence.workflow_id, "base_ref": "main",
    }
    return (
        latest.get("status") == "completed"
        and latest.get("conclusion") == "success"
        and evidence.proof == expected
        and all(type(evidence.proof.get(key)) is int for key in
                ("pr_number", "run_id", "run_attempt", "workflow_id"))
    )


def _candidate_runs(
    runs: list[dict[str, Any]], workflow_id: int, head_sha: str,
) -> list[dict[str, Any]]:
    return [
        run for run in runs
        if isinstance(run, dict)
        and run.get("event") == "pull_request"
        and run.get("workflow_id") == workflow_id
        and run.get("path") == WORKFLOW_PATH
        and run.get("head_sha") == head_sha
    ]


def _select_latest_run(runs_response: Any, workflow_id: int, head_sha: str) -> dict[str, Any]:
    if not isinstance(runs_response, dict):
        raise ProofUnavailable
    runs = runs_response.get("workflow_runs")
    if (not isinstance(runs, list) or type(runs_response.get("total_count")) is not int
            or runs_response["total_count"] != len(runs)):
        raise ProofUnavailable
    candidates = _candidate_runs(runs, workflow_id, head_sha)
    if (not candidates or len(candidates) != len(runs)
            or any(type(run.get("id")) is not int or run["id"] <= 0
                   or type(run.get("run_attempt")) is not int or run["run_attempt"] <= 0
                   for run in candidates)
            or len({run["id"] for run in candidates}) != len(candidates)):
        raise ProofUnavailable
    latest = max(candidates, key=lambda run: (run["id"], run["run_attempt"]))
    if latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise ProofUnavailable
    return latest


def can_reuse_main_push(evidence: MainCIReuseEvidence) -> bool:
    """Return true only for the identical, successful PR-tested tree and base."""
    parents = _parent_shas(evidence)
    if parents is None:
        return False
    base_sha, head_sha = parents
    commit_sha = evidence.event.get("after")
    if not (
        evidence.event.get("ref") == "refs/heads/main"
        and evidence.event.get("before") == base_sha
        and _is_sha(commit_sha)
        and evidence.merged_commit.get("sha") == commit_sha
        and _trees_match(evidence)
    ):
        return False
    pr_number = _matching_pr_number(evidence, head_sha)
    return (
        pr_number is not None
        and _checkout_matches_pr(
            evidence.proof, evidence.checkout_commit, base_sha, head_sha,
            evidence.merged_commit.get("tree_sha"),
        )
        and _latest_pr_run_succeeded(evidence, pr_number, base_sha, head_sha)
    )


class GitHubAPI:
    def __init__(self, base_url: str, repository: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.repository = repository
        self.token = token

    def _request(self, path: str) -> bytes:
        request = urllib.request.Request(
            f"{self.base_url}/repos/{self.repository}/{path.lstrip('/')}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        opener = urllib.request.build_opener(_SafeRedirect())
        with opener.open(request, timeout=10) as response:
            data = response.read(MAX_PROOF_BYTES * 128 + 1)
            if len(data) > MAX_PROOF_BYTES * 128:
                raise ProofUnavailable
            return data

    def get(self, path: str) -> dict[str, Any] | list[Any]:
        return json.loads(self._request(path))

    def artifact_proof(self, run_id: int, attempt: int) -> dict[str, Any]:
        response = self.get(f"actions/runs/{run_id}/artifacts?per_page=100")
        if not isinstance(response, dict) or type(response.get("total_count")) is not int:
            raise ProofUnavailable
        artifacts = response.get("artifacts")
        if not isinstance(artifacts, list) or response["total_count"] != len(artifacts):
            raise ProofUnavailable
        matches = [a for a in artifacts if isinstance(a, dict)
                   and a.get("name") == f"{ARTIFACT_PREFIX}{attempt}"]
        if len(matches) != 1 or matches[0].get("expired") is not False:
            raise ProofUnavailable
        artifact_id = matches[0].get("id")
        if type(artifact_id) is not int or artifact_id <= 0:
            raise ProofUnavailable
        with zipfile.ZipFile(io.BytesIO(self._request(
            f"actions/artifacts/{artifact_id}/zip"
        ))) as archive:
            entries = archive.infolist()
            if (len(entries) != 1 or entries[0].filename != "proof.json"
                    or entries[0].file_size > MAX_PROOF_BYTES):
                raise ProofUnavailable
            proof = json.loads(archive.read(entries[0]), object_pairs_hook=_unique_json_object)
        if not isinstance(proof, dict):
            raise ProofUnavailable
        return proof


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> Any:
        req, newurl = args[0], args[5]
        redirected = super().redirect_request(*args, **kwargs)
        if redirected is not None:
            old = urllib.parse.urlsplit(req.full_url)
            new = urllib.parse.urlsplit(newurl)
            if new.scheme != "https":
                raise ProofUnavailable
            if (old.scheme, old.netloc) != (new.scheme, new.netloc):
                redirected.remove_header("Authorization")
        return redirected


class ProofUnavailable(Exception):
    """A required GitHub API field is missing or not an exact candidate."""


def _collect_main_ci_evidence(event: dict[str, Any], api: GitHubAPI) -> MainCIReuseEvidence:
    after = event.get("after")
    if event.get("ref") != "refs/heads/main" or not _is_sha(after):
        raise ProofUnavailable
    commit = api.get(f"commits/{after}")
    if not isinstance(commit, dict):
        raise ProofUnavailable
    parent_shas = _exact_parent_shas(commit)
    if parent_shas is None:
        raise ProofUnavailable
    base_sha, head_sha = parent_shas

    parent = api.get(f"commits/{head_sha}")
    workflow = api.get("actions/workflows/ci.yml")
    associated_prs = api.get(f"commits/{after}/pulls?per_page=100")
    if not isinstance(parent, dict) or not isinstance(workflow, dict):
        raise ProofUnavailable
    if not isinstance(associated_prs, list) or type(workflow.get("id")) is not int:
        raise ProofUnavailable
    matching_prs = [
        pr for pr in associated_prs
        if isinstance(pr, dict) and _pr_matches_merge(pr, after, head_sha)
    ]
    if (len(matching_prs) != 1
            or type(matching_prs[0].get("number")) is not int):
        raise ProofUnavailable
    pr_number = matching_prs[0]["number"]

    runs_response = api.get(
        "actions/workflows/ci.yml/runs?"
        + urllib.parse.urlencode({
            "head_sha": head_sha,
            "event": "pull_request",
            "per_page": 100,
        })
    )
    latest = _select_latest_run(runs_response, workflow["id"], head_sha)
    proof = api.artifact_proof(latest["id"], latest["run_attempt"])
    checkout_sha = proof.get("checkout_sha") if isinstance(proof, dict) else None
    if not _is_sha(checkout_sha):
        raise ProofUnavailable
    checkout_commit = api.get(f"commits/{checkout_sha}")
    if not isinstance(checkout_commit, dict):
        raise ProofUnavailable
    pr_now = api.get(f"pulls/{pr_number}")
    if (not isinstance(pr_now, dict) or type(pr_number) is not int
            or pr_now.get("state") != "closed" or not pr_now.get("merged")
            or pr_now.get("merge_commit_sha") != after):
        raise ProofUnavailable
    live_base, live_head = pr_now.get("base"), pr_now.get("head")
    if (not isinstance(live_base, dict) or live_base.get("ref") != "main"
            or live_base.get("sha") not in (base_sha, after)
            or not isinstance(live_head, dict) or live_head.get("sha") != head_sha):
        raise ProofUnavailable
    latest_response = api.get(
        "actions/workflows/ci.yml/runs?"
        + urllib.parse.urlencode({
            "head_sha": head_sha,
            "event": "pull_request",
            "per_page": 100,
        })
    )
    latest_after_fetch = _select_latest_run(latest_response, workflow["id"], head_sha)
    if (latest_after_fetch["id"], latest_after_fetch["run_attempt"]) != (
            latest["id"], latest["run_attempt"]):
        raise ProofUnavailable
    return MainCIReuseEvidence(
        event=event,
        merged_commit={
            "sha": after,
            "parents": [{"sha": base_sha}, {"sha": head_sha}],
            "tree_sha": _tree_sha(commit),
        },
        parent_commit={"tree_sha": _tree_sha(parent)},
        checkout_commit=checkout_commit,
        pull_requests=associated_prs,
        workflow_runs=latest_response["workflow_runs"],
        workflow_id=workflow["id"],
        proof=proof,
    )


def should_skip_main_ci(event: dict[str, Any], api: GitHubAPI) -> bool:
    """Query exact merge ancestry, PR state and passing CI; errors fail closed."""
    try:
        evidence = _collect_main_ci_evidence(event, api)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ProofUnavailable,
            zipfile.BadZipFile, RuntimeError, EOFError):
        return False
    return can_reuse_main_push(evidence)


def main() -> None:
    output = Path(os.environ["GITHUB_OUTPUT"])
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    except (OSError, ValueError, TypeError):
        event = {}
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    reusable = False
    if REPO.fullmatch(repository) and token:
        reusable = should_skip_main_ci(event, GitHubAPI(api_base, repository, token))
    with output.open("a", encoding="utf-8") as stream:
        stream.write(f"reuse={'true' if reusable else 'false'}\n")
    if reusable:
        print("::notice::Exact main merge tree already passed this workflow on its matching PR/base; skipping duplicate main checks.")
    else:
        print("::notice::No exact successful PR CI proof found; running normal main CI.")


def write_pr_proof() -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    pr = event["pull_request"]
    base, head = pr["base"], pr["head"]
    repository = os.environ["GITHUB_REPOSITORY"]
    if not REPO.fullmatch(repository) or base["ref"] != "main":
        raise ProofUnavailable
    api = GitHubAPI(os.environ["GITHUB_API_URL"], repository, os.environ["GITHUB_TOKEN"])
    head_sha, base_sha = head["sha"], base["sha"]
    if not _is_sha(head_sha) or not _is_sha(base_sha):
        raise ProofUnavailable
    commit = api.get(f"commits/{head_sha}")
    workflow = api.get("actions/workflows/ci.yml")
    tree = _tree_sha(commit) if isinstance(commit, dict) else None
    workflow_id = workflow.get("id") if isinstance(workflow, dict) else None
    number = pr["number"]
    run_id, attempt = int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"])
    if (not tree or type(workflow_id) is not int or type(number) is not int
            or min(workflow_id, number, run_id, attempt) <= 0):
        raise ProofUnavailable
    checkout_sha = os.environ.get("GITHUB_SHA", "")
    try:
        checked_out_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
        checkout_tree_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD^{tree}"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
        checkout_parents = subprocess.check_output(
            ["git", "show", "-s", "--format=%P", "HEAD"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip().split()
    except (OSError, subprocess.SubprocessError):
        raise ProofUnavailable from None
    if (not _is_sha(checkout_sha) or checked_out_sha != checkout_sha
            or not _is_sha(checkout_tree_sha)
            or checkout_parents != [base_sha, head_sha]):
        raise ProofUnavailable
    proof = {"pr_number": number, "base_ref": "main", "base_sha": base_sha,
             "head_sha": head_sha, "tree_sha": tree,
             "checkout_sha": checkout_sha, "checkout_tree_sha": checkout_tree_sha,
             "checkout_parents": checkout_parents, "run_id": run_id,
             "run_attempt": attempt, "workflow_id": workflow_id}
    Path(os.environ["RUNNER_TEMP"], "proof.json").write_text(json.dumps(proof), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] == ["write-pr-proof"]:
        write_pr_proof()
    else:
        main()
