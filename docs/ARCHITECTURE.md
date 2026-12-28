# Architecture
Proposed modular monolith, single club deployment.

Browser -> Caddy HTTPS -> Django/Gunicorn -> PostgreSQL and private media storage.
Scheduler/worker -> database-backed outbox/inbox -> SMTP / PayPal API.
PayPal -> signed webhook endpoint -> durable inbox -> reconciliation.
Encrypted offsite backups cover database and media.

## Stack
Python 3.13, Django 5.2 LTS (latest supported patch; verify support and compatibility when implementing), Django templates, Tailwind CSS, HTMX and optional Alpine.js, PostgreSQL, Django Admin plus task-oriented custom screens; evaluate Wagtail only if needed. django-allauth or established MFA-compatible alternative. uv lock, OCI container, Compose, Caddy. GitHub Actions, Ruff, pytest, Playwright, pip-audit, Bandit, Gitleaks, Trivy, CycloneDX, Renovate. Pin compatible versions and review current security advisories.

## Modules
accounts, members, website, events, orders, payments, documents, notifications, audit; equipment (MVP); optional directory extensions and community. Payments owns the shared ledger and receivable contracts; orders consume them and `payments` imports no `orders` modules. Payments and fees share some finance/projection helpers across submodules in both directions; changes must avoid new import cycles. No provider logic in templates. Notifications use outbox events after transactions commit. Shared policy services own authorization. Configurable roles map to fixed, server-implemented permission codes; effective permissions include eligible role grants and direct grants, constrained by object scope, membership policy, MFA and delegation rules. A shared public-profile projection enforces member opt-in and field allowlists across all public channels. Public content cannot reference private storage URLs.

## Repository layout
src/config and per-module Django apps; templates/static; tests/{integration,security,e2e}; deploy/{caddy,backup,production}; docs/adr. No Kubernetes/microservices required.

Annual fees module owns year-specific schedules, member assessment and remittance liability. It uses membership and colony revision snapshots, and publishes receivables via shared finance contract; payments remain provider-independent. Do not equate collected member funds with remitted association funds.

## Low-cost deployment profile
Target netcup VPS pico in Germany (1 vCPU, 1 GiB RAM, 30 GB SSD), Debian 13 minimal; portable Compose deployment. Keep existing Django/Tailwind/HTMX/PostgreSQL stack; no Kubernetes, separate SPA, Redis or Celery by default. Run DB-backed inbox/outbox in a lightweight Compose worker using the same application image and bounded, locked jobs; no host timer. Caddy, Gunicorn (start with one worker, tune up to two), PostgreSQL with conservative connection/memory settings. Build static assets and OCI images in CI, not on the VPS; publish versioned artifacts to GHCR. Local Compose uses same application and PostgreSQL, source mounts/hot reload, Mailpit, mocked payment provider and synthetic data; sandbox opt-in. Production profile excludes dev-only services. See OPERATIONS.md and adr/ADR-hosting-pico.md.

## Durable state and release boundary
PostgreSQL runs as a Compose container with data in an explicitly provisioned, stable external production volume at the correct PGDATA mount for the pinned major version. Public/private media and Caddy state use separate external persistent volumes; local development has separate volumes. Production containers and static assets are replaceable; mutable data and runtime secrets are not built into images or Git. Missing volumes during routine deployment are an error, not a bootstrap trigger. Encrypted offsite backup and tested restore protect against host loss; volumes alone are not backups.
Hosted Mend Renovate Community (Interactive, this repository only) proposes dependency updates; GitHub Actions validates/builds versioned AMD64 and ARM64 images on native runners, GHCR stores the validated multi-architecture manifests, and a human initially approves production deployment. After a separate approved automation gate, pre-authorized compatible dependency/security releases may deploy automatically through the same fail-closed release routine; other changes remain manual. Renovate does not run on the VPS. The public repository and AGPL-3.0-or-later software license do not change the primary product scope for Imkerverein Brohltal; see `docs/agents/PROJECT_ALIGNMENT.md` and `ASSET-LICENSES.md`. See OPERATIONS.md for release and database-major-upgrade policy.

## Maintainability and supported versions
Prefer Django LTS, Debian stable/LTS and supported stable Python/PostgreSQL/Caddy/Gunicorn lines; retain explicit version/digest pins and plan upgrades ahead of EOL. Prefer official upstream images and minimal package updates over long-lived custom forks or patches. ADR-0007 specifies staged automated maintenance and deployment qualification.

## Binding integration contracts
See MODULE_CONTRACTS.md and PERMISSION_MODEL.md: shared finance foundation #61 v0.3 before assessments/orders, durable scheduler/outbox #45/#47 v0.3, one independent portal shell #166, central authorized projections. No additional services.
