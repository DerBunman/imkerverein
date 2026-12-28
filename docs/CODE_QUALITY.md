# Verbindliche Codequalitäts- und Abnahmeregeln

Gilt dauerhaft für Entwickler und KI-Agenten. Anforderungen und Sicherheitsgrenzen haben Vorrang; Qualität ist Teil jedes Features. Siehe AGENTS, PERFORMANCE_GUIDELINES, PERMISSION_MODEL, MODULE_CONTRACTS und RELEASE_GATES.

| ID | Regel |
|---|---|
| CQ-01 | KISS und YAGNI: kleinste fachlich korrekte Lösung, keine spekulativen Frameworks/Abstraktionen oder generischen Repository-Schichten. |
| CQ-02 | DRY bei tatsächlich gleicher Semantik; bestehende zentrale Services, Selektoren, Policy, Audit, UI und Registries wiederverwenden, nicht kopieren. |
| CQ-03 | Single Responsibility und Separation of Concerns: HTTP/Forms, Lesezugriff, transaktionale Fachlogik, Autorisierung, Modelle und Darstellung mit klaren Verantwortlichkeiten. |
| CQ-04 | Single Source of Truth für fachliche Regeln, Konfiguration und feste Berechtigungscodes; keine impliziten Rechte, keine hartcodierten variablen Gebühren/Vereinsregeln. |
| CQ-05 | Explizite Datenflüsse, sprechende Namen, kleine kohärente Funktionen, verständliche Schnittstellen; Komposition vor unnötigen Klassenhierarchien. Typen an Modulgrenzen, soweit hilfreich. |
| CQ-06 | Fail closed, least privilege, atomare Writes/Audit, Constraints und bei Bedarf Locks/Idempotenz; Historie erhalten, kein stilles Überschreiben. |
| CQ-07 | Diff auf Duplikate, unnötige Schleifen, tote Funktionen, entfernte Funktionsaufrufe und Call-Sites, Fehlerpfade, Nebenwirkungen, Ressourcen und Sicherheit prüfen; keine sachfremden Formatierungs- oder Großrefactorings. |
| CQ-08 | Neue Abhängigkeiten minimieren, Lockfiles und unterstützte Versionen; keine Dev-Tools im Produktionsimage, keine zusätzlichen Dienste ohne ADR. |
| CQ-09 | Aussagekräftige Tests für Verhalten, Grenzen, Fehler, Autorisierung, Wachstum, Bestandserhalt und Audit; keine Tests abschwächen, um einen Refactor zu akzeptieren. |

## Ruff und technische Schulden

Blockierendes Ruff-Profil in pyproject.toml bleibt maßgeblich (derzeit E4/E7/E9/F/I/RUF012/RUF100/EXE/B006/B007/B023). Erweiterter Report C90/PLR/SIM/B/PERF/DJ/PIE lokal bewerten. B/PERF und echte Korrektheitsprobleme priorisieren; SIM/DJ/PIE und Komplexität nach Review schrittweise in das blockierende Profil übernehmen. Kein blindes unsafe-fixes oder pauschale noqa/ignore/Exclude-Erweiterung. Neue Ausnahme nur eng begrenzt, begründet und mit Owner-Review; keine Risiken selbst akzeptieren.

Review-Schwellen (keine künstlichen Aufteilungsgebote): zyklomatische Komplexität >10, >5 Parameter, >12 Verzweigungen, >50 Anweisungen. Verständliche explizite HTTP-Status- und Testwerte nicht sinnlos durch Konstanten ersetzen; fachliche Konstanten und wiederholte Regeln dagegen benennen. Historische erweiterte Reports sind keine aktuelle oder genehmigte Baseline.

`line-length = 100` in `pyproject.toml` bleibt ein Richtwert für Lesbarkeit und Formatierung; E501 ist nicht Teil des blockierenden Ruff-Profils, und `ruff format` ist kein Gate (Owner-Entscheidung 2026-12-28 zu AUD-16). Neue oder geänderte Zeilen sollen diesen Rahmen möglichst einhalten; eine globale E501-Aktivierung, ein E501-Ratchet oder eine Massenformatierung bedarf einer eigenen Entscheidung und dokumentierten Baseline. Keine pauschalen `noqa`-/Ignore- oder Exclude-Erweiterungen.

