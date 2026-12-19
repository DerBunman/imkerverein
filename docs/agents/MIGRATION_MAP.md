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
