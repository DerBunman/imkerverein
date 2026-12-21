# Datiertes Beschlussprotokoll des Owners

Datiertes Protokoll der Owner-Entscheidungen, die die Agentenregeln betreffen. Jede Regeldatei verweist auf die sie betreffenden Beschlüsse; die operativen Regeln stehen in der jeweils genannten Datei.

## Owner decisions

### 2026-12-20 — Owner-Freigaben #96/#127-core/#124/#182 und #123/#125

- **#127-core Kassenprüfung:** Eigene editierbare Rolle „Kassenprüfer“ mit bestehenden Leserechten und befristeter Rollenzuweisung über die bestehende Rollenverwaltung; kein neuer Permission-Code. Export bleibt separat über `payments.export`; keine Schreib-/Korrekturrechte und keine Produktionsdaten.
- **#96 Verbandsabgleich:** Bestehende `FeeRemittance`-/`AssociationEvidence`-Daten erweitern; historische Abrechnungs-/Verbandssnapshots bleiben Soll-Quelle, Ist-Abführungen werden als unveränderliche dokumentierte Nachweise mit Datum/Beleg/Akteur/Grund geführt. Kein zweiter Zahlungsledger, keine automatische externe Übermittlung/Zahlung; Mitglieds- und Verbandszahlungen getrennt.
- **#124 Vereinsjahresablauf:** Jahresvorlagen mit konfigurierbaren Fristen und Verantwortlichen für bestehende Jahresprozesse (Völkermeldung, Beitragstarif/Abrechnung, Verbandsmeldung/Abführung, Kassenabschluss/Prüfung, Jahresbericht/Mitgliederversammlung); idempotente Aufgaben/Erinnerungen sichtbar im jeweiligen Scope, keine automatische Freigabe, kein automatischer Versand.
- **#123 Vorstands-Dashboard:** In bestehendes Portal-Dashboard `/konto/` integrieren; berechtigungsgefilterte Sektionen ohne neuen Permission-Code, aggregierte Kennzahlen/Stichtage, keine fremden Einzeldaten, direkte Links in berechtigte Fachlisten.
- **#125 Suche und Benachrichtigungen:** Zentraler In-App-Benachrichtigungsdienst für nutzerrelevante Entscheidungen/Statuswechsel der Kerndaten (Mitgliedschaft/Anträge, Beiträge, Termine, Geräte, Bestellungen/Abholung, Rundschreiben-Hinweis) mit Lesestatus und sicheren CTAs, paginiert/bounded, keine E-Mail-Duplizierung, Aufgaben bleiben separat; PostgreSQL-Suche mit ACL-Prüfung vor Treffern/Snippets/Autocomplete.

### 2026-12-20 — Entwurf Regelstraffung (Owner bestätigt im Gespräch)

- **OpenAI für Entwicklung:** Owner bestätigt im Gespräch, 2026-12-20: OpenAI wird nur für kritische unabhängige Reviews und komplexe/schwierige Aufgaben (Sol) eingesetzt; normale Entwicklung und Orchestrierung laufen auf DeepSeek Flash.
- **Regel-Commits/PR:** Owner bestätigt im Gespräch, 2026-12-20: Die `docs(agents):`-Commits liegen auf `feature/19-agent-rules-core` und werden vor dem Feature-PR als eigener Branch/PR herausgelöst.
- **Issue:** Owner bestätigt im Gespräch, 2026-12-20: Die Regelarbeit läuft unter dem bestehenden Issue #19 `[TASK-00.04] Agentenregeln und Projektfreigaben prüfen`.
- **Offene kritische Reviews:** Owner bestätigt im Gespräch, 2026-12-20: Offene unabhängige Reviews kritischer Änderungen werden mit dem GitHub-Label `needs-independent-review` gekennzeichnet; das Label wird bei Bedarf angelegt.
- **Kern-AGENTS.md:** Owner bestätigt im Gespräch, 2026-12-20: Die neue Kernfassung ersetzt die bisherige `AGENTS.md` direkt auf dem Änderungsbranch (alte Fassung bleibt in der Git-Historie); bis zur Owner-Freigabe des PRs bleibt der Entwurf unverbindlich.

### 2026-12-20 — Bank- und PayPal-Anbindung erst nach Go-live

Owner-Anweisung, 2026-12-20: Die Implementierung der Anbindung von Bank-Schnittstellen (einschließlich Bankumsatzimport/Bankabgleich) und PayPal wird bis nach dem Go-live zurückgestellt. Für EPIC-08 und die manuellen Finanzabläufe werden ausschließlich die bestehenden manuellen Zahlungswege (Überweisung/Barzahlung über das gemeinsame Ledger) umgesetzt; keine Bank- oder PayPal-Integration, keine Provider-Zugangsdaten und keine Live-Zahlungen. Die Roadmap-Zuordnung `v1.2.0/later` für #58–#60/#63/#126 bleibt unverändert; dies ist keine Produktivfreigabe.

