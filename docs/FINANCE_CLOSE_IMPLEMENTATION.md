# Finanzabschluss: Verbandsabgleich, Kassenprüfung und Jahresablauf (#96, #127-core, #124)

Stand: 2026-12-21 auf Branch `feature/96-127-124-182-finance-close` (Basis `origin/main` 7e8a18a).
Synthetischer Entwicklungsstand auf Grundlage der Owner-Freigaben vom 2026-12-20 in
`docs/agents/DECISIONS.md` sowie der bestehenden Fachregeln in `BUSINESS_RULES.md`,
`MEMBERSHIP_FEES.md`, `PAYMENT_FLOW.md`, `MODULE_CONTRACTS.md`, `PERMISSION_MODEL.md` und
`UI_GUIDELINES.md`. Keine Produktiv-, Zahlungs-, Bank-, PayPal- oder Provider-Freigabe;
B09 ist durch Auftraggeberfestlegung 26.12.2026 derzeit nicht softwarerelevant; B03/B05 sind fachlich durch die Auftraggeberfestlegungen 26.12.2026 geklärt und am 26.12.2026 umgesetzt; G3/G4 bleiben offen. #182 bleibt separat und wird hier nicht vorweggenommen; die ergänzenden read-only Integritäts-, Sequenz-, Parallelitäts- und Jahresablauf-Nachweise stehen in [FINANCE_INTEGRITY_IMPLEMENTATION.md](FINANCE_INTEGRITY_IMPLEMENTATION.md) und schließen #182, G3/G4 oder #68 nicht.

## #96 — Verbandsabgaben Soll/Ist, Nachmeldepakete und Abweichungsprüfung

### Fachliche Grenzen und Quellen

- Historische `AnnualAssessment`-/`AnnualCorrection`-Snapshots bleiben die alleinige Soll-Quelle.
  Es gibt keinen zweiten Zahlungsledger und keine automatische Buchung, Überweisung, Meldung oder
  externe Übermittlung. Mitgliedszahlungen im `payments`-Ledger bleiben von Verbandszahlungen getrennt.
- Die bestehende `AssociationEvidence` wurde additiv erweitert. Ein eigenes `FeeRemittance`-Modell
  bestand im Repository nicht; die vorhandene Verbands-Nachweis-Tabelle übernimmt diese Rolle.
  Nachweise sind unveränderlich (Modell/QuerySet und PostgreSQL-Trigger); Korrekturen entstehen
  ausschließlich als neue, unveränderliche `AssociationEvidenceAdjustment`-Gegen-/Nachtragsposten.
  Jeder Vorgang schreibt `AssociationAudit` (Akteur, Datum, Beleg, Grund, Vorher/Nachher).
- Entwicklungsannahme in Umsetzung der Owner-Grillme-Antwort #96: `AssociationEvidence` trennt
  ausdrücklich zwischen **Verbindlichkeitsempfänger** (`liability_recipient`, wirtschaftlicher
  Empfänger aus dem historischen Abrechnungssnapshot) und **tatsächlichem Zahlungsempfänger /
  Zahlungsweg** (`recipient`, Freitext). Soll und Ist werden ausschließlich über die normalisierte
  kanonische Verbindlichkeitsidentität abgeglichen: `FeeRecipient`-Name und Kürzel/Alias (z. B.
  `Deutscher Imkerbund`/`DIB`, `Imkerverband Rheinland`/`IVR`) werden auf dieselbe Identität und
  denselben kanonischen Anzeigenamen abgebildet; unbekannte freie Schreibweisen bleiben eigene
  normalisierte Identitäten. Der tatsächliche Zahlungsweg bleibt je Position separat sichtbar und
  wird nicht mit anderen Empfängern verrechnet. Legacy-Nachweise ohne
  `liability_recipient` verwenden den bisherigen Empfänger als Verbindlichkeitsidentität. Die
  endgültige Verbandsregel zu Abführungswegen und Sondertarifen bleibt mit Vorstand/Verband zu
  klären.
- Korrekturen (`AssociationEvidenceAdjustment`) sind über eine stabile Belegidentität je Nachweis
  (`evidence` + externe Referenz `reference`, DB-Unique-Constraint) dedupliziert: dieselbe Referenz
  mit identischen Angaben ist idempotent, abweichende Angaben werden abgewiesen. Die
  Korrekturansicht übergibt den bestätigten Ausgangsstand (`expected_net_cents`,
  `expected_adjustment_count`) als Pflichtfelder; Formular und Service validieren beide Felder
  fail-closed (fehlende, nicht-ganzzahlige/negative oder abweichende Werte werden abgewiesen,
  nur eine identische Vorgangs-ID darf als idempotenter Replay durchgehen). Unter derselben Sperre
  (`RoleControl`, Kampagne, Nachweis) wird die gesamte Nachweis-/Korrekturhistorie chronologisch
  durchgerechnet; rückdatierte Korrekturen dürfen weder Zwischen- noch Endsalden negativ machen
  oder den Höchstbetrag überschreiten.
