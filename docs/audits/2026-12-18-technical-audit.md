# Technischer Gesamtaudit – Fortschritt

Status: **laufend, keine technische oder fachliche Freigabe**. Dieses Dokument ist
der dauerhafte Wiedereinstiegspunkt; es enthält nur Auditfortschritt und
Prüfergebnisse, keine Änderung bestehender Projektregeln.

## Auftrag und Grenzen

Gesamtes Repository einschließlich gemergter Entwicklungen, lokalem Feature-Branch,
uncommittetem Arbeitsstand, Wechselwirkungen, Architektur, Fachlichkeit,
Sicherheit, Datenschutz, Performance, Integrität, Tests, UI, Betrieb und
Dokumentation prüfen. Befunde nach P0–P3 und Evidenzstatus erfassen; getrennt
davon verbleibende Unsicherheiten und nicht geprüfte Bereiche nennen.

Auditphase ausschließlich lesend, ausgenommen Auditdokumente und zulässige
nichtdestruktive lokale Prüfungen. Keine Änderungen an Anwendungscode,
Migrationen, Regeln, Roadmap oder Issues; keine Commits, Pushes, PRs, Merges,
GitHub-CI oder Eingriffe in Produktion. Bestehende Änderungen nicht verändern
oder entfernen. Umsetzung erst nach ausdrücklicher Freigabe.

## Ausgangsstand am 18.12.2026

- Branch: `feature/96-base-acceptance`.
- HEAD: `4dc6198287d52ecd27edd507a96e53d558372cce`.
- Lokaler `main`: `f42bc3ba0f9178669989ceb29c20c5eab05b7263`;
  lokal gespeicherter `origin/main`: `4d4a8dbf214d31bb231ee5a350a804322e83a419`.
  Ob diese Referenzen aktuell sind und wie sie sich unterscheiden, ist noch
  zu prüfen; kein Fetch ausgeführt.
- Bereits vor Auditbeginn geändert:
  `docs/DATA_MODEL.md`, `docs/MEMBERSHIP_FEES.md`,
  `src/fees/membership_reports.py`, `src/fees/models.py`,
  `src/fees/templates/fees/membership_reports.html`,
  `tests/integration/website_cms/test_membership_reports.py`.
- Bereits vor Auditbeginn unversioniert:
  `src/fees/migrations/0022_association_report_chain.py`,
  `src/fees/migrations/0023_association_report_coverage.py`,
  `src/fees/report_baseline.py`,
  `tests/integration/website_cms/test_report_baseline.py`,
  `tests/integration/website_cms/test_report_coverage_migration.py`.
- Vorher laufende Implementierung wurde bei Auditbeginn angehalten; der Agent
  bestätigte, seit seinem Start keine Dateien geändert zu haben.
- `git diff --check` war beim Erfassen erfolgreich. Vorherige Testergebnisse
  sind historisch, nicht automatisch Nachweis für den gesamten Auditstand.

## Arbeitspakete

| Paket | Umfang | Stand |
|---|---|---|
| A | Inventar, Architektur- und Dokumentenlandkarte, Referenzstände | Bestandsaufnahme abgeschlossen; kein Qualitätsreview |
| B | Authentifizierung, MFA, Berechtigungen, Datenschutz, Web-Sicherheit | Teilreview eingegangen; Befunde verifizieren |
| C | Fachlichkeit, Finanzen, Mitgliedschaft, Integrität, Nebenläufigkeit | Expert-Teilreview eingegangen; Befunde verifizieren |
| D | Infrastruktur, Betrieb, Lieferkette, CI und Teststrategie | Developer-Teilreview eingegangen; Befunde verifizieren |
| E | Architekturqualität, UI, Accessibility, Performance-Evidenz | Teilreview eingegangen; Befunde verifizieren |
| F | #96-Meldungskette: bestehender unabhängiger Sicherheitsreview | Review eingegangen; Befunde verifizieren |
| G | Requirements-/Roadmap-/Issue-Abgleich und Konsolidierung | Teilreview eingegangen; Befunde verifizieren |
| H | Priorisierter Gesamtbericht und Maßnahmenplan | Zwischenbericht erstellt; Vollständigkeitseinschränkungen dokumentiert |

Die Pakete arbeiten lesend und sollen Überschneidungen begrenzen. „Läuft“
ist bei Unterbrechung kein Nachweis eines aktiven Prozesses: Ergebnisse bzw.
den konkreten Zwischenstand bei Wiederaufnahme zunächst prüfen.

## Bestätigte Findings und Verdachtsfälle

### Vorläufige Review-Befunde #96

Nachstehend sind konkrete Ergebnisse des unabhängigen Expert-Reviews zur
Wiederaufnahme gesichert; **noch nicht zentral reproduziert oder endgültig
klassifiziert**. Sie betreffen den uncommitteten Arbeitsstand, nicht automatisch
`main`. Keine Korrektur während des Audits.

- **A96-01, vorläufig P1 – Risiko der Unbenutzbarkeit durch Historiengrenzen.**
  `src/fees/report_baseline.py:16–19`, `src/fees/membership_reports.py:124–135,
  178–198, 219–230`: Review zufolge werden 250 Berichte und 5.000 historische
  Zeilen vor, nicht einschließlich des neuen Schreibvorgangs begrenzt. Ein
  nach dem Schreiben überschrittener Grenzwert könne alle Folgevergleiche
  blockieren. Nachweis durch Grenztests erforderlich; Lösung: resultierenden
  Umfang prüfen und sicheren Umgang mit langer Historie definieren.
- **A96-02, vorläufig P1 – unvollständige Snapshots als leer interpretiert.**
  `src/fees/membership_reports.py:124–133`,
  `src/fees/report_baseline.py:79–90`: Vorinitialisierte leere Zeilenlisten
  machen laut Review die Prüfung auf fehlende Daten wirkungslos. Eine leere
  Teilmeldung bzw. verlorene Vollmeldungszeilen könnten als gültig gelten.
  Produktionspfad und mögliche gültige leere Vollmeldungen gesondert prüfen;
  empfohlene Tests: fehlende/inkonsistente Zeilen und erwarteter Zeilenumfang.
- **A96-03, vorläufig P2 – technische Revisionswechsel als Fachänderung.**
  `src/fees/membership_reports.py:86–103`,
  `src/fees/report_baseline.py:108–117`: vollständiger Dictionary-Vergleich
  berücksichtigt `revision_id` und `selection_id`. Review-Szenario: Wert
  3 → 4 → 3 erzeugt trotz identischer Fachwerte eine Differenz. Fachwerte
  separat vergleichen und Herkunft dennoch im Snapshot bewahren; Regressionstest.
- **A96-04, vorläufig P2 – natives Datum falsch vorausgefüllt.**
  `src/fees/membership_reports.py:44,264–266`, `src/config/settings.py:129–131`:
  Expert meldet eine isolierte lokale Django-Probe mit `value="01.01.2027"`
  für `type=date`, das ISO-Format benötigt. Browserwirkung und aktuellen Stand
  reproduzieren; ISO-Format im Widget und HTML-Regressionstest prüfen.
- **A96-05, vorläufig P2 – erste Vollmeldung zeigt scheinbar alle als neu.**
  `src/fees/membership_reports.py:117–119,146–148`,
  `src/fees/templates/fees/membership_reports.html:14–20`: leere technische
  Ausgangsmenge wird laut Review als externe Vergleichsbasis interpretiert,
  obwohl keine Basis belegt ist. „Keine belegte Vergleichsbasis“ gesondert
  darstellen und ersten Vollstand testen.
- **A96-06, vorläufig P3 – Historie auf jüngste 50 Einträge beschränkt.**
  `src/fees/membership_reports.py:330–334`,
  `src/fees/templates/fees/membership_reports.html:64`: ältere Nachweise nur
  über bekannte ID, ohne Seitenwechsel oder Referenzsuche zugänglich.
  Paginierung oder direkte Abdeckungslinks prüfen; Langdaten-/Rechtetests.

Reviewstärken: alte Stände bleiben laut Prüfung `unknown`; explizite Abdeckung,
ausgewählte Teilmeldungsfälle, atomare Speicherung mit Audit und frisch geprüfte
Berechtigungen sind angelegt. Fehlende Evidenz: echte konkurrierende POSTs mit
separaten PostgreSQL-Verbindungen, Widerruf zwischen Vorbereitung und
Speicherung, Browser-/Lasttests. Der als `sha256` bezeichnete Auditwert ist
laut Review ein HMAC über die gesamte Vorschau und kein unabhängig
reproduzierbarer Nachweis des gespeicherten Teilinhalts.

