# Agentenregeln — Übersicht und Pflichtlektüre

Diese Datei beschreibt, wann welche Regeldatei geladen wird und welche Quellen je Aufgabentyp Pflichtlektüre sind. Die Kernregeln stehen in [`AGENTS.md`](../../AGENTS.md); die Rangordnung der Quellen dort in [R2](#R2). Datierte Owner-Beschlüsse und zeitgebundene Ausnahmen stehen ausschließlich in [DECISIONS.md](DECISIONS.md).

## Ladetabelle

| Datei | Inhalt | Wann laden |
|---|---|---|
| [`AGENTS.md`](../../AGENTS.md) | Kernregeln R1–R32: Quellen/Eskalation, Freigaben, Ehrlichkeit, Sicherheit, Workflow, Review/Modelle, Projektausrichtung/Lizenzen/Betrieb | Immer |
| [DOMAIN_RULES.md](DOMAIN_RULES.md) | Vereins- und Beitragsinvarianten, Fachregeln, Audits, Manual finance first, Finanzhärtung, Audit-Invarianten | Bei Fachdomäne (Mitglieder, Beiträge, Finanzen, Verbände) |
| [UI_ACCEPTANCE.md](UI_ACCEPTANCE.md) | Visuelle Qualität, progressive Interaktion, OpenCode Browse | Bei jeder UI-Änderung und UI-Abnahme |
| [CI_AND_TESTS.md](CI_AND_TESTS.md) | CI-Kadenz, Test-Effizienz, Renovate-Bezug, Runtime-CVE, Multiarch | Bei CI-, Test-, Security-, Abhängigkeits- und Release-Arbeit |
| [PERFORMANCE_AND_CODE.md](PERFORMANCE_AND_CODE.md) | Performance, Wartbarkeit, lokale Abnahme, Aufgaben-Sichtbarkeit, Qualitätsprüfung | Bei Code-, Performance-, Dashboard- und Abnahme-Arbeit |
| [OPERATIONS_AND_HOSTING.md](OPERATIONS_AND_HOSTING.md) | Low-cost Hosting, Persistenz, Updates, Betriebs- und Konfigurationsdokumentation | Bei Hosting-, Deployment-, Migrations-, Betriebs-, Backup-/Restore- und Abhängigkeitsarbeit |
| [PROJECT_ALIGNMENT.md](PROJECT_ALIGNMENT.md) | Primäre Ausrichtung auf den Imkerverein Brohltal, sekundäre Open-Source-Nachnutzung, KISS/YAGNI, Lizenz- und Asset-Grenzen | Bei fachlichen/architektonischen Entscheidungen, Lizenz-/Inhaltsfragen, öffentlichen Beiträgen und Projekt-/README-/Roadmap-Änderungen |
| [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md) | Aktuelle Modell- und Reviewpolitik, Provider-Allowlist, Fallback-Grenzen, Werkzeuge/Doku, Messregel, offene Punkte | Bei Delegation, Modellwahl, Review-, Tool- und Doku-Fragen |
| [models.allowlist](models.allowlist) | Zulässige, verbotene und derzeit deaktivierte Modell-IDs | Bei Modellwahl und Prüfung der Modellkonfiguration |
| [DECISIONS.md](DECISIONS.md) | Datiertes Beschlussprotokoll des Owners, zeitgebundene Ausnahmen, offene Entscheidungen | Bei Auslegung von Owner-Entscheidungen, Zeitbezügen und Widersprüchen |
| [MIGRATION_MAP.md](MIGRATION_MAP.md) | Nachweis der früheren Aufteilung und der neuen Kernregel-IDs R1–R32 | Einmalige Migration/Nachprüfung |
| [README.md](README.md) | Diese Übersicht, Pflichtlektüre und Durchsetzungsverweis | Beim Start |
| docs/PERFORMANCE_GUIDELINES.md | Performance-Standards | Bei Code-, Performance- und Dashboard-Arbeit (zusätzlich zu den Agentenregeln) |
| docs/LASTENHEFT.md, docs/PFLICHTENHEFT.md, docs/BUSINESS_RULES.md, docs/ROADMAP.md, docs/ARCHITECTURE.md, docs/DATA_MODEL.md, relevante ADRs, zugewiesenes Issue | Fachliche Quellen und Rangordnung gemäß R2 | Nur nach Aufgabenbezug/Quellenrangordnung und Ladetabelle, nicht mehr pauschale Basis-Pflichtlektüre |

Durchsetzungsübersicht je Kernregel (heute erzwungen oder nur Prosa, plus Vorschläge): [Inventar und Durchsetzung](../audits/2026-12-20-agentenregeln-inventar.md#durchsetzung-der-kernregeln).

<a id="R1"></a>
## Basis-Pflichtlektüre (alle Aufgabentypen)

Vor jeder Aufgabe lesen: `AGENTS.md` (Kernregeln), `docs/CODE_QUALITY.md`, `docs/LOCAL_DEVELOPMENT.md` und das aufgabentypbezogene Dokument gemäß der folgenden Tabelle. Weitere Fachquellen nur nach Ladetabelle bzw. Aufgabenbezug laden.

## Pflichtlektüre nach Aufgabentyp

| Aufgabentyp | Zusätzliche Pflichtlektüre |
|---|---|
| Fees/Payments | docs/BUSINESS_RULES.md, docs/MEMBERSHIP_FEES.md, docs/PAYMENT_FLOW.md, docs/MODULE_CONTRACTS.md, docs/agents/DOMAIN_RULES.md, docs/agents/PERFORMANCE_AND_CODE.md |
| Members/Permissions | docs/PERMISSION_MODEL.md, docs/BUSINESS_RULES.md, docs/MODULE_CONTRACTS.md, docs/agents/DOMAIN_RULES.md |
| UI | docs/UI_GUIDELINES.md, docs/agents/UI_ACCEPTANCE.md, docs/agents/PERFORMANCE_AND_CODE.md |
| CI/Security | docs/agents/CI_AND_TESTS.md, docs/SECURITY_CONCEPT.md, docs/TEST_CONCEPT.md, docs/RELEASE_GATES.md, docs/CI_SECURITY.md, docs/SECURITY_FINDINGS_REVIEW.md |
| Docs-only | Die geänderten Dokumente, docs/ROADMAP.md (falls Roadmap berührt), docs/CODE_QUALITY.md, docs/LOCAL_DEVELOPMENT.md |
| Deploy/Betrieb | docs/OPERATIONS.md, docs/agents/OPERATIONS_AND_HOSTING.md, docs/index.md, docs/adr/0007-low-maintenance-updates.md, docs/RELEASE_GATES.md |
| Projektausrichtung/Lizenz/öffentliche Inhalte | docs/agents/PROJECT_ALIGNMENT.md, ASSET-LICENSES.md, README.md, CONTRIBUTING.md, SECURITY.md |
| Delegation/Modellwahl/Werkzeuge | docs/agents/MODELS_AND_PROVIDERS.md, docs/agents/models.allowlist |
| Agentenregeln/Governance | docs/agents/DECISIONS.md, docs/agents/MIGRATION_MAP.md, docs/audits/2026-12-20-agentenregeln-inventar.md |

<a id="R2"></a>
## Quellenrangordnung und Eskalation

Rangordnung: LASTENHEFT (Was), PFLICHTENHEFT (Wie), BUSINESS_RULES (bestätigte/offene Fachregeln), PERMISSION_MODEL (Autorisierung/MFA), UI_GUIDELINES (UI), MODULE_CONTRACTS (Schnittstellen), RELEASE_GATES (Freigaben), ROADMAP/roadmap.json (Reihenfolge/Umfang), Issues (Fortschritt/Akzeptanz). ADRs bewahren Entscheidungen; spätere genehmigte Änderungen haben Vorrang. Widersprüche oder fehlende Entscheidungen werden gemäß R3 eskaliert; datierte Ausnahmen und Beschlüsse stehen in [DECISIONS.md](DECISIONS.md), nicht in den Dauerregeln.

<a id="R4"></a>
## Roadmap- und Dokumentkonsistenz

Nach Änderungen am Roadmap-Graphen ist `python3 docs/tools/validate_roadmap.py --self-test` auszuführen. Regel-ID-/Dokumentkonsistenz und Modellregeln werden lokal mit `make check-agent-rules` geprüft (`validate_agent_rules.py`, `validate_agent_models.py`; siehe R29); `make check-agent-rules` ist in `make check`/`make check-all` eingebunden.

<a id="R9"></a>
## Ehrlichkeit und Nachweise

Niemals Tests, Prüfungen, Prüfer, Unabhängigkeit, Screenshots oder Dokumentationsnachweise erfinden oder behaupten. Ausgeführte und nicht ausgeführte Prüfungen, unbekannte Messwerte und offene Nachweise werden ausdrücklich so benannt; Einzelheiten zu Delegation und Werkzeugen stehen in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

<a id="R10"></a>
## Daten- und Geheimnisschutz

Keine Secrets, Zugangsdaten, echten Mitglieds-, Zahlungs- oder Produktionsdaten in Logs, Quellcode, Fixtures oder Agentenaufträgen; nur freigegebene Quellcodes, Dokumentationen und synthetische Testdaten verwenden, keine unlizenzierten Website-Bilder oder personenbezogenen Daten übernehmen. Provider- und Datenumfangregeln stehen in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

<a id="R19"></a>
## Sprache

UI und fachliche Dokumente werden auf Deutsch geschrieben; Code, Bezeichner, Commands und Commit-Messages (Conventional Commits) bleiben Englisch.

<a id="R20"></a>
## Branch- und Issue-Workflow

Ein Issue pro Branch `feature/<issue>-<slug>`, außer ausdrücklich owner-freigegebenen Integrationschargen mit getracktem Umfang. Vor Beginn Abhängigkeiten, Akzeptanzkriterien und Scope prüfen; Fremdes außerhalb des Scopes lassen. Zeitgebundene Branch-Ausnahmen stehen in [DECISIONS.md](DECISIONS.md).

<a id="R23"></a>
## Dokumentation und Architektur

Änderungen werden mit Dokumentation, Migration Notes und bei Betriebs-/Konfigurationsbezug mit der Administrator-Dokumentation begleitet; Architekturentscheidungen werden in ADRs festgehalten. Architektur- und Fachregeln dürfen nicht eigenmächtig geändert werden. Betriebsrelevante Änderungen beachten R32 und [`docs/index.md`](../../docs/index.md).

**Mitgliederanleitung (`docs/anleitung/`):** Wird eine mitgliedersichtliche Seite, ein Portaltext, eine Rolle, ein Demo-Datensatz, ein Gerät, eine Sammelbestellung, ein Termin, eine Nachricht, ein Dokument, eine Finanz- oder Verwaltungsfunktion oder ein relevanter Screenshot geändert, sind die betroffenen Dateien unter `docs/anleitung/kapitel/` (Mitglieder) bzw. `docs/anleitung/funktionen/` (geschlossene Funktions-PDFs) sowie bei offenen Vorstands-/Vereinsentscheidungen oder Freigabegates `docs/anleitung/entscheidungen/vorstand.tex`, die Funktionsmatrix `docs/anleitung/funktionen.json`, das Screenshot-Manifest `docs/anleitung/screenshots.yml`, die Demo-Daten (`devtools/demo-data.json`, `devtools/seed_demo.py`) und die zugehörigen Tests im selben Arbeitspaket zu aktualisieren. Verbindlicher Stil-, Aufnahme- und Buildvertrag ist [docs/anleitung/README-AGENTEN.md](../anleitung/README-AGENTEN.md): gleiche Schrift-/Farbwelt, feste Screenshot-Größen (1280×800 bzw. 360×800), keine Demo-Hinweise in Screenshots, keine Geheimnisse, Du-Form mit großgeschriebenen Anredeformen, endanwenderverständliche Schritt-für-Schritt-Erklärungen ohne URL-Pfade oder englische Rechtebezeichnungen (Berechtigungen auf Deutsch, sichtbare Schaltflächenbezeichnungen, passender Screenshot je Schritt), ein vollständiges Mitglieder-PDF und je eine in sich geschlossene, ausführliche Funktionsanleitung ohne erneute Einladungs-/Login-Erklärung. Für die Dokumentation werden ausschließlich DeepSeek-Agenten verwendet. `make -C docs/anleitung pdf` baut das Mitglieder-PDF, Einzelkapitel und alle Funktions-PDFs; `python3 devtools/capture_anleitung.py` erzeugt die Screenshots reproduzierbar aus der lokalen Demo. Jede neue oder geänderte mitgliedersichtliche Funktion braucht eine Zuordnung in `funktionen.json` und eine passende Ausgabe unter `ausgaben/`; die Tests unter `tests/test_anleitung_demo.py` prüfen Matrix, Assets, Manifest, Stilregeln und Funktionsumfang. Die Pflege ist Teil der Abnahme und wird nicht durch „später dokumentieren“ ersetzt; bei bewusst nicht aktualisierten Kapiteln ist der Grund im selben Arbeitspaket zu dokumentieren.

## Projektausrichtung und Betrieb

Die verbindliche Priorisierung auf den Imkerverein Brohltal, die sekundäre Open-Source-Nachnutzung, KISS/YAGNI sowie die Lizenz- und Assetgrenzen stehen in [PROJECT_ALIGNMENT.md](PROJECT_ALIGNMENT.md) (R30/R31). Betriebs- und Konfigurationsdokumentation sowie administrative Werkzeuge folgen [OPERATIONS_AND_HOSTING.md](OPERATIONS_AND_HOSTING.md#R32) (R32).

## Offene Punkte

Unbelegtes automatisches Fallback- und Rückwechselverhalten (Rate-Limit/Rückwechsel), der reale Provider-Fallback-Test und der Stand globaler OpenCode-Agentendefinitionen gegenüber der Modell- und Reviewpolitik sind in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md#offene-punkte) und [DECISIONS.md](DECISIONS.md) als offen dokumentiert. Das GitHub-Label `needs-independent-review` wurde angelegt; Branch-Protection für `main` wurde gemäß dem dokumentierten Owner-Entscheid aktiviert (siehe [DECISIONS.md](DECISIONS.md)). Die Projektausrichtung, Lizenz-/Assetregeln und die CI-Ausführung auf kostenlosen Standard-Runnern sind durch den dokumentierten Owner-Beschluss in R30–R32 sowie R8/R22 verankert.
