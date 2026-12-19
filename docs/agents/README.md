# Agentenregeln — Übersicht und Pflichtlektüre

Diese Datei beschreibt, wann welche Regeldatei geladen wird, und welche Quellen je Aufgabentyp Pflichtlektüre sind. Die Rangordnung der Quellen steht in [`AGENTS.md`](../../AGENTS.md#source-of-truth).

## Ladetabelle

| Datei | Inhalt | Wann laden |
|---|---|---|
| [`AGENTS.md`](../../AGENTS.md) | Kern: Quellen, Workflow, Security and quality, Human approval gates, Ladetabelle | Immer |
| [DOMAIN_RULES.md](DOMAIN_RULES.md) | Club- und Beitragsinvarianten, Fachregeln, Audits, Manual finance first, Finanzhärtung | Bei Fachdomäne (Mitglieder, Beiträge, Finanzen, Verbände) |
| [UI_ACCEPTANCE.md](UI_ACCEPTANCE.md) | Visuelle Qualität, progressive Interaktion, OpenCode Browse | Bei jeder UI-Änderung und UI-Abnahme |
| [CI_AND_TESTS.md](CI_AND_TESTS.md) | CI-Kadenz, Test-Effizienz, Renovate-Kadenz, Runtime-CVE, Multiarch | Bei CI-, Test-, Security-, Abhängigkeits- und Release-Arbeit |
| [PERFORMANCE_AND_CODE.md](PERFORMANCE_AND_CODE.md) | Performance, Wartbarkeit, lokale Abnahme, Aufgaben-Sichtbarkeit, Qualitätsprüfung | Bei Code-, Performance-, Dashboard- und Abnahme-Arbeit |
| [OPERATIONS_AND_HOSTING.md](OPERATIONS_AND_HOSTING.md) | Low-cost Hosting, Persistenz, Updates | Bei Hosting-, Deployment-, Migrations- und Abhängigkeitsarbeit |
| [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md) | Verbindliche Modell- und Reasoningstrategie, bestätigte Provider-Allowlist, Fallback-Grenzen, Werkzeuge/Doku | Bei Delegation, Modellwahl, Tool- und Doku-Fragen |
| [DECISIONS.md](DECISIONS.md) | Datiertes Beschlussprotokoll des Owners, offene Entscheidungen | Bei Auslegung von Owner-Entscheidungen und Widersprüchen |
| [MIGRATION_MAP.md](MIGRATION_MAP.md) | Nachweis der Aufteilung aus der früheren AGENTS.md | Einmalige Migration/Nachprüfung |
| [README.md](README.md) | Diese Übersicht und Pflichtlektüre | Beim Start |

## Basis-Pflichtlektüre (alle Aufgabentypen)

Read README.md, docs/PERFORMANCE_GUIDELINES.md, docs/CODE_QUALITY.md, docs/LOCAL_DEVELOPMENT.md, docs/LASTENHEFT.md, docs/PFLICHTENHEFT.md, docs/ROADMAP.md, docs/ARCHITECTURE.md, docs/DATA_MODEL.md, relevant ADRs and the assigned issue.

## Pflichtlektüre nach Aufgabentyp

| Aufgabentyp | Zusätzliche Pflichtlektüre |
|---|---|
| Fees/Payments | docs/BUSINESS_RULES.md, docs/MEMBERSHIP_FEES.md, docs/PAYMENT_FLOW.md, docs/MODULE_CONTRACTS.md, docs/agents/DOMAIN_RULES.md, docs/agents/PERFORMANCE_AND_CODE.md |
| Members/Permissions | docs/PERMISSION_MODEL.md, docs/BUSINESS_RULES.md, docs/MODULE_CONTRACTS.md, docs/agents/DOMAIN_RULES.md |
| UI | docs/UI_GUIDELINES.md, docs/agents/UI_ACCEPTANCE.md, docs/agents/PERFORMANCE_AND_CODE.md |
| CI/Security | docs/agents/CI_AND_TESTS.md, docs/SECURITY_CONCEPT.md, docs/TEST_CONCEPT.md, docs/RELEASE_GATES.md, docs/CI_SECURITY.md, docs/SECURITY_FINDINGS_REVIEW.md |
| Docs-only | Die geänderten Dokumente, docs/ROADMAP.md (falls Roadmap berührt), docs/CODE_QUALITY.md, docs/LOCAL_DEVELOPMENT.md |
| Deploy | docs/OPERATIONS.md, docs/agents/OPERATIONS_AND_HOSTING.md, docs/adr/0007-low-maintenance-updates.md, docs/RELEASE_GATES.md |
| Delegation/Modellwahl/Werkzeuge | docs/agents/MODELS_AND_PROVIDERS.md |