#### Unabhängige Verifikation A96-01/02

Auf HEAD `98f051f` über reguläre HTTP-Route und isoliertes synthetisches
PostgreSQL 17.12: 12 gezielte Prüfungen bestanden, inkl. temporärer Probe und
elf bestehender Baseline-Tests. Nach Speicherung erneut über neue Verbindung
gelesen; keine CI oder Produktionszugriffe.

- **A96-01 bestätigt, P2:** 249 → 250 Berichte und 4.999 → 5.000 Zeilen
  funktionieren. 250 → 251 bzw. 5.000 → 5.001 werden noch gespeichert
  (HTTP 302), danach scheitern Voll- und Teilvergleiche (400); gespeicherte
  Detailansicht bleibt erreichbar (200). Grenzen werden vor Hinzufügen statt
  für resultierenden Zustand geprüft. 21 Vollmeldungen à 250 können genügen.
  Grenzregressionen inkl. unveränderter Audits nach Ablehnung und ein
  begrenzter Weg für bereits lange Historien erforderlich.
- **A96-02 bestätigt, P1 bei korrumpierten Daten:** Nach direkter Simulation
  von fehlenden Snapshotzeilen im isolierten Test-DB wurden zuvor gemeldete
  Mitglieder als neu bzw. Änderungen erneut angeboten und weitere Nachweise
  gespeichert. Es ist **kein regulärer Löschpfad** und kein echter Datenverlust
  nachgewiesen. Eine gültige leere Vollmeldung blieb benutzbar; leere
  Teilmeldung wurde beim Vorbereiten abgewiesen. Unvollständige JSON-Payload
  mit korrekter ID wurde akzeptiert. Erwartete Zeilenanzahl und Payload-
  Integrität nachweisen, beschädigte Stände sperren, keine Rekonstruktion aus
  heutigen Daten; gültige leere Vollmeldungen weiter zulassen.

Temporäre Reproduktion: `/tmp/opencode/a96-verify-E8x60C/test_a96_probe.py`;
Laufprotokoll `/tmp/opencode/a96-verify-E8x60C/result.log`. Diese temporären
Dateien sind keine dauerhafte Repository-Evidenz.

Weitere Befunde noch nicht konsolidiert. Den früher lokal gemeldeten
CVE-Gate-Fehler nicht ohne aktuellen Nachweis als gegenwärtig bestätigte
Schwachstelle einstufen.

### Vorläufige Sicherheits- und Datenschutzbefunde

Unabhängiger Expert-Teilreview, zentral noch nicht reproduziert. Der Reviewer
nennt keine bestätigten P0 im geprüften Ausschnitt; das ist keine globale
Sicherheitsfreigabe. Die folgenden IDs und Prioritäten sind vorläufig.

- **SEC-01, P1, vom Reviewer als Fehler bestätigt:** zusätzliche Rollen und
  Direktrechte an mitgliedsgebundene Konten prüfen laut
  `src/accounts/role_admin.py:34–39,258–266` und
  `src/members/selectors.py:88–93` die eindeutig verifizierte, passende
  Mitgliederadresse nicht so wie die Grundrollenprüfung
  `src/accounts/member_base_role.py:44–50`. Kontrakt
  `docs/PERMISSION_MODEL.md:82`; bestehender Test
  `tests/integration/test_role_administration.py:471–499` ist zu prüfen.
  Folge: unzureichend verifizierte Mitgliedskonten könnten zusätzliche Rechte
  erhalten. Vorschlag: gemeinsame Eignungsprüfung für mitgliedsgebundene
  Grant-Ziele, Recovery-Konten/Entzüge separat erhalten. Aufwand 1–2 Tage;
  Einladungs- und Mailwechsel-Semantik beachten. Negativfälle, Entzug und
  indirekte Rollenänderung testen.
- **SEC-02, P1, vom Reviewer mit synthetischem LogRecord reproduziert:**
  `src/accounts/logging.py:5–21`, `src/accounts/urls.py:49`,
  `src/accounts/email_change_views.py:73–84`: Filter redigiert den Link zum
  E-Mail-Wechsel nicht, während Einladungslinks entfernt werden. Gespeicherte
  produktive Tokens oder ein Kontoübernahmeweg sind nicht nachgewiesen;
  weitere Bestätigung benötigt Konto, Passwort und ggf. MFA. Zentrale
  Redaktionsliste und Logs/Proxy prüfen. Parametrisierte Tests aller
  Tokenrouten, Logging-Argumente und Querystrings; Aufwand 0,5–1 Tag.
- **SEC-03, P2, Verhalten bestätigt, Regelzuordnung offen:** aggregierter
  Beitrags-CSV-Export `src/fees/association_views.py:230–248` verwendet
  globale Zahlungslese-/Verwaltungsrechte, kein separates `fees.export` und
  keinen Exportnachweis. `docs/MEMBERSHIP_FEES.md:32` und
  `docs/SECURITY_CONCEPT.md:8` mit aktuellen Verträgen abgleichen; noch kein
  gesicherter Policy-Verstoß. Rechtskatalog-/Auditentscheidung, GET-read-only,
  scoped Grants, MFA und Widerruf prüfen; Aufwand 1–3 Tage.
- **SEC-04, P2, Datenschutzrisiko/Entscheidung offen:** Kontoadressen sind in
  `src/accounts/role_admin_views.py:51–125` außerhalb des Mitglieder-Lesescope
  sichtbar; `tests/integration/test_role_administration.py:530–548` erwartet
  das. Berechtigten Informationsbedarf und Recovery abwägen; kein eindeutiger
  Vertragsverstoß nachgewiesen. Aufwand 0,5–2 Tage.
- **SEC-05, P3, dokumentierte Härtungslücke:** CSP nur Report-Only,
  `src/website/security_headers.py:4–18`; keine XSS-Ausnutzung belegt.
  Umstellung erst nach qualifizierten Browserabläufen und Bewertung von
  Inline-Stilen; Aufwand 1–3 Tage.
- **SEC-06, P3, Inkonsistenz/Verdacht:** CSV-Formelpräfixprüfung in
  `src/fees/association_views.py:225–227` schmaler als
  `src/members/import_csv.py:18,102–105`. Tatsächliche Erreichbarkeit und
  Tabellenprogramm-Verhalten unbewiesen. Gemeinsame Absicherung nur bei
  identischer Semantik prüfen; Grenzwerttests, Aufwand 0,25–0,5 Tage.

Der Reviewer nennt als Stärken explizite Policy ohne implizite Staffrechte,
MFA-Epoch/Gerätebindung, Schutz vor TOTP-Replay, begrenzten und auditierten
Mitgliederexport sowie Medienzugriffsprüfung vor 304. Geprüft wurden zentrale
Dienste und repräsentative Pfade, nicht alle Endpunkte, Bild-/PDF-Parser,
Outbox, Produktivlogs, Providerintegration oder Git-Historie. Keine vollständige
Test-, Browser-, Last- oder Concurrencyausführung in diesem Paket.

### Vorläufige Architektur-, UI- und Performancebefunde

Developer-Teilreview, zentral noch nicht reproduziert. Codebasierte
Beobachtungen ersetzen keine reale visuelle oder Lastabnahme.

- **UX-01, P2, #96-Arbeitsbaum:** Auswahl der Teilmeldung geht beim
  Paginieren oder nach einem Eingabefehler verloren,
  `src/fees/templates/fees/membership_reports.html:23–34,58`,
  `src/fees/membership_reports.py:303–329`: GET-Seitenlink verwirft
  POST-Auswahl; Fehler zeigt laut Review nicht das gebundene Formular erneut.
  Belegtest mit ≥26 Mitgliedern, Auswahl, Seite 2 und korrigiertem Fehler;
  Lösung: geschützten Zustand im Prüfschritt bewahren, keine IDs in GET.
  Aufwand mittel; Sicherheits-/Fallbacktests erhalten.
- **UX-02, P2, #96-Arbeitsbaum:** Vergleich und Bestätigung rendern bis zu
  500 Vorher-/Nachher-Zeilen bzw. 250 Bestätigungszeilen trotz paginierter
  Vorschau, `src/fees/templates/fees/membership_reports.html:17–33,48–57`.
  DOM-/Payload-Größe noch nicht gemessen. Bounded Drilldown/Pagination mit
  vollständig prüfbarer Bestätigung untersuchen; HTTP-Payload-/SQL-Tests bei
  25/250 Fällen und Browserprüfung. Aufwand mittel.
