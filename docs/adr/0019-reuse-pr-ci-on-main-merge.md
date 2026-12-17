# ADR-0019: Reuse successful PR CI for an identical main merge

Status: approved direction by project owner on 2026-12-17; local implementation checks passed on `feature/ci-main-dedupe`; the GitHub workflow proof and actual savings measurement remain pending the next authorized PR and eligible merge.

## Context

ADR-0008 runs the full applicable development checks on PRs and main pushes. For a normal merge, this duplicates the same suite when the successful PR workflow tested the exact source tree against the exact first-parent base and the resulting main merge introduces no tree changes. The owner also clarified that agents must complete local checks before opening the PR; the PR's normal workflow is the one GitHub CI run. A separate manual pre-PR run is redundant unless explicitly requested or exceptional need is documented.

## Decision

Keep the required PR workflow and all of its checks. On a main `push`, an inexpensive read-only preflight may suppress the duplicate checks job only if it proves all conditions below:

1. The pushed commit is exactly a two-parent merge commit, and GitHub associates exactly one merged PR to `main` whose merge SHA is that commit and whose head SHA is the second parent.
2. The PR workflow uploads an identity proof from its pull request event snapshot, recording `main` and the exact base/head SHAs, plus the head commit tree retrieved from the GitHub API. `github.sha` is the synthetic PR merge ref, not the PR head, and must not be used as the head SHA. The live PR base SHA is not trusted after merge because GitHub may advance it.
3. The pushed merge commit's Git tree SHA is exactly the PR head commit's tree SHA; no conflict resolution or post-PR merge changes altered the tested content.
4. GitHub reports the latest run of this same CI workflow for `pull_request` and the exact head as completed successfully. Its run-scoped artifact uniquely proves the PR number, base, head, tree, workflow ID, run ID and current attempt. The whole workflow conclusion must be successful, including the applicable infrastructure job; uploading the proof itself is not evidence of success. A newer run for the same head is conservatively decisive even when its base or PR differs.

`deploy/ci/main_ci_reuse.py` implements the proof using GitHub API read access only. It downloads the single attempt-named artifact from the exact selected run, bounds and validates its ZIP and JSON, and does not rely on the run's `pull_requests` association, which GitHub may empty after merge. Artifact retention is seven days; deletion, expiry, an unavailable API, pagination beyond the bounded first 100 results, or a rerun without a new attempt-specific artifact all cause normal main CI. No claim is made that artifacts remain available for the full retention period. The proof relies on GitHub's run-scoped artifact integrity and normal review/trust of PR workflow changes, not a cryptographic signature against a malicious authorized workflow author. The preflight does not print tokens or fetched content. The checks job runs normally for all non-main-push events. For main pushes, missing fields, API/network errors, rate limits, permission errors, no/ambiguous PR association or artifact, malformed proof, non-merge/squash/rebase commits, stale/different base or head, different tree, and every missing/non-success/latest-pending/skipped/cancelled PR result return `reuse=false` and execute the existing main checks. It is not acceptable to infer success from a commit message, label, merge state, check name alone, cached result, or a stale run.

## Consequences

- For an exactly verified merge, the PR's successful `checks` and any full infrastructure workflow already validate the same tree; a duplicate main suite is avoided.
- When proof is unavailable or not exact, current main behavior and all checks remain unchanged (fail closed).
- This does not change `ci_scope.py`, the docs-only tests, application/security tests, image/build/CVE gates, infrastructure smoke, full release tests, or any human approval. A successful PR CI remains mandatory before normal merge. CI reuse is not release readiness or production approval.
- The pre-PR sequence is: run applicable local acceptance once on the final candidate; request/open the PR; let its normal workflow run. No manual dispatch/rerun before the PR just to duplicate it. Additional CI needs explicit owner request or a documented exceptional reason.

## Validation requirements

Unit tests must cover an exact eligible merge, direct/non-merge pushes, base/head/tree mismatches, wrong workflow/event, failed/pending/cancelled runs, missing PR/run association, duplicate PR associations and fail-closed API errors. Workflow checks continue to prove one full pytest invocation and existing fail-fast/security gates. Validate locally before requesting a PR; verify actual GitHub savings from completed run timings only after an eligible future merge. No extra scheduled CI or new CI dependency.
