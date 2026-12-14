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
| 16 | Board/member dashboards, statistics, annual workflows, search | 02, 04, 05; adapters with respective modules; 06 for reminders | v0.3–v1.0 |
| 17 | Bank statement import, reconciliation, auditor access | 09, 10, 15; G3 before real data | v0.6 / v1.1+ |
| 18 | Meetings, resolutions, tasks, archive and document templates | 12, 05, 06, 07 | v1.1+ |
| 19 | Volunteer shifts, training, surveys | 12, 07, 06 | v1.2+ |
| 20 | Knowledge/FAQ and consumables inventory | 12, 03, 14 | v1.2–v1.3+ |
| 21 | SEPA mandates, file export and returns | 12, 15, 17; separate approval | v1.3+ |

Parallel lanes after EPIC-02: website (03), members (04/05), communications (06). Orders after stable member model. Payment provider mock/sandbox design can start before orders merge but integration must wait. Each issue has acceptance criteria and explicit dependencies; no autonomous production changes. Native GitHub milestones/labels are desirable; release targets in issues remain authoritative until milestones exist.

## Parallele Designvorbereitung (#147)
- Nach EPIC-01 kann #147 unabhängig von EPIC-02 als isolierter Designstrang starten: drei responsive Entwürfe für öffentliche Startseite und Mitglieder-Dashboard mit synthetischen Inhalten, lokal ohne Runtime oder zusätzliche Infrastruktur.
- Reihenfolge: Designvarianten und Entscheidung (#147), Design-Tokens und Komponenten (#30), öffentliche Seiten (#31), News/Editor (#33), anschließend rollen- und modulbezogene Portalansichten (#41 und jeweilige Fachmodule). Die vorhandenen Abhängigkeiten und Releases bleiben unverändert; #30 setzt weiterhin #4 voraus.
- Bis zur Designfreigabe keine Änderung an produktiven Templates, Auth, Datenmodell oder Migrationen. UI-Kontrakte gemeinsam abstimmen, keine parallelen Änderungen derselben Dateien. Django/Tailwind/HTMX, WCAG 2.2 AA als Ziel, 360px, lokale Assets, Vereinsidentität konfigurierbar (#31), Bildrechte G1 und pico-Budget bleiben verbindlich.

- Designentscheidung #147: A Natur & Heimat als initialer Standard; B/C als dauerhaft umschaltbare Presets. #30 liefert gemeinsame Design-Tokens und Komponenten; #31 persistente, berechtigungsgeschützte Theme-Verwaltung mit individuellen Overrides, Vorschau, Publikation, Kontrastvalidierung und Versionshistorie. Bestandteil v0.2.0; keine Änderung der Epic-Abhängigkeiten, kein zusätzlicher Serverdienst.

## Scope-Erweiterung (#108)
- v0.2.0: #33 WYSIWYG für News und Seiten, Redaktion und Publikation getrennt, Versionen, sichere Medien; #31 pflegbare Vereinsidentität und Rechtstexte. Editor in v0.4.0 für Rundschreiben (#48) wiederverwenden. Keine Änderung der bestehenden Epic-Abhängigkeiten; #31/#33 gemeinsame Editor-Schnittstelle abstimmen.
- v1.1+: #109 Galerien, #110 öffentlicher Opt-in-Newsletter, #111 XLSX-Import und Datenportabilität. Vorhandene #79 Honigfinder und #82 Marktplatz nicht duplizieren.
- #112 Verbands-Schnittstellenklärung darf frühzeitig erfolgen; #114 Adapter erst ab v1.2+ nach bestätigter Schnittstelle, Datenschutz- und Betriebsfreigabe. Datei-/manueller Fallback bei fehlender API.
- v1.2+: #113 wiederverwendbare getrennte Vereinsinstanzen; keine Multi-Tenant-Architektur, kein öffentlicher Repository-/Lizenzwechsel ohne separate Freigabe. Bestehende MVP-Freigaben und Ressourcenbudget bleiben unverändert.

- #33/#31: v0.2.0 Linkdialog für interne/externe Links und CTA-Buttons mit stabilen Referenzen; fachliche Zieladapter zusammen mit den jeweiligen Modulen (v0.3 Mitglieder/Dokumente, v0.4 Termine/Geräte, v0.5 Bestellungen, v0.6 Beitragsübersicht, v1.1+ Honigfinder). Keine zusätzlichen Epic-Abhängigkeiten für das CMS-Grundgerüst.

## Vereinsorganisation (#116)
- EPIC-16 #117: #123 Vorstandsdashboard/Statistik, #124 Jahresablauf, #125 Suche/Benachrichtigungszentrale. #41 persönliches Dashboard, #39 Mitgliedschaftslebenszyklus und #49 Terminserien erweitern; Adapter mit dem jeweiligen Modul, keine zyklischen Abhängigkeiten.
- EPIC-17 #118: #126 Bankumsatzimport CSV/CAMT (v0.6), #127 Kassenprüfung (Lesezugriff v0.6, erweiterte Jahresübersichten v1.1+). Bestehendes Zahlungsledger wiederverwenden, keine Bank-API oder Vollbuchhaltung.
- EPIC-18 #119: #128 Sitzungen/Beschlüsse, #129 Aufgaben/Archiv, #130 Dokumentvorlagen/PDF/Serienbriefe (v1.1+).
- EPIC-19 #120: #131 Helferplanung/Fortbildungen, #132 unverbindliche Umfragen (v1.2+).
- EPIC-20 #121: #133 Wissen/FAQ/offizielle Warnhinweise (v1.2+), #134 Verbrauchsmaterial (v1.3+).
- EPIC-21 #122: #135 SEPA-Mandate/Dateiexport/Rücklastschriften (v1.3+, separate fachliche, rechtliche und Bankfreigabe).
- Vor G4/G5 MVP-Teile aus EPIC-16/17 in UAT aufnehmen; #71 Datenschutzprozesse und #77 Amts-/Betriebsübergabe/technische Zustandsübersicht konkretisiert. Spätere Ausbaustufen blockieren den Go-live nicht. Kein neuer Serverdienst; Druckansichten, zugängliche mobile UI, Datenerhalt und pico-Budget beachten.
- Versicherungsschadensmeldungen und digitale Stockkarten sind nicht im Scope. Bestehende Versicherungsbeiträge/Verbandsabgaben (EPIC-15) bleiben unverändert.

## Human gates
G0 technical baseline reviewed; G1 public content/rights approved; G2 membership/exports and privacy approved; G3 real payment rules/account/finance reviewed; G4 restore, security and UAT approved; G5 pilot and release authorized.

Hosting gate: use local development and synthetic staging until go-live approval; verify VPS/domain <= EUR 35/year and separately approve external backup/SMTP/payment costs. Validate the 1 GiB target in EPIC-11 before purchasing or releasing production; no paid infrastructure needed for EPIC-01.


Dependency and persistence gates: EPIC-01 establishes hosted Renovate policy/config (#98), persistent Compose state and migration/seed regression tests. EPIC-11 proves populated-data upgrades, backup-failure abort, rollback/restore and state preservation; EPIC-12 delivers approved deployment/rollback runbooks and automation, stable external volumes, backup destination and monitoring. EPIC-01 specifies a fail-closed dependency automerge gate (security first); EPIC-11/12 qualify automated updates after synthetic upgrade/restore tests and a successful pilot. Explicit activation by the project owner is required; until then no automatic production release. See ADR-0007. No live deployment before G4/G5 and no new recurring cost without approval.

## Temporary development CI budget (#140)
- Quick PR/main CI; full infrastructure checks on dependency, build, deployment, settings, CI or unknown changes. Separate complete Release workflow on explicit main dispatch or version tag from main history. No publishing on normal development merges.
- #141 is a mandatory EPIC-11 prerequisite to G4: qualify complete release-candidate checks, restore the appropriate mandatory cadence and verify #138 fail-closed automerge. No production or autonomous release approval implied. ADR-0008.
