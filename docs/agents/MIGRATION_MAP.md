# MIGRATION_MAP: Aufteilung der früheren AGENTS.md

Nachweis der migrationsbedingten Aufteilung der `AGENTS.md` (Stand vor der Neustrukturierung, 4.917 Wörter auf `feature/49-calendar`). Jede Regel ist in genau einer Zieldatei wiedergefunden; Entscheidungen und temporäre Statusaussagen sind an ihren neuen Zielort verschoben.

| Abschnitt der alten AGENTS.md | Zieldatei | Vermerk |
|---|---|---|
| Source of truth (Leseliste) | docs/agents/README.md (Leseliste, Pflichtlektüre nach Aufgabentyp) | gekürzt |
| Source of truth (Rangordnung, ADRs, Widersprüche, Roadmap-Selftest) | AGENTS.md | unverändert |
| Workflow | AGENTS.md | unverändert |
| Security and quality | AGENTS.md | unverändert |
| Mandatory visual quality and UI acceptance (all modules) | docs/agents/UI_ACCEPTANCE.md | unverändert |
| Mandatory progressive interaction (all modules) | docs/agents/UI_ACCEPTANCE.md | unverändert |
| MCP, OpenCode Browse and technical documentation — lokale Agenten | docs/agents/MODELS_AND_PROVIDERS.md | unverändert |
| MCP, OpenCode Browse and technical documentation — Orchestrator-/MCP-Regeln | docs/agents/MODELS_AND_PROVIDERS.md | unverändert |
| MCP, OpenCode Browse and technical documentation — Modell-/Agentenwahl | docs/agents/MODELS_AND_PROVIDERS.md | unverändert |
| MCP, OpenCode Browse and technical documentation — OpenCode Browse | docs/agents/UI_ACCEPTANCE.md | unverändert |
| MCP, OpenCode Browse and technical documentation — Context7/Doku | docs/agents/MODELS_AND_PROVIDERS.md | unverändert |
| MCP, OpenCode Browse and technical documentation — Tool-Nichtverfügbarkeit/Untrusted Content | docs/agents/MODELS_AND_PROVIDERS.md | unverändert |
| Human approval gates | AGENTS.md | unverändert |
| Club domain invariants | docs/agents/DOMAIN_RULES.md | unverändert |
| Annual fees invariants | docs/agents/DOMAIN_RULES.md | unverändert |
| Low-cost hosting and local-first development | docs/agents/OPERATIONS_AND_HOSTING.md | unverändert |
| Persistent state and dependency updates — Renovate-Bullet | docs/agents/OPERATIONS_AND_HOSTING.md | unverändert |
| Persistent state and dependency updates — Persistenz/Upgrade-Bullet | docs/agents/OPERATIONS_AND_HOSTING.md | unverändert |
| Owner decision 2026-12-18 Runtime-CVE-Kadenz | docs/agents/DECISIONS.md; Regel in docs/agents/CI_AND_TESTS.md | Beschluss |
| Temporärer Satz „Release … currently blocked because …" | docs/RELEASE_GATES.md | temporär |
| Multiarch-Bullet | docs/agents/CI_AND_TESTS.md | unverändert |
| Historical workflow operational blocker | docs/agents/CI_AND_TESTS.md | unverändert |
| Temporary development CI cadence (ADR-0008, #140) | docs/agents/CI_AND_TESTS.md | unverändert |
| Temporärer Satz „#141 is a mandatory blocker before G4 …" | docs/RELEASE_GATES.md | temporär |
| Temporary Renovate development cadence (#152) | docs/agents/CI_AND_TESTS.md | gekürzt |
| Temporärer Satz „reassess before automerge/G4 (#138/#141)" | docs/RELEASE_GATES.md | temporär |
| Requirement consistency per work package | docs/agents/DOMAIN_RULES.md | unverändert |
| Fachliche Änderungsprotokolle (alle Module) | docs/agents/DOMAIN_RULES.md | unverändert |
| CI and test efficiency (mandatory, #158/#180) | docs/agents/CI_AND_TESTS.md | unverändert |
| Performance and maintainability (mandatory, #172–#180) | docs/agents/PERFORMANCE_AND_CODE.md | unverändert |
| CMS news validation evidence | docs/agents/PERFORMANCE_AND_CODE.md | unverändert |
| Permanent local-first and acceptance rules (all work packages) — übrige Bullets | docs/agents/PERFORMANCE_AND_CODE.md | unverändert |
| Owner decision 2026-12-18 Query-Budgets (in Bullet 107) | docs/agents/DECISIONS.md; Regel in docs/agents/PERFORMANCE_AND_CODE.md | Beschluss |
| Owner decision 2026-12-16 Rollenverwaltung/Offline-Mitglieder | docs/agents/DECISIONS.md | Beschluss |
| Actionable work visibility (mandatory for every feature) | docs/agents/PERFORMANCE_AND_CODE.md | unverändert |
| Owner decision 2026-12-16 eigene Profildatenanträge | docs/agents/DECISIONS.md | Beschluss |
| Owner decision 2026-12-16 gestapelte Feature-Branches | docs/agents/DECISIONS.md | Beschluss |
| Owner decision 2026-12-16 (#89) direkte transaktionale Speicherung | docs/agents/DECISIONS.md | Beschluss |
| Manual finance first (owner 2026-12-16) | docs/agents/DOMAIN_RULES.md; Protokolleintrag in docs/agents/DECISIONS.md | unverändert |
| Mandatory finance hardening (owner 2026-12-16, #182) | docs/agents/DOMAIN_RULES.md; Protokolleintrag in docs/agents/DECISIONS.md | unverändert |

## Neue Inhalte (nicht aus der alten AGENTS.md)

| Neuer Inhalt | Zieldatei | Vermerk |
|---|---|---|
| Aus Audit 2026-12-18 abgeleitete Invarianten (FIN-01/04/06/08/10/11) | docs/agents/DOMAIN_RULES.md; Hinweis in docs/agents/DECISIONS.md | Owner-bestätigt 2026-12-18 |
| Qualitätsprüfung vor Übergabe (`make quality-check`) | docs/agents/PERFORMANCE_AND_CODE.md; Protokolleintrag in docs/agents/DECISIONS.md | neu |
| Provider-Allowlist | docs/agents/MODELS_AND_PROVIDERS.md | Owner-bestätigt 2026-12-18 |
| Auswahlreihenfolge für Aufgaben | docs/agents/MODELS_AND_PROVIDERS.md | Owner-bestätigt 2026-12-18 |
| Unabhängiger Review / Messung statt Bauchgefühl | docs/agents/MODELS_AND_PROVIDERS.md | Bestandteil der bestätigten Modellregeln 2026-12-18 |
| `[skip ci]`-Klärung | docs/agents/DECISIONS.md; docs/RELEASE_GATES.md | beschlossen 2026-12-18 |
| Offene Entscheidungen | docs/agents/DECISIONS.md | 2026-12-18 entschieden (keine offenen) |
| Ladetabelle / Pflichtlektüre nach Aufgabentyp | docs/agents/README.md | neu |

## Neustrukturierung 2026-12-20: Kern-AGENTS.md und Regel-IDs

Die frühere Aufteilung oben bleibt als historischer Nachweis erhalten. Die Kernfassung `AGENTS.md` enthält nach der Nachbesserung die Regeln R1–R29 (unter 600 Wörter, je Regel höchstens etwa 25 Wörter); Details bleiben in den genannten Dateien und sind je Regel-ID verlinkt. Die vollständige Bestandsaufnahme jeder alten Regel mit Disposition und Durchsetzungsprüfung steht in [docs/audits/2026-12-20-agentenregeln-inventar.md](../audits/2026-12-20-agentenregeln-inventar.md).

| Kern-ID | Thema (Kurzfassung) | Detaildatei(en) |
|---|---|---|
| R1 | Pflichtlektüre und Ladetabelle | docs/agents/README.md |
| R2 | Quellenrangordnung und ADRs | docs/agents/README.md |
| R3 | Widersprüche eskalieren, Unbekanntes nicht erfinden | docs/agents/DOMAIN_RULES.md, docs/agents/DECISIONS.md |
| R4 | Roadmap-Selbsttest nach Graphänderung | docs/agents/README.md |
| R5 | Technische Doku, Context7/MCP, Untrusted Content | docs/agents/MODELS_AND_PROVIDERS.md |
| R6 | Menschliche Freigaben, Sandbox, sichere Alternativen | docs/RELEASE_GATES.md, docs/agents/DECISIONS.md |
| R7 | Automatisierungsgate und Release-Klassen | docs/RELEASE_GATES.md, docs/agents/CI_AND_TESTS.md |
| R8 | Keine CI-/Git-/Käufe-/Rechteänderungen ohne Freigabe | docs/agents/CI_AND_TESTS.md |
| R9 | Ehrlichkeit bei Nachweisen und Tests | docs/agents/README.md |
| R10 | Geheimnis-, Daten- und Fixture-Schutz | docs/agents/README.md |
| R11 | Keine falsche Unabhängigkeit/Prüferbehauptung | docs/agents/MODELS_AND_PROVIDERS.md |
| R12 | Deny by default, Autorisierung, Framework-Sicherheit | docs/agents/DOMAIN_RULES.md |
| R13 | Geld-, Transaktions- und Zahlungsintegrität | docs/agents/DOMAIN_RULES.md |
| R14 | Testpflichten und unveränderte Gates | docs/agents/CI_AND_TESTS.md |
| R15 | Abhängigkeiten, SBOM, CVE-Gate und Multiarch | docs/agents/CI_AND_TESTS.md |
| R16 | Barrierefreie UI und Portalmodul-Standards | docs/agents/UI_ACCEPTANCE.md, docs/UI_GUIDELINES.md |
| R17 | Fach- und Finanzregeln | docs/agents/DOMAIN_RULES.md |
| R18 | Performance, Wartbarkeit und Betrieb | docs/agents/PERFORMANCE_AND_CODE.md, docs/agents/OPERATIONS_AND_HOSTING.md |
| R19 | Deutsch für UI/Fachdoku, Englisch für Code/Commits | docs/agents/README.md |
| R20 | Branch-/Issue-Workflow und Scope | docs/agents/README.md |
| R21 | Inspizieren, Plan, Umsetzung, Review, Restrisiken | docs/agents/PERFORMANCE_AND_CODE.md |
| R22 | Lokale Prüfungen und einzige PR-CI | docs/agents/PERFORMANCE_AND_CODE.md |
| R23 | Doku, Migration Notes, ADRs, keine Regeländerung | docs/agents/README.md |
| R24 | Keine Selbst-Freigabe; Parallelisierung/Migrationen | docs/agents/DECISIONS.md |
| R25 | Zeitgebundenes nur in DECISIONS | docs/agents/DECISIONS.md |
| R26 | Orchestrierung nur DeepSeek Flash, Standardmodell, nie OpenAI | docs/agents/MODELS_AND_PROVIDERS.md |
| R27 | OpenAI-Einsatz, Kontingentprobe, Messung | docs/agents/MODELS_AND_PROVIDERS.md |
| R28 | Review kritisch/nichtkritisch, ohne OpenAI offen, Vorreview | docs/agents/MODELS_AND_PROVIDERS.md |
| R29 | Verbotene Modelle, Eskalation/Fallback, Allowlist-Prüfung | docs/agents/MODELS_AND_PROVIDERS.md, docs/agents/models.allowlist |
| R30 | Primäres Ziel Imkerverein Brohltal, sekundäre Open-Source-Nachnutzung, KISS/YAGNI, keine spekulative Generalisierung | docs/agents/PROJECT_ALIGNMENT.md |
| R31 | AGPL-3.0-or-later, Asset-/Lizenzgrenzen, keine erfundenen Rechte, keine Secrets/personenbezogenen Daten in öffentlichen Artefakten | docs/agents/PROJECT_ALIGNMENT.md, ASSET-LICENSES.md |
| R32 | Betriebs-/Konfigurationsdokumentation, Backup/Restore/Migrationsbewertung, sichere administrative Werkzeuge, kein Betriebswissen nur in KI-Sessions | docs/agents/OPERATIONS_AND_HOSTING.md |

### Zusammenführung der früheren Modell-/Reviewregeln

Die erste Fassung hatte R26–R34 getrennt; die Nachbesserung zieht sie auf vier Modell-/Reviewregeln zusammen. Kein Inhalt entfällt, die Details stehen weiterhin in `docs/agents/MODELS_AND_PROVIDERS.md`.

| Frühere ID | Inhalt | Heutige Kern-ID | Detailziel |
|---|---|---|---|
| R26 | Orchestrierung nur DeepSeek Flash, nie OpenAI | R26 | MODELS_AND_PROVIDERS.md#R26 |
| R27 | Standardmodell, OpenAI-Einsatz, Provider-Auswahl | R26, R27, R29 | MODELS_AND_PROVIDERS.md#R26, #R27, #R29 |
| R28 | DeepSeek V4 Pro verboten; Eskalation/Fallback | R29 | MODELS_AND_PROVIDERS.md#R29 |
| R29 | Zweistufiger Review kritisch/nichtkritisch | R28 | MODELS_AND_PROVIDERS.md#R28 |
| R30 | Ohne OpenAI offen halten, Label, kein Merge/G3/G4 | R28 | MODELS_AND_PROVIDERS.md#R28 |
| R31 | Kontingent sparen, Vorreview, schmale Pakete | R28 | MODELS_AND_PROVIDERS.md#R28 |
| R32 | Kritischer Review nur OpenAI, Ersatz nur Owner | R28 | MODELS_AND_PROVIDERS.md#R28; eigene ID entfällt |
| R33 | Modell-Allowlist und Prüfskript | R29 | MODELS_AND_PROVIDERS.md#R29, docs/agents/models.allowlist |
| R34 | Messregel inklusive offener kritischer Reviews | R27 | MODELS_AND_PROVIDERS.md#R27 |

Zeitgebundene Verweise und Ausnahmen (u. a. frühere Issue-/PR-/Datumsbezüge aus CI_AND_TESTS, PERFORMANCE_AND_CODE, DOMAIN_RULES, UI_ACCEPTANCE und MODELS_AND_PROVIDERS) sind nach [DECISIONS.md](DECISIONS.md) verschoben; die Datensätze vom 2026-12-18 und 2026-12-19 bleiben dort als Historie erhalten, werden in den betroffenen Punkten aber durch den Entwurf vom 2026-12-20 aufgehoben.