### 2026-12-20 — Nachbesserung Regelstraffung (Grillme-Antworten)

- **Luna:** Owner bestätigt im Gespräch, 2026-12-20: `openai/gpt-6-luna` bleibt verboten; OpenAI bleibt auf Sol für kritische Reviews und schwere Aufgaben beschränkt.
- **Label:** Owner bestätigt im Gespräch, 2026-12-20: OpenCode legt das GitHub-Label `needs-independent-review` an (GitHub-Schreibzugriff nur auf diese ausdrückliche Owner-Antwort); am 2026-12-20 per GitHub CLI angelegt (Farbe `d93f0b`, Beschreibung „Critical change awaits independent OpenAI review“).
- **Make-Ziel:** Owner bestätigt im Gespräch, 2026-12-20: Eigenes Make-Ziel `check-agent-rules` ruft `validate_agent_rules.py` und `validate_agent_models.py` auf und ist in `make check`/`make check-all` eingebunden; keine neuen CI-Jobs/-Workflows. `make check` läuft nicht in der CI; die neuen Pytest-Tests laufen in der bestehenden CI-Suite.
- **Branch-Hygiene:** Owner bestätigt im Gespräch, 2026-12-20: Der Bank-/PayPal-Beschluss wird aus diesem Branch in einen eigenen Branch/Commit mit Präfix `docs(decisions):` ausgelagert (kein History-Rewrite/Force-Push); der Beschluss bleibt erhalten.
- **Kernregeln:** Owner bestätigt im Gespräch, 2026-12-20: Die Modell-/Reviewregeln werden zu vier Kernregeln R26–R29 zusammengezogen; `AGENTS.md` wird auf unter 600 Wörter gekürzt, Details bleiben in den Detaildateien.

### 2026-12-20 — Entwurf Modell- und Reviewpolitik (Vorschlag/Entwurf, wartet auf Owner-Freigabe)

Status: **Vorschlag/Entwurf, wartet auf Owner-Freigabe.** Grillme-Antworten: Owner bestätigt im Gespräch, 2026-12-20. Dieser Entwurf hebt frühere Orchestrierungs- und Lokalregeln in den genannten Punkten ausdrücklich auf; die bisherigen Einträge vom 2026-12-18 und 2026-12-19 bleiben als Historie erhalten. Details stehen in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md), die Modell-Allowlist in [models.allowlist](models.allowlist).