- `AssociationEvidence.Kind` unterstützt nun `report` (Meldung), `remittance` (Abführung) und
  `invoice` (dokumentierte externe Verbandsrechnung). Rechnungen dienen ausschließlich der
  Abweichungsprüfung und verändern nicht den Ist-Zahlungsstand.
- Neue Spalte `FeeRate.includes_district_rebate_cents` kennzeichnet die im Tarif enthaltene
  Kreisrückvergütung und ist nullable/unknown-fähig (`NULL` = unbekannt; `0` nur ausdrücklich
  bekannt). Die additive Migration `fees.0026` setzt 2,10 EUR (210 Cent) ausschließlich bei
  bestehenden aktiven, nicht freigegebenen Matrix-/Typ-`IVR`-Tarifen mit belastbarem Jahresbetrag
  (mindestens 210 Cent), deren Tarifquelle (`source_note`) die Kreisrückvergütung **eindeutig
  positiv** mit exakt „2,10 EUR“/„2,10 €“/„2.10 EUR“/„2.10 €“ ausweist (ohne verneinende oder
  unklare Zusätze wie „keine“, „nicht“, „ohne“, „offen“, „zu prüfen“, ohne Fragezeichen oder
  Frageformulierung und ohne negatives/vorzeichenbehaftetes Minus oder Plus vor dem Betrag;
  andere Beträge wie 3,50 EUR zählen nicht). Unmarkierte Tarife – auch der Seed 2027, andere Jahre, freigegebene Pläne,
  Sondertarife –, negierte/unbestimmte Quellen sowie `0`-Beträge, unbekannte `NULL`-Tarife und
  historische Gruppen-/Legacy-Tarife bleiben ausdrücklich unbekannt (`NULL`). Modellvalidierung und ein DB-Trigger
  begrenzen die Rückvergütung auf `IVR`, nicht-negative Werte und höchstens den enthaltenen
  jährlichen Betrag; das Feld ist in Katalog-, Matrix-Formular/Matrix-Template, `save_rate`,
  `save_matrix` und Audit-Snapshots enthalten. Neue Abrechnungen übernehmen das Feld in den
  Positionssnapshot (Nicht-IVR-Positionen tragen dort ausdrücklich `0` als nicht anwendbar,
  unbekannte IVR-Angaben bleiben `NULL`). Snapshots ohne diese Angabe bleiben in neuen
  Auswertungen ausdrücklich „unbekannt“ statt 0. Verbandsrechnungen, `NULL`-Rückvergütungen und
  Nachmeldeprojektionen bleiben von unbekannten Werten geprägt, statt still 0 zu summieren.
- Die Auswertung je Verbindlichkeitsempfänger, historischer Beitragsgruppe (Snapshot-Name und
  -ID der Mitgliedschaftsart, nicht der heutige Typname), Jahr, Völkerzahl, Pflicht-/Zusatzbeitrag
  und Kreisrückvergütung wird in `/verwaltung/finanzen/verbandsabgaben/<jahr>/abgleich/` angezeigt
  und als CSV exportiert. Bruttoverpflichtung, enthaltene Rückvergütung, tatsächlich abgeführte
  Beträge, offene und überzahlte Salden sowie die dokumentierte Verbandsrechnung werden getrennt
  ausgewiesen. Überzahlungen werden je Verbindlichkeitsempfänger ohne Verrechnung mit anderen
  Empfängern geführt; tatsächliche Zahlungswege werden separat ausgewiesen. Legacy-Snapshots ohne
  gespeicherte Typdimension fallen auf den bisherigen Typnamen zurück (nicht rekonstruierbar).