Vor CI ist der lokale Vergleich `make quality-check QUALITY_BASE=<genehmigter-vollständiger-SHA>` erforderlich für Code-/Test-/Toolingänderungen. Base ist der vor Arbeitsbeginn dokumentierte, vom Owner akzeptierte Vorfahr (normalerweise die aktuelle main-Basis; bei laufendem genehmigtem Integrationspaket dessen ausdrücklich festgelegter Qualitätscheckpoint). Kein rollierendes Verschieben zur Umgehung neuer Findings. Vergleich beider Git-Snapshots mit gleicher Ruff-Version und Kandidatenkonfiguration, gleiche Regelgruppen; keine Zeilennummern als Identität. Neue oder zahlenmäßig erhöhte Findings pro Datei/Regel/Meldung führen zum Fehler, entfernte Findings werden getrennt gezählt. Der Vergleich ist ein Ratchet, kein Beweis semantischer Gleichheit: eine entfernte und identische neue Meldung in derselben Datei kann sich ausgleichen, Umbenennungen können als neu erscheinen. Diff-Review und make quality-report bleiben erforderlich; Konfigurations-/Suppression-Änderungen ausdrücklich reviewen. Bei notwendiger Ausnahme dokumentierte Entscheidung statt stiller Baseline-Anpassung. Keine neue automatische CI-Stufe für diesen lokalen Vergleich; weitere blockierende Ruff-Regeln erst nach lokaler Bereinigung/Validierung und Freigabe.

Für dieses laufende Integrationspaket vom Owner am 15.12.2026 bestätigter, fester Vergleichscheckpoint: `ef334a95d35d4c83ba53b4a49cdb892591a804dd` (Stand unmittelbar vor dieser Governance-Änderung). Er friert keine offenen Qualitätsbefunde als akzeptierte Risiken ein. Der bestehende #178-Qualitätsreview bleibt offen, bis Befunde bewertet und erforderliche Korrekturen umgesetzt sind.

## Definition of Ready (vor Implementierung)

- AGENTS, relevante Anforderungen, Architektur, Modulverträge, Roadmap/Issue und Abhängigkeiten lesen; bestätigte und offene Regeln unterscheiden.
- Vorhandene Services/Selektoren/Policy/Registries/UI und wiederverwendbare Tests identifizieren. Sicherheits-, Datenschutz-, Audit- und Datenintegritätsgrenzen sowie mögliche Migrationen benennen.
- Erwartete Datenmengen, SQL-Wachstum, Payload-/Ressourcenauswirkungen und gemeinsame Navigation/Dashboard berücksichtigen. Abnahmetests und Route-Budgets definieren.
- Fokus/Branch, exakte Basis, Qualitätsvergleichsbasis, lokale Prüfbefehle und CI-Trigger feststellen; lokale Prüfungen bleiben erste Wahl, CI-Läufe zur Validierung und Fehlerbehebung sind ohne zusätzliche Freigabe zulässig.

## Definition of Done

Vor Abschluss und Übergabe: fachliche Kriterien, wiederverwendete Architektur, Query-Budgets und Wachstum, kein neuer unbegründeter Qualitätsbefund, positive/negative Tests einschließlich MFA/Widerruf/Feldrechte, atomarer Audit-Delta, Migration/Bestandserhalt falls relevant, mobile/desktop UI und Fehlerpfade, bewertete Security-/Dependency-/Image-Befunde, konsistente Doku/Issue und lokal nachgewiesene Checks am exakten Kandidaten. Nicht anwendbare Prüfschritte begründen.

Jeder Agent führt verfügbare lokale Checks zuerst aus und bietet dem Owner lokale Tests mit kopierbarem Befehl an. Bei fehlender eigener Laufzeitumgebung die lokale Ausführung durch den Owner anfordern und tatsächliche Ausgabe abwarten. Lokale Prüfungen bleiben erste Wahl; CI-Läufe zur Validierung, Fehleranalyse und Fehlerbehebung sind ohne zusätzliche Freigabe zulässig, unnötige Duplikate sind zu vermeiden. Push, PR-Erstellung und Merge bleiben nach den Freigaberegeln zustimmungsbedürftig; der PR-getriggerte Workflow ist die abschließende unabhängige Prüfung. Lokales Grün ersetzt nicht die erforderliche PR-CI.

Vor Merge zusätzlich: erfolgreicher erforderlicher PR-CI-Lauf für den aktuellen Kandidaten, fachlicher/technischer Review und dokumentierte Restpunkte. Main-CI darf diesen Lauf nach PR-Merge nur unter der exakten fail-closed Tree/Base/Head-Prüfung in ADR-0019 wiederverwenden. Release/Produktion bleiben separat nach RELEASE_GATES freigabepflichtig.

