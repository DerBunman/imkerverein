# Agent development instructions

## Source of truth

Read the required sources for the task type before starting (see [docs/agents/README.md](docs/agents/README.md)). Source ownership: LASTENHEFT (what), PFLICHTENHEFT (how), BUSINESS_RULES (confirmed/open domain rules), PERMISSION_MODEL (authorization/MFA), UI_GUIDELINES (UI), MODULE_CONTRACTS (interfaces), RELEASE_GATES (approvals), ROADMAP/roadmap.json (order and scope), Issues (progress and acceptance). ADRs preserve decisions; explicit later approved amendments prevail. Escalate contradictions; do not silently change approved requirements. Run python3 docs/tools/validate_roadmap.py --self-test after graph changes.

## Workflow

- Work on one issue per branch (feature/<issue>-<slug>), except explicitly owner-approved integration batches with tracked scope. Run the required local checks first; create the focused PR only after local acceptance and the owner's request/authorization. Creating the PR starts its normal CI: do not dispatch or rerun a duplicate pre-PR CI. Never push to main after initial documentation bootstrap.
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
- Mandatory for all portal modules: read and reuse `docs/UI_GUIDELINES.md` and the existing shared components before implementing any new screen. Do not copy module-specific shells/status styles. Provide the shared contextual edit link on directly editable published content, including future modules, using the actual object-level edit policy and MFA; never authorize edits via the link. Reuse the shared ImageSelect/thumbnail picker for every current and future image selection; no plain text-only image dropdowns except the native no-JS fallback. Keep publication status and actions together in the top status card next to the saved draft; use consistent semantic colors, icons and text. Preserve module-specific approval and authorization rules; immediate-save identity settings are not a staged publication workflow.

## Human approval gates

No autonomous production deployment before the explicitly approved automation gate, and no autonomous real payments, member imports, data deletion, public repository/license changes or destructive migrations. After that gate, only pre-authorized dependency/security release classes may deploy automatically under the documented fail-closed safeguards; code/feature, incompatible schema, major-version and destructive changes remain human-controlled. PayPal Sandbox only until explicit sign-off. Never change repo permissions without authorization. If credentials or decisions are missing, implement safe local/test alternatives and document the blocker.

## Agent rule files

Modellwahl und Delegation einschließlich lokaler Agenten und unabhängiger Reviews folgen verbindlich `docs/agents/MODELS_AND_PROVIDERS.md`; spätere Owner-Entscheidungen stehen in `docs/agents/DECISIONS.md`.

| Datei | Wann laden |
|---|---|
| [docs/agents/README.md](docs/agents/README.md) | Ladetabelle und Pflichtlektüre nach Aufgabentyp |
| [docs/agents/DOMAIN_RULES.md](docs/agents/DOMAIN_RULES.md) | Fachdomäne (Mitglieder, Beiträge, Finanzen) |
| [docs/agents/UI_ACCEPTANCE.md](docs/agents/UI_ACCEPTANCE.md) | UI-Änderungen und UI-Abnahme |
| [docs/agents/CI_AND_TESTS.md](docs/agents/CI_AND_TESTS.md) | CI, Tests, Security, Abhängigkeiten, Release |
| [docs/agents/PERFORMANCE_AND_CODE.md](docs/agents/PERFORMANCE_AND_CODE.md) | Code, Performance, Abnahme, Aufgaben-Sichtbarkeit |
| [docs/agents/OPERATIONS_AND_HOSTING.md](docs/agents/OPERATIONS_AND_HOSTING.md) | Hosting, Deployment, Migrationen, Updates |
| [docs/agents/MODELS_AND_PROVIDERS.md](docs/agents/MODELS_AND_PROVIDERS.md) | Delegation, Modellwahl, Werkzeuge |
| [docs/agents/DECISIONS.md](docs/agents/DECISIONS.md) | Owner-Entscheidungen und offene Punkte |