- `Nachmeldepaket` aggregiert ohne personenbezogene Daten gebuchte Neuzugänge und Korrekturen
  seit einem wählbaren Stichtag aus den unveränderlichen Abrechnungssnapshots. Der Stichtag wird
  als lokale Tagesgrenze (`Europe/Berlin`) ausgewertet; Korrekturen ab Stichtag werden auch dann
  als Delta angewendet, wenn die Basisabrechnung selbst am/ab Stichtag erstellt wurde, und
  Rückvergütungen werden je Position summiert bzw. bei Korrekturen differenziert. Fehlende
  Völkerzahlen werden im Paket als „unbekannt“ statt als Delta 0 geführt; die Oberfläche und
  Paket-CSV weisen Rückvergütungsdeltas und unbekannte Völkerstände aus. Bekannte negative
  Völkerdeltas (z. B. −2) werden in der Paket-CSV als numerischer Wert exportiert; der
  Formelschutz greift nur für Textzellen. Die Korrekturhistorie des
  Nachweises wird für das Positionslimit gestreamt statt vollständig materialisiert. Die
  personenbezogene Meldeliste bleibt getrennt im bestehenden Meldepfad (#96-base).
- Fehlende/unbekannte Beträge in Positionssnapshots führen in Auswertung, Paket und Zusammenfassung
  fail-closed zu einem Validierungsfehler statt zu einer stillen 0-Summe.
- Historische Exporte werden in `AssociationExportRun` nur mit minimierten Metadaten (Art,
  Stichtag, Zeilen, Abschnittszahlen, Akteur) auditiert; Dateiinhalte oder PII werden nicht
  gespeichert. Der bisherige Verbands-CSV-Abzug ist als `summary`-Export auditiert, verlangt
  `payments.export`, ist CSRF-geschützter POST (GET/HEAD bleibt rein lesend und liefert 405 ohne
  Auditeintrag) und unterliegt denselben Zeilen-/Größenlimits sowie dem zentralen Formelschutz.
  Die bestehende
  #67-Gesamtexport-Integration nutzt dieselben Soll/Ist-Daten (inklusive Korrekturen) und weist
  Rückvergütungs-, Rechnungs- und tatsächliche Zahlungswegsangaben in den Verbandspositionsdetails
  sowie eine Summenzeile „Verband Rückvergütung enthalten“ aus. Dashboard und Kassenbericht
  verweisen auf die neue Prüfansicht. Die Soll/Ist-Breakdown-CSV trennt Zeilen mit
  `Werteebene=Position` von Empfängerabgleich-Zeilen (`Werteebene=Empfaenger`,
  `Position=Summe Empfaenger`, `Tatsaechliche_Zahlungswege`); empfängerbezogene Werte
  (Abgeführt/Offen/Überzahlt/Zahlungsstatus/Verbandsrechnung) stehen nicht mehr wiederholt in
  Positionszeilen.
- Exporte (auch der bisherige Verbands-CSV-Abzug) erfordern zusätzlich das bestehende globale
  privilegierte Recht `payments.export`; die Anzeige ist rein lesend (GET). Alle CSV-Exporte
  (`/csv/` sowie `breakdown`/`package`) sind CSRF-POST, begrenzt (2.000 Zeilen/2 MiB),
  deterministisch, formelgeschützt (zentraler `import_csv.spreadsheet_safe_cell`-Helfer) und
  no-store. Zeilenlimits werden vor der
  CSV-Serialisierung geprüft; `breakdown` und `package` berechnen nur ihre jeweilige Projektion.
  Bestehende Rechte `payments.read`/`payments.manage` steuern Lesen bzw. Nachweiserfassung und
  Korrekturen; es wurden keine neuen Permission-Codes eingeführt. Die Korrekturansicht zeigt das
  Netto über alle Nachträge (SQL-Aggregat) und paginiert die Historie getrennt.
- Formular- und Nachweisregeln: Für neue Verbandsnachweise ist der Grund (`reason`) im Formular und
  in `record_evidence` Pflicht; das Template kennzeichnet ihn nicht mehr als optional. Bestehende
  Legacy-Nachweise ohne Grund bleiben unverändert lesbar und unveränderlich. Korrekturen verlangen
  zwingend Beleg und Grund; Beträge in der Korrekturansicht werden als Euro statt roher Cent
  angezeigt. Externe Verbandsrechnungen werden nur als Nachweis erfasst, nicht automatisch
  importiert oder abgeglichen. Rückvergütungsbeträge alter Snapshots ohne Kennzeichnung bleiben
  unbekannt. Abführungsweg, Sondertarife und Rückvergütung sind fachlich weiter mit
  Vorstand/Verband zu klären.

### Migrationen und Reverse-Guards

- `fees.0026_associationaudit_associationevidenceadjustment_and_more` (additiv, abhängig von
  `fees.0025`): neue Tabellen `AssociationEvidenceAdjustment`, `AssociationAudit`,
  `AssociationExportRun`; Erweiterung von `AssociationEvidence` (`reason`, `submission_id`,
  `liability_recipient`, Kind `invoice`, Constraints); eindeutige Korrektur-Belegreferenz je
  Nachweis; `AssociationExportRun`-Art `summary` für den auditierten Alt-CSV-Abzug;
  `FeeRate.includes_district_rebate_cents` nullable mit Betrags-/Within-Annual-Constraints;
  Trigger gegen UPDATE/DELETE auf Nachweis-/Korrektur-/Audit-/Exportzeilen und ein Trigger für die
  IVR-/Jahresbetrag-Regel der Rückvergütung; die Vorwärtsmigration setzt die dokumentierte
  IVR-Rückvergütung nur bei zulässigen, ausdrücklich gekennzeichneten aktiven Matrix-/Typ-IVR-
  Tarifen, die Rückmigration verweigert den Rückbau, sobald Korrekturen/Audit/Exporte/Rechnungen/
  erweiterte Nachweisfelder oder administrierte/backfillte Rückvergütungswerte vorhanden sind.
  Keine bereits gemergte Migration wurde geändert; `fees.0026` sowie `annualcycle.0001`/`0002`/`0003`
  sind noch nicht gemergte Feature-Migrationen dieses Arbeitspakets.

### Upgrade-Hinweis für lokale Entwicklungs-/Testdatenbanken

- `fees.0026_associationaudit_associationevidenceadjustment_and_more` und
  `annualcycle.0003_step_draft_guard` wurden gegenüber den früheren lokalen Kandidaten
  `2bd0ee6`/`a36e400`/`b8353ead` inhaltlich geändert (strikter Rückvergütungs-Backfill inkl.
  Frage-/Vorzeichen-Ablehnung bzw. Erinnerungs-Trigger inkl. INSERT-Schutz). Beide Migrationen
  sind nicht gemergt. Bereits migrierte lokale
  Entwicklungs-/Testdatenbanken müssen neu aufgebaut werden (Test-DB/Volume zurücksetzen und
  Migrationen frisch anwenden); die geänderten Migrationsdateien dürfen nicht als bereits
  angewendet weiterverwendet werden. Eine additive Korrekturmigration wurde bewusst nicht
  ergänzt, weil ein bereits falsch gesetzter Backfill nicht sicher von administrativ gepflegten
  Werten unterscheidbar wäre. Keine Produktionsmigration/-freigabe.

## #127-core — Kassenprüfung mit befristetem Nur-Lese-Zugriff

- `accounts.0028_finance_auditor_role` legt idempotent die editierbare, archivierbare Rolle
  „Kassenprüfer“ (`template_key=FINANCE_AUDITOR`, `office_hint=Kassenprüfer`) mit ausschließlich
  `payments.read` an. Keine automatische Zuordnung, kein neuer Permission-Code, keine Schreibrechte.
  Ein Administrator kann Name/Beschreibung/Rechte über die bestehende Rollenverwaltung ändern oder
  die Rolle archivieren; eine bereits vorhandene aktive gleichnamige Rolle wird weder überschrieben
  noch umgewidmet. In diesem Kollisionsfall stellt der Seed die befristete Nur-Lese-Vorlage
  eindeutig unter dem stabilen Namen „Kassenprüfer (Nur-Lese-Vorlage)“ mit ausschließlich
  `payments.read` bereit; eine archivierte Namenskollision wird kontrolliert als
  „Kassenprüfer (archiviert)“ markiert, damit die aktive Vorlage ihren Namen ohne Datenverlust
  erhalten kann. Die Ablaufpflicht (`valid_until`) bleibt über `template_key=FINANCE_AUDITOR`
  erhalten.
- Für diese Rollenvorlage verlangt die bestehende Rollenzuweisung ein Ablaufdatum (`valid_until`);
  Ablauf, Widerruf, fehlende MFA und Scope-Grenzen wirken über die vorhandene zentrale Policy
  sofort bei jedem Aufruf. Technische Einzelrechte (`payments.read`) bleiben getrennt und ebenfalls
  optional befristbar. Die bestehenden Regeln gegen Selbstprivilegierung und für Recovery-Verwaltung
  bleiben unverändert.
- Neue getrennte Nur-Lese-Ansicht `/verwaltung/finanzen/pruefung/?jahr=...` (globales
  `payments.read` oder `payments.manage` mit MFA): aggregierte Übersicht über Bank-/Barkassen,
  Abschlussereignisse, Kassenabgleiche, Ledger-Kennzahlen, Verbandsverbindlichkeiten, offene/
  überzahlte Beträge und die letzten Kassenänderungen. Wirksamkeitsdatum und Erfassungsstand sind
  getrennt: Forderungen werden über ihre Fälligkeit im Prüfungszeitraum, Zahlungen über ihr
  Eingangsdatum (ersatzweise Erfassungsdatum) einbezogen; Zuordnungen/Rückbuchungen und alle
  Salden werden auf den Stichtag (Jahresende bzw. heute bei laufendem Jahr) begrenzt. Damit nutzt
  die Kassenprüfung dieselbe Ereignismenge wie der #67-Finanzexport; Verbandsdaten werden ebenfalls
  mit `snapshot_as_of`/`evidence_as_of = Stichtag` gelesen. Die Konto-Brücke zeigt unterjährige
  Eröffnungsbestände (`opening_initial`) sowie Ledger-Zahlungen/-Rückbuchungen; gekürzte
  Abschluss-/Abgleichlisten (maximal 100) und die auf 25 begrenzte Änderungsliste werden
  ausdrücklich gekennzeichnet. Abschlussereignisse und der Abschlussstatus je Konto folgen derselben
  Erfassungs-/Wirksamkeitsgrenze wie #67 (`created_at`-Tagesstichtag; spät erfasste
  Vorjahresabschlüsse werden ausgeschlossen) und die gekürzte Ereignisliste ist tatsächlich nach
  Erfassungszeitpunkt absteigend sortiert, passend zum Hinweis „neueste 100“. Letzte Kassenänderungen werden auf die Konten des Prüfungsjahres und
  `created_at` im Prüfungsjahr eingegrenzt. Fehler/Überläufe bei Kasse, Ledger, Verbänden oder
  Änderungsliste werden als „unbekannt“ mit Ursache angezeigt, nicht als 0 oder leere Summe.
  Die Seite ist ausschließlich GET, enthält keine Schreib-, Korrektur-, Storno- oder
  Prüfungsbestätigungsaktionen und verlinkt bestehende Lesesichten. Export bleibt separat
  `payments.export`; ohne dieses Recht wird kein Export-Link angeboten und kein Export-Endpunkt
  freigegeben.
