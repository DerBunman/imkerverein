# Datiertes Beschlussprotokoll des Owners

Datiertes Protokoll der Owner-Entscheidungen, die die Agentenregeln betreffen. Jede Regeldatei verweist auf die sie betreffenden Beschlüsse; die operativen Regeln stehen in der jeweils genannten Datei.

## Owner decisions

### 2026-12-19 — Owner-Freigabe Batch #46 + #88 (Benachrichtigungen und Gerätewart-Dashboard)

Owner-Entscheidung: #46 (Benachrichtigungseinstellungen) und #88 (Gerätewart-Dashboard und Erinnerungen) werden als ausdrücklich freigegebener Integrationsbatch auf einem gemeinsamen Feature-Branch (`feature/46-88-notifications-equipment-dashboard`, Basis #87) und in einem fokussierten PR umgesetzt; Scope und Abhängigkeiten werden in Doku/PR nachvollziehbar getrackt. Grillme-Entscheidungen: Pflichtmitteilungen sind Konto/Sicherheit, Zahlung/Beiträge, Leihpflichten und gesetzliche/Vereinspflichten (nicht abbestellbar); optionale Kategorien sind Termine, News und Rundschreiben, verwaltbar unter `/konto/` mit Opt-in-Default aus (Datenschutz/B08, keine öffentliche Abmeldung ohne Login). Rückgabe-Erinnerungen laufen einmalig 24 Stunden vor Fälligkeit sowie bei Überfälligkeit und danach alle 7 Tage, durch berechtigte Verwaltung global konfigurierbar, ohne Duplikat pro Intervall; ohne verifizierte E-Mail oder ohne freigegebenen Mailkanal entsteht genau eine manuelle Gerätewart-Aufgabe pro Erinnerung. Die bestehende Verwaltungsübersicht wird erweitert; „defekt“ bleibt über Status `maintenance` mit Grund/Zustand abgebildet (kein neuer Status), Kontaktdaten nur im frischen Member-Scope als Entwurf (mailto/tel, kein automatischer Versand), Export und Audit nutzen bestehende granulare Rechte/Scopes ohne neue Permission-Codes. Keine Merge-/Deploy-/Produktionsfreigabe und keine echten Mails.

### 2026-12-19 — Modellpriorität und adaptives Reasoning

