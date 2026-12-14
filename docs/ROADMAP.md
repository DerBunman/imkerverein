# Roadmap
Issues are authoritative progress; this sequence defines dependencies and release gates.

| Epic | Deliverable | Depends on | Release |
|---|---|---|---|
| 00 | Specs, ADR, domain model, agent rules, board decisions | – | v0.1.0 |
| 01 | Repo foundation, Django, PostgreSQL, local Compose/Make, CI/GHCR and resource budget | 00 technical review | v0.1.0 |
| 02 | Identity, editable roles, granular direct grants, invites, MFA | 01 | v0.1.0 |
| 03 | Design, CMS, public website, migration | 01, 02 | v0.2.0 |
| 04 | Member data, configurable membership types (three seeded), flags and history, import, approval, exports | 02 | v0.3.0 |
| 05 | Portal, profile opt-in and field visibility, colony count revisions, documents | 04 | v0.3.0 |
| 06 | SMTP, outbox, templates, notifications | 01, 02 | v0.4.0 |
| 07 | Public/internal events, ICS, registration | 03, 05, 06 | v0.4.0 |
| 08 | Collective orders, campaigns, pricing, aggregation | 04, 05 | v0.5.0 |
| 09 | PayPal Sandbox, manual payments, reconciliation | 08, 06 | v0.6.0 |
| 10 | Supplier/receipt/pickup, finance exports | 08, 09 | v0.6.0 |
| 14 | Equipment inventory, loan management, equipment steward | 02, 04, 05; 06 for reminders | v0.4.0 |
| 15 | Annual fees, association contributions and insurance; catalog/assessment v0.3.0, collection/remittance v0.6.0 | 02, 04, 05; 09, 10 for financial completion | v0.3.0 / v0.6.0 |
| 11 | Integrated UAT, security, privacy, restore, pico resource/load test | 03–10, 14, 15 | v1.0.0 |
| 12 | Production readiness, low-cost pico hosting, pilot, deployment | 11, board sign-off | v1.0.0 |
| 13 | Directory extensions, swarm help, mentoring, PWA, galleries, public newsletter, XLSX import/portability | 12 | v1.1+ |
| 13 (continued) | Federation integration and reusable club instances | 12, interface and privacy approval | v1.2+ |

Parallel lanes after EPIC-02: website (03), members (04/05), communications (06). Orders after stable member model. Payment provider mock/sandbox design can start before orders merge but integration must wait. Each issue has acceptance criteria and explicit dependencies; no autonomous production changes. Native GitHub milestones/labels are desirable; release targets in issues remain authoritative until milestones exist.

## Scope-Erweiterung (#108)
- v0.2.0: #33 WYSIWYG für News und Seiten, Redaktion und Publikation getrennt, Versionen, sichere Medien; #31 pflegbare Vereinsidentität und Rechtstexte. Editor in v0.4.0 für Rundschreiben (#48) wiederverwenden. Keine Änderung der bestehenden Epic-Abhängigkeiten; #31/#33 gemeinsame Editor-Schnittstelle abstimmen.
- v1.1+: #109 Galerien, #110 öffentlicher Opt-in-Newsletter, #111 XLSX-Import und Datenportabilität. Vorhandene #79 Honigfinder und #82 Marktplatz nicht duplizieren.
- #112 Verbands-Schnittstellenklärung darf frühzeitig erfolgen; #114 Adapter erst ab v1.2+ nach bestätigter Schnittstelle, Datenschutz- und Betriebsfreigabe. Datei-/manueller Fallback bei fehlender API.
- v1.2+: #113 wiederverwendbare getrennte Vereinsinstanzen; keine Multi-Tenant-Architektur, kein öffentlicher Repository-/Lizenzwechsel ohne separate Freigabe. Bestehende MVP-Freigaben und Ressourcenbudget bleiben unverändert.

- #33/#31: v0.2.0 Linkdialog für interne/externe Links und CTA-Buttons mit stabilen Referenzen; fachliche Zieladapter zusammen mit den jeweiligen Modulen (v0.3 Mitglieder/Dokumente, v0.4 Termine/Geräte, v0.5 Bestellungen, v0.6 Beitragsübersicht, v1.1+ Honigfinder). Keine zusätzlichen Epic-Abhängigkeiten für das CMS-Grundgerüst.

## Human gates
G0 technical baseline reviewed; G1 public content/rights approved; G2 membership/exports and privacy approved; G3 real payment rules/account/finance reviewed; G4 restore, security and UAT approved; G5 pilot and release authorized.

Hosting gate: use local development and synthetic staging until go-live approval; verify VPS/domain <= EUR 35/year and separately approve external backup/SMTP/payment costs. Validate the 1 GiB target in EPIC-11 before purchasing or releasing production; no paid infrastructure needed for EPIC-01.


Dependency and persistence gates: EPIC-01 establishes hosted Renovate policy/config (#98), persistent Compose state and migration/seed regression tests. EPIC-11 proves populated-data upgrades, backup-failure abort, rollback/restore and state preservation; EPIC-12 delivers approved deployment/rollback runbooks and automation, stable external volumes, backup destination and monitoring. EPIC-01 specifies a fail-closed dependency automerge gate (security first); EPIC-11/12 qualify automated updates after synthetic upgrade/restore tests and a successful pilot. Explicit activation by the project owner is required; until then no automatic production release. See ADR-0007. No live deployment before G4/G5 and no new recurring cost without approval.