- **PERF-01, P2, CMS:** per Rich-Text-Ziel und pro kontextuellem Edit-Link
  möglicherweise lineare SQL-Abfragen, `src/website/richtext.py:263–295,322–332,
  403–412`, `src/website/templatetags/website_content.py:68–91`,
  `src/website/templates/website/home.html:47`. Reviewer beschreibt 1 vs.
  32 News-Ziele und wachsende Unterseiten; bestehende Query-Budgets decken
  diese Fixtures nicht ab. HTTP-Wachstum lokal messen, gebündelte aktuelle
  Scope-/MFA-/Audience-Prüfung nur falls semantisch gleichwertig. Aufwand
  mittel bis groß; Autorisierung bleibt unabhängig im Schreibpfad.
- **PERF-02, P2, CMS-Archiv:** `src/website/cms.py:130–152` und
  `src/website/cms_views.py:250–282` materialisieren laut Review sichtbare
  und archivierte Schlüssel vor 25er-Pagination; bei wachsendem Archiv steigen
  Transfer/IN-Listen. Mit synthetischem großem Archiv und Scope/Suche/Sortierung
  messen, QuerySet-Pagination und Systemseiten prüfen. Aufwand mittel.
- **UX-03, P3, Risiko:** Live-Suche lädt volle Shell und übernimmt nur Liste,
  `src/website/static/website/live_list.js:43–82`, `src/website/context.py:36–50`;
  Aufgaben-/Trefferzähler können veraltet bleiben. Browserinteraktion mit
  Fehlern, Fokus, schneller Eingabe und paralleler Erledigung nachweisen;
  begrenzte Fragmente/Zähler oder nativen Wechsel prüfen. Aufwand mittel.
- **PERF-03, P3, Risiko:** Portalnavigation baut für berechtigte Rollen
  Abrechnungsplanung mit bis zu 250 Zeilen auf; Planungsfehler oberhalb der
  Grenze kann in einen Nullzähler übergehen,
  `src/website/portal.py:136–156,203–211,585–588`,
  `src/fees/batch.py:78–132`. Keine Laufzeitmessung. Parität einer günstigen
  Zählprojektion und sichtbares Grenzverhalten testen; Aufwand mittel–groß.
- **EVID-01, offen:** kein aktueller dokumentierter Browser-/Screenreader- oder
  repräsentativer Pico-Mischlastnachweis für diesen Kandidaten. Historischer
  Benchmark 1.062 → 286 Queries ist kein aktueller Kapazitätsnachweis;
  `tests/integration/website_cms/test_performance_baseline.py:76–99`,
  `devtools/benchmark_runtime.py:9–16,30–38`. Desktop/360 px, gefüllte/leere
  Zustände, Tastatur/Zoom sowie authentifizierte Last separat qualifizieren.

Stärken laut Review: gemeinsamer Portal-Shell, semantische Bedienelemente,
gebündelte Mitgliederprojektionen, requestlokale Aufgabenprojektion, Medien-
und News-Fallbackmuster. Keine flächendeckende Template- oder WCAG-Abnahme.

### Vorläufige Finanz- und Integritätsbefunde

Expert-Review ohne ausgeführte Tests. Die nachfolgenden Szenarien sind
codebasiert und zentral noch nicht reproduziert. P0-Vorschläge des Reviewers
bedürfen besonders sorgfältiger Bewertung gegen bestätigte Regeln und reale
Schadensvoraussetzungen; lokale/Produktionsgates nicht ignorieren.

- **FIN-01, Reviewer-P0, Schrittauf-MFA:** `src/fees/payment_policy.py:30–36`,
  `src/payments/access.py:17–48`, `src/accounts/mfa.py:94–105`,
  `docs/PERMISSION_MODEL.md:110`: Finanzmutationen verwendeten laut Review das
  bis achtstündige Standardfenster statt `recent=True`. Szenario: 31 Minuten
  alter MFA-Marker bei IBAN-Änderung oder Rückbuchung. Frische-MFA-Vorgabe
  und alle Einstiegspfade abgleichen; Grenz-, Epoch-, Widerrufstests.
  Aufwand M; unabhängiger Auth-Review, keine Abschwächung.
- **FIN-02, Reviewer-P0, Ehrenbefreiung:** `src/members/type_admin.py:309–333`,
  `src/fees/validation.py:70–99`, `src/fees/calculation.py:13–29`:
  `local_fee_exempt=False` für Satzungsklasse honorary könne positive
  Ortsgebühren zulassen, entgegen bestätigter Befreiung. Fachliche Regel vs.
  flexible B01-Auszeichnung und bestehende Schutzpfade genau tracebar prüfen;
  Regression beider Ehren-Typen und administrativer Typen. Aufwand M.
- **FIN-03, Reviewer-P0, Völkerfreiheit:** `src/fees/annual.py:239–261`,
  `tests/integration/website_cms/test_annual_batch.py:128–146`: passive
  Abrechnung ohne Meldestand/Nachweis möglich, obwohl
  `docs/MEMBERSHIP_FEES.md:20` tatsächliche Völkerfreiheit anspricht.
  Konkrete bestätigte Anforderungen und B02/B04 von ungeklärten Regeln trennen;
  fehlend/Null/positiv sowie historisierte Nachweise testen. Aufwand L,
  Modellentscheidung ggf. erforderlich.
- **FIN-04, P1, veraltete Einzelabrechnung:** `src/members/colony_views.py:313–322`,
  `src/fees/annual.py:283–301`: bestätigtes altes Einzel-Formular könne nach
  zwischenzeitlicher Völker-/Optionsänderung aktuelle andere Beträge ausstellen.
  Batch-Fingerprint und genaue Anforderungen vergleichen; Zwei-Client-/
  PostgreSQL-Racetest ohne Forderung/PDF bei Abweichung. Aufwand S–M.
- **FIN-05, P1, widersprüchliche Nachmeldung:** `src/fees/annual.py:181–218`,
  `src/fees/change_requests.py:75–108`, `src/fees/corrections.py:76–90`:
  positive Nachmeldung für passives Mitglied könne freigegeben werden, danach
  Korrektur blockieren. End-to-end reproduzieren, Regel- und Typprüfung vor
  wirksamer Revision; historischer Zustand bleibt erhalten. Aufwand M.
- **FIN-06, P1, inkonsistente Leseprojektion:** `src/payments/balances.py:27–36`
  nutzt drei Aggregate unter READ COMMITTED; parallele Korrektur könnte
  kurzzeitig falschen offenen Betrag anzeigen, ohne bewiesene Ledgerverletzung.
  Deterministischer Zwei-Verbindungs-Test und einzelne SQL-Projektion;
  Aufwand M.
- **FIN-07, P1, Korrekturgrenze:** `src/payments/credit.py:55–99`,
  `src/payments/refund_views.py:43–54`,
  `src/payments/allocation_views.py:26–54`: automatische Verrechnung könne
  >100 Zuordnungen erzeugen, Korrekturformulare diese dann ablehnen.
  Portal-Szenario 99/100/101/250 inkl. Teilrefund prüfen; begrenzte Auswahl
  und nachvollziehbaren Sonderprozess konzipieren. Aufwand M–L.
- **FIN-08, P1, historisches Seed-Upgrade:** `src/fees/migrations/0004_chairman_tariffs_2027.py:29–33`,
  `src/fees/migrations/0005_ivr_optional_insurance_2027.py:18–54`: heuristische
  Seed-Erkennung könne zwischen Migrationen administrativ deaktivierte und
  umbenannte Option reaktivieren/überschreiben. Kein betroffener Bestand
  nachgewiesen. MigrationExecutor-Populated-Upgrade reproduzieren; historische
  Migrationen nicht im Audit ändern, Vorwärtskorrektur/Diagnose sorgfältig
  bewerten. Aufwand M.
- **FIN-09, P1, Identitätsscope:** `src/members/colony_views.py:333–339,495–505`,
  `src/members/templates/members/colony_report.html:37,45`: auf Mitglied
  begrenzte Leserechte könnten Bearbeitername/E-Mail außerhalb eigenen
  Scopes offenlegen. Drei-Identitäten-Negativtest und bestehende
  `src/members/audit_history.py:57–76`-Projektion vergleichen. Aufwand S.
- **FIN-10, P2, Unbekannt vs. Null:** `src/fees/association_views.py:73–93,
  120–122,243–247` verwendet laut Review für Positionssummen `colony_count
  or 0`, CSV ohne fehlende Anzahl. Gemischte unbekannte/explizite Null/
  positive Daten testen, separate Kennzeichnung. Aufwand S.