- Keine Bank-/PayPal-Anbindung, keine Buchungsänderung durch Prüfer, keine Vollbuchhaltung.
  Die tatsächliche Prüfung durch zwei Rechnungsprüfer, B09 und die produktive Freigabe bleiben offen.

## #124 — Konfigurierbarer Vereinsjahresablauf

- Neue App `annualcycle` (`annualcycle.0001_initial`, additiv, abhängig von `accounts.0028` mit
  Reverse-Guard gegen vorhandene Pläne):
  - `AnnualCycleVersion`: versioniert je Jahr (`year`, `version`, `state=draft/active/superseded`,
    Herkunft `based_on`, `submission_id`, Grund, Ersteller/Aktivierer/Zeit). Pro Jahr ist höchstens
    eine aktive Version erlaubt; abgelöste Versionen bleiben vollständig erhalten.
  - `AnnualCycleStep`: genau ein konfigurierbarer Eintrag je bestehendem Jahresprozess
    (`colony_report`, `fee_tariff_assessment`, `association_report_remittance`, `cash_close_audit`,
    `annual_report_meeting`) mit Beginn, Frist, Erinnerungsdatum, Hinweisen und explizit gewählter
    verantwortlicher **bestehender** Rolle oder **bestehendem** privilegiertem Recht. Es werden keine
    Konten erfunden oder angelegt.
  - `AnnualCycleReminder`: idempotente In-App-Erinnerungsvormerkung je Schritt (OneToOne), bei
    Aktivierung angelegt; kein E-Mail-/Outbox-Versand. Modellvalidierung und die Trigger aus
    `annualcycle.0002_reminder_version_consistency`/`annualcycle.0003_step_draft_guard` erzwingen
    `version_id == step.version_id`, passendes Erinnerungsdatum und Schutz vor nachträglicher
    Schrittänderung bei bestehender Erinnerung. Erinnerungen dürfen ausschließlich in
    Entwurfsversionen angelegt oder geändert werden: Modell (`save`/`clean`/`delete`), QuerySet
    (`bulk_create`/`update`/`bulk_update`/`delete`) und Trigger
    (`annualcycle_reminder_draft_guard`) blockieren INSERT/UPDATE/DELETE in aktiven oder
    abgelösten Versionen – unabhängig davon, ob `step.reminder_on` gesetzt, `NULL` oder
    abweichend ist. Die Aktivierung legt die Erinnerungen deshalb noch während des
    Entwurfsstatus (innerhalb derselben Transaktion) an, bevor die Version aktiviert wird;
    nachträglich eingesetzte Reminder können die Aufgabenprojektion nicht verändern.
  - `AnnualCycleAudit`: append-only Protokoll (Modell/QuerySet-Schutz) über Anlage, Bearbeitung und
    Aktivierung mit Vorher/Nachher und Akteur/Grund.
