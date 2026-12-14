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

## Authentication baseline (#26)
Django's built-in password authentication, Argon2id with Django defaults and legacy hash upgrade, database sessions, CSRF, POST logout and native single-use password-reset token (30 minutes). Reset invalidates old password-bound sessions; no auto-login after reset. Fixed-window PostgreSQL attempt counters for login/reset/confirm POSTs: global, source IP, and normalized identity where applicable; HMAC keys, bounded creation and lazy cleanup of expired rows. No raw email/IP in bucket keys, no external cache. Global caps can temporarily deny legitimate requests; monitor and tune before go-live. Only trust Caddy-sanitized single forwarded IP under the reviewed private topology; do not enable trust on a directly exposed service. Generic reset response, but synchronous SMTP can reveal existence through timing; production reset mail stays disabled until canonical HTTPS origin, authenticated SMTP/outbox and timing/abuse review (#06, G4). Gunicorn access format omits URL, query and referer; Django reset paths redacted. Actual proxy/error log review, CSP, HSTS, Argon2 memory/latency and rate-limit concurrency under pico load are release acceptance items. Authenticated account is not proof of membership or MFA. No privileged endpoints.

Use `Referrer-Policy: same-origin` for account forms, not `no-referrer`, so browser POST Origin/HTTPS Referer checks remain intact. Null and foreign origins are rejected even with a valid token. Cross-origin referrers remain omitted; no external resources in reset forms.

## MFA (#27)
TOTP and one-use recovery codes, encrypted seeds, database-serialized replay protection, password/recent-factor reauthentication for replacement, session epoch rotation on recovery/replacement/revocation. Use accounts.policy.allows_request for HTTP authorization; derive MFA from current session, not incoming context. See ADR-0011 for key custody, initial enrollment and recovery risks; complete audited delegation, membership adapters and endpoint tests before privileged functions.

## Invitations (#28)
Single-use 256-bit tokens, digest only, 48-hour validity, revocation on reissue, transactional locked redemption and uniqueness. GET never consumes, POST CSRF and rate limited. No account takeover, client-controlled role/email or automatic membership. Clean URL after initial bearer link, log redaction; accepted link proves mailbox possession only. No live issuer; synthetic guarded Mailpit command. Approved issuance, audit, member binding and real mail remain gated. See ADR-0012.

## Role administration (#85)
Explicit recovery/admin delegation, recent MFA and serialized writes, no self-assignment or indirect self-elevation via role edits, no transitive administrative delegation, fixed business-code envelope, protected last recovery authority and atomic audit. Local synthetic operation only; all endpoints and services fail closed outside the guarded dev profile. Role office hints and technical superuser confer no rights. Existing membership/object checks remain mandatory; production activation, account lifecycle guards and real member/target adapters remain gated. See ADR-0013.
