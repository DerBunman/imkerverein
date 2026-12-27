# Roadmap
Issues record progress. [roadmap.json](roadmap.json) is the authoritative task-level dependency/scope plan (partial milestones within existing issues); [RELEASE_GATES.md](RELEASE_GATES.md) defines approvals. The table is a release overview.

| Epic | Deliverable | Depends on | Release |
|---|---|---|---|
| 00 | Specs, ADR, domain model, agent rules, open board questions | – | v0.1.0 |
| 01 | Repo foundation, Django, PostgreSQL, local Compose/Make, CI/GHCR and resource budget | 00 technical review | v0.1.0 |
| 02 | Identity, editable roles, granular direct grants, invites, MFA | 01 | v0.1.0 |
| 03 | Design, CMS, public website, migration, independent portal shell #166 | 01, 02 | v0.2.0 |
| 04 | Member data, configurable membership types (four seeded, three statutory classes), flags and history, import, approval, exports | 02 | v0.3.0 |
| 05 | Portal, profile opt-in and field visibility, colony count revisions, documents | 04 | v0.3.0 |
| 06 | SMTP/outbox foundation #45/#47; templates, notifications, circulars | 01, 02; #33/#39 for circulars | v0.3.0 / v0.4.0 |
| 07 | Public/internal events, ICS, registration | 03, 05, 06 | v0.4.0 |
| 08 | Collective orders, campaigns, pricing, aggregation | 04, 05 | v0.5.0 |
| 09 | Shared finance foundation #61; manual payments/refunds #62; optional PayPal/provider reconciliation later | #36/#39 for #61; 08, 06 for providers | v0.3.0 / v1.2.0 |
| 10 | Supplier/receipt/pickup, finance exports | 08, 09 | v0.6.0 |
| 14 | Equipment inventory, loan management, equipment steward | 02, 04, 05; 06 for reminders | v0.4.0 |
| 15 | Annual fees, own account, PDF, notifications, association reporting v0.3; reminders v0.4; complete remittance/export v0.6 | 02, 04, 05, #61/#62; 10 for financial completion | v0.3.0–v0.6.0 |
| 11 | Integrated UAT, security, privacy, restore, pico resource/load test | 03–10, 14, 15, MVP parts 16/17, #141 | v0.9.0 |
| 12 | Production readiness, low-cost pico hosting, pilot, deployment | 11, G5a for pilot / G5b for public launch | v0.9.0 / v1.0.0 |
| 13 | Directory extensions, swarm help, mentoring, PWA, galleries, public newsletter, XLSX import/portability | 12 | v1.1+ |
| 13 (continued) | Federation integration and reusable club instances | 12, interface and privacy approval | v1.2+ |
| 16 | Board/member dashboards, statistics, annual workflows, search | 02, 04, 05; adapters with respective modules; 06 for reminders | v0.3–v1.0 |
| 17 | Auditor access v0.6; bank statement import after go-live | 09, 10, 15; G3 before real data | v0.6 / v1.1+ audit extensions / v1.2 bank import |
| 18 | Meetings, resolutions, tasks, archive and document templates | 12, 05, 06, 07 | v1.1+ |
| 19 | Volunteer shifts, training, surveys | 12, 07, 06 | v1.2+ |
| 20 | Knowledge/FAQ and consumables inventory | 12, 03, 14 | v1.2–v1.3+ |
| 21 | SEPA mandates, file export and returns | 12, 15, 17; separate approval | v1.3+ |

Parallel lanes after EPIC-02: website (03), members (04/05), communications (06). Orders after stable member model. Manual finance is core; provider integration, reconciliation and bank import remain post-go-live v1.2. Synthetic foundation tests do not require provider credentials. Each issue has acceptance criteria and explicit dependencies; no autonomous production changes. Native GitHub milestones/labels are desirable; issue release targets must mirror roadmap.json; partial milestones are not whole-epic dependencies.

## Aktueller Integrationsstand – 17.12.2026

Bezugsstand: main nach PR #183, Entwicklungsbranch `feature/158-ci-deduplication`. Ältere datierte Einträge unten sind Entwicklungsprotokoll, keine aktuellen Statusmeldungen. Issues dokumentieren Fortschritt und offene Abnahmen; der Graph bleibt die Soll-Reihenfolge und kein Erledigungsnachweis.

| Bereich | Im Code integriert / vorhanden | Weiter offen |
|---|---|---|
| #36–39/#89, #45/#47 | Konfigurierbare Typen mit vier Standarddatensätzen (Migration 0031), CSV-Import, Antrags-/Mitgliederverwaltung, Einladungen/Kontostatus, Mail-Outbox | Formale Satzungs-/Datenschutzentscheidungen, Live-Mail erst nach Freigabe |
| #40–44/#86 | Mitgliederexport, Portal und Profiländerungen, Völkermeldung, geschützte Dokumente, freiwilliges öffentliches Profil; gemeinsame Aufgaben-/Dashboard-Infrastruktur | Vollständige fachliche, Browser-, Rechte- und Datenschutzabnahme; weitere Moduladapter |
| #172–180 | Performance-/Qualitätsimplementierung über PR #181 integriert; lokale Messwerte siehe unten | Repräsentativer authentifizierter Lastmix, Browser, unabhängige und integrierte Qualifikation |
| #61/#62/#92–94, 62-hardening/94-hardening | Manueller Ledger, Zahlung/Zuordnung/Korrektur/Rückbuchung, Tarifmatrix, Jahresabrechnung, Typ-/Völker-/Versicherungsregeln und Korrekturpfade | Fachliche B01–B04/B09-Restfragen, kombinierte Invarianten-/Parallelitäts- und Abnahmenachweise |
| 95-base/#95, 96-base/#96 | Eigenes Beitragskonto, PDF-/Zustellpfade, Zahlungspolitik/Erinnerungen, Verbandsübersicht, CSV und Abführungsnachweise vorhanden; Implementierung im v0.3-Stack vorgezogen | Vollständiger Jahresablauf, Offline-/Versand-/Korrekturszenarien, umfassender Soll/Ist-Abgleich, Kassen-/Exportintegration und #182 |
| #123-base/#124-base | Gemeinsame rollen-/objektbezogene Aufgaben- und Dashboard-Grundlage; Völker-/Beitragsjahresabläufe teilweise vorhanden | Vollständige fachliche Auswertung, Jahresablauf und spätere Moduladapter |
| #158/#140/#141 | Entwicklungs-CI mit Fail-fast, Pytest-Dauerprofil, schnellen synthetischen Passwort-Fixtures (Argon2 für echte Authentifizierung unverändert); darüber hinaus native AMD64-/ARM64-Parallelisierung, parallele Backend-/Frontend-/Security-/Build-/Scan-/Restore-Jobs, laufgebundener Image-Transfer und Multi-Architektur-Release-Manifeste im Arbeitsstand dieses Pakets | Reale CI-Laufzeiten vor/nach Messung aus tatsächlichen GitHub-Actions-Läufen dokumentieren; vollständige Qualifikation und unabhängige Reviews stehen aus; Renovate-Evaluation bleibt optional; #141 unverändert |

Der volle vorausgehende CI-Lauf 49919251635 absolvierte 734 Tests (3 übersprungen); Runtime-Scan war wegen CVE-Befunden nicht vollständig grün. Die spätere kontextgebundene CVE-Korrektur ist keine neue vollständige Laufzeitqualifikation. Keine automatische Abnahme, kein neues Release oder produktive Aktivierung. #182 und G1–G5 bleiben verbindlich. Nächste fachliche Schritte folgen der bestehenden Graph-Reihenfolge: vollständige Abnahme 95-base/96-base, danach Ereignisse/Geräte (#49/#78) und allgemeine Sammelbestellungen (#53 nach #95/96-base), Kasse/Audit/Finanzabschluss #182 vor integriertem G4.

Ergänzung 22.12.2026: Das Repository ist öffentlich und der Softwarecode steht unter AGPL-3.0-or-later; vereinsbezogene Inhalte sind in `ASSET-LICENSES.md` abgegrenzt, die primäre Ausrichtung bleibt der Imkerverein Brohltal. Die CI-Architektur wurde auf native AMD64-/ARM64-Runner, parallele Prüfungen, architekturgetrennte Builds/Scans und Multi-Architektur-Manifeste umgestellt; ein vollständiger CI-Qualifikationslauf und die unabhängigen Reviews stehen noch aus. Installations-, Administrator-, Backup-/Restore-, Troubleshooting- und Übergabedokumentation sowie lokale Werkzeuge für Backup-Verifikation, -Liste, -Bereinigung und Status wurden ergänzt. Release/Publikation und Produktion bleiben bis zum erfolgreichen Qualifikationslauf und den Gates gesperrt.