- Bearbeiten ist nur für Entwürfe möglich; aktive/abgelöste Versionen und Schritte sind auf
  Modell- und QuerySet-Pfad (`save`, `update`, `bulk_update`, `delete`; `bulk_create` mit
  `update_conflicts` für Versionen, `bulk_create` für Schritte nur auf Entwürfe, Statuswechsel nur
  über den Aktivierungsservice) geschützt. `create_version` kopiert Vorjahresfristen (oder eine
  bestehende Vorversion desselben Jahres), verschiebt Daten auf das Zieljahr und ersetzt archivierte
  verantwortliche Rollen kontrolliert durch zulässige Rechte/Standardverantwortliche, damit die
  Kopie nicht in einer UI-Sackgasse endet; es erfolgt keine automatische Freigabe, kein Versand und
  keine Änderung an Tarifen, Meldejahren, Verbandsnachweisen oder Kasse. Die Aktivierung ist
  explizit, CSRF-geschützt, verlangt einen Pflichtgrund (im Audit gespeichert), läuft unter
  `RoleControl`-Sperre und ist idempotent (wiederholte Aktivierung erzeugt weder neue Erinnerungen
  noch zusätzliche Audits). Die Ablösung einer bisher aktiven Version erzeugt einen eigenen
  `supersede`-Auditeintrag. Jahreszahlen ab 9999 werden in Anlage/Formular/Standardplanung
  kontrolliert mit 400 abgewiesen; die Ansicht bleibt für bestehende Jahrgänge lesbar.
  Die Schritt-Invariante wird zusätzlich zum frischen Datenbank-Reload im Modell durch einen
  PostgreSQL-Trigger (`annualcycle_step_draft_guard`, `FOR SHARE` auf der Version) atomar gegen
  parallele Aktivierung und stale Relationen abgesichert; Reminder-Konsistenz bleibt auch bei
  Schrittänderungen gewahrt. Nach Anlage einer Nachfolgeversion führt der Redirect direkt auf
  diesen Entwurf (`?version=...`); die Versionstabelle bietet Auswahl, Bearbeiten und Aktivieren
  für Entwürfe, sodass aktive und nachfolgende Versionen desselben Jahres bedienbar bleiben.