### Verbindliche visuelle und interaktive Abnahme (UI-Q01–UI-Q11)

Für jede neue oder wesentlich geänderte Benutzeroberfläche ist die visuelle Definition of Done in UI_GUIDELINES.md zusätzlich verbindlich. Vor Implementierung Referenzansichten und gemeinsame Komponenten identifizieren; vor Abschluss und Übergabe tatsächliche lokale Browseransichten in relevanten Zuständen auf Desktop und Mobilgeräten prüfen, offensichtliche Mängel beheben und Evidenz dokumentieren. Technisch grüne Tests oder eine reine Template-Prüfung ersetzen keine visuelle Abnahme. Ist ein Browserlauf nicht möglich, genaue manuelle Prüfschritte an den Owner übergeben und den Abnahmepunkt bis zur Rückmeldung oder ausdrücklichen Owner-Abnahme offen halten. Keine unnötigen zusätzlichen CI-Jobs, keine geschwächten Qualitäts-, Sicherheits- oder Freigabegates.

Für jede neue oder wesentlich geänderte UI ist zusätzlich UI-Q11 zu prüfen: sinnvolle progressive Interaktionen mit JavaScript/Fetch/AJAX umsetzen oder den fehlenden Nutzen konkret begründen. Vorhandene synchrone und asynchrone Fachpfade müssen dieselben serverseitigen Sicherheits- und Fachregeln durchsetzen. Lokale Abnahme umfasst relevante Interaktionen, Fehl-/Rennzustände, aktuelle Autorisierung, Doppelsubmit, Fallbacks und begrenzte Requests/SQL-Abfragen/Payloads. Tatsächliche Browsernachweise oder offene manuelle Prüfschritte dokumentieren; keine CI als Ersatz für lokale Interaktionsprüfung.

## Abschlussbericht je Arbeitspaket

Issue, Branch, Base und exakter Head-SHA; Änderung und Wiederverwendung; Performance (gemessen vs erwartet), Qualität und Sicherheits-/Audit-Auswirkungen; je Test exakter Befehl, Ergebnis/Skip-Grund/nicht ausgeführt; lokale manuelle Abnahme, CI-Status, offene Risiken und nächster kopierbarer Befehl. Keine erfundenen Testnachweise oder automatische Selbstfreigabe.

Transaktionstests mit echten parallelen PostgreSQL-Verbindungen müssen ihre fachlichen Testdaten selbst anlegen (auch Tarife und Mitgliedschaftstypen). Nicht auf durch frühere TransactionTestCase-/pytest-django-Flushes entfernte Migrations-Seeds oder globalen serialisierten Rollback vertrauen; dieser kann mit neu erzeugten Django-Systemdaten kollidieren. Paralleltests sollen unabhängig von der Ausführungsreihenfolge und mit separaten DB-Verbindungen arbeiten. Bei nebenläufigen Serviceaufrufen keine globalen Template-Render-Signale des Django-Testclients zur Ergebniszuordnung verwenden. Unabhängige HTTP-/Policy-Tests bleiben bestehen. Neue PermissionCodes immer zugleich im unabhängigen EXPECTED-Vertrag in tests/integration/test_authorization_matrix.py ergänzen, einschließlich MFA-/Objektscope- und Negativmatrix.


## Verbindliche Definition of Done für Tests (#158/#180)

TEST-01–TEST-07 aus [TEST_CONCEPT.md](TEST_CONCEPT.md) sind Bestandteil jedes Reviews und der Definition of Done. Bei neuen/geänderten Tests muss der Agent Testniveau, Wiederverwendung und minimalen Fixture-Aufwand prüfen, Passwort-/Auth-Sicherheitsgrenzen einhalten, keine doppelten bzw. unnötigen Prüfungen hinzufügen und notwendige teure Integrationstests ausdrücklich erhalten. Vollständige lokale Suite und Qualitätsvergleich am Kandidaten dokumentieren; Gesamtdauer und die 25 langsamsten Phasen gegen eine vergleichbare Basis prüfen und auffällige Regressionen beheben oder begründen. Ist die Laufzeit nicht gemessen, bleibt dieser Nachweis offen; keine Abnahme aus der bloßen Existenz von Tests ableiten. Kein Wegoptimieren von Testabdeckung, Negativfällen, Datenintegrität, realem PostgreSQL, tatsächlicher Authentifizierung oder Release-Gates. Keine pauschale zeitliche Obergrenze ohne Messbasis.