- **FIN-11, P2, Nachweisbindung offen:** `src/fees/association_views.py:155–166,
  182–221` speichert bei externem Abführungsnachweis möglicherweise einen
  seit Nutzerprüfung geänderten Finanzsnapshot. Fachliche Snapshot-Semantik
  bestätigen und Zwei-Client-Stale-Test durchführen, ggf. signierte Bindung;
  Aufwand M.

Stärken laut Review: exakte Centwerte, Mitgliedssperren, getrennte Spenden/
Guthaben/Erstattungen, signierte Sammelvorschauen und atomare PDF-Archive.
Keine Aussage über alle Module; #182, Jahresablauf und unabhängige echte
PostgreSQL-Rennen bleiben offen.

#### Unabhängige Verifikation FIN-01–05

Ein Developer prüfte vollständige Aufrufpfade und meldet zwei bestehende Tests
und sechs temporäre synthetische PostgreSQL-Proben. Zwei Proben wurden nach
Korrektur eines fehlerhaften PDF-ORM-Lookups wiederholt. Keine produktiven
Daten, Repositoryänderungen oder echten parallelen Racetests.

- **FIN-01 bestätigt, enger als Erstbericht:** Für Bankverbindung,
  Erinnerungsregeln und manuelle Nachhaltung schreibt
  `docs/PERMISSION_MODEL.md:14,110` frische MFA vor; für
  Fremdkontokorrektur `docs/PAYMENT_FLOW.md:56–57`. Reviewer reproduzierte
  Bankdatenänderung und Fremdkontokorrektur mit 31 Minuten altem MFA-Marker.
  Epoch-Wechsel und Grant-Widerruf blockierten die Bankdatenänderung.
  Rückbuchung akzeptierte ebenfalls 31 Minuten, jedoch ist für diesen
  Aufzeichnungspfad kein eindeutiger Step-up-Vertrag belegt: **Risiko,
  kein bestätigter Vertragsverstoß**. Local-only-Gate begrenzt Exposition.
- **FIN-02 bestätigt:** `local_fee_exempt=False` für einen Ehrentyp konnte
  gespeichert und ein synthetischer 1.200-Cent-Ortsbeitrag tatsächlich über
  Freigabe und Einzelabrechnung erzeugt werden. Die verbindliche lokale
  Befreiung ist von B01-Rechtsform und externen Abgaben zu unterscheiden.
  `HONORARY_NO_BEES` hat laut Code gleiche Satzungsklasse; dieser konkrete
  Typ wurde in der Probe nicht ausgeführt.
- **FIN-03 bestätigt als fehlender Belegguard**, nicht als Umwandlung von
  unbekannt in Null: Bestandstest und Probe zeigen Passivabrechnung mit
  `revision=None`. Welche alternative Evidenz für Völkerfreiheit genügt,
  bleibt fachlich offen. Dokumentation einer tatsächlich historischen
  Verbandsmeldung ist nicht automatisch zu sperren.
- **FIN-04 bestätigt:** Zwei Django-Clients: geprüfte Einzelvorschau mit
  10 Völkern/62,88 EUR, zwischenzeitlich gültige Änderung auf 15, danach
  Bestätigung des alten Formulars; gespeichert 71,68 EUR samt PDF. Ledger
  dabei intern konsistent, aber bestätigter und ausgestellter Stand weichen ab.
- **FIN-05 bestätigt:** Für passives Mitglied wurde eine positive Revision
  freigegeben; nachfolgende Abrechnung verweigerte die Korrektur. Ursprüngliche
  Forderung/PDF blieben unverändert, aber der reguläre Ablauf steckte laut
  Analyse fest. Tatsächliche positive Völkerzahl nicht wegkorrigieren;
  fachlichen Klärungsprozess erhalten.

Der Prüfer bezeichnet FIN-01–03 nach einer Roadmap-internen Definition als
P0-Freigabeblocker. Der **Auditauftrag** definiert P0 jedoch als kritisch:
Sicherheitsproblem, Datenverlust oder fundamentaler Funktionsfehler. Für die
endgültige Priorisierung sind Schwere, derzeitige lokale Exposition und
Produktionsblocker getrennt zu bewerten; eine Freigabe folgt daraus nicht.

#### Unabhängige Verifikation FIN-06–11

Auf HEAD `98f051f` synthetisch reproduziert: neun gezielte pytest-Proben und
eine separate PostgreSQL-17.12-Migrationsprobe. Im kombinierten Lauf scheiterte
eine transaktionale Variante im Setup an zuvor geleerten Seeds; isolierter
Wiederholungslauf der PDF-Variante bestand. Keine Vollsuite, keine Browser-,
CI- oder Produktionsprüfung. Temporäre Prüfdateien:
`/tmp/opencode/fin-06-11-98f051f/`; kein dauerhaftes Repo-Artefakt.

- **FIN-06 bestätigt, P1:** Zwei getrennte READ-COMMITTED-Verbindungen,
  deterministischer Commit zwischen Aggregaten: tatsächlich vor/nach
  Korrektur 0,00 EUR offen, eigene Abrechnungsseite zeigte 10,00 EUR offen
  **mit Überweisungshinweisen**. Bei synthetischem Altbestand ohne Archiv
  enthielt ein als Rekonstruktion gekennzeichnetes PDF ebenfalls 10,00 EUR
  offen und Bankhinweis. Keine Ledgerabweichung, Änderung eines originalen
  Archiv-PDFs oder Versand nachgewiesen. Neuausstellung/Korrektur archivieren
  unter Mitgliedssperre; Erinnerungen nutzen laut Review Einzel-SQL-Projektion.
  Owner toleriert keine falschen zahlungsleitenden Ausgaben.
- **FIN-07 bestätigt, P1:** Reguläre synthetische Zahlungen erzeugten
  99/100/101/250 Zuordnungen. Bei 99/100 funktionierten Teilrefund und
  Einzelrücknahme; bei 101/250 blockierten Korrekturformulare GET und POST
  selbst bei einer ausgewählten Zuordnung. Kein Refund/keine Freigabe, Guthaben
  und Spendenanteil blieben unverändert. Paginierte Einzel-/Gruppenkorrektur
  entsprechend Owner-Wunsch bleibt umzusetzen.
- **FIN-08 bestätigt, P1, Zeitpunkt präzisiert:** In isoliertem
  MigrationExecutor-Upgrade `0003 → 0004 → 0005` wurde eine vor `0004`
  administrativ umbenannte und deaktivierte Option nach `0005` überschrieben
  und reaktiviert; ein 200-Cent-Satz entstand im unfreigegebenen Entwurf.
  Reguläre Änderung zwischen `0004`/`0005` auf Revision 2 blieb erhalten;
  synthetischer Import ohne Revisionserhöhung wurde überschrieben. Kein
  betroffener realer Bestand nachgewiesen. Historischen Modellzustand des
  früheren Schreibpfads beachten, Daten nicht pauschal reparieren.
- **FIN-09 bestätigt nach geltender Regel, P1:** Auf ein Mitglied begrenzter
  Leser sah Namen eines fremden Bearbeiters bei Antragsrücknahme und dessen
  Konto-E-Mail sogar bei vorhandenem Namen in Korrekturtabelle; direkte fremde
  Mitgliedsrouten blieben 404. Neuer Owner-Wunsch ist eine Ausnahme für
  berechtigte Verlaufsleser mit E-Mail nur bei fehlendem Namen; aktuelle
  Korrekturtabelle erfüllt selbst diese gewünschte Begrenzung nicht.
  Datenschutz- und Quellenabgleich offen.
- **FIN-10 bestätigt, P2:** Drei gebuchte Positionen unbekannt/0/10 ergaben
  in Positionssumme und CSV nur 10 bei drei Mitgliedern; globaler Hinweis
  „1 ohne Völkerangabe“ und Einzel-Drilldown existieren. Fehlende Anzahl pro
  Positionssumme und CSV nicht erkennbar. Keine falschen Eurobeträge oder
  veränderten Rohdaten belegt.
- **FIN-11 bestätigt, P2:** Zwei Portal-Clients: nach Prüfung 10 Völker /
  62,88 EUR erfolgte eine Korrektur auf 15 / 71,68 EUR; alter Abführungs-POST
  speicherte mit 302 den neuen Snapshot. Extern eingegebener Zahlbetrag blieb
  gleich, Replay idempotent, keine Zahlung angelegt. Owner verlangt Bindung
  an den geprüften Stand. Personenbezogene #96-Meldung ist gesonderter Pfad.

#### Owner-Rückmeldungen zu FIN-02–05

