"""Fail-closed proof that a main merge commit is already covered by its PR CI."""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
WORKFLOW_PATH = ".github/workflows/ci.yml"
MERGE_PARENT_COUNT = 2


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _tree_sha(commit: dict[str, Any]) -> str | None:
    commit_data = commit.get("commit")
    tree = commit_data.get("tree") if isinstance(commit_data, dict) else None
    value = tree.get("sha") if isinstance(tree, dict) else None
    return value if _is_sha(value) else None


def _run_matches_pr(
    run: dict[str, Any], pr_number: int, base_sha: str, head_sha: str, workflow_id: int,
) -> bool:
    if not (
        run.get("event") == "pull_request"
        and run.get("workflow_id") == workflow_id
        and run.get("path") == WORKFLOW_PATH
        and run.get("head_sha") == head_sha
    ):
        return False
    associations = run.get("pull_requests")
    if not isinstance(associations, list):
        return False
    return any(
        isinstance(item, dict)
        and item.get("number") == pr_number
        and isinstance(item.get("base"), dict)
        and item["base"].get("ref") == "main"
        and item["base"].get("sha") == base_sha
        and isinstance(item.get("head"), dict)
        and item["head"].get("sha") == head_sha
        for item in associations
    )


@dataclass(frozen=True)
class MainCIReuseEvidence:
    event: dict[str, Any]
    merged_commit: dict[str, Any]
    parent_commit: dict[str, Any]
    pull_requests: list[dict[str, Any]]
    workflow_runs: list[dict[str, Any]]
    workflow_id: int


def _parent_shas(evidence: MainCIReuseEvidence) -> tuple[str, str] | None:
    parents = evidence.merged_commit.get("parents")
    if not isinstance(parents, list) or len(parents) != MERGE_PARENT_COUNT:
        return None
    base = parents[0].get("sha") if isinstance(parents[0], dict) else None
    head = parents[1].get("sha") if isinstance(parents[1], dict) else None
    if not _is_sha(base) or not _is_sha(head):
        return None
    return base, head


def _trees_match(evidence: MainCIReuseEvidence) -> bool:
    merge_tree = evidence.merged_commit.get("tree_sha")
    head_tree = evidence.parent_commit.get("tree_sha")
    return _is_sha(merge_tree) and merge_tree == head_tree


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
        and _run_matches_pr(run, pr_number, base_sha, head_sha, evidence.workflow_id)
    ]
    if not matching:
        return False
    latest = max(matching, key=lambda run: (run["id"], run["run_attempt"]))
    return latest.get("status") == "completed" and latest.get("conclusion") == "success"


def can_reuse_main_push(evidence: MainCIReuseEvidence) -> bool:
    """Return true only for the identical, successful PR-tested tree and base."""
    parents = _parent_shas(evidence)
    if parents is None:
        return False
    base_sha, head_sha = parents
    commit_sha = evidence.event.get("after")
    if not (
        evidence.event.get("ref") == "refs/heads/main"
        and _is_sha(commit_sha)
        and evidence.merged_commit.get("sha") == commit_sha
        and _trees_match(evidence)
    ):
        return False
    pr_number = _matching_pr_number(evidence, head_sha)
    return pr_number is not None and _latest_pr_run_succeeded(
        evidence, pr_number, base_sha, head_sha,
    )


class GitHubAPI:
    def __init__(self, base_url: str, repository: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.repository = repository
        self.token = token

    def get(self, path: str) -> dict[str, Any] | list[Any]:
        request = urllib.request.Request(
            f"{self.base_url}/repos/{self.repository}/{path.lstrip('/')}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)


class ProofUnavailable(Exception):
    """A required GitHub API field is missing or not an exact candidate."""


def _collect_main_ci_evidence(event: dict[str, Any], api: GitHubAPI) -> MainCIReuseEvidence:
    after = event.get("after")
    if event.get("ref") != "refs/heads/main" or not _is_sha(after):
        raise ProofUnavailable
    commit = api.get(f"commits/{after}")
    if not isinstance(commit, dict):
        raise ProofUnavailable
    parents = commit.get("parents")
    if not isinstance(parents, list) or len(parents) != MERGE_PARENT_COUNT:
        raise ProofUnavailable
    base_sha = parents[0].get("sha") if isinstance(parents[0], dict) else None
    head_sha = parents[1].get("sha") if isinstance(parents[1], dict) else None
    if not _is_sha(base_sha) or not _is_sha(head_sha):
        raise ProofUnavailable

    parent = api.get(f"commits/{head_sha}")
    workflow = api.get("actions/workflows/ci.yml")
    associated_prs = api.get(f"commits/{after}/pulls?per_page=100")
    if not isinstance(parent, dict) or not isinstance(workflow, dict):
        raise ProofUnavailable
    if not isinstance(associated_prs, list) or type(workflow.get("id")) is not int:
        raise ProofUnavailable

    runs_response = api.get(
        "actions/workflows/ci.yml/runs?"
        + urllib.parse.urlencode({
            "head_sha": head_sha,
            "event": "pull_request",
            "per_page": 100,
        })
    )
    if not isinstance(runs_response, dict):
        raise ProofUnavailable
    runs = runs_response.get("workflow_runs")
    if not isinstance(runs, list):
        raise ProofUnavailable
    return MainCIReuseEvidence(
        event=event,
        merged_commit={
            "sha": after,
            "parents": parents,
            "tree_sha": _tree_sha(commit),
        },
        parent_commit={"tree_sha": _tree_sha(parent)},
        pull_requests=associated_prs,
        workflow_runs=runs,
        workflow_id=workflow["id"],
    )


def should_skip_main_ci(event: dict[str, Any], api: GitHubAPI) -> bool:
    """Query exact merge ancestry, PR state and passing CI; errors fail closed."""
    try:
        evidence = _collect_main_ci_evidence(event, api)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ProofUnavailable):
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


if __name__ == "__main__":
    main()
