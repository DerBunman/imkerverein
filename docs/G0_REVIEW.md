# G0 – Technical baseline review (2026-12-14)

Status: technical recommendation to approve EPIC-01 only; human G0 approval pending. No board, legal, payment or production approval. Reviewed baseline main after PRs #97, #98 and #99 (28e659757298213fced8953faa099e706bb369ad).

## Scope and result
Reviewed README, AGENTS, LASTENHEFT, PFLICHTENHEFT, ARCHITECTURE, DATA_MODEL, ROADMAP, PAYMENT_FLOW, MEMBERSHIP_FEES, SECURITY_CONCEPT, PRIVACY_CONCEPT, OPERATIONS, TEST_CONCEPT, ADRs 0001–0004 and ADR-hosting-pico, renovate.json, and the G0/foundation issues #1, #2, #16–#24. The foundation has no blocking architectural contradiction if scope below is observed. This is a document review, not an implementation, test run or complete independent review of every downstream issue.

- Retain Python 3.13, Django 5.2 LTS (supported combination; https://docs.djangoproject.com/en/5.2/releases/5.2/), PostgreSQL, server-rendered templates, Tailwind/HTMX, Caddy, Compose, uv and GitHub Actions/GHCR. Choose supported patched versions and verify compatibility, lockfiles and image digests during implementation. No extra service or hosting purchase. The pico budget and capacity are targets, not measurements.
- ADR 0001 (monolith) and the technical part of ADR 0003 (custom User from first migration, independent Member) support foundation. ADR 0002/0004 and hosting ADR are consistent conceptual decisions; financial/member-specific schema, legal rules and hosting purchase remain subject to later review.
- Security, privacy, authorization, money precision, payment idempotency, external volumes, no destructive resets and backup-first deployment are consistent across documents. Do not implement member-domain assumptions in the initial User migration.
- Renovate JSON syntax and documented presets/options reviewed (https://docs.renovatebot.com/upgrade-best-practices/ and https://docs.renovatebot.com/configuration-options/); no CLI validator or actual bot run performed. #23 must validate with renovate-config-validator and inspect real dashboard/update behavior; security alerts depend on platform capabilities and independent CI scanners remain mandatory. Review major update grouping/approval and actual schedule semantics.

## Findings and proposed clarifications
| ID | Finding | Resolution / gate |
|---|---|---|
| G0-01 | #20–#24 all reference G0, but do not express their sequential foundation dependencies explicitly. | #20 then #21 then #22 then #23 then #24; use a minimal healthcheck and custom User in #20, PostgreSQL integration and migration verification in #21, production-like persistence in #22. Do not introduce SQLite as production fallback. |
| G0-02 | First release has no preceding release to migrate from. | #21/#23: test clean PostgreSQL initialization, create synthetic state then exercise forward migration on a versioned test fixture; require previous released version upgrade tests as soon as one exists. Extend regression fixtures as domains land. |
| G0-03 | Conceptual finance model includes legacy MembershipFee and newer FeeAssessment/Receivable. | Before #92/financial schema, specify one authoritative assessment and receivable contract shared by orders and annual fees; no duplicate liabilities. Define money representation, unique source keys, allocation/refund constraints, reconciliation and transition table in relevant module ADRs. Not a blocker for #20. |
| G0-04 | Honorary status may be alternative or concurrent; passive fee, voting and eligibility rules not confirmed. | #36/#89/#92: resolve statutes before affected migrations, preserve history, unknown flags block affected actions; only local honorary exemption confirmed. No automatic external waiver. |
| G0-05 | Missing colony count wording uses German "null" ambiguously. | Database NULL/absent report is unknown, integer 0 is an explicit report, not equivalent. Follow DATA_MODEL and tests. |
| G0-06 | EPIC-07 includes registration while LASTENHEFT lists it as post-MVP optional; private feeds likewise optional. | L-05 core calendar/visibility/ICS is MVP. Confirm optional registration/private feeds scope before implementing those items. No scope expansion implied. |
| G0-07 | EPIC-12 and #73–#77 refer to all G1–G5 as prerequisites although G5 includes pilot/release approval. | No circular gate: prepare production-like local environment/runbooks, obtain required G1–G4 plus board procurement/pilot authorization before paid/live activity; complete authorized pilot, then G5 before general production go-live. No weakening of existing live-action approval. Confirm gate sequencing before EPIC-12. |
| G0-08 | Requirements tables contain blank separators that can break Markdown tables. | Formatting-only cleanup in a subsequent focused docs change. |
| G0-09 | ADR statuses are proposed, board choices and actual hosting/backup/payment terms not fully verified. | G0 approves only technical baseline for synthetic local foundation; do not mark board decisions/ADRs as unconditionally accepted. |

## Deferred decisions (not EPIC-01 blockers)
- Before identity implementation: choose verified authentication/MFA implementation and stable account identifier, case/uniqueness normalization, initial technical administrator bootstrap and privilege boundaries. Before first User migration in #20 settle identifier and manager behavior; no membership dependency.
- Before affected member migrations: statutes, honorary classification, membership/office rules, association fields/export formats and retention policy; source documents not independently verified in this review (#16/#18 remain open).
- Before annual assessment: confirm passive tariff, 2027 association rules, group eligibility, reporting deadlines, contribution approval and correction rules.
- Before order/payment flows: campaign/storno rules, payment provider/account/fee and accounting requirements; sandbox or mocks only.
- Before go-live: board approval, rights and privacy review, SMTP/backup destination, retention and key custody, contract and cost verification, load/restore/UAT, production authorization. No real data, real payments, deployment or server order.

## Foundation implementation sequence
1. #20: modular src/config and accounts, custom User from first migration, uv lock, reproducible quickstart, minimal health endpoint and unit test. Determine account identifier explicitly before creating migration. No real user or business records.
2. #21: PostgreSQL configuration, migrations and integration tests; synthetic state preservation and clean setup.
3. #22: OCI/Compose, separate dev/prod configuration, durable external production state and safe defaults.
4. #23: Actions/CI, dependency and secret scanning, SBOM, immutable artifacts, Renovate validation and quota guard.
5. #24: complete one-command local workflow, Mailpit, mock provider, safe fixture/update/reset commands; demonstrate clean clone.

## Acceptance recommendation
G0 technical approval can be granted by the project requester for #20–#24 after this review is accepted and merged. The remaining source/board checks in #16/#18/#19 must be tracked, not falsely marked completed. No runtime tests, dependency lock validation, full repository issue graph audit or actual provider/hosting verification were executed. Revisit module decisions before their migrations and enforce G1–G5 separately.