Im Auditgespräch festgehalten; noch keine Umsetzung oder Änderung bestehender
verbindlicher Quellen. Der gepushte Audit-Checkpoint kann älter sein.

- **FIN-02:** Ortsbeitrag soll über Mitgliedschaftstyp-Regeln konfigurierbar
  sein; bei einer widersprüchlichen Einstellung für Ehrenmitgliedschaft wünscht
  der Owner Warnung und Zulassen. Das widerspricht der bisher als verbindlich
  dokumentierten satzungsmäßigen Befreiung. Rechtliche/fachliche Einordnung
  und ausdrückliche Auflösung in den maßgeblichen Quellen stehen aus; keine
  stillschweigende Änderung oder Behauptung, die aktuellen administrativen
  Einstellungen seien geprüft. Auf Nachfrage wünscht der Owner, auch eine
  tatsächliche Forderung zuzulassen; die dokumentierte Satzungskollision und
  die Zuständigkeit für eine verbindliche Vereinsentscheidung bleiben offen.
  Owner bestätigt Klärung durch das zuständige Vereinsorgan anhand des
  Satzungsoriginals, bevor echte Forderungen betroffen sind. Keine Aktivierung
  oder Umsetzung im Audit.
- **FIN-04:** Abgerechnet wird der aktuelle Stand. Ändert sich nach der
  Vorschau der Betrag oder seine Grundlage, wird vor der Buchung die neue
  Aufschlüsselung gezeigt und ausdrücklich bestätigt. Bis dahin keine Buchung.
- **FIN-07:** Owner wünscht paginierte, gezielte Korrektur einzelner oder
  begrenzter Gruppen von Zahlungszuordnungen; Guthaben, Spendenanteil und Audit
  müssen bei jedem Schritt geprüft werden. Der >100-Fall ist bislang ein
  codebasierter Auditbefund; reproduzierender Portaltest bleibt offen.
- **FIN-06:** Owner toleriert eine kurzzeitige Abweichung einer reinen Anzeige,
  aber keine möglicherweise falsche Zahlungsaufforderung oder ausstellbaren
  Beleg. Das Nebenläufigkeitsszenario und die betroffenen Ausgabepfade sind
  bisher nicht reproduziert; vor Umsetzung gezielt nachweisen.
- **FIN-10:** Owner bestätigt, fehlende Völkerangaben in Verbandsauswertung
  und CSV ausdrücklich von bestätigter Null zu unterscheiden und fehlende
  Angaben je Position sichtbar zu machen; keine impliziten Nullwerte.
- **FIN-11:** Owner bestätigt Bindung des Abführungsnachweises an den geprüften
  Finanzstand. Bei zwischenzeitlicher Änderung vor Speicherung neu anzeigen
  und bestätigen; kein stillschweigender Austausch des Snapshots.
- **FIN-08:** Owner wünscht administrative Alt-Einstellungen bei einem
  widersprüchlichen Seed-Upgrade zu erhalten und Konflikte zu melden, nicht
  automatisch zurückzusetzen. Der MigrationExecutor-Regressionstest und die
  Beurteilung ggf. schon migrierter Bestände stehen aus.
- **FIN-09:** Owner wünscht Identität des Bearbeiters für alle berechtigten
  Leser des betroffenen fachlichen Verlaufs, auch außerhalb deren sonstigen
  Mitgliederscopes; Konto-E-Mail darf bei fehlendem Namen als Fallback
  erscheinen. Abgleich mit `PERMISSION_MODEL.md`/Datenschutz und ausdrückliche
  Regelanpassung bleiben offen; keine neue Berechtigung umgesetzt.
- **FIN-03/05:** Eine berechtigte Verwaltung bestätigt Völkerfreiheit mit
  Grundlage, Datum und Akteur. Die Bestätigung gilt bis Widerruf. Bei
  widersprechender positiver Völkermeldung bleibt die tatsächliche Meldung
  erhalten, die Abrechnung wird bis zur Klärung blockiert und der
  Mitgliedschaftstyp nicht automatisch geändert.
- **FIN-01:** Der Owner wünscht 60 Minuten frische MFA für die besprochenen
  Bankdatenänderungen, Erinnerungsregeln, manuelle Nachhaltung und Korrektur
  einer falschen Mitgliedskontozuordnung. Das weicht von der bisherigen
  30-Minuten-Regel ab; Sicherheitsbewertung und bewusste Anpassung der
  verbindlichen Quellen/Freigaben stehen aus. Keine Umsetzung im Audit.
- **SEC-01:** Der Owner wünscht zusätzliche Rollen/Einzelrechte mit Warnung
  auch vor E-Mail-Verifikation sofort wirksam. Dies widerspricht der bisherigen
  expliziten Owner-Regel zur verifizierten eindeutigen Adresse. Sicherheits-/
  Missbrauchsbewertung, konkrete Grenzen und bewusste Anpassung der
  verbindlichen Quellen stehen aus; unabhängige technische Recovery-Konten
  bleiben getrennt. Das Konto muss laut Owner aktiviert und eindeutig einem
  Mitglied zugeordnet sein; MFA sowie Rechte-/Scope-Prüfungen bleiben bestehen.
  Keine vertraulichen oder sicherheitsrelevanten Informationen allein aufgrund
  der unbestätigten Adresse versenden; Einladungs- und Wiederherstellungspfade
  bleiben gesondert geschützt. Für Wiederzugang bei fehlender Verifikation
  wünscht der Owner persönliche Identitätsprüfung durch Berechtigte außerhalb
  des Portals und danach sicheren auditierten Aktivierungs-/Adressprozess;
  konkreter Prozess und Nachweis noch zu definieren. Der Owner möchte keine
  Ausnahmen für sensible Rechte wie Rollenverwaltung und Bankdatenpflege;
  Aktivierung, eindeutige Mitgliedsbindung, MFA und Scope bleiben erforderlich.
  Sicherheitsbewertung weiterhin offen. Keine Umsetzung oder eigenständige
  Risikoakzeptanz.
- **SEC-02:** Owner wünscht derzeit nur Dokumentation des Logfilter-Befunds,
  keine unmittelbare Behebung. Der Befund bleibt offen; reale Logexposition
  und Sicherheits-/Produktivfreigabe sind nicht geprüft. Keine Aussage, dass
  Tokens tatsächlich protokolliert oder missbraucht wurden. Vor Produktivbetrieb
  soll die vorgesehene App-/Fehler-/Proxy-Konfiguration mit synthetischen
  Links auf tatsächliche Logexposition geprüft werden.
- **OPS-01:** Owner möchte Behebung vor Release priorisieren. Die bestehende
  Pflicht zum fail-closed CI-Nachweis gilt weiterhin; der Wunsch autorisiert
  weder Überspringen erforderlicher Checks noch eine eigenständige
  Sicherheitsausnahme. Zwischenzeitliche Merge-Freigabe benötigt eine konkrete
  abgesicherte Vorgehensweise und Prüfung der zuständigen Freigaben.
- **OPS-02:** Owner bestätigt Härtung der Scanbericht-Vollständigkeitsprüfung
  vor Release-Qualifikation. Ein realer Scannerfehler bleibt unbewiesen;
  gültige Nullbefundberichte müssen weiterhin möglich sein.
- **OPS-03:** Owner wünscht einen gemeinsamen Release-Nachweis, der die exakten
  Digests von App-, PostgreSQL- und Caddy-Image an Commit und Prüfungen bindet.
  Nur eine vollständig veröffentlichte und geprüfte Dreiergruppe soll für
  Deployment auswählbar sein. Keine Änderung während der Auditphase.
- **A96-02:** Owner bestätigt: Bei fehlenden/beschädigten Snapshot-Zeilen
  Vergleich und Nachmeldung auf dieser Basis sperren und dokumentierte
  Prüfung verlangen; keine automatische Rekonstruktion aus heutigen Daten.
- **A96-01:** Owner wünscht Prüfung der resultierenden Historiengrenzen vor
  Speicherung, damit nachfolgende Vergleiche nicht durch diese Speicherung
  unbenutzbar werden; begrenzten, nachvollziehbaren Pfad für lange Historien
  vorsehen. Auditbefund bisher Review-Szenario, Grenztest offen.
- **A96-03:** Für Nachmeldedifferenzen nur tatsächlich zu meldende Fachwerte
  vergleichen; neue interne Revisions-IDs allein erzeugen keinen
  Nachmeldebedarf. Herkunft und Revisionen bleiben historisch nachweisbar.
- **A96-05:** Bei erster belegter Vollmeldung „keine Vergleichsbasis“ anzeigen;
  enthaltene Mitglieder nicht als gegenüber unbekannter Vergangenheit neu
  darstellen.
