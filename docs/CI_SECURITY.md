# CI and security policy

The CI workflow runs on every PR to main (including Renovate), pushes to main and manual dispatch. The foundation job uses ephemeral PostgreSQL; the security job runs Bandit, pip-audit against the fully locked Python environment, Gitleaks with redacted output and the strict Renovate validator. The Compose job checks builds, persistence, state guards and non-root Caddy. It builds static assets in the production image, runs a synthetic Gunicorn/PostgreSQL/Caddy smoke test with aggregate CPU caps of 1 vCPU and container memory caps of 704 MiB, and records container memory statistics and OOM state. This is not a full-host load test: operating system, Docker and production traffic overhead are not measured; EPIC-11 remains mandatory.

Trivy generates CycloneDX SBOMs and scans the application, PostgreSQL and Caddy runtime images; HIGH/CRITICAL findings or scanner errors fail CI. All severity levels remain visible in JSON vulnerability reports and can be evaluated during review; any exceptions require explicit review with justification, owner and expiry, not a blanket disable. No exceptions are introduced here. Reports are short-lived artifacts, not production data. Scanner and action references are immutable digests/SHAs resolved by CI. The Python security tool group is locked and excluded from production images.

Only a successful push to main can publish the exact tested application image to private GHCR using the commit SHA tag. The publish job has package-write permission; PR jobs have only read permission. No latest release tag, no production secrets, no deployment. The digest recorded by the publish job is the deployment identity. GHCR access and visibility must be checked before using it. The transferred image archive is retained for one day; scan reports for seven days. Monitor Actions minutes, artifacts and private package storage; never enable paid overages without approval. Before routine releases implement a reviewed cleanup policy retaining rollback images. No package or repo visibility changes.

Hosted Renovate remains the only dependency update bot. Validate its config and check actual dependency-dashboard/PR behavior separately; security alert delivery depends on GitHub dependency graph/alerts support. The strict validator cannot prove bot scheduling or permissions. No automerge or live deployments.

Commands for local source scans (after uv sync --locked --group security):
- uv run --locked --group security bandit -r src
- uv export --locked --all-groups --no-emit-project --format requirements-txt
- uv run --locked --group security pip-audit --requirement <exported-file> --no-deps --disable-pip

A failed scanner, failed database/test or missing report blocks publication. Report actual vulnerabilities and remediate before approving the PR; do not make a failing pipeline green by silently ignoring findings.
