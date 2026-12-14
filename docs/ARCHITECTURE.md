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
