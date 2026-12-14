# Security concept
Threats: account takeover, IDOR, private document/feed leaks, privilege escalation, payment manipulation/replay, malicious uploads, CSV formula injection, secret exposure, data loss.

- Django CSRF, secure cookies, HTTPS, HSTS after validation, CSP, trusted hosts/proxies; Argon2id; rate limits and MFA for all privileged users; secure reset, invite and revocation.
- Deny by default; role AND object authorization at every view/API/export/file endpoint. Member only sees own private records. Editors public content, order managers campaigns/fulfillment, treasurer payments, board member administration. System admin technical tasks, not routine access to business records. Roles combined explicitly; audit role changes.
- Upload allowlist, size limits, randomized names, private media, no executable content; scan when feasible. Escape spreadsheet formulas on exports.
- PayPal signed webhooks, idempotency, exact amount and merchant verification, secret rotation, least-privilege provider account.
- Audit privilege, member changes, exports, financial corrections; redact secrets and personal payloads; restrict access and retention.
- Secret manager or protected runtime env; no committed .env; synthetic fixtures; dependency/container scans; document approved exceptions with expiry.
- Backup encryption, separate credentials, restore drills, patch cadence and incident response. Revoke compromised sessions and rotate keys; assess breach notification requirements with responsible club officers.