## Scope-Erweiterung (#108)
- v0.2.0: #33 WYSIWYG für News und Seiten, Redaktion und Publikation getrennt, Versionen, sichere Medien; #31 pflegbare Vereinsidentität und Rechtstexte. Editor in v0.4.0 für Rundschreiben (#48) wiederverwenden: Auswahl aller zulässigen Mitglieder oder mehrerer zulässiger Rollen (ODER, dedupliziert); keine fiktiven Konten für Offline-Mitglieder, Empfänger- und Versandprüfung. #31-core (gemergter Unterbau) vor #33, #166 folgt auf #31-core/#33/#85; vollständige #31-Integration einschließlich der neuen Bedienlogik erst nach #33 und #166; kein Zyklus. #48 nach #33.
- v1.1+: #109 Galerien, #110 öffentlicher Opt-in-Newsletter, #111 XLSX-Import und Datenportabilität. Vorhandene #79 Honigfinder und #82 Marktplatz nicht duplizieren.
- #112 Verbands-Schnittstellenklärung darf frühzeitig erfolgen; #114 Adapter erst ab v1.2+ nach bestätigter Schnittstelle, Datenschutz- und Betriebsfreigabe. Datei-/manueller Fallback bei fehlender API.
- v1.2+: #113 wiederverwendbare getrennte Vereinsinstanzen; keine Multi-Tenant-Architektur. Das Repository ist öffentlich und der Softwarecode steht unter AGPL-3.0-or-later; vereinsbezogene Inhalte sind in `ASSET-LICENSES.md` abgegrenzt. Primäres Ziel bleibt der Imkerverein Brohltal; die Open-Source-Nachnutzung ist sekundär und begründet keine automatische Generalisierung. Bestehende MVP-Freigaben und Ressourcenbudget bleiben unverändert.

- #33/#31: v0.2.0 Linkdialog für interne/externe Links und CTA-Buttons mit stabilen Referenzen; fachliche Zieladapter zusammen mit den jeweiligen Modulen (v0.3 Mitglieder/Dokumente, v0.4 Termine/Geräte, v0.5 Bestellungen, v0.3 Beitragsübersicht, v1.1+ Honigfinder). Keine zusätzlichen Epic-Abhängigkeiten für das CMS-Grundgerüst.

## Vereinsorganisation (#116)
- EPIC-16 #117: #123 Vorstandsdashboard/Statistik, #124 Jahresablauf, #125 Suche/Benachrichtigungszentrale. #41 persönliches Dashboard, #39 Mitgliedschaftslebenszyklus und #49 Terminserien erweitern; Adapter mit dem jeweiligen Modul, keine zyklischen Abhängigkeiten.
- EPIC-17 #118: #126 Bankumsatzimport CSV/CAMT (v1.2, nach Go-live), #127 Kassenprüfung (Lesezugriff v0.6, erweiterte Jahresübersichten v1.1+). Bestehendes Zahlungsledger wiederverwenden, keine Bank-API oder Vollbuchhaltung.
- EPIC-18 #119: #128 Sitzungen/Beschlüsse, #129 Aufgaben/Archiv, #130 Dokumentvorlagen/PDF/Serienbriefe (v1.1+).
- EPIC-19 #120: #131 Helferplanung/Fortbildungen, #132 unverbindliche Umfragen (v1.2+).
- EPIC-20 #121: #133 Wissen/FAQ/offizielle Warnhinweise (v1.2+), #134 Verbrauchsmaterial (v1.3+).
- EPIC-21 #122: #135 SEPA-Mandate/Dateiexport/Rücklastschriften (v1.3+, separate fachliche, rechtliche und Bankfreigabe).
- Vor G4/G5 MVP-Teile aus EPIC-16/17 in UAT aufnehmen; #71 Datenschutzprozesse und #77 Amts-/Betriebsübergabe/technische Zustandsübersicht konkretisiert. Spätere Ausbaustufen blockieren den Go-live nicht. Kein neuer Serverdienst; Druckansichten, zugängliche mobile UI, Datenerhalt und pico-Budget beachten.
- Versicherungsschadensmeldungen und digitale Stockkarten sind nicht im Scope. Bestehende Versicherungsbeiträge/Verbandsabgaben (EPIC-15) bleiben unverändert.

## Technischer Meilenstein Performance & Code Quality (v0.3.0; #172–#180)

Auftraggeberentscheidung 15.12.2026: Nach dem integrierten Mitgliederverwaltungsstand #39, vor weiteren größeren Fachmodulen, den vorhandenen modularen Monolithen messbar optimieren. Parent Epic #13, Master #1; keine neuen Fachfunktionen, keine zusätzliche Infrastruktur, kein zusätzlicher CI-Lauf für diese Planung. Alle neun Arbeitspakete sind core in v0.3.0; #180 ist der verbindliche Abschlussnachweis. Bestehende fachliche Abnahmen bleiben offen, sofern nicht separat bestätigt.

| Issue | Priorität | Arbeitspaket | Direkte Voraussetzungen |
|---|---|---|---|
| #172 | P0 | Reproduzierbare Performance-Baseline | #39, #166, #33, #23 |
| #173 | P0 | Requestlokaler Authorization Context | #172, #85, #29 |
| #174 | P0 | Mitgliederverwaltung: N+1, Listenprojektionen | #173, #39 |
| #175 | P1 | Statische Assets, versionierte CSS/JS und Produktionsauslieferung | #172, #31, #33, #166 |
| #176 | P1 | CMS-/News-Pagination und validierte Projektionen | #173, #31, #33 |
| #177 | P1 | Responsive Medien, sichere ETag-Revalidierung | #175, #176, #34 |
| #178 | P1 | Gezieltes KISS/DRY/SRP/YAGNI-Refactoring | #174, #176 |
| #179 | P2 | Gunicorn/DB/Ressourcen messen und qualifizieren | #174, #175, #176, #177 |
| #180 | P1 | Verbindliche Quality Gates und Abschlussnachweis | #172–#179 |

Reihenfolge: Baseline zuerst, gemeinsame Policy und N+1 zuerst optimieren; Assets können parallel nach Baseline bearbeitet werden. CMS vor Medien, gezieltes Refactoring und Runtime-Tuning erst auf belastbarer Grundlage. #180-Regeln gelten bereits für jedes Arbeitspaket nach Merge der Planung; der Abschlussnachweis folgt zuletzt. #40–44, #61, #92/#93 beginnen bzw. werden nach #180 fortgeführt; daraus folgen die bestehenden Abhängigkeiten für Geräte (#78), Termine (#49), Bestellungen (#53), Beiträge (#94) und weitere Dashboard-Adapter. #68 erhält #180 explizit als Voraussetzung. Bereits implementierte Grundlagen #31/#33/#39 werden nicht rückwirkend neu eröffnet oder fachlich umdefiniert; ihre vorhandenen Abnahmen bleiben erforderlich. Kein Zyklus über #40 oder #41.

Abgrenzung: #40 behält Export-/Filter-/Verbandsfachumfang; #41/#123 bleiben fachliche Dashboards, #33/#31/#34 bleiben Inhalts-/Medienfunktionen, #109 bleibt spätere Galerie. #23/#140/#141/#156–158 betreffen vorhandene CI-/Release-Qualifikation und CI-Kosten, nicht Anwendungs-Performance; #68–72 behalten integrierte E2E-, unabhängige Sicherheits-, Datenschutz- und Restore-Abnahme. #73 bleibt Hosting/Deployment nach G5a. Kein Wegfall von B01–B09, G1–G5, Security- oder Freigabepflichten. Das bestehende p95-Ziel < 1 s bei 100 Mitgliedern/20 gleichzeitigen Sessions und normale Gesamt-RAM <= 750 MiB bleiben maßgeblich; engere warm-single-request-Ziele sind zunächst Mess-/Optimierungsziele, keine bereits bestätigte Kapazität. Details: TEST_CONCEPT.md, PFLICHTENHEFT.md, AGENTS.md und Issues.

## Human gates
G0 technical baseline; G1 public content/rights; G2 membership/privacy; G3 finance; G4 integrated release candidate; G5a approved limited pilot/hosting, G5b public go-live after pilot. Exact conditions in RELEASE_GATES.md.

