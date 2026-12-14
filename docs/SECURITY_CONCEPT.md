# Security concept
Threats: account takeover, IDOR, private document/feed leaks, privilege escalation, payment manipulation/replay, malicious uploads, CSV formula injection, secret exposure, data loss.

- Django CSRF, secure cookies, HTTPS, HSTS after validation, CSP, trusted hosts/proxies; Argon2id; rate limits and MFA for all privileged users; secure reset, invite and revocation.
- Deny by default; role AND object authorization at every view/API/export/file endpoint. Member only sees own private records. Editors public content, order managers campaigns/fulfillment, treasurer payments, board member administration. System admin technical tasks, not routine access to business records. Roles combined explicitly; audit role changes.
- Upload allowlist, size limits, randomized names, private media, no executable content; scan when feasible. Escape spreadsheet formulas on exports.
- PayPal signed webhooks, idempotency, exact amount and merchant verification, secret rotation, least-privilege provider account.
- Audit privilege, member changes, exports, financial corrections; redact secrets and personal payloads; restrict access and retention.
- Secret manager or protected runtime env; no committed .env; synthetic fixtures; dependency/container scans; document approved exceptions with expiry.
- Backup encryption, separate credentials, restore drills, patch cadence and incident response. Revoke compromised sessions and rotate keys; assess breach notification requirements with responsible club officers.

## Configurable roles and equipment
Fixed server-side permission catalog (e.g. members.read/export, equipment.inventory.manage, equipment.loan.issue/return, roles.manage/assign); editable role templates, multiple roles and direct grants. Permission assignment requires explicitly delegated scope; no self-elevation or last-admin removal; privileged actions require MFA, changes audited and effective immediately. Role names and club office assignments never imply privileges. Public projection only allowlisted opted-in fields; revoke and invalidate application caches; private media never leaked. Members see their own loans and anonymized availability only; equipment steward sees necessary borrower details with object-level permissions. Test cross-role and revoked access.

## Runtime vulnerability prioritization
Use contextual remote reachability rather than package count. Internet-facing Caddy/Django and SQL/data paths to PostgreSQL are in scope. Pure local privilege escalation is reported and patched through supported updates; do not treat existing local compromise as permission to expose host/backup credentials. Unknown or possible remote parser paths require review. Full scan reports and security tests remain mandatory; see CI_SECURITY.md and SECURITY_FINDINGS_REVIEW.md.

Use the same contextual runtime CVE gate for full infrastructure checks and release candidates; quick source-only CI is not release qualification (ADR-0008); explicitly assessed, expiring residual risks may pass it. No user-controlled SQL/XML, JWK/PKI configuration or public database access under the reviewed scope. Reassess relevant changes and verify production controls before go-live.

## Authorization implementation boundary (#25)
See ADR-0009. The read-only club policy has no technical superuser shortcut and denies missing verified membership/MFA/object context. Only trusted server-side adapters may construct context; no request fields, no native Django permission bypass. No actual privilege activation or exposed management routes until MFA, membership integration, audited delegation and endpoint negative tests are implemented. Collection permissions still require downstream row filtering.