- **UX-01:** Owner wünscht Erhalt der #96-Auswahl und korrigierbarer Eingaben
  bei Blättern und Fehlern; vor Speicherung Aktualität und Berechtigung erneut
  prüfen. Tatsächlicher Browsernachweis steht aus.
- **#96-Browserauftrag:** Owner hat ausdrücklich lokale tatsächliche
  Browserabnahme sowie Behebung dabei festgestellter #96-UI-Fehler
  autorisiert. Übriger Audit bleibt lesend; keine CI oder GitHub-Aktion.
  Browse war verbunden; Migration `fees.0023` wurde lokal im
  Entwicklungsstack nichtdestruktiv angewendet. Mit synthetischem
  Finanzverwaltungskonto/MFA am tatsächlichen Pfad
  `/verwaltung/finanzen/verbandsabgaben/2027/mitgliedermeldung/` sah die
  erste Vollvorschau 75 Fälle fälschlich als „Neu“ (A96-05) und das
  vorbelegte Datumsfeld war leer (A96-04). Desktop-Screenshot
  `/tmp/opencode/audit96-desktop.png`, 360-px-Screenshot
  `/tmp/opencode/audit96-mobile.png`; mobile Dokumentbreite 360 px bei
  360 px Viewport. Diese Bilder belegen nur den geprüften Anfangszustand,
  nicht die restlichen Abläufe. Behebung und erneuter Browserlauf laufen;
  andere Rollen, Fehler, Auswahl, Zoom und lange Daten bleiben offen.
  Nach UI-Fix per Browse erneut beobachtet: erste Vollvorschau zeigt „Keine
  Vergleichsbasis“, Datumsfeld `2027-01-01`, bei 360 px keine globale
  horizontale Überbreite. Developer meldet 45 gezielte PostgreSQL-Tests,
  Ruff und Migrations-Dry-Run bestanden. Für weitere schreibende Browserfälle
  wird eine getrennte Umgebung mit ausschließlich synthetischen Datensätzen
  vorbereitet; bestehender Entwicklungsbestand wird nicht als Testbestand
  verändert. Browserabnahme insgesamt weiterhin offen.
  Isolierte synthetische Umgebung `127.0.0.1:8001`, eigenes Compose-Projekt
  `imkerverein-96-browser-3b5slf31`: 75 synthetische Mitglieder, lange Daten,
  Geschäftsdatum 20.01.2027. Mit Manager + echter lokaler MFA wurden zwei von
  vier neuen Fällen in der Teilmeldung gewählt, ein ungültiges Meldedatum
  führte zu HTTP 400; beide ausgewählten IDs, Datum und Belegreferenz blieben
  im Formular erhalten. Nach Datumskorrektur wurden genau diese zwei Fälle
  bestätigt und lokal gespeichert (`?bericht=9`); Reader + MFA konnte den
  gespeicherten Stand lesen (HTTP 200). Bei 360 px gespeicherte Ansicht:
  Dokumentbreite 360 px, fünf Tab-Schritte erreichten das Stichtagsfeld.
  Screenshots aus ausschließlich synthetischer Umgebung:
  `/tmp/opencode/audit96-synthetic-desktop.png`,
  `/tmp/opencode/audit96-synthetic-error.png`,
  `/tmp/opencode/audit96-synthetic-mobile-saved.png`.
  Bestätigungsseite zeigte technische Werte `partial` und `2` statt
  benutzerverständlicher Meldeart/Basisreferenz; Developer behebt diesen
  Browserfund. Voll-/Altfall, Rollennegative, Zoom, Stale/Doppelsubmit,
  native Fallbacks und abschließender Review noch offen.
  Nach Korrektur im echten Browse-Lauf: Teilbestätigung zeigt „Teilmeldung“
  und Basis-Belegreferenz, erste Vollmeldung zeigt „Vollmeldung · Basis:
  Keine“. Vollmeldung für separaten synthetischen Empfänger mit 75 Zeilen
  gespeichert (`?bericht=10`). Bei zwei offenen Altberichten blockierte
  native Pflichtfeldvalidierung unvollständige Abdeckung; nach Auswahl beider
  und ausdrücklicher Bestätigung wurde der synthetische Anker gespeichert
  (`?bericht=11`), beide Altbelege sichtbar. Anonymer Direktzugriff auf
  Meldeseite lieferte HTTP 403. Screenshots:
  `/tmp/opencode/audit96-synthetic-confirm-desktop.png`,
  `/tmp/opencode/audit96-synthetic-confirm-mobile.png`,
  `/tmp/opencode/audit96-synthetic-anchor-mobile.png`.
  Sichtbarer Voll-/Altpfad im Testbestand ist **keine** Aussage über tatsächliche
  externe Einreichung. Zoomversuche veränderten gemessene Browser-Zoomwerte
  nicht; Zoomabnahme bleibt offen. Browser-Zurück führte zum Browserfehler,
  daher Doppelsubmit im Browser nicht nachgewiesen. Für gesonderten UI-Fix
  meldet Developer 17 gezielte PostgreSQL-Tests, Ruff und Diff-Check grün.
- **UX-02:** Owner bevorzugt vollständige Vorher-/Nachher-Daten auf einer
  Seite. Über einer noch nachzuweisenden sicheren Grenze soll nach Hinweis
  eine vollständige seitenweise Darstellung genutzt werden. Keine erfundene
  Ressourcen- oder Latenzmessung; 360-px-/Pico-Nachweis steht aus.
- **UX-03:** Bei erfolgreicher Live-Suche betroffene Zähler zusammen mit
  Ergebnissen aktualisieren; bei Fehlern keine veralteten Zahlen als aktuell
  darstellen. Keine Hintergrundabfragen oder Rechteumgehung daraus ableiten.
- **PERF-01/02:** Owner möchte gezielte Untersuchung der CMS-Lastfälle bis zur
  G4-Qualifikation verschieben. Dies ändert nicht bestehende deterministische
  Query-Budgets und Wachstumstests für neue/geänderte Routen; ob bestehende
  Auffälligkeiten ein früheres Gate betreffen, bleibt im Audit zu bewerten.
- **PERF-03:** Ein Aufgaben-Zählfehler soll nicht als null erscheinen;
  stattdessen verständlichen Fehler bzw. unbekannten Zähler und Link zur
  Arbeitsliste zeigen. Codebasiertes Grenzszenario ist noch zu reproduzieren.
- **OPS-05:** Owner wünscht beim lokalen Restore unvollständiger Medienarchive
  Warnung und Fortsetzung; fehlende Medienbereiche sollen dabei unverändert
  bleiben. Die Konsistenz mit der wiederhergestellten Datenbank muss sichtbar
  gemacht und der sichere Teilrestore noch technisch und fachlich geklärt
  werden. Keine bestehende Datenlösch- oder Produktionsfreigabe abgeleitet.
- **SEC-03:** Owner bestätigt für den aggregierten Beitrags-CSV-Export ein
  eigenes Exportrecht und einen Exportnachweis mit Akteur, Zeitpunkt, Jahr
  und Umfang. Bestehende Scope-/MFA-Prüfungen und GET-read-only bleiben zu
  berücksichtigen; noch keine Umsetzung.
- **SEC-04:** Owner wünscht Anzeige sämtlicher Konto-E-Mail-Adressen für alle
  Personen mit Rollenverwaltungsrecht, ausdrücklich auch ohne Recht zur
  Rollenzuweisung und außerhalb ihres Mitgliederscopes. Mitgliedsdetails und
  Zuweisungsberechtigung bleiben unabhängig. Datenschutz-/Rechtsprüfung und
  Abgleich mit den geltenden Sichtbarkeitsregeln bleiben offen.

### Vorläufige Infrastruktur- und Lieferkettenbefunde

Developer-Teilreview; teilweise synthetisch reproduziert, zentral noch nicht
nachvollzogen. Keine neuen Scans, Builds, GitHub- oder Produktionsaktionen.

- **OPS-01, P1, CI-Reuse:** `deploy/ci/main_ci_reuse.py:166–183,256–302,335–358`
  binde `push.before` nicht an den ersten Merge-Parent; zudem werde PR-Head-
  statt nachgewiesenem getesteten Merge-Tree belegt. Reviewer reproduzierte
  abweichendes/fehlendes `before` im Fixture. Folge: zusätzlicher Push-Diff
  könne ohne vollen Main-Lauf bleiben. Fail-closed Parent/Checkout-Tree/
  Eltern binden; Negative für Mehrcommit-Push und Merge-Tree; Aufwand S–M.