- **Orchestrierung:** Owner bestätigt im Gespräch, 2026-12-20: Orchestriert wird nur mit `deepseek/deepseek-flash` (normal `high`, kritische Orchestrierung `max`; bestehende Agenten `orchestrator-deepseek` und `orchestrator-deepseek-max`). OpenAI orchestriert nie. Dies ersetzt ausdrücklich Punkt 2 der Modellstrategie sowie den Orchestrierungseintrag vom 2026-12-18 (lokal zuerst, Terra für Orchestrierung und normale Entwicklung).
- **OpenAI-Kontingent gezielt:** Owner bestätigt im Gespräch, 2026-12-20: Belastbare Verfügbarkeit des inkludierten OpenAI-Kontingents wird per kleiner Probeanfrage geprüft; zuerst unabhängiger Review kritischer Änderungen, danach komplexe Aufgaben und schwierige Fehler (Sol). Normale Entwicklung und Orchestrierung laufen auf DeepSeek Flash; Q1: Terra wird nicht für Normalentwicklung eingesetzt. Keine Zukäufe, höheren Limits oder Abos.
- **Review zweistufig:** Owner bestätigt im Gespräch, 2026-12-20: Kritische Änderungen (Finanzen/Zahlungen, Auth/MFA, Rechte, Migrationen, Nebenläufigkeit, Sicherheit) erhalten einen unabhängigen Review durch ein anderes Modell als den Autor = OpenAI, solange verfügbar. Ein Flash-Review (auch andere Stufe oder frische Sitzung) zählt nicht als unabhängig, wenn Flash den Code schrieb; unterschiedliche Reasoningstufen desselben Modells sind keine Unabhängigkeit. Nichtkritische Änderungen erhalten eine frische Flash-Sitzung `high` getrennt vom Autor-Kontext plus Tests, ohne Unabhängigkeitsbehauptung.
- **Ohne OpenAI:** Owner bestätigt im Gespräch, 2026-12-20: Der kritische Review bleibt offen; kein Gate wird umgangen. Branch-Entwicklung darf weiterlaufen, aber kein Merge und kein Issue-Schluss; G3/G4 bleiben bis zum Reviewnachweis blockiert. Offene kritische Reviews werden mit dem GitHub-Label `needs-independent-review` gekennzeichnet, gesammelt und bei verfügbarem Kontingent gebündelt geprüft; kleine frühe Diffs bevorzugen.
- **Kontingent sparen:** Owner bestätigt im Gespräch, 2026-12-20: Vor dem OpenAI-Review erfolgt ein abhängiger Vorreview durch eine frische Flash-Sitzung auf `max` (kritisch) bzw. `high`; dieser ist ausdrücklich kein Unabhängigkeitsnachweis. Im Issue beide Reviews getrennt nennen und den Flash-Review als abhängig kennzeichnen. OpenAI erhält nur den relevanten Diff, die betroffenen Tests und die jeweilige Fachregel statt des ganzen Repos. Kritische Änderungen in kleine Pakete schneiden; Reihenfolge nach Gates: G3/G4-Blocker zuerst.
- **Provider und Modelle:** Owner bestätigt im Gespräch, 2026-12-20: Zugelassen sind nur DeepSeek und OpenAI. Lokale Agenten/Qwen sind derzeit abgeschaltet; Anthropic und bezahlte Drittanbieter sind nicht zugelassen; Gemini und OpenCode-Hosted-Modelle bleiben unzulässig. Kritische Reviews erfolgen nur durch OpenAI, sonst wird gewartet; einen Ersatz darf nur der Owner selbst entscheiden. Kein Agent darf falsche Unabhängigkeit oder Prüfer behaupten. Die frühere Provider-Allowlist vom 2026-12-18 wird in den betroffenen Punkten ausdrücklich ersetzt.
- **DeepSeek V4 Pro und Fallback:** Owner bestätigt im Gespräch, 2026-12-20: DeepSeek V4 Pro ist hart verboten (Kernregel R29). Einziges aktives DeepSeek-Modell ist `deepseek/deepseek-flash`. Bei Scheitern wird zuerst zu `deepseek/deepseek-flash#max`, dann zu OpenAI Sol falls Kontingent verfügbar ist, sonst an den Owner eskaliert. Die konfigurierte Fallback-Kette bleibt OpenAI → `deepseek/deepseek-flash#high`.
- **Erzwingung:** Owner bestätigt im Gespräch, 2026-12-20: Modell-Allowlist `docs/agents/models.allowlist` mit allen zulässigen sowie klar getrennten verbotenen Modell-IDs und Prüfskript `docs/tools/validate_agent_models.py`; das Skript prüft Doku/Regeln auf nicht erlaubte oder verbotene Modellnamen und liest optional die globale OpenCode-Konfiguration `~/.config/opencode/opencode.json` sowie Agentendefinitionen gegen die Allowlist, ohne sie zu ändern oder Secrets auszugeben. Keine globalen Configs ohne Owner-Freigabe ändern.
- **Lokale Agenten deaktiviert:** Owner bestätigt im Gespräch, 2026-12-20: Die lokalen Agenten (`local-explore`, `local-developer`) und das lokale Qwen-Modell sind derzeit deaktiviert. Der bisherige lokale Abschnitt bleibt in [MODELS_AND_PROVIDERS.md](MODELS_AND_PROVIDERS.md) unter „derzeit deaktiviert; bei Reaktivierung gelten die alten Regeln“ erhalten. Auswahlreihenfolge im Ist-Zustand: DeepSeek Flash Standard, OpenAI für Review und schwere Aufgaben.
- **Messregel:** Owner bestätigt im Gespräch, 2026-12-20: Die Messregel umfasst zusätzlich die Anzahl offener kritischer Reviews und das Alter des ältesten offenen Reviews.

### 2026-12-20 — Zeitgebundene Verweise und Ausnahmen aus den Dauerregeln (Entwurf, wartet auf Owner-Freigabe)

Diese Verweise wurden aus den Dauerregeln (`AGENTS.md`, `docs/agents/*.md`) hierher verschoben; ihr Inhalt bleibt erhalten. Die früheren datierten Beschlüsse oben werden nicht gelöscht.