Owner-Entscheidung: Geeignete lokale Agenten zuerst; danach OpenAI Terra/Sol/Luna nur mit belastbar verfügbarem kostenfreiem Kontingent, sonst DeepSeek Flash. Flash verwendet abhängig vom Risiko `none`, `low`, `high` oder `max`; kritische Aufgaben unmittelbar `max`. Flash soll das einzige aktiv eingesetzte DeepSeek-Modell sein. Keine neuen Provider oder Zukäufe; bei kritischen Finanz-, Authentifizierungs- und Sicherheitspfaden müssen Autor und unabhängiger Reviewer unterschiedliche Modelle sein. Siehe [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

**Ergänzende Owner-Anweisung vom 19.12.2026:** DeepSeek V4 Pro wurde aus der aktiven globalen Konfiguration, den Agenten, der Modellstrategie, den Eskalationsregeln und der technischen Fallback-Kette entfernt. Die einzig verbleibende DeepSeek-Variante ist `deepseek/deepseek-flash`; die konfigurierte Fallback-Kette lautet OpenAI → `deepseek/deepseek-flash#high`. Nicht freigegebene Gemini- und OpenCode-Hosted-Agenten wurden aus der aktiven Konfiguration entfernt. Anwendungs-Code, Rollen und Berechtigungen blieben unverändert.

**Owner-Freigabe 19.12.2026 — lokale Agenten:** Nach bestandenem Smoke-Test erhalten `local-explore` und `local-developer` den aktuellen lokalen Kontext von 65536 Token; der lokale Provider erhält zusätzlich die empfohlenen Sampling-Optionen (`temperature 0.3`, `top_p 0.8`, `top_k 20`, `min_p 0.0`, `repeat_penalty 1.05`). `local-developer` darf im zugewiesenen Umfang kontrollierte lokale Shell-/Test-/Lint-Befehle ausführen, berichtet ausgeführte Befehle und nicht ausgeführte Tests. Beide lokalen Agenten dürfen `webfetch`, `websearch`, Browser-/Skills und konfigurierte MCP-Werkzeuge im Rahmen der Provider-Allowlist und Projekt-/Datenregeln nutzen; Git-Commit/Push, PR/Merge, CI-Auslösung, GitHub-API sowie Secret-/`.env`-Zugriffe und die Übermittlung echter Mitglieds-, Zahlungs- oder Produktionsdaten bleiben gesperrt. Der Parent prüft Ergebnisse unabhängig. Siehe [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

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

### 2026-12-18 — Abgestufte Browserabnahme

Owner decision 2026-12-18: Die vollständige visuelle Browserabnahme (Desktop/360 px, Tastatur/Zoom, Fehler-/Rechtezustände) ist für neue Screens und wesentliche UI-Änderungen Pflicht; für kleine Text-/Wording-Änderungen genügt eine gezielte Prüfung der betroffenen Darstellung und Funktion. Siehe [UI_ACCEPTANCE.md](UI_ACCEPTANCE.md).

Umfang/Betroffene Regel: UI-Abnahme; [UI_ACCEPTANCE.md](UI_ACCEPTANCE.md).

### 2026-12-18 — `[skip ci]` geklärt

Owner decision 2026-12-18: `[skip ci]` ist ausschließlich auf Zwischen-Commits ohne PR erlaubt, nie auf dem Head-Commit eines PR, nie auf `main`. Pflicht-Checks und Release-Gates bleiben unverändert. Siehe docs/RELEASE_GATES.md.

Umfang/Betroffene Regel: CI-/Release-Abnahme; [CI_AND_TESTS.md](CI_AND_TESTS.md) und docs/RELEASE_GATES.md.

### 2026-12-18 — Lokale Einzelanfrage bleibt Richtlinie

Owner decision 2026-12-18: „höchstens eine lokale Modellanfrage gleichzeitig" bleibt verbindliche Orchestrierungsrichtlinie; keine technische Sperre über zusätzliche Infrastruktur. Die Einschränkung bleibt als nicht sitzungsübergreifend technisch garantiert dokumentiert.

Umfang/Betroffene Regel: lokale Agenten; [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

### 2026-12-18 — Provider-Allowlist und Auswahlreihenfolge bestätigt

Owner decision 2026-12-18: Provider-Allowlist und Auswahlreihenfolge sind bestätigt: lokal zuerst; GPT-Terra für Orchestrierung und normale Aufgaben, GPT-Sol für komplexe Aufgaben; jeweils im freien Kontingent, sonst DeepSeek-Fallback (Lokal → GPT → DeepSeek; Orchestrierung mit DeepSeek nutzt Flash); keine Zukäufe; erlaubt nur Quellcode/Doku des Repos und synthetische Daten, nie echte Mitgliedsdaten, Zahlungsdaten oder Zugangsdaten. Der Owner bestätigte außerdem, dass bei ChatGPT-Abos die Datenfreigabe für Modelltraining deaktiviert ist. Siehe [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

Umfang/Betroffene Regel: Modell-/Providerwahl; [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md).

### 2026-12-18 — Aus Audit 2026-12-18 abgeleitete Invarianten bestätigt

Owner decision 2026-12-18: Die fünf aus dem Audit abgeleiteten Invarianten (Bestätigungs-Bindung FIN-04/FIN-11, zentrale MFA-Frische FIN-01, Unbekannt ≠ Null FIN-10, Seed-/Datenmigrationen FIN-08, konsistente Lesesicht FIN-06) sind verbindliche Regeln. Siehe [DOMAIN_RULES.md](DOMAIN_RULES.md#aus-audit-2026-12-18-abgeleitete-invarianten-owner-bestätigt-2026-12-18).

Umfang/Betroffene Regel: Finanz-/Dateninvarianten; [DOMAIN_RULES.md](DOMAIN_RULES.md).

### 2026-12-18 — Kalender: CMS-Linkadapter und Serien-Ausnahmen

Owner decision 2026-12-18: Termine werden als typisiertes Linkziel im CMS-Linkpicker auswählbar (öffentliche Termine serverseitig aufgelöst, keine geschützten Titel in öffentlicher Suche). Der aktuelle Serien-Ausnahmenumfang (Einzeltermin, dieser und folgende, alle künftigen für Titel, Zeiten, Datum, Zielgruppe, Kapazität, Veröffentlichung, Absage) genügt; keine weiteren Ausnahmen nötig.

Umfang/Betroffene Regel: Kalender #49; docs/CALENDAR_IMPLEMENTATION.md.

### 2026-12-18 — Repository-Sichtbarkeit öffentlich

Owner decision 2026-12-18: Das Repository bleibt öffentlich; der entsprechende Satz in README.md wird an die tatsächliche öffentliche Sichtbarkeit angepasst. Eine Open-Source-Lizenz bedarf weiterhin einer eigenen Entscheidung.

Umfang/Betroffene Regel: README.md; keine Repository-Berechtigungsänderung.

## Owner-bestätigte aus Audit 2026-12-18 abgeleitete Invarianten

Am 2026-12-18 durch den Owner bestätigt; Quelle: [docs/audits/2026-12-18-audit-report.md](../audits/2026-12-18-audit-report.md). Die Regeln stehen in [DOMAIN_RULES.md](DOMAIN_RULES.md#aus-audit-2026-12-18-abgeleitete-invarianten-owner-bestätigt-2026-12-18):

- Bestätigungs-Bindung (FIN-04, FIN-11)
- MFA-Frische zentral (FIN-01)
- Unbekannt ≠ Null in Summen und Exporten (FIN-10)
- Seed- und Datenmigrationen (FIN-08)
- Konsistente Lesesicht für zahlungsleitende Ausgaben (FIN-06)

## Offene Entscheidungen

Keine offenen Entscheidungen aus den zuvor gelisteten Punkten; alle wurden am 18.12.2026 entschieden. Außerhalb der Agentenregeln bleibt die FIN-01-Frage zur Frischematrix bzw. zum 60-Minuten-Wunsch ein separates, unabhängig zu prüfendes Sicherheitsthema gemäß Auditbericht.
