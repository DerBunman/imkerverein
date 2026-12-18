# Datiertes Beschlussprotokoll des Owners

Datiertes Protokoll der Owner-Entscheidungen, die die Agentenregeln betreffen. Jede Regeldatei verweist auf die sie betreffenden Beschlüsse; die operativen Regeln stehen in der jeweils genannten Datei.

## Owner decisions

### 2026-12-16 — Rollenverwaltung und Offline-Mitglieder

Owner decision 2026-12-16: keep role administration as the single operational UI for additional portal roles and club-function hints. Offline members are full members of their recorded membership type, but cannot receive account roles or direct grants until an eligible activated account with a unique verified email exists. Preserve all existing security guards and independent technical recovery accounts. Do not build a parallel ClubOffice/OfficeAssignment module or infer elections from role grants; future statutory office evidence requires an explicitly approved scope. See BUSINESS_RULES.md.

Umfang/Betroffene Regel: Rollen- und Berechtigungsverwaltung; [DOMAIN_RULES.md](DOMAIN_RULES.md).

### 2026-12-16 — Eigene geschützte Profildatenanträge

Owner decision 2026-12-16: a member administrator may explicitly approve or reject their own protected profile-data requests within their existing members.manage object scope, with the same validation, MFA and audit as for others. This is limited to member profile data, not payment, authentication, security or permission changes.

Umfang/Betroffene Regel: Profildatenfreigaben; [DOMAIN_RULES.md](DOMAIN_RULES.md).

### 2026-12-16 — Gestapelte Feature-Branches (Integrationscharge)

Owner decision 2026-12-16: for the current integration batch use stacked feature branches based on the last owner-accepted feature head, not intermediate merges to main. Track issue scope and exact parent/head; local acceptance is not final CI or release approval. Create no PR or discretionary CI without explicit authorization. Final cumulative branch must satisfy all applicable acceptance and merge gates. This exception supersedes the requirement for intermediate dependency merges only for this batch.

Umfang/Betroffene Regel: Workflow/Branch-Ausnahmen; `AGENTS.md` (Workflow).

### 2026-12-16 (#89) — Direkte transaktionale Speicherung