- Rechte: keine neuen Permission-Codes. Lesen und Verwalten nutzen die bestehenden globalen
  Finanzrechte (`payments.read`/`payments.manage` mit MFA); Verwalten bleibt globalem
  `payments.manage` vorbehalten. Die Berechtigungsprüfung läuft vor der Jahrvalidierung, damit
  anonyme/unberechtigte Aufrufe mit ungültigem `jahr` keinen 400/Seitenoutput erhalten.
  Ausdrücklich verantwortliche Rollen oder Rechte werden je Schritt geprüft und erhalten die
  Ansicht auch per direktem Link im eigenen Scope; sie sehen ausschließlich ihre eigenen/
  berechtigten Schritte und Jahre, ohne Finanzstatus/Ableitungen, Audit, Akteurs-E-Mails oder
  fremde Versionen. Navigation bleibt an den bestehenden Finanz-Lese-Scope gekoppelt; der
  Portal-Aufgabenzähler zählt nur Schritte, für die das Konto tatsächlich als verantwortlich
  konfiguriert ist, und ist auch für Nicht-Finanz-Verantwortliche bei Fälligkeit sichtbar (ohne
  Finanzdetailerweiterung). Die nicht-finanzielle Sichtbarkeitsprüfung läuft nur dort, wo der
  Aufgabenbereich tatsächlich dargestellt wird (Dashboard; programmatischer Aufruf ohne Route),
  weil der Navigationseintrag „Jahresablauf“ für Nicht-Finanzkonten ausgeblendet bleibt und
  andere Portal-Seiten den Zähler nicht anzeigen; so entsteht auf fremden Finanz-/Fachseiten keine
  zusätzliche Query. Auf dem Dashboard ist dafür eine begrenzte, nicht mit Daten wachsende
  `AnnualCycleVersion`-Existenzprüfung fachlich notwendig. Die dadurch bedingte Dashboard-Budget-
  anpassung um genau +1 (75 → 76 in `test_dashboard_query_budget_with_realistic_loan_role`) ist
  eng begrenzt und mit Ursache/Kostenabwägung gemäß Owner-Beschluss vom 2026-12-18 dokumentiert:
  keine N+1-/Zeilenabhängigkeit, keine Alternative ohne fachlich falsche Auslassung
  nicht-finanzieller Verantwortlicher, Zusammenlegen in fremde Modulqueries wäre unverhältnismäßig.
  Das Portal registriert einen gemeinsamen Aufgabenadapter
  (`annual-cycle`, Navigation „Jahresablauf“) und teilt die Projektion je GET/HEAD-Anfrage.
  Der Dashboard-Aufgabenlink enthält konkretes Jahr und Version des fälligen Plans; die
  Standardauswahl für nicht-finanzielle Verantwortliche wählt eine zugängliche aktive bzw.
  verantwortete Version/Jahr, und ein explizit gewähltes Jahr ohne Version fällt auf eine
  zugängliche verantwortete Version zurück, sodass eine sichtbare Aufgabe nicht in einem 403
  endet. Völkermeldung und Beitragstarif/Abrechnung werden bewusst **nicht** zusätzlich gezählt, da dafür
  die bestehenden Aufgabenadapter `colony-admin` und `annual-assessments` zuständig sind; nur die
  drei übrigen Prozesse zählen, fällige/überfällige Schritte. Keine Doppelzählung, keine
  Autorisierung aus Zählern.
