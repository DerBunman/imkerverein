# Agent development instructions

## Source of truth
Read README.md, docs/LASTENHEFT.md, docs/PFLICHTENHEFT.md, docs/ROADMAP.md, docs/ARCHITECTURE.md, docs/DATA_MODEL.md, relevant ADRs and the assigned issue. Source ownership: LASTENHEFT (what), PFLICHTENHEFT (how), BUSINESS_RULES (confirmed/open domain rules), PERMISSION_MODEL (authorization/MFA), UI_GUIDELINES (UI), MODULE_CONTRACTS (interfaces), RELEASE_GATES (approvals), ROADMAP/roadmap.json (order and scope), Issues (progress and acceptance). ADRs preserve decisions; explicit later approved amendments prevail. Escalate contradictions; do not silently change approved requirements. Run python3 docs/tools/validate_roadmap.py --self-test after graph changes.

## Workflow
- Work on exactly one issue per branch (feature/<issue>-<slug>); open a focused PR linked to the issue. Never push to main after initial documentation bootstrap.
- Verify dependencies are merged and acceptance criteria are clear. Keep unrelated work out of scope.
- First inspect the repository, write a short implementation plan, implement, test, review the diff and report residual risks.
- Use German UI and business-facing docs; English code, identifiers and commit messages (Conventional Commits).
- Update docs and migration notes with changes. Record architectural decisions in ADRs.
- Never claim tests were run if they were not. No self-approval of payment/auth/security changes.
- Agents may parallelize separate modules only after shared interfaces and migration ownership are agreed; do not edit the same migrations simultaneously.
- Do not copy unlicensed website images or import personal information. Use synthetic fixtures only.

## Security and quality
- Deny by default; server-side role and object authorization, including exports, media, APIs and feeds.
- No secrets, production data, credentials or full payment payloads in logs, source control, fixtures or agent prompts.
- Use framework security features; never disable CSRF, TLS, webhook verification, tests or scanners to make CI pass.
- Use integer minor units or exact Decimal for money, positive quantities, transaction boundaries, unique provider IDs, immutable order price snapshots and idempotent payment processing.
- Never trust browser-submitted price, payment success or role. Verify PayPal webhook signatures and authoritative capture details.
- Unit, integration and negative authorization tests per feature; E2E for core flows; PostgreSQL for integration.
- Dependency pins/lockfile, minimal containers, SBOM, documented security exceptions with owner and expiry. Contextual CVE gate: block remote-relevant HIGH/CRITICAL or unresolved attack paths; report local privilege-only findings and maintain supported updates. Reassess untrusted-input/SQL/parser paths on feature changes; never suppress full reports.
- Ensure accessible mobile UI, semantic HTML, keyboard access and error messages in German.

## Human approval gates
No autonomous production deployment before the explicitly approved automation gate, and no autonomous real payments, member imports, data deletion, public repository/license changes or destructive migrations. After that gate, only pre-authorized dependency/security release classes may deploy automatically under the documented fail-closed safeguards; code/feature, incompatible schema, major-version and destructive changes remain human-controlled. PayPal Sandbox only until explicit sign-off. Never change repo permissions without authorization. If credentials or decisions are missing, implement safe local/test alternatives and document the blocker.

## Club domain invariants
Membership type (ordinary/passive/honorary), status, office and account permissions are independent. Retain membership, honorary award and colony report revision history. Do not wait for B01–B09 to implement synthetic demos. #36/#89 must preserve both possible honorary-membership interpretations (exclusive type or effective-dated additional award); no exclusive schema assumption, no production activation until board decision. Use explicit draft/test policies, never infer fees or voting rights. Board decisions follow the integrated demonstration; revalidate affected migrations, policies and tests before release. See docs/BUSINESS_RULES.md. Configurable roles plus direct grants use a fixed permission catalog; no delegated self-escalation; explicit recovery business self-assignment is allowed per docs/PERMISSION_MODEL.md; no implicit rights from role names. All public member fields require explicit allowlist/opt-in and revocation enforcement. Equipment inventory and loan history are MVP; prevent overlapping reservations and concurrent active loans transactionally. Do not expose borrower identities to ordinary members.