Owner decision 2026-12-16 (#89): ordinary authorized administrative changes use direct transactional save, with effective dates/history and audit where required. Do not introduce separate preview/draft/approval workflows unless an actual domain, publication, payment or security requirement justifies them. For membership-type rules `membership_types.manage` is the sole operational right; legacy approval grants are inert, never auto-promoted. Existing formal club decisions, B01–B09, financial approvals, production/release gates and security requirements remain independent.

Umfang/Betroffene Regel: Mitgliedschaftstypen und gewöhnliche Verwaltungsänderungen; [DOMAIN_RULES.md](DOMAIN_RULES.md).

### 2026-12-16 — Manual finance first

Owner-Entscheidung vom 2026-12-16: Kern-Mitgliedsbeiträge, Benachrichtigungen, druckbare/PDF-Abrechnungen, Verbandsmeldungen, Bestellabwicklung, Audit und Export müssen mit manuellen Überweisungen/Bargeld und ohne Provider-Zugangsdaten funktionieren. PayPal/Provider-Abgleich und Bankimport sind post-go-live v1.2; SEPA v1.3.

Umfang/Betroffene Regel: Manuelle Finanzabläufe; vollständige Regel in [DOMAIN_RULES.md](DOMAIN_RULES.md#manual-finance-first-owner-2026-12-16) (Abschnitt „Manual finance first").

### 2026-12-16 (#182) — Mandatory finance hardening

Owner-Entscheidung vom 2026-12-16 (#182): Jede geldliche Operation muss exakte Cent-Erhaltung, Atomarität, historische Evidenz und frische Autorisierung unter der gemeinsamen Mitgliedersperre wahren. Keine Produktionsfinanzfreigabe oder Schließung der Härtungspakete ohne dokumentierte lokale/CI/unabhängige Reviewnachweise; #182 blockiert #68/G3/G4.

Umfang/Betroffene Regel: Finanzhärtung; vollständige Regel in [DOMAIN_RULES.md](DOMAIN_RULES.md#mandatory-finance-hardening-owner-2026-12-16-182).

### 2026-12-18 — Runtime-CVE-Entwicklungs- und Releasekadenz

Owner decision 2026-12-18 supersedes the former common blocking cadence for runtime-image CVEs: development PR/main/local scans warn on valid review/block findings and retain all reports for bundled review before release. Scanner, invalid/missing report and other gate errors still block; all other security checks remain strict. Individual gate classifications are not release qualification. Release remains strict, requires release_ready=true and all CI checks. The owner alone explicitly decides per-CVE risk acceptance and expiry; full non-reachability is not a prerequisite for accepting residual risk. No autonomous acceptance or production activation; never claim an accepted CVE is fixed. Reassess relevant evidence and changed attack surfaces.

Umfang/Betroffene Regel: Runtime-Image-CVEs; [CI_AND_TESTS.md](CI_AND_TESTS.md), Qualifikation in docs/RELEASE_GATES.md.

### 2026-12-18 — Query-Budget-Anpassung eng begrenzt und dokumentiert

Owner decision 2026-12-18: prefer removing genuinely unnecessary or N+1 queries; only when a query is fachlich notwendig and further KI-cost-intensive optimization is unverhältnismäßig may a query-budget expectation be adjusted, narrowly scoped and with documented cause and cost trade-off. Never raise budgets pauschal or silently, never weaken negative/permission semantics, and never change other modules' fachliche Semantik or test values to hide growth.

Umfang/Betroffene Regel: Performance-/Query-Budgets; [PERFORMANCE_AND_CODE.md](PERFORMANCE_AND_CODE.md).

### 2026-12-18 — Qualitätsprüfung vor Übergabe

Owner decision 2026-12-18: `make quality-check` läuft vor der Übergabe an den Owner, nicht erst im PR. Ein rotes Ergebnis wird mit Zahlen berichtet (neue/entfernte Meldungen, Gruppen). Das ändert nicht die Owner-Ausnahme vom 18.12. (siehe docs/audits/2026-12-18-ruff-ratchet-review.md).

Umfang/Betroffene Regel: Qualitätsprüfung/Übergabe; [PERFORMANCE_AND_CODE.md](PERFORMANCE_AND_CODE.md).

## Aus Audit 2026-12-18 abgeleitet, Owner-Bestätigung ausstehend

Quelle: [docs/audits/2026-12-18-audit-report.md](../audits/2026-12-18-audit-report.md). Die folgenden Regeln sind aus den dortigen Befunden abgeleitet und noch nicht durch den Owner bestätigt; sie stehen in [DOMAIN_RULES.md](DOMAIN_RULES.md#aus-audit-2026-12-18-abgeleitete-invarianten-owner-bestätigung-ausstehend):

- Bestätigungs-Bindung (FIN-04, FIN-11)
- MFA-Frische zentral (FIN-01)
- Unbekannt ≠ Null in Summen und Exporten (FIN-10)
- Seed- und Datenmigrationen (FIN-08)
- Konsistente Lesesicht für zahlungsleitende Ausgaben (FIN-06)

## Vorschläge zur Owner-Bestätigung

- **Provider-Allowlist und Auswahlreihenfolge** ([MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md)): Tabelle und Reihenfolge sind Vorschläge; der Owner trägt die endgültigen Werte ein. Offener Punkt: Bei ChatGPT-Abos prüfen, ob die Datenfreigabe für Modelltraining ausgeschaltet ist (Datenschutzeinstellungen des Kontos); das kann der Agent nicht feststellen.
- **`[skip ci]`-Klärung (nicht in Kraft):** Vorschlag: `[skip ci]` ist nur auf Zwischen-Commits ohne PR erlaubt, nie auf dem Head-Commit eines PR, nie auf `main`. Der Wortlaut in docs/RELEASE_GATES.md („keine Umgehung mit Skip-Direktiven") und die Praxis (rund 58 Commit-Titel mit `[skip ci]`) passen derzeit nicht zusammen. Dieser Vorschlag ist nicht in Kraft und wartet auf eine Owner-Entscheidung.

## Offene Entscheidungen

1. **Visuelle Browser-Abnahme:** Die visuelle Browserabnahme ist Pflicht ([UI_ACCEPTANCE.md](UI_ACCEPTANCE.md)); das Audit nennt aber keinen aktuellen Nachweis (EVID-01) und der Owner hat Teile per Ausnahme zurückgestellt. Frage: Pflicht beibehalten und Werkzeug bereitstellen, oder abgestufte Abnahme (Pflicht nur für neue Screens)?
2. **Lesepflicht vor jeder Aufgabe:** Die pauschale Lesepflicht ist sehr breit; siehe die aufgabentypspezifische Tabelle in [README.md](README.md).
3. **`[skip ci]`:** siehe Vorschlag oben; Wortlaut in docs/RELEASE_GATES.md und Praxis passen nicht zusammen.
4. **Lokale Einzelanfrage:** Die Regel „höchstens eine lokale Modellanfrage gleichzeitig" ist laut eigener Formulierung nicht sitzungsübergreifend technisch garantiert. Frage: beibehalten (als Richtlinie) oder technisch absichern? Die Fünf-Minuten-Pause nach jeder Anfrage ist auf feature/49-calendar bereits entfernt und kein offener Punkt mehr.
5. **Provider-Allowlist/Auswahlreihenfolge:** Vorschlag in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md) bestätigen oder anpassen; endgültige Provider-/Datenumfangs-Werte und die ChatGPT-Trainingsdaten-Einstellung sind vom Owner festzulegen.