- Bestehende Prozesse werden nur lesend als **Indikatoren** angezeigt (Meldejahr vorhanden,
  freigegebener Tarif, dokumentierte Meldung/Abführung, Kassenabschluss); deren Fachlogik wird
  nicht dupliziert. Kein Indikator gilt als fachliche Erledigung oder blendet fällige Aufgaben
  aus: auch beliebige Melde-/Abführungsnachweise lassen die Verbandsaufgabe bei offener Restschuld
  sichtbar, und ein Kassenabschluss erledigt nicht Jahresbericht/Versammlung. Die
  Portal-/Statusprojektion wird gebündelt und mit geordnetem Prefetch geladen, sodass fremde
  Finanzseiten (insbesondere Kassenprüfung) nicht mit der Zahl aktiver Jahrespläne wachsen.
- UI: `/verwaltung/jahresablauf/` mit Jahresauswahl, Metriken, Prozesstabelle (Frist, Erinnerung,
  Verantwortliche, Status, Link zur bestehenden Fachansicht), Versionen und Protokoll mit deutschen
  Vorgangsbezeichnungen; Aktivierung erfordert das Grundfeld. `/neu/` und `/<id>/bearbeiten/` nutzen
  gemeinsame Portalformulare, deutsche Beschriftungen, Tastaturbedienung und native GET/POST-Formulare.
  Grenzen: 100 Jahre, 25 Versionen/Protokolleinträge, 200 Rollen in der Auswahl, fünf feste
  Prozesse; deterministische Query-Wachstumstests.

## Browser-Nachprüfung

- Browser-Nachprüfung 21.12.2026 auf frisch migriertem synthetischem Stack
  (`127.0.0.1:8002`, Migrationen inkl. `fees.0026`, `accounts.0028`, `annualcycle.0003`,
  synthetischer Finanzaccount mit MFA und Direktrechten, synthetische Kampagne 2027 und ein
  dokumentierter Verbandsnachweis): Jahresablauf-Liste mit Leerzustand, Anlage 2027, Bearbeiten
  und Speichern der Fristen/Verantwortlichen, Aktivierung mit Pflichtgrund, Anlage eines
  Nachfolgeentwurfs (Version 2 wird nach Redirect ausgewählt und ist bearbeit-/aktivierbar),
  Verbands-Soll/Ist inkl. Empfängerzeile/Überzahlung, Abweichungstabelle, Nachweisformular mit
  Pflichtfeld-/Fachfehlern (Zukunft, „Eine Meldung ist keine Zahlung“) und erfolgreicher
  Dokumentation mit Zahlungsweg; Kassenprüfung 2027 mit Nur-Lese-Kennzahlen, Kontentabelle,
  Ledger-/Verbandswerten und Fehler-/Leerzuständen. Bei der 360-px-Prüfung fiel eine durch
  `white-space:nowrap` überbreite Hinweiszeile in `audit.html` auf; die Zeile wurde aus dem
  Flex-Control-Container heraus verschoben, danach 360 px ohne globalen horizontalen Überlauf.
  Keine doppelten IDs auf den geprüften Seiten; Desktop und 360 px ohne globalen horizontalen
  Überlauf. Screenshots: `/tmp/opencode/finance98-annualcycle-desktop.png`,
  `finance98-annualcycle-360.png`, `finance98-annualcycle-successor-360.png`,
  `finance98-accountability-desktop.png`, `finance98-accountability-360.png`,
  `finance98-audit-desktop.png`, `finance98-audit-360.png`. Offen bleiben vollständige
  Tastatur-/Zoom-/Rollen-/Fehlermatrix, Last-/Restore-Qualifikation und produktive Freigabe;
  diese Nachprüfung ersetzt keine vollständige Abnahme.

## Lokale Prüfungen und offene Punkte