Hosting gate: use local development and synthetic staging until G5a pilot/hosting approval; verify VPS/domain <= EUR 35/year and separately approve external backup/SMTP/payment costs. Validate the 1 GiB target in EPIC-11 before purchasing or releasing production; no paid infrastructure needed for EPIC-01.


Dependency and persistence gates: EPIC-01 establishes hosted Renovate policy/config (#98), persistent Compose state and migration/seed regression tests. EPIC-11 proves populated-data upgrades, backup-failure abort, rollback/restore and state preservation; EPIC-12 delivers approved deployment/rollback runbooks and automation, stable external volumes, backup destination and monitoring. EPIC-01 specifies a fail-closed dependency automerge gate (security first); EPIC-11/12 qualify automated updates after synthetic upgrade/restore tests and a successful pilot. Explicit activation by the project owner is required; until then no automatic production release. See ADR-0007. No limited live pilot before G4/G5a, no public go-live before G5b and no new recurring cost without approval.

## CI/CD und öffentliches Repository
- Kostenlose Standard-Runner auf dem öffentlichen Repository werden genutzt; CI-Läufe, Reruns, Dispatch und Fehlerbehebung sind ohne zusätzliche Freigabe zulässig. Push/PR/Merge/Deployment und kostenpflichtige Runner/Dienste bleiben freigabepflichtig.
- Die CI läuft nativ und parallel auf AMD64 (`ubuntu-24.04`) und ARM64 (`ubuntu-24.04-arm`) ohne QEMU. Backend-, Frontend-, Policy-, Security-, Build-, Scan-, Runtime-, Restore- und Cross-Architektur-Prüfungen sind soweit möglich parallelisiert; laufgebundene Image-Caches trennen die Architekturen; veröffentlichte Release-Images werden erst nach vollständiger Prüfung als korrekte Multi-Architektur-OCI-Manifeste zusammengeführt.
- Schnelle PR/main-CI; vollständige Infrastrukturprüfungen bei Abhängigkeits-, Build-, Deployment-, Einstellungs-, CI- oder unbekannten Änderungen. Der separate Release-Workflow bleibt der einzige Publisher und erzwingt vollständige Prüfungen sowie strikte Runtime-Gates. Keine Veröffentlichung auf normalen Entwicklungs-Merges.
- Context7/offizielle Quellen bestätigen die kostenlose Nutzung der Standard-Runner für öffentliche Repositories; Artefakt-/Cache-Speichergrenzen werden beachtet und nicht durch unnötige Uploads belastet. #141 bleibt EPIC-11-Voraussetzung vor G4; keine Produktions- oder Autonomiefreigabe. ADR-0008.

## Consolidated sequencing and scope
#36/#89 prepare both honorary-status variants with reversible synthetic migrations; #36 schema, #89 admin/configuration; B01 resolved only after integrated demonstration. #45/#47 and #61 move to v0.3. #166 precedes #41 and new portal modules. #123-base and #124-base precede module adapters, #127-core v0.6; extended #127 v1.1+. v0.9 release candidate/pilot; v1.0 go-live. All core graph tasks are MVP; later/optional tasks (including remaining prototype review #147 and Slim/caching experiments #156/#157/#158) do not block G4. #16/#18 capture outstanding rules and implementable alternatives early, #19 verifies definitions before G4. Board-demo after #68, remaining decisions within B01–B09 after demo; board-integration implements approved policies and requalifies impacted tests before G1–G4. #77-prep proves operational/training readiness before pilot and G5b; #77 is the actual go-live. #147-choice already recorded; remaining prototype review independent of production themes. No new features or production authorization. See REQUIREMENTS_TRACEABILITY.md for offline validation.

### Board decision milestone
Development releases v0.2–v0.6 and initial v0.9 synthetic integration proceed with explicit unconfirmed policies and isolated demo scenarios. Present the integrated system plus concrete open questions to the board. Confirmed statute and owner rules apply during development; no unresolved B01–B09 remainder as implementation prerequisites; final decisions and resulting policy/migration/acceptance adjustments are mandatory before affected productive gates, not before independent development.

## Portal-Refactoring (#166, v0.2.0)

Vor weiteren fachlichen Modulen: eigenständiges Portaldesign, Dashboard unter `/konto/`, getrennte Kontoseiten sowie berechtigungsabhängige Navigationsgruppen. Öffentliche Themes bleiben unabhängig. #41 und #123 ergänzen fachliche Dashboard-Daten mit dem jeweiligen Modul; keine Platzhalter für noch nicht verfügbare Funktionen.

### Verbindlicher Abnahmeumfang #166 (Auftraggeberfeedback 15.12.2026)
- Portal-Shell: öffentliche Webseite zuerst in der Navigation, Dashboard danach und als Login-Ziel; lokale Icons, getrennte Kontoseiten und Administration, gemeinsame Tabellen/Status/Forms, berechtigte Adapter. #41/#123 und alle Folgemodule nutzen dieselben Komponenten.
- Vereinsidentität getrennt vom Theme: direkte Übernahme von Name/Untertitel und Bildzuordnungen mit beiden Theme-Rechten; feldbezogene Uploads, Vorschau, Bildbibliothek, Löschung nur inaktiver Bilder; Theme-Entwurf/Publikation und historische Designvorschau ohne Rücksetzen der Identität. Browseroptimierung, Größenhinweis und verständliche Fehler; kein Aufweichen der Medienlimits.
- Erscheinungsbild: effektive Hex-Farbvorschau mit nativem Picker, Farben zuletzt. Rich-Text: gruppierte Icon-Werkzeuge direkt über Schreibfläche, Tabellen-Dropdown, Inline-Formatierung, bestehende Links und Bilder. Veröffentlichungsstatus und Aktionen gemeinsam im oberen Statusbereich neben dem Entwurf; Status und Zielgruppe separat und eindeutig. Maßgeblich UI_GUIDELINES/ADR-0015/0016/0018.
- #31 wird erst nach #33 und #166 technisch abgeschlossen; #33-Grundeditor bleibt Voraussetzung von #166. Nicht vorziehen: PDF/sonstige Anhänge, noch fehlende Titelbild-/Download-Funktionen und fachliche Zieladapter bleiben bei den vorhandenen #31/#33/#34 bzw. Folgemodulen offen, bis umgesetzt und abgenommen. Keine neuen Issues oder Release-Verschiebungen.
- Abnahme noch offen: vollständige aktuelle Frontend-/PostgreSQL-/Security-CI, lokale Browserprüfung Desktop/Mobil/Tastatur, negative Autorisierungs- und Medien-/Restore-Tests gemäß TEST_CONCEPT. Keine Freigabe durch statische Prüfungen oder bloßen Branch-Stand. B01–B09, G1–G5 und Produktionssperren unverändert.

Technische Konsolidierung vor #166-Abnahme (kein neuer Knoten): gemeinsame Publikationsprojektion, benannte Formulargruppen, requestlokale Seitenrechte, gemeinsame Bildbibliothek/-vorbereitung und getrennte Editor-Extensions/Toolbar. Lokale JavaScript-Unit-Tests und vollständige CI/Browserprüfung erforderlich. Editor-/CSS-/Testdatei-Aufteilung umgesetzt. Physische Trennung der Identitätswerte mit Migration 0007 und Altbestands-/Rollbacktests implementiert; Ausführung auf aktuellem PostgreSQL-CI-Stand und echte Browser-Regressionstests bleiben Abnahmekriterien. Keine Freigabe durch diesen Zwischenstand.

#166 Konsolidierungsstand: Identitätsservice aus CMS und Medienpipeline herausgelöst; physische Speicherung in separaten Identitätssnapshots umgesetzt; gemeinsamer Revisions- und Auditzyklus bleibt bewusst erhalten. Migrationsabnahme offen. Keine Änderung der Release-Abhängigkeiten.

Editor-Module und gemeinsamer Rich-Text-/Editor-Stylesheet sind weiter konsolidiert. Keine Änderung der fachlichen Funktionen oder Release-Abhängigkeiten; Build-/Browserabnahme offen.

CMS-Integrationstests nach Berechtigungen, Theme, Identität, Medien, News, Seiten und Portal gegliedert (`tests/integration/website_cms/`). Alle 49 Testfunktionen mit unveränderten Testkörpern erhalten. Referenzstand 50ea238: vollständige CI erfolgreich. Migration 0007 und ergänzende Tests benötigen erneute CI; echte Browser-Regressionstests weiterhin offen.


## Mitglieder-Grundrolle und niedrigschwelliger Zugang (15.12.2026)
- v0.2.0 / #34: öffentliche Downloads in der Hauptnavigation, sechste editierbare Rollenvorlage `MEMBER` („Mitglied“) ohne Amtsbezug, initial ohne Grants oder Zuordnungen. Die damalige interne CMS-Downloadseite und das Leserecht `downloads.read_internal` werden durch #44 ersetzt (Owner-Entscheidung 16.12.2026); keine Datenübernahme, keine Weiterleitung. Integrations-/Security-CI und Kontaktformular noch offen.
- v0.3.0 / #39: nach #34 und vorhandener Rollenbasis #85 echte Mitgliedschafts-/Kontobindung. Konfigurierbare, ausdrücklich aktivierte Standardrollenzuordnung bei Aufnahme und Wiederaufnahme; idempotent, auditierbar, kein implizites Recht aus Name, Amt oder Mitgliedschaftstyp. Bei Austritt/Sperre unzulässigen Zugriff und zugehörige Grants/Sitzungen entziehen, unabhängige Zuordnungen und Historie korrekt behandeln; Offline-Mitglied ohne Konto. Keine produktive Aktivierung vor Freigaben.
- #44 ist das einzige interne Dokumentenmodul für persönliche und gemeinschaftliche Dokumente mit eigener ACL/MFA-Bewertung; öffentliche Downloads nicht für geschützte Inhalte verwenden. Alle folgenden Module unterscheiden nicht-privilegierte gewöhnliche Mitgliederaktionen von administrativen/sensiblen Aktionen; MFA-Pflicht pro Recht fachlich prüfen und negative Tests ergänzen. Das vorhandene MFA-pflichtige Nachrichtenrecht bleibt bis gesonderter Entscheidung unverändert.

#34 Kontaktformular: öffentlicher Formularweg mit bestehender CMS-Kontaktseite, minimierten Feldern, Honeypot, CSRF, persistenter pseudonymer Rate-Limit-Infrastruktur und festem konfigurierbarem Testempfänger implementiert. Lokaler Mailpit-Adapter, produktiv weiterhin gesperrt. #45/#47 übernehmen zentralen Outbox-/SMTP-Anschluss; G1/G4 verlangen bestätigten Empfänger, Datenschutz-/Aufbewahrungstext und Betriebs-/Missbrauchsprüfung. Aktuelle Tests/Browser/CI und Restabnahme offen.

Kontakt-Konfiguration (Owner-Freigabe 15.12.2026): #45 implementiert unter Webseitenverwaltung → Kontakteinstellungen eine separat berechtigte, MFA-geschützte und auditierte Konfiguration: ein oder mehrere validierte Empfänger, Aktivierung/Deaktivierung, editierbarer Bestätigungstext; optional konfigurierbare Anliegen mit Empfängerzuordnung und festem Standardempfänger als Fallback. Empfänger ausschließlich serverseitig aus freigegebener Konfiguration, keine frei übermittelten Adressen, keine Offenlegung von Empfängerlisten, kein Auto-Reply. Fehlende/ungültige Konfiguration verweigert Annahme. #47 bindet das Formular an die persistente Outbox an, bestätigt nur erfolgreich gespeicherte Annahme (nicht Zustellung), behandelt Wiederholungen und Fehler nach zentralem Vertrag; keine blinden Wiederholungen bei unklarem SMTP-Ausgang. SMTP-Zugangsdaten bleiben außerhalb der Inhaltsverwaltung. Keine echten E-Mails vor Freigabe; lokale Mailpit-Tests, Datenschutz/Retention und Missbrauchsschutz bleiben Pflicht.
#45 setzt für die Kontakt-Konfiguration zusätzlich #34 voraus; #47 folgt #45. Release v0.3.0 und MVP bleiben unverändert. Anliegen-Routing ist optionale Erweiterung, kein Go-live-Blocker.

#34 Owner-Ergänzung: Unser Verein redaktionell pflegbar; explizite Rücknahme von Seitenveröffentlichungen mit Historie und Wiederveröffentlichung. Keine neue Migration oder Rechteklasse; bestehende Publikationssperren bleiben. Aktuelle Tests/Browserabnahme offen.

#34/#31 Ergänzung: frei anlegbare öffentliche Inhaltsseiten (bis zu 250 gleichzeitig nicht archivierte eigene Seiten, dauerhafte Kurzadresse, WYSIWYG/Medien, optionale Hauptnavigation, Links unter Unser Verein und typisierte Linkziele) umgesetzt im bestehenden Feature-Branch. Explizite Rücknahme mit erhaltener Historie und Wiederveröffentlichung. Keine neue Migration oder Rechteklasse; bestehende Publikationssperren unverändert. Laufzeit-/Browser-/Security-Abnahme offen.

#34: Nicht veröffentlichte optionale Inhaltsseiten (eigene Seiten, Unser Verein, Geschichte, Ziele, Mitglied werden, Downloads) archivieren und ohne automatische Publikation wiederherstellen. Geschützte Systemseiten bleiben von Archivierung ausgeschlossen. Archivierte Seiten zählen nicht zum aktiven Kontingent von 250; Übersicht mit 25 Einträgen je Seite, aktive vor archivierten über alle Paginierungsseiten, zusätzlicher Archivfilter. Migration 0008 ergänzt Audit-Aktionen; Laufzeit-/Browserabnahme offen. Keine endgültige Löschung in diesem Schritt.

## Bestandsübernahme und Mitglieder-Stammdaten (Owner-Präzisierung)
- v0.3.0 / #36/#89: vollständige Altliste abbilden, Eintrittsjahr ohne erfundenes Tagesdatum, stabile Mitgliedsnummer unabhängig von Listen-Nr., unbekannte Typen/Status/Völkerzahlen/Einwilligungen offen halten. Individuelles Onlinekonto nur mit eigener eindeutiger verifizierter E-Mail; bei gemeinsamer Altadresse höchstens ein Konto, übrige offline oder eigene E-Mail.
- v0.3.0 / #37: CSV-Import mit Vorlage, Feldmapping, Dry-run, Konfliktprüfung, bestätigter atomarer Übernahme und Idempotenz; #40 CSV/XLSX/PDF-Export mit Filter/Spaltenwahl und CSV-Roundtrip. Separate delegierbare MFA-geschützte Verwaltungsrechte. Keine automatische Konto-/Rollen-/Mail-/Finanz-/Publikationswirkung.
- v0.9.0 / #75: aktuelle freigegebene Quelldatei außerhalb Git/CI aufbereiten, nötigenfalls PDF lokal nach CSV konvertieren, fachliche Lücken in B01/B03/B04/B07/B08 klären, Dry-run/Summenabgleich/Backup und Freigabe. #111 nativer XLSX-Import und vollständige Portabilität bleiben v1.1+. Keine Änderung an roadmap.json, Release-Reihenfolge oder Gates. Nur Planung im bestehenden #34-Branch; Implementierung und Tests in den zuständigen Tasks.

#34/#33: gemeinsame interne Linkauswahl nach Zieltyp gruppiert, sichtbare Präfixe, lokale Icon-Filter; Suchergebnisse behalten Typdarstellung. Zukünftige Sammelbestellungs- und Geräteverleihmodule erweitern den gemeinsamen Vertrag um eigene autorisierte Zieltypen, keine Platzhalter. Releaseumfang unverändert.

## Mitglieder-Einladungen und Onlinezugangsstatus (Owner-Präzisierung)
- v0.3.0 / #39: bestehendes Mitglied als führender Datensatz, optionale individuelle Kontobindung, Einladungsservice #28 wiederverwenden; neue Einladungen 30 Tage gültig (statt bisher 48h), einzeln oder ausdrücklich bestätigt für geeignete Auswahl versenden, jederzeit berechtigt erneut auslösen mit neuem Link und Widerruf des alten; aktivierte ohne ersten Login erhalten Login-Erinnerung. #38 und damit #45/#47 bereits Voraussetzungen; keine zusätzliche Graphkante.
- v0.3.0 / #40: berechtigungsabhängige Mitgliederliste mit Konto-/Einladungsstatus, Versand-/Ablauf-/Aktivierungszeit, jemals erfolgreich angemeldet und letzter vollständiger Anmeldung, Filter, Aktionen für #39. Fehlende/mehrdeutige E-Mail als Klärfall, Offline-Mitglieder gleichwertig. #45/#47 Mailvorlagen, Outbox und Status; keine automatische Aussendung beim CSV-Import. #75 nach Freigabe und Import ausdrücklich bestätigter Initialversand, nicht Teil des Import-Commits. Keine Änderung der Release-/Gate-Reihenfolge, keine Produktionserlaubnis.

#36: separates Members-Schema, vollständige Stammdaten und explizite Eintrittspräzision, unabhängige Typ-/Status-/Ehrenhistorien, unbestätigte B01-Policy, Datenbankconstraints und bestandserhaltende Typ-Seeds umgesetzt im gestapelten Branch `feature/36-member-data-model`. #89 UI/Freigaben, #37 Import, #38 Anträge und #39 Kontobindung/Rechte/Status-Schreibdienste folgen; keine Produktivwirkung. PostgreSQL- und Migrationsabnahme offen, keine vorgezogene CI.

#34/#36 lokale Test-Rückmeldung: Kontaktformular-Testprofil explizit isoliert (nur Test-DB und locmem), zusätzliche Fail-closed-Tests; Roadmap-Validator prüft zusätzlich die expliziten direkten Kanten #39→#34 und #45→#34 trotz redundanter transitativer Pfade. Kein neuer Graphknoten, keine Freigabe, Laufzeitabnahme erneut offen.

#36 lokale Abnahme auf 390716c: 341/341 Python-/PostgreSQL-Tests, Ruff und Roadmap-Selbsttest grün; #34-Kontaktfix bestätigt, keine CI. #89 gestapelt: Typübersicht, Suche, aktive zuerst, paginierte Versionen, Anlage/Metadaten/Deaktivierung, nullable Fachflags, separate lokale Testfreigabe und Audit. B01-Auswahl bleibt offen, echte Satzungsfreigabe und Mitgliedschaftszuordnung folgen gemäß Gates/#39, Verbandsgruppe nur Vorschlagsschlüssel. Vollständige aktuelle Tests und CI offen.

#89 Owner-Feedback: normale Verwaltungsbegriffe ohne Testbetrieb-/Satzungsfragen-Hinweise in der Typverwaltung, fünf Fachflags im Editor ausschließlich Ja/Nein. Bisher nicht gesetzte Werte werden als Nein im neuen Entwurf vorgeschlagen (keine automatische Übernahme); bekannte Werte, insbesondere Ehrenmitgliedsbeitragsbefreiung, bleiben erhalten. Historische NULL-Werte bleiben unverändert und werden mit Strich dargestellt; unvollständige Altentwürfe vor Freigabe ausdrücklich speichern. Technischer Local-only-/MFA-/Freigabeschutz und B01–B09 Go-live-Gates bleiben unverändert.

#89 lokal abgenommen (Owner-Bestätigung grün nach 5501e76). #37 gestapelt: CSV-Stammdatenimport unter Vereinsverwaltung, UTF-8/Komma/Semikolon, automatische und manuelle Header-Zuordnung, Vorschau/Bestätigung, neue UUID-basierte Mitgliedsnummern, explizite Bestandsänderungen, separate Importberechtigung, Audit. Keine echte Datenübernahme. Aktuelle Laufzeit-/Browserabnahme und vollständige CI offen.

#37 Owner-Feedback: fehlende CSV-Typen/Status für Neuanlagen nicht mehr offen lassen, sondern pro Import konfigurierte Standardzuordnung (Ordentliches Mitglied/Aktiv, bestätigtes Gültigkeitsdatum). Eintrittspräzision bleibt unverändert. Bestehende Zuordnungen bleiben unberührt, Grundrolle Mitglied erst bei Kontobindung #39.

#37 Owner-UX: getrennte Upload-/Bestätigungsansicht, einmalige Dateiauswahl und eindeutiger Importbutton, Einzeländerungen weiterhin auswählbar. Begrenzter Browser-Payload, keine dauerhafte Dateiablage, bestehende signierte Vorschau und atomare erneute Prüfung bleiben erhalten.

#37 lokal grün laut Owner auf f245036. #45 vor #38 vorgezogen (Roadmap-Voraussetzungen #45/#47): zentraler lokaler Mailadapter, deutsche HTML/Text-Vorlagen und Kontakteinstellungen, separate Berechtigung und Audit. #47 übernimmt persistente Outbox/Scheduler und asynchrone Kontaktannahme. Laufzeit-/Mailpit-Abnahme offen, keine Live-Freigabe.

#45 Owner bestätigt lokale Tests nach 6575d6d grün. #47 gestapelt: PostgreSQL-Mail-Outbox, verschlüsselte Payloads, eindeutige Kontakt-Ereignisse, Annahme erst nach Commit, Lease/Backoff/Dead-letter und konservativer Unklar-Status; lokaler begrenzter Worker und Statuskommando. #38/#39 müssen die fachlichen Guards für personenbezogene Token-/Einladungsjobs ergänzen; noch kein solcher Versand. Allgemeiner Webhook-Inbox-Adapter folgt beim Provider-Modul. Scheduler-Installation und Laufzeit-/CI-Abnahme offen.

#47 Owner-Entscheidung: Scheduler als eigener Compose-Dienst mit identischem App-Image, nicht als Host-systemd-Timer. Lokale Make-Wartungsabläufe stoppen den Worker; Produktions-Scaffold bleibt ohne freigegebenen Transport inaktiv. Ressourcen- und Laufzeitprüfung offen.

#47 lokal grün laut Owner auf 51560b3; Compose-Start belegt. #38 darauf gestapelt: lokaler Mitgliedsantrag, E-Mail-Bestätigung über Outbox, geschützt einsehbare Anträge aller Zustände, keine Aufnahme oder Kontoanlage. #39 übernimmt Aufnahme-/Ablehnungsentscheidung, Mitglieds-/Kontobindung und Einladung; B07-Restfragen (Formnachweis, Minderjährigenzustimmung, Vertretung etc.)/produktive Datenschutzfreigabe offen.

#38 Owner-Korrektur: keine Typauswahl im Antrag, alle Antragszustände und Versandstatus in geschützter Übersicht, öffentliche Antragsfunktion und Kontaktformular im redaktionellen Linkgenerator, Antrag-CTA auf Startseite. Lokale Mailursache ohne Queue-Protokoll nicht nachweisbar.

## Satzungsabgleich 15.12.2026 (#39)
- BUSINESS_RULES.md trennt die Satzung vom 17.03.2019, Auftraggeberfestlegungen (alle Typen bei Sammelbestellungen) und offene Restfragen. B01–B09 bleiben v0.9-Entscheidungsknoten für Restfragen, nicht Sperren für belegte Regeln. Keine Änderung der Graph-Abhängigkeiten, Releases oder Gates.
- v0.3 #39/#89/#40: Aufnahmebeschluss, Minderjährigen-/Vertretungsnachweis, natürliche/juristische Personen, getrennte Konten/Mitgliedschaften, Jahresendkündigung, Endegrund/Datum, Ausschluss/Berufung, Rechte-Ruhen getrennt von Kontosperre, Amtsende als Satzungsregel; operative Rollen-/Rechtehistorie über die bestehende Rollenverwaltung. Separate Amtsverwaltung und fachliche Wahlhistorie nicht Teil von #40 (Auftraggeberentscheidung 16.12.2026); verbleibende Satzungsnachweise vor betroffener Freigabe klären. B01-Ausgestaltung bleibt offen.
- v0.3 #43/#92–96/#61: Satzungsbeiträge, Jahresgrenzen, Forderungserhalt, Kassenabschluss/Prüfbarkeit; fehlende Tarife/Stichtage weiterhin offen. v0.4 #78/#87: alle Typen ausleihberechtigt, Inventaränderungen mitteilen; v0.5 #53–65: alle Typen bestellberechtigt, auch offline, konkrete Bestell-/Zahlungsregeln offen. §9–12/§14 bei bestehenden Termin-, Dokumenten-, Amts-/Finanzmodulen und #68–72 als Abnahmepunkte berücksichtigen. Keine digitale Wahlfunktion oder neue Epic.
- Statische Prüfung des #39-Stands: Typflags sind vorhanden; Statusmodell kennt pending/active/suspended/ended/deceased, unterscheidet Ausschluss/Auflösung nicht als eigene Statuswerte. Nachweis der Beendigungsgründe, Berufung, Beitragsrückstands-Rechte und Beschluss-/Vertretungsnachweise im bestehenden Modell/Workflow prüfen und ergänzen; keine Behauptung, dass dies bereits umgesetzt oder getestet ist.

#39 Driftkorrektur: getrennte Kontostatus-/Einladungsrechte, reguläre Aufnahme nur ordentlich/passiv mit Beschlussnachweis, bekannte Typflag-Vorschläge, unbekannte ohne Vorauswahl. Keine neue Release-Reihenfolge; vollständiger IAM-Adapter, Lifecycle/Rechteentzug/Recovery-Schutz, Minderjährige/juristische Personen und Berufung bleiben offene Abnahmepunkte. Keine Laufzeitabnahme durch Dokumentations-/Codeänderung.

#39 lokaler Lifecycle: historisierte Beendigungsgründe, Kündigungsfrist/Jahresgrenze, Typwechsel/Wiederaufnahme/Archivierung und Berufungsdokumentation; fällige Zugriffsbereinigung über lokalen Scheduler, technische Recovery-Autorität bleibt getrennt. Abnahme und Vertretungs-/Profiladapter offen, keine Gate-Änderung.


### Aktueller Stand Satzungs-/Driftabgleich (#39)
Die lokale Implementierung umfasst Beendigungs-/Wiederaufnahmeereignisse, fälligen Rechte-/Token-/Sitzungswiderruf, Recovery-Schutz, Personenart und erforderliche Vertretungsnachweise. Reguläre Aufnahme und Typwechsel verwenden die explizite stabile Satzungszuordnung eines konfigurierbaren Typs (ordentlich/fördernd), nicht dessen Namen oder Seed-Key. Ehrenverleihung, Berufungsrechtswirkung, Rechte-Ruhen bei Beitragsrückstand, Vertretungswechsel, vollständige produktive IAM-/Profiladapter und die Laufzeitabnahme bleiben offen. Frühere Statusabschnitte dokumentieren Zwischenstände; die neuen Migrationen und Regressionstests sind noch nicht ausgeführt. Keine Produktivfreigabe.


#39 Owner-Präzisierung Mitgliedsdetail: responsives erweiterbares Kartenraster für Mitgliedschaft, Onlinekonto und vorhandene Aufnahmeangaben, breite Rollen-/Stammdatenbereiche, Verlauf/Audit nebeneinander bei ausreichender Breite. EPIC-05 (Völkerhistorie/Profil/Dokumente), EPIC-15/09 (Beiträge/Zahlungen), EPIC-14 (Ausleihen), EPIC-08 (Sammelbestellungen) und EPIC-07 (Terminanmeldungen) ergänzen bei ihrem jeweiligen Release berechtigungsgefilterte mitgliedsbezogene Karten gemäß UI_GUIDELINES.md. Keine leeren Modulplatzhalter, keine vorgezogenen Fachmodule, keine Graph-/Gate-Änderung; Laufzeit-/Browserabnahme offen.

#39 Owner-Nacharbeit: getrennte Kontosperre/-entsperrung mit eigenem Objekt-Recht, Sitzungswiderruf und Audit. Mitgliedschaftsgebundener Lifecycle-Rechteentzug bleibt unverändert; normale Zugangssperre verändert keine noch gültigen Zuordnungen. Keine neue Graphkante/Gate-Änderung oder Produktivfreigabe.

Implementierungsstand #172–#180 (17.12.2026): PR #181 auf main integriert. Lokaler Nachweis auf Integrationskandidat: 538 Tests bestanden, 3 übersprungen; Query-Summe 1062 → 286 (−73,1 %), sechs gemessene Routen warm p95 <100 ms, Ruff-Analyse 1208 → 1135. Das ist kein repräsentativer Host-/Browser-Lastnachweis; Browser-Wasserfall, authentifizierter Lastmix und abschließende #180/#68/#141-Qualifikation bleiben offen. Implementierungsreihenfolge erfüllt; keine fachliche Abnahme oder Gate-Freigabe.

Auftraggeberentscheidung 16.12.2026: Die bestehende Rollenverwaltung ist die einzige operative Verwaltung zusätzlicher Portalrollen und Vereinsfunktionen (Role.office_hint). Mitgliedschaft bleibt auch ohne E-Mail/Onlinekonto vollständig abbildbar; ohne Onlinekonto keine zusätzliche technische Rolle oder Einzelrechte. Für zusätzliche Portalrollen ist zunächst ein aktiviertes, geeignetes Onlinekonto mit eindeutiger verifizierter E-Mail erforderlich; bestehende Autorisierungs-, MFA-, Delegations- und Objektprüfungen bleiben maßgeblich. Keine fiktiven Konten. Mitgliedschaftstyp und satzungsmäßige Rechte bleiben davon unberührt. Rollenname/Funktionshinweis ist weder ein Wahlbeschluss noch eine automatische Rechtevergabe. Keine separate Amtsverwaltung im MVP; tatsächliche satzungsmäßige Amts-/Wahlhistorie ggf. anhand bestätigter Anforderungen später integrieren, nicht aus technischen Grants rekonstruieren.

#43/B03 (Vorstandsdemo v0.9 verbindlich nachhalten): vorläufige Meldepflicht für Ehrenmitglieder ausdrücklich bestätigen oder korrigieren; Verhältnis zu ordentlicher/fördernder Mitgliedschaft B01 berücksichtigen. Auftraggeber 16.12.2026: ordentlich und vorläufig Ehrenmitglied Pflicht, passiv keine Pflicht; Nachmeldungen durch Mitglied und berechtigte Verwaltung nach Frist möglich. Erinnerungen bei Anlage und standardmäßig sieben Tage vor Frist. B03 bleibt offen für Ehrenmitglieder/Verbandsgruppen; B04 für endgültige Stichtage und Folgeprozesse. Keine Änderung der Graph-Gates.

#43 lokale Tests und UI laut Auftraggeber auf c1c3710 erfolgreich; Merge/CI bewusst zurückgestellt. #44 gestapelt auf diesem Stand: geschützte persönliche und gemeinschaftliche PDF-Dokumente, separate Berechtigungen, versionierte Entwürfe/Freigabe, Rücknahme, Audit und private Downloads. Laufzeit-, Sicherheits-, Browser- und Ressourcenabnahme offen. Keine Produktivfreigabe.

#44 Owner-Nacharbeit: eigene und gemeinschaftliche Dokumente getrennt sichtbar, gezielte persönliche Uploads sofort bereitgestellt, gemeinschaftliche Freigabe unverändert. PDF-Validator erlaubt übliche anklickbare Web-/Mail-Links (Word-Export), aktive/automatische Funktionen weiterhin blockiert. Lokale Abnahme offen.

#44 Owner bestätigt optische Abnahme der Völkerdiagramme auf 3b9ae5f; kumulativer lokaler Test-/CI-Nachweis weiter offen. #86 gestapelt: freiwilliges öffentliches Mitgliederprofil mit Feldfreigaben, gespeicherter Vorschau, Widerruf, isolierter Bildablage, privatem Einwilligungsaudit und gemeinsamem öffentlichem Projektor. Keine Produktivfreigabe; lokale Abnahme offen.

#86 Owner-Nacharbeit: öffentliche Profilpflege ohne redundante Feldfreigabeschalter, nur globale Freigabe/Bestätigung und optionale öffentliche Werte. Bestehende Freigaben bleiben erhalten, keine automatische Übernahme privater Stammdaten. Lokale Abnahme offen.

#86 optische Abnahme durch Owner auf b20e480; kumulativer Testnachweis offen. #61 auf diesem Stand gestapelt: providerneutrale Forderungs-/Zahlungsbasis, Centbeträge, idempotente Referenzen, Zuordnungen, Korrekturen, freie Guthaben, Rückbuchungen und Quarantäne für abweichende verifizierte Captures. Nur interne Fach-API; keine echten Zahlungen, keine Oberfläche bis fachlicher Adapter. Laufzeit-, Parallelitäts- und unabhängige Sicherheitsabnahme offen.

#61 auf 9fc5ed4 als nächster Stapelstand; lokale Test-/Reviewnachweise nicht impliziert. #92: Beitragskatalog, getrennte Verbandsgruppen, versionierte Tarife und 2027-Entwurf aus dokumentierter Quelle. Keine Aktivierung, keine Forderungen, keine automatischen Gruppenzuweisungen. #93 baut die Bedienoberfläche und Freigabe auf diesem Modell auf; #94 die Mitgliedsabrechnung. B01–B04/B09 bleiben offen.

#93 Owner-Korrektur 16.12.2026: Beitragsmatrix je vorhandenem Mitgliedschaftstyp statt separater Verbandsgruppenverwaltung, direkte Betragseingabe und optionale Checkboxen, kompakte Rahmendaten und verständliche Quellen. Alt-Gruppenpositionen nur Referenz; #94 nutzt Typmatrix, unbekannte passive/Ehren-Verbandsbeträge bleiben B02/B03. Keine Änderung der Graph-Abhängigkeiten; lokale Abnahme erneut erforderlich.

#93 16.12.2026: Vorsitzender nennt sechs Standardbeiträge. fees.0004 und Beitragsmatrix aktualisiert, historische Zusatzbeiträge deaktiviert. B02/B04: formale Freigabe/Fristen bleiben offen; #94 passive Völkerfreiheit ohne künstliche Nullmeldung behandeln. Ehren-IVR und Völkerabgaben siehe MEMBERSHIP_FEES.md. Keine Änderung der Graph-Gates.

#93 IVR 2027: sechs Pflichtbeiträge plus sieben freiwillige Zusatzangebote in zwei exklusiven Gruppen, Standard keine Wahl; #94 Mitgliederwahl, Offline-Erfassung, Nachweis/Änderungen; #95/#96 Verbandsmeldung/Abführung. B01/B02 Ehrenstatus/Rechtsschutz, B04 interne vs. externe Fristen. Keine Graphänderung.

#93 Ehrenmitgliedschaft: vier Standardtypen, zwei Ehrenvarianten, vorhandene Identität erhalten; Vorschlag Tarifmatrix und Versicherungsberechtigung, B01/B02 IVR/DIB-Anerkennung vor Freigabe. #94 Nullbetrag, Plausibilitäts-/Nachweisprüfung und dokumentierte Typwechsel; #43 Meldegrundregel für neuen Typ nein. Keine Graphänderung.

Auftraggeberentscheidung #89 (16.12.2026): separate Freigabe für Mitgliedschaftstypregeln entfällt; direkte versionierte Speicherung mit Verwaltungsrecht, Wirksamkeitsdatum, Historie/Audit und unverändertem Local-only-/MFA-Guard. Alte Entwürfe nicht aktivieren, Alt-Freigaberecht nicht aufwerten, Dashboard-Aufgaben/Arbeitsliste entfallen. Keine Änderung der Graphabhängigkeiten, B01–B09 oder G1–G5 und keine Produktionsfreigabe.

## Auftraggeber-Priorisierung 16.12.2026: manuelle Finanzen und allgemeine Sammelbestellungen
- #62 (v0.3) manuelle Überweisung/Barzahlung, Zuordnung, Guthaben, Spenden, Rückbuchungen und Erstattungsnachweis auf #61, ohne Provider.
- #95-base (v0.3 nach #94/#62/#47/#41/94-hardening): persönliche Beitragsübersicht, detaillierte PDF-Abrechnung, idempotente automatische Benachrichtigung für Erst-/Korrekturabrechnung, Offline-/Fehlerfälle und offene Beiträge. #95 (v0.4) konfigurierbare Zahlungserinnerungen und vollständige manuelle Nachhaltung. #96-base (v0.3 nach #95-base): stichtagsbezogene Verbands-/Versicherungsmeldeliste, Nachmeldedifferenzen, Empfänger-/Positionssummen und separate Abführungsübersicht; #96 (v0.6) vollständige Soll/Ist-Abführung, Export und Abgleich mit #67. Keine automatische externe Übermittlung/Zahlung.
- #53–57 (v0.5) allgemeine Sammelbestellungen: Winterfutter, Gläser, Rähmchen, Mittelwände, Imkereibedarf, zugelassene Tierarzneimittel soweit Abgabe/Bestellung im jeweiligen Fall zulässig. Frei pflegbare Artikel, Kategorien, Einheiten, Lieferanten und mehrere Produkte pro Kampagne; keine hartcodierten Warengruppen. Bestellabschluss und Abholung mit manueller Zahlung möglich. #64–67 bleiben core; Lieferantenbestellung/Kassenübersicht nutzen #62 statt Provider-Abgleich.
- #58/#59/#60/#63 (PayPal und automatisierter Provider-Abgleich) und #126 (Bankumsatzimport CSV/CAMT) sind v1.2.0/later nach #77, kein Go-live-Blocker. #127-core bleibt v0.6 unabhängig vom Import. #68/G3 prüfen weiterhin vollständigen manuellen Finanzablauf, Berechtigungen, Dubletten, Summen, Kassenabgleich, Korrekturen und fachliche Freigabe. Spätere Provider-/Importmodule brauchen eigene Sicherheits-/UAT-/Live-Freigaben; SEPA bleibt v1.3. Keine Echtbetriebsfreigabe durch diese Umpriorisierung.

## Verbindlicher Finanzhärtungsmeilenstein (Auftraggeber 16.12.2026)

P0 = zwingend vor produktivem Finanzbetrieb; Entwicklungsabnahme ausschließlich synthetisch, B01–B09 und G1–G5 bleiben offen. Kein Haken allein aufgrund eines Commits. Die Teilmeilensteine sind verbindliche Abhängigkeiten, nicht bloße Wunschliste. [Abschlussnachweis #182](https://github.com/DerBunman/imkerverein/issues/182).

| Phase | Arbeitspaket / Roadmap-ID | Release | Abnahmeumfang |
|---|---|---|---|
| 1 | #61/#62, 62-hardening | v0.3.0 | Freies Guthaben/älteste Fälligkeit, Teil- und Mehrfachzahlung, explizite Abweichung, Vorschau für Altbestände, Dublettenerkennung, Zuordnung/Rücknahme, belegte Storno/Refunds, Überzahlung nach Korrektur, kein Spendenverbrauch |
| 2 | #93/#94, 94-hardening | v0.3.0 | Unterjährige Aufnahme, Jugend-/Ehren-/Passivregeln, Typ-/Tarif-/Versicherungskorrektur, Austritt/Tod/Ausschluss, Rückstand und Zugang zur eigenen Abrechnung, kurze eindeutige Referenzen |
| 3 | #95-base / #95 | v0.3 / v0.4 | Konfigurierbare Bankdaten, vollständiges Beitragskonto, historische PDF-Versionen, Zustellung/Status/Wiederholung/offline, Erinnerungen vor/nach Fälligkeit |
| 4 | #96-base / #96 | v0.3 / v0.6 | Personenbezogene Meldeliste, Ämter, Fristen, Nachmeldedifferenzen, Empfänger/Abführungsweg, Soll/Ist, Verbandsrechnung, Kreisrückvergütung, Belegkorrektur |
| 5 | #66-cash/#67/#127-core/#124/#182 | v0.6.0 | Manuelle Bank-/Barkasse, sonstige Einnahmen/Ausgaben, Belege, Transfers, Abschluss/Wiedereröffnung, zwei Rechnungsprüfer, vollständiger Export, Integritätsprüfungen, Jahresablauf-E2E, Restore/Review |

#62-hardening folgt auf #62 und #94 (bereits integrierte Abrechnungsbasis), #94-hardening darauf; #95-base setzt beide voraus. #49/#78 nach #96-base, #53 nach #95/#96-base. Vollständige Kassen-/Verbandsabnahme v0.6 nach Bestellabwicklung; kein künstlicher Zyklus. #182 ist core und direkte Voraussetzung für #68, G3 und G4. #68 bleibt zunächst synthetischer Vorführstand; nach Vorstandsbeschlüssen betroffene Finanznachweise wiederholen. Keine Vorziehung von #58–60/#63/#126 (v1.2) oder #135 (v1.3). Kein ERP/Vollbuchhaltungssystem oder neue Infrastruktur; Umfang ist nachvollziehbare manuelle Vereinsbuchführung und Abnahme nach Satzung §14.

Detailkriterien in #61/#62/#93–96/#66/#67/#124/#127/#182 und BUSINESS_RULES/PAYMENT_FLOW/TEST_CONCEPT. Priorität P1 (kurzer Verwendungszweck, Jahresvorlagen, komfortable Auswertungen) ebenfalls core, spätestens zum jeweiligen Teilmeilenstein. Fachlich ungeklärte Regeln als explizite Sperre/Prüffall, keine stillen Annahmen.

## UI-/UX-Konsolidierung

`ui-consolidation` ist verbindlicher Core-Meilenstein in v0.9.0 und Voraussetzung für `77-prep`. Die systemweite Umsetzung der UI-Q01–11 beginnt bereits im Entwicklungsbranch; die tatsächliche Abnahme einschließlich offener Nacharbeiten erfolgt vor Produktionsvorbereitung. Siehe [UI_CONSOLIDATION.md](UI_CONSOLIDATION.md).

Recovery #89/#94 (17.12.2026): unreferenzierte Mitgliedschaftstypen dauerhaft archivieren, Historie erhalten, Archivansicht schreibgeschützt; keine zusätzliche Freigabeaufgabe. Gemeinsame Filter- und Statusdarstellung sowie historische Tarif-Kopieraktion konsolidiert. Keine Änderung der Meilensteine, Abhängigkeiten oder fachlichen Finanzregeln; lokale Laufzeit-, Qualitäts- und Browserabnahme vor Merge erforderlich.

## Benutzeranleitung und Demo-Instanz (#208, v0.9.0)

#208 ist als Core-Aufgabe in v0.9.0 aufgenommen (`depends: 68`); `77-prep` setzt #208 zusätzlich voraus, und L-12 umfasst #208. Die Anleitung umfasst ein vollständiges Mitglieder-PDF (alle normalen Mitgliedsfunktionen: Anmeldung/Konto, Nachrichten, Dokumente, Völker/Jahresmeldungen, Beiträge, Termine, Geräte, Sammelbestellungen) sowie geschlossene Funktions-PDFs je Verwaltungsfunktion (Geräteverwaltung, Sammelbestellungen, Redaktionssystem, Termine, Mitgliederverwaltung, Rollen/Rechte, Finanzen, Vereinsauftritt, Dokumente, Rundschreiben, Jahresablauf/Völkermeldungen), erzeugt aus `funktionen.json`, mit idempotent befüllbarer lokaler Demo-Instanz (IV-Brohltal-Branding, Theme A, `DEV_ANNUAL_DATE=2027-01-02`, synthetische Daten). Die Pflege ist über R23 und `tests/test_anleitung_demo.py` abgesichert. Keine Rollen-PDFs mehr, keine Änderungen an `src/`, keine Produktion und keine CI-Änderungen. Weitere Funktionen folgen erst nach ausdrücklicher Owner-Freigabe. Für die Dokumentation werden ausschließlich DeepSeek-Agenten verwendet. Siehe `docs/anleitung/README-AGENTEN.md` und `docs/agents/DECISIONS.md`.

## Ergebnisoffene Repository-Prüfung 2026-12-27

Die unabhängigen Prüfungen (DeepSeek Flash MAX und OpenAI Sol) sowie Gegenprüfung/Besprechung sind in [`docs/audits/2026-12-27-pruefung-flash.md`](audits/2026-12-27-pruefung-flash.md), [`docs/audits/2026-12-27-pruefung-sol.md`](audits/2026-12-27-pruefung-sol.md) und [`docs/audits/2026-12-27-pruefung-besprechung.md`](audits/2026-12-27-pruefung-besprechung.md) dokumentiert. Die daraus abgeleiteten Aufgaben stehen in [`docs/audits/2026-12-27-pruefung-aufgaben.md`](audits/2026-12-27-pruefung-aufgaben.md).

Die 22 Aufgaben sind in `roadmap.json` als **optionale** v0.9.0-Knoten (`audit-*`) aufgenommen, um die Owner-Entscheidung über Umfang und Umsetzung abzubilden; die bestehenden Gates werden dadurch **nicht** verändert. **Owner-Freigabe 2026-12-28 (Grill):** Alle 22 Aufgaben werden im Integrationsbatch auf Branch `feature/255-audit-2026-12-27` und Tracking-Issue #255 umgesetzt; Merge/Deployment bleiben separat offen (siehe `docs/agents/DECISIONS.md`, Eintrag 2026-12-28). Sicherheitsrelevante Aufgaben (AUD-01, AUD-02, AUD-17, AUD-18, AUD-19) haben kein öffentliches GitHub-Issue und werden über GitHub Private Vulnerability Reporting bzw. vertraulich beim Owner verfolgt. Nicht-geheime Aufgaben sind als Issues #238–#254 angelegt; kritische Aufgaben sind mit `needs-independent-review` gekennzeichnet. Nichts davon ist umgesetzt oder abgenommen.

| Audit-ID | Issue | Priorität | Kritisch (R28) | Kurzbeschreibung |
|---|---|---|---|---|
| AUD-01 | vertraulich | hoch | ja | Zentrale MFA-Frische für Finanzmutationen gemäß Aktionsmatrix |
| AUD-02 | vertraulich | mittel | ja | Finanzexport-Schutzgrenze, Vertrag und Widerrufstest |
| AUD-03 | [#238](https://github.com/DerBunman/imkerverein/issues/238) | mittel | ja | orders.0009: Bestandsprüfung und Upgrade-Test |
| AUD-04 | [#239](https://github.com/DerBunman/imkerverein/issues/239) | mittel | ja | Bestellvorschau/CSV: Materialisierung messen und reduzieren |
| AUD-05 | [#240](https://github.com/DerBunman/imkerverein/issues/240) | mittel | ja | orders/services.py fachlich schneiden |
| AUD-06 | [#241](https://github.com/DerBunman/imkerverein/issues/241) | niedrig | ja | Kanonische Digest-Serialisierung teilen |
| AUD-07 | [#242](https://github.com/DerBunman/imkerverein/issues/242) | mittel | ja | Komplexitäts-Hotspots Mitglieder-/Beitragsberichte |
| AUD-08 | [#243](https://github.com/DerBunman/imkerverein/issues/243) | mittel | ja | Komplexitäts-Hotspots Events/Geräte/Kassenbuch |
| AUD-09 | [#244](https://github.com/DerBunman/imkerverein/issues/244) | mittel | ja | editor_context im CMS zerlegen |
| AUD-10 | [#245](https://github.com/DerBunman/imkerverein/issues/245) | mittel | ja | Geräte-Großdateien schneiden |
| AUD-11 | [#246](https://github.com/DerBunman/imkerverein/issues/246) | mittel | ja | payments/finance_integrity.py schneiden |
| AUD-12 | [#247](https://github.com/DerBunman/imkerverein/issues/247) | mittel | ja | fees/association_views.py + membership_reports.py schneiden |
| AUD-13 | [#248](https://github.com/DerBunman/imkerverein/issues/248) | mittel | ja | orders/selectors.py, admin_views.py, models.py prüfen |
| AUD-14 | [#249](https://github.com/DerBunman/imkerverein/issues/249) | mittel | ja | website/portal.py + fulfillment/services.py schneiden |
| AUD-15 | [#250](https://github.com/DerBunman/imkerverein/issues/250) | niedrig | ja (Rechte-/Policy-Kandidaten) | Unreferenzierte Top-Level-Definitionen prüfen/bereinigen |
| AUD-16 | [#251](https://github.com/DerBunman/imkerverein/issues/251) | niedrig | nein | Format-/E501-Policy entscheiden und dokumentieren |
| AUD-17 | vertraulich | niedrig | ja | E-Mail-Wechsel-Pfad in Django-Logredaktion ergänzen |
| AUD-18 | vertraulich | niedrig | ja | HTML-CSP-Enforcing qualifizieren und einführen |
| AUD-19 | vertraulich | niedrig | ja | pg_hba.conf begrenzen oder Netzabhängigkeit dokumentieren/testen |
| AUD-20 | [#252](https://github.com/DerBunman/imkerverein/issues/252) | mittel | nein | Doku-Widersprüche B06/Architektur/Benchmark bereinigen |
| AUD-21 | [#253](https://github.com/DerBunman/imkerverein/issues/253) | niedrig | nein | Kerndokumente strukturieren, historische Blöcke verlagern |
| AUD-22 | [#254](https://github.com/DerBunman/imkerverein/issues/254) | niedrig | nein | CI-/Pilot-Überschneidung nur nach Messung bewerten |

Offene Owner-Entscheidungen aus der Prüfung (FIN-01-Aktionsmatrix, SOL-S01-Exportvertrag, Umgang mit Sicherheitsbefunden, E501-Policy, Umfang der Großdateien-Schnitte) stehen in [`docs/audits/2026-12-27-pruefung-aufgaben.md`](audits/2026-12-27-pruefung-aufgaben.md) und [`docs/agents/DECISIONS.md`](agents/DECISIONS.md). Die Besprechung protokolliert den offenen Komplexitätsnoten-Widerspruch (Flash 4, Sol 3) ungeglättet.