- **OPS-02, P1, Scan-Validierung:** `deploy/ci/vulnerability_gate.py:123–148,
  158–174`: synthetisches unvollständiges Trivy-JSON mit leerem
  `os-pkgs`-Resultat werde akzeptiert und könne `release_ready=true` ergeben.
  Ein realer Scannerfehler in dieser Form ist nicht belegt. Identität,
  Architektur, erwartete Ziele und Struktur gegen gepinnte Scanner-Version
  fail-closed prüfen; echte saubere Nullberichte zulassen. Aufwand M.
- **OPS-03, P1 vor Release, Artefaktgruppe:** `.github/workflows/release.yml:11–12,
  54–74` publiziere drei SHA-Tags nacheinander; erneut gebaute Live-Pakete
  können gleichen Tag mit anderen Bits belegen, Teil-Push eine inkonsistente
  Gruppe hinterlassen. Erfolgreicher Lauf überträgt positiv das geprüfte
  Archiv. Gemeinsamen Release-Beleg aus drei Registry-Digests/Commit/
  Architektur/Scanbezug prüfen; Wiederholung/Parallelität/Teil-Push testen.
  Aufwand M.
- **OPS-04, P1 vor Pilot, offenes #73:** `deploy/production/README.md:3–11`,
  `deploy/production/preflight.sh:8–23`: Produktionsupdate/Recovery ist
  dokumentiertes Scaffold; kein gemeinsamer nachgewiesener Lock/Backup/
  Migrations-/Health-/Recovery-Pfad. Keine Produktionsreife behaupten.
  Isolierte befüllte Restore-/Fehler-/Digestgruppenqualifikation. Aufwand L.
- **OPS-05, P2, lokaler Medienrestore:** `devtools/media_archive.py:13–27,43–53`,
  `deploy/dev/dev.sh:291–303`: synthetische leere bzw. nur `public/`-TARs
  würden akzeptiert, obwohl Zielwurzeln beim Restore geleert werden können.
  Kein Restore ausgeführt. Vor jeglicher DB-/Medienänderung beide Wurzeln
  validieren; negative Tests auf unveränderte Zielzustände. Aufwand S.
- **OPS-06, P2, lokale Testreihenfolge/Image-Frische:** `deploy/dev/dev.sh:132–137,
  214–235`, `docs/TEST_CONCEPT.md:195–197`: Security erst nach DB/Vollsuite,
  potenziell wiederverwendete APT-Layer bei lokaler Qualifikation. Reihenfolge
  per Fake-Docker-Test und qualifizierte Paketfrische nachweisen, keine Checks
  entfernen. Aufwand S–M.
- **OPS-07, P3, Dokumentationsdrift:** `docs/LOCAL_DEVELOPMENT.md:120`
  nennt `CONTACT_RECIPIENT` in `.env`, Validator `deploy/dev/dev.sh:24–44`
  lehnt den Schlüssel laut synthetischem Test ab. Weitere Drift:
  `docs/CI_SECURITY.md:19` vs. `deploy/images/caddy.Dockerfile:18` /
  PostgreSQL-Build und README-Status. Dokumentation/eigentlichen Vertrag
  abgleichen; Aufwand S.

Historische Scanbeobachtung des Reviewers: lokaler AMD64-Bericht vom
18.12.2026 blockiert PostgreSQL/Gosu für CVE-2026-97044 nach geänderten
Vektordaten; kein aktueller Scan am Auditkandidaten ausgeführt und keine neue
Risikoakzeptanz. ARM64-Freigabe/Frist für CVE-2026-38754 nur exakt gemäß
`docs/SECURITY_FINDINGS_REVIEW.md:28–34`; Multiarch-Release, produktiver
Restore, TLS, Host-/Stack-Last und reale GitHub-Rechte bleiben unbewiesen.

#### Unabhängige Verifikation OPS-01/02/05

- **OPS-01 bestätigt als Nachweislücke**, nicht als nachgewiesene
  CI-Umgehung: `push.before` fehlt im Reuse-Nachweis; ein abweichender
  getesteter PR-Merge-Tree wird nicht belegt. Tatsächlicher Fehler setzt
  passende GitHub-Push-/PR-Zuordnung und Berechtigungen voraus; diese wurden
  nicht untersucht. Regulärer Einzelmerge hat normalerweise passenden
  Parent. P1 für das dokumentierte fail-closed Gate bleibt vorläufig.
- **OPS-02 bestätigt als Strukturvalidierungsmangel**, kein realer
  Scannerfehler oder falsche Veröffentlichung nachgewiesen. Scanner-Exitcode,
  nichtleere Ausgabe und JSON-Parser fangen gewöhnliche Fehler/byteweise
  Abschneidung ab. Ein syntaktisch gültiges, semantisch unvollständiges
  Resultat bleibt möglich. In einem echten sauberen OS-Ergebnis darf
  `Vulnerabilities` fehlen; dieses Feld nicht pauschal vorschreiben.
  Aktuell P2, vor Release P1 empfohlen.
- **OPS-05 bestätigt für lokalen Restore**, nicht Produktion: In-Memory-
  Archive mit fehlenden Verzeichniswurzeln wurden vom Validator akzeptiert.
  Normales Backup erzeugt beide Wurzeln und Hashes; betroffen ist die Auswahl
  eines unvollständigen Archivs mit passenden Prüfsummen und expliziter
  lokaler Bestätigung. Kein Restore ausgeführt. Vor Zustandsänderung Struktur
  und Extrahierbarkeit derselben Archivkopie prüfen.
- Unabhängiger Prüfer meldet `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp/opencode
  python3 -m unittest discover -s deploy/ci -p 'test_*.py'`: 47 Tests
  bestanden; außerdem In-Memory-TAR-Prüfung und lesende Auswertung von
  24 bestehenden AMD64-Trivy-Berichten. Keine neue CI oder Scans.

### Anforderungen, Roadmap und Abnahme – Teilreview