- Automatisierte Tests decken ab: Verbands-Breakdown/Rückvergütung (auch unbekannt statt 0,
  fehlende Beträge fail-closed, Positions-/Korrektur-Rückvergütungssummen, lokale Tagesgrenze,
  historische Snapshot-Beitragsgruppe, CSV-Werteebenen und getrennte Zahlungswege),
  unveränderliche Nachweise inkl. Modell-/QuerySet-/Trigger-Grenzen, Pflichtgrund für neue
  Nachweise bei lesbarem Legacy-Nachweis, Korrekturen mit stabiler Beleg-Deduplizierung,
  verpflichtendem bestätigtem Ausgangsstand (fehlende/falsche Werte HTTP und Service),
  chronologischer Saldenprüfung/Idempotenz und Negativgrenze,
  vollständige SQL-Nettosumme mit getrennter Historienpagination, Euro-Formatierung,
  Verbandsrechnung/Abweichung, DIB-an-IVR-Zuordnung ohne Verrechnung, Kürzel-/Langname-Alias
  (`DIB`/`Deutscher Imkerbund`) mit Überzahlung ohne Doppelzeile, Nachmeldepaket inkl.
  unbekannter Völker und Rückvergütung sowie numerischem negativem Völkerdelta in der CSV,
  Exportrechte/CSRF/Limits vor Serialisierung/zentraler Formelschutz/Audit des Alt-CSV nur per
  POST (GET/HEAD 405, kein Audit)/keine PII, Dashboard-/#67-Integration inkl. unbekannter
  Rückvergütung, Kassenprüfer-Rolle (Seed, Editierbarkeit/Archivierung per HTTP,
  Archiv-/Aktiv-Namenskollision mit Nur-Lese-Fallback, Ablauf, Widerruf, MFA, Direkt-/Rollen-/
  Scope-Grenzen, negative Schreibzugriffe, Ablaufpflicht bei Zuweisung), neue Nur-Lese-Sicht
  (gleiche Ereignismenge/Stichtag wie #67, Verbandsdaten-Stichtag, spät erfasste
  Vorjahresabschlüsse ausgeschlossen, neueste-100-Sortierung, Konto-Brücke mit
  Eröffnungsbestand/Ledger, Kürzungshinweise, Fehler/Überlauf „unbekannt“),
  Jahresablauf-Versionierung/Entwurfsauswahl und -bearbeitung/Kopie/Archivrollenbereinigung/
  Validierung/Aktivierung mit Pflichtgrund/Unveränderlichkeit/Supersede-Audit, Stale-Relation-
  und DB-Trigger-Schutz, Reminder-Datums-/Versionsschutz in Modell/QuerySet/Trigger,
  Nicht-Finanz-Scope ohne fremde Details, Portalaufgabe für Nicht-Finanz-Verantwortliche mit
  konkretem Jahr/Version und zugänglicher Standard-/Jahresauswahl ohne 403, Indikatoren ohne
  Aufgabenunterdrückung, Erinnerungs-Idempotenz und Versionskonsistenz, 9999-Guard, gebündeltes
  Query-Wachstum sowie Upgrade-/Reverse-Guards der neuen Migrationen auf PostgreSQL (inkl.
  strengem positivem Rückvergütungs-Backfill, negierten/Frage-/Vorzeichen-/abweichenden Quellen
  als NULL und DB-Trigger; Reminder-INSERT/UPDATE/DELETE-Schutz für aktive/abgelöste Versionen
  auch bei `reminder_on=NULL`, Entwurf weiterhin erlaubt).
- Letzter lokaler Stand (2026-12-21, finaler Kandidat auf
  `feature/96-127-124-182-finance-close`, Basis `origin/main` `7e8a18a`):
  `make check-all` erfolgreich mit **1429 passed, 3 skipped** (inklusive
  `docs/tools/validate_roadmap.py --self-test`, `deploy/ci`-Unittests, Image-Build,
  `makemigrations --check --dry-run`, `migrate --check`, `manage.py check`,
  `ruff check --no-cache .` und vollständiger PostgreSQL-Suite); `bandit -q -r src` ohne Befund.
  Gezielte Migrations-/AnnualCycle-Suiten mit **17 passed** sowie betroffene Finanz-/Fees-/
  Cashbook-/Portal-Suiten geprüft. `make quality-check QUALITY_BASE=7e8a18a`: **0 neue Befunde**
  (2366 Basis → 2365 Kandidat, 1 entfallen). Abhängiger Flash-Max-Vorreview und unabhängiger
  OpenAI-Sol-Review wurden mehrfach nachgehärtet; die letzten Restbefunde (Backfill-Matcher,
  Reminder-INSERT-Schutz) wurden unabhängig bestätigt.
- Nicht behauptet: vollständige Tastatur-/Zoom-/Rollen-/Fehlermatrix, Last-/Restore-Qualifikation,
  produktive Finanzfreigabe, Release-taugliche Image-/Security-Scans (Runtime-CVEs gemeldet),
  Mailpit-Ende-zu-Ende oder formale Abnahme durch zwei Rechnungsprüfer. Diese Punkte bleiben
  offen und sind vor einem PR/Release durch die zuständigen owner-/review-gesteuerten Nachweise
  zu schließen.