- **Entwicklungs-CI-Kadenz (ADR-0008, #140; bisher CI_AND_TESTS.md):** Schnelle Anwendungs-CI für PRs und gemergtes `main`; reine Dokumentationsänderungen behalten Secret- und CI-Policy-Tests. Infrastruktur-, Abhängigkeits-, Einstellungs- und unbekannte Änderungen führen automatisch zur vollständigen CI. Ein `main`-Merge-Push darf PR-CI nur wiederverwenden, wenn ein fail-closed-Check denselben Merge-Tree, exakte Basis/Head und einen abgeschlossenen erfolgreichen CI-Lauf für diesen PR belegt; sonst läuft die normale `main`-CI. Für relevante Sicherheits-/Reachability-, Migrations- oder Integrationsänderungen manuell vollständige CI anfordern, auch wenn der Klassifikator schnell wählt. Die normale vollständige Entwicklungs-CI führt die vollständige native Suite und Policy-Checks einmal aus, danach fokussierte Smoke-Tests des gebauten Images (`make test-smoke`); die Release-Qualifikation führt zusätzlich die vollständige Suite in den gebauten Images aus. Einmalige Image-, Sicherheits-, Persistenz-, Restore- oder Ressourcenprüfungen niemals entfernen. Günstige Gitleaks-/CI-Policy-/Ruff-/Bandit-/Abhängigkeitsprüfungen vor teurer DB-/pytest-Arbeit; pytest-Slow-Durations berichten. Schnelles Passwort-Hashing nur als ausdrücklich funktionsbezogene Fixture für synthetische Fach-Tests ohne Authentifizierungsprüfung; echtes Argon2 bei allen Login-/Reset-/Passwort-/MFA-/Einladungs-/Security-/Lifecycle-Tests und als Standard. Keine gecachten veralteten Sicherheitsdaten und keine Parallelisierung ohne gemessene Isolations- und Kostenbeweise. Keine gewöhnliche CI veröffentlicht Images; der Release-Workflow ist einziger Publisher und erzwingt alle Tests, Scans und exakte Artefaktübertragung. Keine Abschwächung der Vulnerability-Gate-Policy, menschlicher Security-Reviews oder Produktionsgates. Keine doppelte manuelle CI vor dem PR oder nach jedem Zwischenschritt; zuerst lokale Prüfungen, sobald grün und der Owner den PR angefordert hat, ist der PR-getriggerte Workflow der einzige CI-Lauf; manueller Dispatch/Rerun nur auf ausdrückliche Owner-Anfrage oder dokumentierten Ausnahmebedarf; automatische Pflicht-Checks niemals überspringen und nicht auf veralteten Ergebnissen mergen.
- **Renovate-Entwicklungskadenz (#152, ADR-0007; bisher CI_AND_TESTS.md):** Während der Entwicklung mit deaktiviertem Automerge hat die temporäre Ausnahme in ADR-0007 Vorrang vor der wöchentlichen Routine-Update-Kadenz: täglich 00:00–04:00 Europe/Berlin, Lock-Wartung montags in diesem Fenster, keine gewöhnlichen Updates außerhalb des Fensters, konfliktbedingter automatischer Rebase, zwei gleichzeitige Routine-PRs und ein neuer Routine-PR pro Stunde. Security-Alerts bleiben beschleunigt, wo unterstützt. Veraltete Kandidaten manuell aktualisieren und aktuelle-Basis-CI vor dem Merge verlangen.
- **Test-Effizienz (#158/#180; bisher CI_AND_TESTS.md):** Die Issue-Bezüge #158/#180 kennzeichnen den Entstehungskontext der dauerhaften Regeln TEST-01–TEST-07; die Dauerregeln stehen in [CI_AND_TESTS.md](CI_AND_TESTS.md#R14).
- **Performance-Pakete (#172–#180, PR #181; bisher PERFORMANCE_AND_CODE.md):** Die Performance-Arbeitspakete #172–#180 sind gemäß `roadmap.json` vor abhängigen neuen Feature-Paketen umzusetzen; die gemergte Implementierung (PR #181) erfüllt die Entwicklungsreihenfolge, nicht die Endabnahme. Regressionschecks für alle Folgemodule erhalten; offene Browser-/Ressourcen- und integrierte Qualifikationsnachweise bleiben vor G4 Pflicht.
- **Fachdomäne (#36/#89, #182, #68/G3/G4; bisher DOMAIN_RULES.md):** Die laufende Entwicklung bewahrt beide möglichen Ehrenmitgliedschafts-Interpretationen (#36/#89: exklusiver Typ oder wirksamkeitsdatierter zusätzlicher Award); keine exklusive Schema-Annahme, keine Produktivaktivierung vor Vorstandsbeschluss. #182 blockiert #68/G3/G4 und verlangt dokumentierte lokale/CI/unabhängige Reviewnachweise; die vollständigen Inhalte stehen in den Einträgen vom 2026-12-16 sowie in [DOMAIN_RULES.md](DOMAIN_RULES.md#R17). Manual finance first: PayPal/Provider-Abgleich und Bankimport sind post-go-live v1.2, SEPA v1.3 (siehe Eintrag 2026-12-16).
- **Bereits datiert protokollierte Ausnahmen (unverändert oben):** Runtime-CVE-Kadenz, Query-Budget-Anpassung, Qualitätsprüfung vor Übergabe, abgestufte Browserabnahme, `[skip ci]`-Klärung, lokale Einzelanfrage, Provider-Allowlist und Auswahlreihenfolge vom 2026-12-18, Audit-Invarianten vom 2026-12-18 sowie die Modellpriorität und lokalen Agenten vom 2026-12-19. Die Dauerregeln verweisen darauf, ohne Datums- oder Issue-Bezüge zu wiederholen.
- **Historische technische Einordnung (aus MODELS_AND_PROVIDERS.md, Stand 19.12.2026):** Geprüft wurde OpenCode 2.6.1 mit der globalen Konfiguration unter `~/.config/opencode/opencode.json`; projektlokale OpenCode-Konfigurationen existieren nicht. Der Modellkatalog zeigt für `deepseek/deepseek-flash` die Varianten `none` (Thinking per Request-Body deaktiviert), `low`, `high` und `max` (jeweils `reasoningEffort` und aktiviertes Thinking). Die damals wirksame Agentenzuordnung war: Orchestratoren/Developer Terra `medium` (bzw. `orchestrator-advanced` Terra `high`), Developer-advanced/Expert Sol `high`, Expert-principal Sol `xhigh`, Explore/Title Luna `low`, Developer-deepseek Flash `high`, Developer-deepseek-max Flash `max`, Expert-deepseek Flash `max`, Routine-deepseek Flash `none`, Explore-deepseek Flash `low`, lokale Agenten `local-4090/qwen3-coder-local` mit 65536-Token-Kontext und empfohlenen Sampling-Optionen (`temperature 0.3`, `top_p 0.8`, `top_k 20`, `min_p 0.0`, `repeat_penalty 1.05`, per OpenCode-Modell-Body und Llamaserver). Die Fallback-Orchestratoren waren `orchestrator-deepseek` (Flash `high`) und `orchestrator-deepseek-max` (Flash `max`). Die konfigurierte Fallback-Kette im OpenCode-Plugin ist OpenAI → `deepseek/deepseek-flash#high`. V2-Agenten-`request`-Overlays werden laut offizieller Dokumentation derzeit nicht gesendet; die Strategie verwendet deshalb Modellvarianten und Session-/Modellwahl statt Agent-Request-Bodies. Kleine Smoke-Tests am 19.12.2026 mit `local-4090/qwen3-coder-local` und `deepseek/deepseek-flash#none`, `#low`, `#high` sowie `#max` lieferten jeweils `OK`; die tatsächlichen Provider-Anfragekörper wurden dabei nicht separat mitgeschnitten, die Variantenauflösung ist über `/api/model` und die OpenCode-Konfiguration belegt. `openai/gpt-6.2-sol` listet im Katalog zusätzlich `max`; die Konfiguration verwendet für `expert-principal` bewusst `xhigh`, für die absolut höchste Sol-Stufe wäre `#max` zu wählen. Automatische Fallback- und Rückwechselfunktionen werden nicht unbelegt als garantiert bezeichnet; ein realer Fallback-/Rate-Limit-Test bleibt offen.
### 2026-12-20 — Owner-Freigaben EPIC-08, #48, Finanzkette und Dashboards

- **EPIC-08 (#53–#57):** Owner-Freigabe für einen gemeinsamen Integrationsbatch/PR nach #46/#88. Entwicklungsannahmen: Fixpreis und variables Preismodell wie in `PAYMENT_FLOW.md`; Staffelpreise über die Gesamtmenge der Kampagne pro Produkt; Mitglieder ändern/stornieren nur eigene offene, unbestätigte Reservierungen, berechtigte Verwaltung korrigiert/storniert mit Grund und Audit; teilnahmeberechtigt sind aktive Mitglieder mit `collective_orders_eligible=True`, Offline-Erfassung durch `orders.manage` plus frischen Member-Scope, Zahlungsrückstand sperrt nicht automatisch (B03 bleibt offen); Zahlungsfälligkeit je Kampagne als festes Datum oder Frist nach Bestätigung konfigurierbar; Storno verringert eine bereits erzeugte Forderung automatisch über das bestehende Ledger ohne zusätzliche Freigabe (mit Audit und unveränderlicher Historie); CMS-Kampagnenlinks nur für aktive gebundene berechtigte Mitglieder, keine Offenlegung für Unberechtigte; ausschließlich manuelle Zahlung über das gemeinsame Ledger. B05 bleibt als Vorstandsentscheidung dokumentiert.
- **Reihenfolge:** EPIC-08 zuerst; #48 Rundschreiben unabhängig parallel; danach #64/#65 (Lieferantenbestellung/Wareneingang) und die Finanzkette #66/#66-cash/#67/#96/#127-core/#124/#182 in Abhängigkeitsreihenfolge; danach Dashboards #123/#125.
- **#48 Rundschreiben:** Pflichtmitteilung an alle aktiven Mitglieder mit E-Mail-Adresse – unabhängig davon, ob ein Onlinekonto besteht – ohne Opt-in; kein Brief-/Offline-Versand. Die #46-Opt-in-Kategorie „Rundschreiben“ wird damit gegenstandslos und bei Umsetzung angepasst/entfernt. Neues globales MFA-Recht `members.circulars.send`; Inhalte über bestehende `content.edit`/`content.publish`-Pfade; alle aktiven, nicht archivierten Rollen als ODER-Vereinigung wählbar (dedupliziert), zusätzlich „alle aktiven Mitglieder mit E-Mail“. Ablauf: Entwurf → Vorschau → bestätigter Sofortversand über die Outbox, kein automatischer Zeitversand; unveränderlicher Empfängersnapshot, Versand-/Fehlerstatus und Audit.
- **Finanzkette:** Synthetische Umsetzung mit den dokumentierten Minimalannahmen aus ROADMAP/BUSINESS_RULES (manuelle Bank-/Barkasse, Einnahmen/Ausgaben/Belege/Transfers, Abschluss/Wiedereröffnung mit Grund, getrennte Kassenprüfer-Leserechte, vollständiger Finanzexport, Soll/Ist-Abgleich, Jahresablauf, Integritätsprüfungen); keine Vollbuchhaltung und keine Vorwegnahme einer Vorstandsentscheidung zu B09.
- **#123 Vorstands-Dashboard:** Berechtigte offene Aufgaben, Mitglieder-/Völkerstatistik mit Stichtag sowie Finanz-/Geräte-/Bestell-/Termin-Kennzahlen nur im jeweiligen Scope, aggregiert ohne unberechtigte Einzeldaten.
- **#125 Suche und Benachrichtigungen:** PostgreSQL-Suche über alle vorhandenen Kerndaten mit serverseitiger ACL-Prüfung vor Treffer/Snippet/Autocomplete (Mitglieder, CMS/News/Seiten, Dokumente, Termine, Geräte, Beiträge/Finanzen, Bestellungen) sowie eigene In-App-Benachrichtigungszentrale mit Lesestatus und sicheren CTAs für fachliche Ereignisse; kein externer Suchdienst, keine Duplizierung des E-Mail-Versands.
- **Bank/PayPal:** Bank-Schnittstellen/Bankumsatzimport und PayPal werden bis nach dem Go-live zurückgestellt; EPIC-08 und manuelle Finanzabläufe nutzen ausschließlich Überweisung/Barzahlung über das bestehende Ledger. Keine Provider-Zugangsdaten, keine Live-Zahlungen.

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

### 2026-12-21 — Benutzeranleitung #208 und lokale Demo-Instanz (Etappe 1)

Owner decision 2026-12-21: Die Benutzeranleitung für normale Mitglieder wird als LaTeX/PDF-Projekt unter `docs/anleitung/` mit idempotent befüllbarer lokaler Demo-Instanz umgesetzt. Etappe 1 (Pilot) umfasst Gerüst, Makros, Screenshot-Manifest, Befunde und ausschließlich die drei Kapitel Einladung/Anmeldung/Passwort, Dashboard/Mein Konto sowie Gerät ausleihen/reservieren (ca. 8–12 Seiten, 12–20 Screenshots); keine Rollenkapitel, keine Änderungen an `src/`, keine Produktion, keine echten Daten oder Mails, kein Push/PR/Merge und keine CI-Änderungen. Etappe 2 folgt erst nach ausdrücklicher Freigabe.

Branding: IV Brohltal, Theme A, festes `DEV_ANNUAL_DATE=2027-01-02`; Logo und Bienenfoto dürfen aus der alten IV-Brohltal-Seite übernommen werden, Mitgliederliste und personenbezogene Textbilder nicht. Für fehlende Bilder sind passende eigene oder generierte Illustrationen ohne Urheberrechtsverletzung zu verwenden (die Bildgenerierungsfunktion war in dieser Sitzung technisch nicht verfügbar; eigenständige SVG-Illustrationen wurden lokal gerendert). Demo-Daten ausschließlich synthetisch, Personen nur aus dem „Biene Maja“-Motivumfeld mit neutralen Nachnamen und `@example.invalid`; alle fachlichen Rollen mit mindestens einem Konto, technische Recovery-Rolle separat; Ameisensäure/Varroa als realistisches Kampagnenprodukt ohne abweichende Verkaufsformulierung. Passwörter und MFA-Secrets ausschließlich in `local-data/` (gitignored), niemals in Repository, PDF oder Screenshots.

Roadmap: #208 als v0.9.0/core aufgenommen (`depends: 68`), `77-prep` setzt #208 zusätzlich voraus, L-12 umfasst #208. Befunde: normale in `docs/anleitung/BEFUNDE.md`, sicherheits-/rechtebezogene ausschließlich in `local-data/BEFUNDE-SICHERHEIT.md`; keine eigenmächtigen Fixes.

Owner-Präzisierung 2026-12-21 (Feedbackrunde): Die Anleitung verwendet durchgehend großgeschriebene Du-Form (`Du`, `Dein`). Screenshots zeigen keine lokalen Demo-Hinweise (Designvorschau/lokaler Testmodus werden nur für die Aufnahme per CSS ausgeblendet) und werden gut lesbar gesetzt. Das Thema Ameisensäure wird als normales Kapitel „Sammelbestellungen“ erklärt (Kapitel 4), ohne eigene Arzneimittel-Sonderanleitung. Owner-Präzisierung 2026-12-21 (Funktionsbündel): Die früheren Rollenausgaben entfallen. Das Mitglieder-PDF enthält alle normalen Mitgliedsfunktionen; Administrative Funktionen werden jeweils als eigene, in sich geschlossene Funktions-PDFs ohne erneute Einladungs-/Login-Erklärung gebündelt (Geräteverwaltung, Sammelbestellungen verwalten, Redaktionssystem, Termine verwalten, Mitgliederverwaltung, Rollen und Rechte, Finanzen, Vereinsauftritt, Dokumente verwalten, Rundschreiben, Jahresablauf und Völkermeldungen). Die Funktionsmatrix liegt in `docs/anleitung/funktionen.json`, die Ausgaben unter `docs/anleitung/ausgaben/` (`mitglied.pdf`, `funktionen/*.pdf`, Einzelkapitel der Mitgliederanleitung). Owner-Präzisierung 2026-12-21 (Endanwenderqualität): Die Anleitungen sind für Endanwender ohne IT-Kenntnisse geschrieben. Funktions-PDFs erklären alle Prozessschritte von der Übersicht bis zur Bestätigung mit sichtbaren Menü-/Schaltflächenbezeichnungen und passenden Screenshots (bei Bedarf mit roter Hervorhebung), ohne URL-Pfade oder englische Rechte-/API-Bezeichnungen; Berechtigungen werden auf Deutsch genannt. Die Mitgliederanleitung bleibt die einzige vollständige Mitgliederausgabe; Funktions-PDFs sind ebenso ausführlich wie nötig, ohne unnötigen Text. Zusätzlich gehört eine Entscheidungsvorlage (`ausgaben/vorstandsentscheidungen.pdf`, Quelle `docs/anleitung/entscheidungen/vorstand.tex`) zu den Ausgaben; sie fasst B01–B09, weitere offene Vorstandsentscheidungen und formale Freigaben zusammen und wird bei Änderungen der Fachregeln, des Lastenhefts oder der Freigabegates mitgepflegt. Für Erstellung und Pflege der Dokumentation werden ausschließlich DeepSeek-Agenten verwendet, keine ChatGPT-/OpenAI-Agenten. Die Pflege ist über R23 und `tests/test_anleitung_demo.py` abgesichert; `devtools/capture_anleitung.py` und `devtools/build_anleitung.py` reproduzieren Screenshots und PDFs nach Website-Änderungen; der Stil- und Pflegevertrag steht in `docs/anleitung/README-AGENTEN.md`.

Umfang/Betroffene Regel: `docs/anleitung/`, `devtools/`, Tests unter `tests/`, Roadmap/DECISIONS; [README-AGENTEN.md](../../docs/anleitung/README-AGENTEN.md), [BEFUNDE.md](../../docs/anleitung/BEFUNDE.md).

### 2026-12-22 — CVE-2026-137940 in Pillow 13.0.0 eng begrenzt akzeptiert

Owner decision 2026-12-22: pip-audit blocks all PR CI on `CVE-2026-137940` (alias `GHSA-rr9w-vmjp-9cg9`) in Pillow 13.0.0; no fixed Pillow release existed at decision time (latest PyPI 13.0.0; upstream fix commit `f1d7ae17507a9131ee5f7599dd045a6ef4d40e08`, PR #10641 merged 2026-11-27). The owner explicitly accepts the residual risk only for exact `CVE-2026-137940` / `pillow` / `13.0.0` until `2027-02-28`, with expiry-inclusive review. The advisory requires a crafted TIFF mode-I image passed to ImageMath integer division/modulo with a -1 operand; application uploads accept only JPEG/PNG/WebP and current source never imports or calls ImageMath. Implemented as a fail-closed `deploy/ci/pip_audit_gate.py` wrapper with `deploy/ci/pip_audit_exceptions.json`: full findings remain printed (including accepted findings with aliases/fix versions), malformed or expired records, duplicate entries, malformed reports, scanner errors, inconsistent exit codes and any unlisted finding fail. Reassess before expiry or on Pillow upgrade, upload-format change or ImageMath introduction; remove the exception once a fixed release is locked. No other dependency/Trivy exception or release authorization follows.

Umfang/Betroffene Regel: Abhängigkeitsprüfung/pip-audit; [CI_SECURITY.md](../../docs/CI_SECURITY.md), [TEST_CONCEPT.md](../../docs/TEST_CONCEPT.md), `deploy/ci/pip_audit_gate.py`, `deploy/ci/pip_audit_exceptions.json`.

### 2026-12-22 — Branch-Protection und Aggregate-Gate für `main`

Owner decision 2026-12-22: Branch protection for `main` is enabled with pull-request requirement, strict required status checks, no admin bypass, no force-pushes or deletion, and required conversation resolution. The CI workflow adds a lightweight always-running aggregate `gate` job that verifies exact `main_ci_reuse`, `checks` and `infrastructure` results without repeating tests or builds; it is the sole intended required status context. The rollout order is to merge the workflow first and then change the required context from `checks` to `gate` so existing PR heads are not blocked. Exact reusable PR CI on an identical main merge remains governed by ADR-0019; no change to release, production, automerge or auto-deploy gates.

Umfang/Betroffene Regel: CI/Branch-Protection; [CI_SECURITY.md](../CI_SECURITY.md), [ADR-0019](../adr/0019-reuse-pr-ci-on-main-merge.md), [TEST_CONCEPT.md](../TEST_CONCEPT.md).

## Owner-bestätigte aus Audit 2026-12-18 abgeleitete Invarianten

Am 2026-12-18 durch den Owner bestätigt; Quelle: [docs/audits/2026-12-18-audit-report.md](../audits/2026-12-18-audit-report.md). Die Regeln stehen in [DOMAIN_RULES.md](DOMAIN_RULES.md#aus-audit-2026-12-18-abgeleitete-invarianten-owner-bestätigt-2026-12-18):

- Bestätigungs-Bindung (FIN-04, FIN-11)
- MFA-Frische zentral (FIN-01)
- Unbekannt ≠ Null in Summen und Exporten (FIN-10)
- Seed- und Datenmigrationen (FIN-08)
- Konsistente Lesesicht für zahlungsleitende Ausgaben (FIN-06)

## Offene Entscheidungen

Keine offenen Entscheidungen aus den zuvor gelisteten Punkten; alle wurden am 18.12.2026 entschieden. Außerhalb der Agentenregeln bleibt die FIN-01-Frage zur Frischematrix bzw. zum 60-Minuten-Wunsch ein separates, unabhängig zu prüfendes Sicherheitsthema gemäß Auditbericht.

Aus den Entwürfen vom 2026-12-20 warten auf Owner-Freigabe: die Regelstraffung mit neuer Kern-`AGENTS.md`, die Modell- und Reviewpolitik einschließlich Abschaltung der lokalen Agenten, die Provider-/Modell-Allowlist und das Prüfskript unter `docs/tools/`. Technisch offen und nicht als vorhanden zu behaupten: automatisches Fallback- und Rückwechselverhalten (Rate-Limit/Rückwechsel) sowie ein realer Fallback-/Rate-Limit-Test. Branch-Protection für `main` wurde am 2026-12-22 gemäß dem oben dokumentierten Owner-Entscheid aktiviert. Das GitHub-Label `needs-independent-review` wurde am 2026-12-20 angelegt. Der lokale Lauf von `python3 -I docs/tools/validate_agent_models.py` am 2026-12-20 meldete in der globalen Konfiguration `~/.config/opencode/opencode.json` 8 Abweichungen (Terra, Luna, lokale Agenten) und in den Agentendefinitionen 2 Abweichungen (lokale Agenten); die globale Konfiguration wurde nicht geändert, die Bereinigung bleibt beim Owner.