## Annual fees invariants
Tariffs are administrable per year, never hardcoded in calculation logic. Seed drafts are idempotent and never auto-approved. Unset is not zero; missing colony count is not zero. Approved assessment lines snapshot tariff, membership/association group and colony revision; corrections are separate audited deltas. Member collection and association remittance separate. Honorary local club fee exemption is confirmed; never infer association waiver, no double district levy, no live collection without approval.

Membership types are configurable records, seeded with ORDINARY, PASSIVE and HONORARY. Do not hardcode type-based behavior; resolve effective-dated approved policy flags. Honorary local_fee_exempt=true; never infer external fee exemptions, voting rights, feature permissions or public visibility. Unknown flags are not true. No retroactive mutation of approved assessments.

## Low-cost hosting and local-first development
Production target is netcup VPS pico (1 vCPU, 1 GiB RAM, 30 GB SSD, Debian 13); VPS/domain target <= EUR 35/year gross. No paid cloud services, paid staging or production purchase before explicitly approved G5a; additional recurring costs require board approval. Preserve one-command local Compose bootstrap with synthetic data, Mailpit and mocked payments; optional sandbox only. Keep the modular monolith, PostgreSQL and Caddy; no Redis, Celery, Kubernetes, separate SPA or full monitoring stack without an explicit ADR and approval. Bound memory, connections, job batches, uploads and logs; build assets/images in CI/GHCR, not on VPS. Test and report actual memory/latency within target constraints; never claim measured capacity without testing. Preserve MFA, payment verification, backup and privacy requirements. Follow docs/OPERATIONS.md.

## Persistent state and dependency updates
- Use hosted Mend Renovate Community only for this repository; no Renovate runner on the VPS. Maintain validated config, weekly grouped routine updates, expedited security updates where supported, Dependency Dashboard, digest/SHA pins and lockfiles. Prefer upstream maintained stable/LTS releases, minimize local forks and retire temporary security patches once upstream fixes ship. Target policy: compatible security updates first, then approved routine patch/digest classes may automerge only after a separately validated fail-closed CI merge gate. Keep automerge disabled until the gate is proven; no unreviewed major, runtime line, database major, workflow/security-policy or schema-incompatible changes. Never bypass required CI. Autonomous production updates require a separate approval after pilot/restore/rollback qualification. See docs/adr/0007-low-maintenance-updates.md.
- Never reset or overwrite existing business data or administrator-maintained settings during deployment, startup, migrations or seed runs. Create missing defaults idempotently using stable keys; demo fixtures only in dev/test. Preserve history and audit, test upgrades on populated PostgreSQL and media. Treat production volumes as externally provisioned persistent resources; fail closed if missing on update. No destructive volume/reset commands in production tooling; no latest tags. Back up before release, abort on failed backup, serialize deployment, require migration/health checks and schema-compatible rollback or approved recovery. See docs/OPERATIONS.md and docs/TEST_CONCEPT.md.


- Use one common contextual CVE gate for development and release candidates. Exact, evidence-based and expiring non-reachability or conditional residual-risk decisions may pass both; record accepted_risk separately, never claim a CVE is fixed. Reassess when inputs, SQL/XML, database privileges/network, Caddy/ACME/PKI configuration or dependency evidence changes. No autonomous risk acceptance or production activation; owner review remains mandatory. Release requires release_ready=true and all CI checks.

## Temporary development CI cadence (ADR-0008, #140)
Use quick application CI on PRs and merged main; documentation-only changes retain secret and CI-policy tests. Infrastructure/dependency/settings/unknown changes automatically run full CI. Manually request full CI for relevant security/reachability, migration or integration changes even if the classifier selects fast. No ordinary CI publishes images. Release workflow is the only publisher and forces all tests, scans and exact artifact transfer. No reduction of vulnerability gate policy, human security reviews or production gates; #141 is a mandatory blocker before G4 and automerge stays disabled until #138/#141 qualify it. Do not trigger redundant release builds for every feature.

## Temporary Renovate development cadence (#152)
During development with automerge disabled, the temporary exception in ADR-0007 takes precedence over weekly routine update cadence: daily 00:00–04:00 Europe/Berlin, lock maintenance Monday in that window, no ordinary out-of-window updates, conflict-only automatic rebase, two concurrent routine PRs and one new routine PR per hour. Security alerts remain expedited where supported. Manually update stale candidates and require current-base CI before merging; reassess before automerge/G4 (#138/#141).