Paket G meldet lesende GitHub-Abfragen: Remote-`main` entsprach zum
Abfragezeitpunkt `4d4a8dbf214d31bb231ee5a350a804322e83a419`. Main-CI
[50125398456](https://github.com/DerBunman/imkerverein/actions/runs/50125398456)
für diesen Stand war erfolgreich; das ist weder ein Nachweis für den
uncommitteten Arbeitsbaum noch Release- oder Finanzfreigabe. Feature-HEAD
hatte nach dieser Abfrage keinen Actions-Run und keinen offenen PR. Die
Live-Aussage ist zeitpunktgebunden. `git ls-remote` und GitHub-Reads wurden
laut Agent lesend genutzt, kein Fetch oder Schreibzugriff.

- **SEC-01 unabhängig bestätigt:** Eignung gebundener Konten für manuelle
  Rollenzuweisung weicht von `AGENTS.md`, `docs/BUSINESS_RULES.md:60` und
  `docs/PERMISSION_MODEL.md:82` ab. Gemeinsamen Befund oben führen, nicht
  doppelt zählen. Kein produktiver Rechtegewinn nachgewiesen.
- **SEC-03 präzisiert:** `docs/MODULE_CONTRACTS.md:21` verlangt separates
  Exportrecht und Audit; der untersuchte CSV ist aggregiert. Vertrag, spätere
  Amendments und tatsächlich eingesetzte Katalogrechte zentral prüfen;
  mögliche sichere Lösung ist bestätigter CSRF-POST, sodass GET lesend bleibt.
- **REQ-01, P2, synthetischer Nachweis offen:** B01 verlangt nach
  `docs/BUSINESS_RULES.md:7,30–33` beide Ehrenvarianten im Demo. Additive
  Auszeichnung wird laut Review im Gebührenrechner `src/fees/annual.py:35–71`
  nicht als Typbefreiung konsumiert. Keine Aussage über zu wählenden
  Produktionsmodus; synthetische Alternativen mit Orts-/externen Gebühren
  demonstrieren und nicht eigenmächtig Beschluss ersetzen. Aufwand 1–3 Tage.
- **REQ-02, P2, Scope-Dokumentationsdrift:** Owner-Beschluss „Manual finance
  first“/`docs/RELEASE_GATES.md:25–28` verschiebt PayPal/Bankimport auf v1.2;
  ältere Muss-/Testtexte in `docs/LASTENHEFT.md:64–71`,
  `docs/TEST_CONCEPT.md:5,51`, `docs/MODULE_CONTRACTS.md:15` und #68 nennen
  laut Review Sandbox/Bankimport noch im MVP-Kontext. `roadmap.json` soll
  sie nicht vorziehen. Texte und Issue-Historie fachlich konsistent abgleichen,
  ohne aktuelle Release-Gates abzuschwächen; Aufwand 0,5–1 Tag.
- **REQ-03, P2/P3, Traceability:** Teilnehmeranmeldung #50 sei in
  `docs/roadmap.json:569–575,898–925` korrekt MVP-Abhängigkeit, fehle aber
  in L-05-Zuordnung `docs/roadmap.json:1525–1528` /
  `docs/REQUIREMENTS_TRACEABILITY.md:11`. Einzelne ORG-Musskriterien und
  Finanzhärtungsnachweise seien nicht vollständig verknüpft; #166/G0 hätten
  ältere Statusdarstellungen. Validator belegt Struktur, nicht fachliche
  Vollständigkeit. Vor Änderungen echte Quellen/Status und freigabepflichtige
  Graphänderung prüfen; Aufwand 0,5–1,5 Tage.

G0 ist laut Paket G synthetisch freigegeben; G1–G5, #68, #141, #180 und
#182 sowie integrierte Browser-/Last-/Restore-Nachweise sind nicht daraus
abgeleitet. Spätere Ereignis-/Geräte-/Bestellpakete sind geplante Arbeit und
nicht allein deshalb Defekte. Regelvorschläge nur im Audit: „integriert“,
„am exakten Kandidaten geprüft“ und „fachlich freigegeben“ unterscheiden;
Musskriterien mit Quelle und Evidenz-SHA verknüpfen; aktive Checklisten
nach Scope-Entscheidungen konsistent halten.

## Bisherige Prüfungen dieses Audits

- `opencode debug agents`: konfigurierte Rollen Developer/Sol, Expert/Astra,
  Explore/Luna und Orchestrator/Terra sichtbar. Keine zusätzliche Modellauswahl.
- `git status --porcelain=v1 -uall`, Branch-/Referenz-SHAs, `git diff --stat`,
  `git diff --check` und letzter Commit erhoben.
- `README.md` und `docs/ARCHITECTURE.md` als Einstieg geprüft;
  verbindliche Agentenregeln aus `AGENTS.md` sind im Auftrag vorhanden.
- Noch keine neue vollständige lokale Test- oder CI-Ausführung für den Audit.
- Paket F: unabhängiger Expert-Review eingegangen. Er meldet eine isolierte
  lokale Django-Datumsformatprobe, aber keine pytest-, Migrations-, Browser-
  oder Lastausführung. Sechs vorläufige Befunde oben gesichert.
- Paket A: Explore-Inventar abgeschlossen. Tatsächlich vorhandene Django-Apps:
  `accounts`, `members`, `fees`, `payments`, `notifications`, `website`, `config`.
  656 getrackte Dateien; die ermittelten Python-Dateien aus `src`/`tests`
  und Markdown-Dateien in `docs` zusammen etwa 47.492 Zeilen. Anzahl und
  Umfang sind Inventarwerte, keine Prüfungsabdeckung.
- Lokaler Referenzvergleich: `git rev-list --left-right --count main...origin/main`
  ergab `0 9`; der lokal gespeicherte `origin/main` enthält neun Commits
  gegenüber lokalem `main`. `git merge-base HEAD origin/main` ergibt
  `4d4a8dbf214d31bb231ee5a350a804322e83a419`. Der Feature-HEAD baut darauf auf.
  Keine Aussage über den aktuellen Zustand des entfernten Repositories ohne Fetch.
- Zentrale Einstiegspunkte: `docs/REQUIREMENTS_TRACEABILITY.md`,
  `docs/SECURITY_FINDINGS_REVIEW.md`, `docs/G0_REVIEW.md`, `docs/ROADMAP.md`,
  `docs/roadmap.json`, `docs/LOCAL_DEVELOPMENT.md`, `docs/adr/`,
  `.github/workflows/{ci,infrastructure,release}.yml`, `Makefile` und
  `tests/{unit,integration}`. Kein bestehender zentraler Gesamtprojekt-Audittracker
  wurde bei der Inventarsuche gefunden.
- Paket B: Expert-Teilreview eingegangen. Er meldet eine isolierte synthetische
  Logfilter-Reproduktion, keine vollständige Testsuite und keine Produktionstests.
  Sechs vorläufige Befunde oben gesichert; zentrale Verifikation steht aus.
- Paket E: Developer-Teilreview eingegangen. `git diff --check` und
  `node --test frontend/editor/*.test.mjs` laut Agent erfolgreich
  (13/13); keine PostgreSQL-Suite, Migration, Browser- oder Lastmessung.
  Sieben vorläufige Punkte oben gesichert; zentrale Verifikation steht aus.
- Paket C: Expert-Teilreview eingegangen, elf codebasierte Szenarien gesichert;
  keine Tests ausgeführt. Review-P0 sind nicht bereits endgültige Audit-P0.
- Paket D: Developer-Teilreview eingegangen; meldet 47 CI-/Policy-Unittests,
  Roadmap-Selbsttest (144 Knoten), Shell-Syntax, Caddy-Konfigurationsvergleich
  und `git diff --check` erfolgreich sowie synthetische Reproduktionen zu
  OPS-01/02/05/07. Keine neuen Images/Scans, keine GitHub- oder Produktionstests.
- Eigenständige Verifikation der vorrangigen FIN-01–05 und OPS-01/02/05 sowie
  Anforderungs-/Roadmap-Abgleich gestartet. Ergebnisse nach Eingang sichern;
  keine parallele erneute Vollsuite oder CI.
- OPS-01/02/05 unabhängig verifiziert; Reichweite und noch fehlende reale
  Fehlernachweise oben präzisiert. FIN-Verifikation und Paket G laufen.
- Paket G meldet Roadmap-Selbsttest (144 Knoten) und Validierung eines
  GitHub-Issue-Snapshots (114 zugeordnete Issues) erfolgreich. Lesende
  Remote-/Issue-/CI-Metadatenabfrage; keine Django-/PostgreSQL-, Browser-,
  Last-, Restore- oder Security-Prüfung in diesem Paket.
- FIN-01–05 unabhängig mittels synthetischer PostgreSQL-Proben und
  Aufrufpfad-/Anforderungsprüfung verifiziert; Differenzierung oben gesichert.
- Owner hat Fortsetzung mit Verifikation gewählt. FIN-06–11 und A96-01/02
  werden gezielt read-only bzw. mit isolierten synthetischen lokalen Tests
  nachgeprüft. Keine CI-/Produktionsaktionen. Gesprächsentscheidungen nach
  `98f051f` sind aktuell nur im lokalen Arbeitsbaum dokumentiert.
- Konsolidierter Zwischenbericht und Maßnahmenplan:
  `docs/audits/2026-12-18-audit-report.md`. Qualitätsvergleich auf HEAD
  `98f051f` gegen festen Checkpoint `ef334a95d35d4c83ba53b4a49cdb892591a804dd`
  nicht bestanden: 1.208 Basis-, 2.013 Kandidatenbefunde, 943 hinzugefügt,
  138 entfernt. Vollständige lokale Suite am exakten HEAD und umfassende
  Einzelprüfung aller Codepfade bleiben offen. Beide Auditdateien nach
  `98f051f` lokal geändert bzw. neu und nicht gepusht.

## Nächste Schritte und Wiederaufnahme

1. Agentenergebnisse je Paket sichern und unabhängig auf Fundstellen,
   Reproduzierbarkeit, Duplikate und aktuelle Referenzstände prüfen.
2. `main`, `origin/main` und Feature-HEAD lokal vergleichen, ohne Fetch oder
   Arbeitsbaumänderung; nicht erreichbare bzw. ungeprüfte Stände offenlegen.
3. Fach-/Anforderungs- und Roadmap-Abgleich einschließlich belegbarer Issues
   fortsetzen; externe Lesezugriffe nur, soweit verfügbar und zulässig.
4. Bei geeigneter Gelegenheit nichtdestruktive, kostengünstige lokale
   Validierungen mit exaktem Stand dokumentieren; keine CI auslösen.
5. Priorisierten Gesamtbericht und nach Abhängigkeiten gegliederten
   Maßnahmenplan erstellen; keine Implementierung ohne Owner-Freigabe.

Bei Nutzungsgrenze vorhandene OpenCode-Retry-Mechanismen respektieren; keine
Anbieterwechsel, zusätzlichen Kosten oder Umgehung. Falls keine automatische
Fortsetzung möglich ist, anhand dieses Dokuments und `git status` manuell
fortsetzen. Abgeschlossene Pakete nicht ohne neuen Anlass wiederholen.
