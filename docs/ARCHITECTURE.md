# Architecture
Proposed modular monolith, single club deployment.

Browser -> Caddy HTTPS -> Django/Gunicorn -> PostgreSQL and private media storage.
Scheduler/worker -> database-backed outbox/inbox -> SMTP / PayPal API.
PayPal -> signed webhook endpoint -> durable inbox -> reconciliation.
Encrypted offsite backups cover database and media.

## Stack
Python 3.13, Django 5.2 LTS (latest supported patch; verify support and compatibility when implementing), Django templates, Tailwind CSS, HTMX and optional Alpine.js, PostgreSQL, Django Admin plus task-oriented custom screens; evaluate Wagtail only if needed. django-allauth or established MFA-compatible alternative. uv lock, OCI container, Compose, Caddy. GitHub Actions, Ruff, pytest, Playwright, pip-audit, Bandit, Gitleaks, Trivy, CycloneDX, Renovate. Pin compatible versions and review current security advisories.

## Modules
accounts, members, website, events, orders, payments, documents, notifications, audit; equipment (MVP); optional directory extensions and community. Payments depend on order/receivable contracts, never vice versa; no provider logic in templates. Notifications use outbox events after transactions commit. Shared policy services own authorization. Configurable roles map to fixed, server-implemented permission codes; effective permissions include eligible role grants and direct grants, constrained by object scope, membership policy, MFA and delegation rules. A shared public-profile projection enforces member opt-in and field allowlists across all public channels. Public content cannot reference private storage URLs.

## Repository layout
src/config and per-module Django apps; templates/static; tests/{integration,security,e2e}; deploy/{caddy,backup,production}; docs/adr. No Kubernetes/microservices required.

Annual fees module owns year-specific schedules, member assessment and remittance liability. It uses membership and colony revision snapshots, and publishes receivables via shared finance contract; payments remain provider-independent. Do not equate collected member funds with remitted association funds.

## Low-cost deployment profile
Target netcup VPS pico in Germany (1 vCPU, 1 GiB RAM, 30 GB SSD), Debian 13 minimal; portable Compose deployment. Keep existing Django/Tailwind/HTMX/PostgreSQL stack; no Kubernetes, separate SPA, Redis or Celery by default. Run DB-backed inbox/outbox using a lightweight timer and bounded, locked jobs. Caddy, Gunicorn (start with one worker, tune up to two), PostgreSQL with conservative connection/memory settings. Build static assets and OCI images in CI, not on the VPS; publish versioned artifacts to GHCR. Local Compose uses same application and PostgreSQL, source mounts/hot reload, Mailpit, mocked payment provider and synthetic data; sandbox opt-in. Production profile excludes dev-only services. See OPERATIONS.md and adr/ADR-hosting-pico.md.
