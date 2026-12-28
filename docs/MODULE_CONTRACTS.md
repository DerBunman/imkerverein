# Modulverträge

**Gültigkeit und Pflege:** Verbindlicher Vertragsstand für den modularen Monolithen; aktuelle Regeln, Schnittstellen, Rechte- und Finanzgrenzen gelten
fortlaufend, datierte Abschnitte sind Präzisierungen (Änderungen nur mit dokumentierter Entscheidung). Historische Nachweise und Messblöcke stehen im
[Historienanhang](../CHANGELOG.md#historische-nachweise). Pflege: Architektur- und Modulverantwortung gemeinsam mit den Modul-Eigentümern laut Vertragstabelle.

## Status und Ablösungshinweis (Umsetzungsstand 26.12.2026)

**Auftraggeberfestlegungen B01–B09, Umsetzungsstand 26.12.2026 (inkl. vierter Review-Runde):**

- **B03:** manuelles Ruhen-Flag.
- **B04:** 30.09.-Warnung/Ausnahme mit Begründungspflicht; nach Meldefrist keine eigene wirksame Melderevision, Änderungsantrag/Verwaltung.
- **B05:** verbindliche variable Bestellungen, Preisspanne mit Vorschau-Token, Vorschau/Revisions-/Tagesbindung der Preisfeststellung inkl. Blockade gemischter
  Alt-/Neu-Kampagnen, automatische Preisfeststellung/Endpreis/Forderung nur neuer verbindlicher Bestellungen, Altreservierungen mit Altbestätigung und klarer
  Trennung, Korrektur bestätigter Fixpreis-/variabler Bestellungen mit Vorschau-Token/auditierten Deltas, gescopte druckbare Rechnung, Fehlmengen-Gutschrift nur
  in der Abwicklung mit Pflicht-Nachweis/globalem `payments.manage`/frischer MFA/Vorschau-Freigabeplan, Abschluss „Fehlmenge ausgeglichen“ ohne Abholbeleg.
- **B06:** Weiterverleihung, Offline-Übernahme mit Nachweis, Ausleih-Transparenz mit Kontaktgrenzen/öffentlichem Standort, Ausgabefreitext- und
  Reservierungs-Scope, Bindung an Leih-ID/Frist/Revision mit Rücksetzung, A→B→A-Intervalle, Portal-Aufgaben, redigierte Historien/Scopes.
- **B07:** Wiedereintritts-Anzeige je folgendem Wiedereintritt mit 10-Jahres-Ausblendung, Typwechsel-Zusammenfassung, geschützte Archivroute.
- **B08:** Portal-Mitgliederübersicht.
- **Umsetzung:** Die genannten Festlegungen B03–B08 sind im Code umgesetzt.
- **Offen:** Nichtabholung bleibt ohne automatische Gebühren/Erstattungen; die technische 10-Jahres-Löschung (#71), formale Gates G1–G4, Rechtsprüfung und Browser-/Screenshotabnahme bleiben offen.
- **Ablösung historischer Annahmen:** Die nachfolgenden Vertragsabschnitte dokumentieren teilweise historische Implementierungsstände; wo sie alte Annahmen (z. B. unverbindliche variable Reservierung, anonyme Ausleiheransicht) beschreiben, sind diese durch den Umsetzungsstand 26.12.2026 abgelöst. Details:
  [BUSINESS_RULES.md](BUSINESS_RULES.md) und [agents/DECISIONS.md](agents/DECISIONS.md).

### Review-Fixes 26.12.2026 (B04/B05/B06/B07)

- **B04/B07:** Späte Eintritte/Wiedereintritte ab 01.10. verlangen in Antragsentscheidung, manueller Aufnahme und Wiedereintritt Ausnahmebestätigung und
  Pflicht-Begründung (`late_entry_reason`, max. 300 Zeichen), auditiert; späte Völkermeldungen/Nachmeldungen nach 30.09. oder konfigurierter Frist warnen
  fallbezogen und verlangen Ausnahmebestätigung + Begründung (Audit), getrennt von externen Verbands-/Abrechnungsfristen und ohne neue Mitgliedsgrenzen. Die
  B07-Anzeige früherer Zeiträume blendet nach zehn Jahren in Profil und Mitgliedsdetail frühere Perioden sowie „Mitglied seit“/Ersteintritt aus, erhält aber
  Historie/Audit; Typwechsel werden zu einem Zeitraum zusammengefasst, echte Austritte/Wiedereintritte bleiben getrennt. `members.0036` verweigert die
  Rückmigration bei gesetztem `rights_suspended`.
- **B05:** `Order.binding` unterscheidet neue verbindliche Bestellungen (`binding=True`) von Altreservierungen (`binding=False`).
  - Variable Neubestellungen binden den Abschluss an einen serverseitigen kurzlebigen Vorschau-Token (Kampagne/Mitglied/Quelle/Mengen/Preisspanne, Zweischritt
    auch ohne JavaScript); fehlende/abweichende/abgelaufene Tokens scheitern ohne Bestellung.
  - Preisfeststellung prüft den frischen Mitglieds-Scope aller betroffenen neuen Bestellungen, bindet an die Kampagnenrevision und bestätigt nur `binding=True`
    automatisch; Altreservierungen bleiben ungebunden und werden ausdrücklich alt-bestätigt.
  - Verwaltung korrigiert bestätigte variable Bestellungen nach Preisfeststellung mit Pflicht-Grund und zu festgestellten Endpreisen (Ledger-Anpassung
    `orders:amend`, Audit; gesperrt nach Abholbeginn, zugeordneter Forderung oder Fehlmengen-Gutschrift).
  - `OrderShortfallCredit` (unveränderlich, `submission_id`-idempotent) mindert die Forderung mit Grund/Bestätigung/Audit über `orders:shortfall`, gibt ggf. Zuordnungen von neuesten beginnend als Guthaben frei (keine automatische Auszahlung) und lässt Originalbestand/Staffel unverändert; danach Storno/Änderung
    gesperrt.
  - Mitglieder mit ruhenden Rechten können eigene Bestellungen nicht ändern/stornieren (Verwaltung weiterhin).
  - Kampagnenstorno blockiert bei neuen verbindlichen Bestellungen und storniert Altreservierungen old-style.
  - Migrationen `orders.0003`–`0005` additiv mit Reverse-Guards.
- **B06:** Mitgliedskatalog/-detail zeigen bestätigte aktuelle/zukünftige Reservierungen und aktuellen/letzten Ausleiher nur im freigegebenen Kontaktrahmen
  (abgelaufene Reservierungen, ausgeschiedene/archivierte Mitglieder ohne volle Kontaktdaten).
  - Mitgliedern wird ausschließlich der ausdrücklich freigegebene `public_location` als „Öffentlicher Standort“ gezeigt, niemals private
    `storage_location`-/`return_location`-Freitexte; Ausgabefreitexte (`issue_condition`, `issue_accessories`, `issue_note`) sind nur für den damaligen
    Ausleiher bzw. mit Mitglieds-Scope des damaligen Ausleihers sichtbar (sonst Hinweis, Rückgabeformular ohne Fremdtext-Vorbelegung); verknüpfte Reservierung
    nur mit Reservierungs-Scope und Mitglieds-Scope des Reservierungsmitglieds.
  - Weiterverleihung per Web/Telefon mit Bestätigung durch Zielmitglied oder Offline-Dokumentation der tatsächlich erklärten Übernahme durch Gerätewart mit
    Pflicht-Nachweis (`confirmed_offline`, `confirmation_note`) und anschließend zwingender separater Gerätewart-Entlastung; Verantwortung wechselt erst mit
    Entlastung.
  - `LoanTransfer.due_at` bindet Bestätigung/Entscheidung an Leih-ID, aktuelle Frist und Revision; Friständerungen/Verlängerungen setzen offene Bestätigungen
    auf `pending` zurück (erneute Bestätigung, Audit `loan_transfer_due_changed`).
  - A→B→A-Verantwortungsintervalle werden getrennt.
  - Erinnerungen sind über `EquipmentNotice.member` an den aktuellen Ausleiher gebunden; erledigte Altausleiher-Erinnerungen blockieren neue Erinnerungen im selben Zyklus nicht.
  - Mitglieder sehen nur eigene/beteiligte Transfer- und Leihhistorien (Altausleiher mit Entlastungsansicht, neuer Ausleiher ohne fremde frühere
    Versuche/Notizen); Verwaltungshistorien und offene Entscheidungen sind an die Mitglieds-Scopes beider Beteiligter gebunden (sonst redigiert/ausgeblendet).
  - Portal-Aufgaben „Offene Geräteübernahmen“ (`/konto/geraete/weiterverleihungen/`) und „Offene Weiterverleihungs-Entlastungen“ (gescopte gefilterte
    Ausleihliste `/verwaltung/geraete/ausleihen/?weiterverleihungen=1`, Filter „Nur entscheidbare Weiterverleihungen“ mit derselben Bedingung wie die Zählung,
    Zählung nur mit vollständigen Mitglieds-Scopes beider Beteiligter bzw. globalem Scope).
  - `equipment.0004`–`0007` additiv; `0004`/`0005` mit Reverse-Guards.

### Dritte Review-Runde 26.12.2026 (B04/B05/B06/B07 – Präzisierung)

- **B04:** Nach Ablauf der konfigurierten Meldefrist sind eigene Meldungs-/Änderungs-POSTs des Mitglieds fail-closed gesperrt; im integrierten Abrechnungsflow
  gilt der Änderungsantrag (Verwaltung entscheidet mit Begründung/Nachweis), sonst Verweis auf begründete Verwaltungsnachmeldung. Die Ausnahmebestätigung
  `late_report_exception` mit Begründung gilt nur für Neuaufnahme/Erhöhung (erste positive Meldung/höhere Völkerzahl), nicht für Senkungen/reine
  Versicherungs-/Tarifänderungen; Audit speichert `late_report_increase`/Ausnahme/Begründung. Verwaltungsnachmeldungen bleiben mit Grund/Ausnahme möglich.
- **B05:** Fehlmengen-Gutschrift nur in Kampagnenstatus `fulfilling` für bestätigte/abgeholte Bestellungen und nur für die noch fehlende Menge (bestellt −
  abgeholt − gutgeschrieben; vollständig abgeholte Positionen abgelehnt); Pflichtfelder Grund, Nachweisreferenz der endgültigen Minderlieferung, Bestätigung der
  endgültigen Minderlieferung und Gutschrift-Bestätigung; zusätzlich zu `orders.manage`+Mitglieds-Scope sind globales `payments.manage` und frische MFA
  erforderlich.
  - Zuordnungsrücknahme nur über Vorschau/Freigabeplan-Token (30 Min., bindet
    Bestellung/Revision/Submission/Grund/Nachweis/Mengen/Forderung/Zuordnungsplan/Akteur), nur für manuelle Zahlungen (`bank`/`cash`) ohne
    Spendenanteil/Rückbuchung; Provider-Captures oder Spenden blockieren fail-closed.
  - `pickup_status="shortfall"`/„Fehlmenge ausgeglichen“ mit eigenem Abschluss-Button `Fehlmenge ausgleichen`, Audit `order_shortfall_settled`, ohne Abholbeleg;
    auch teilweise Abholung + Rest-Gutschrift endet in `shortfall`.
  - Druckbare HTML-Rechnung nach Preisfeststellung für eigenes Mitglied bzw. Verwaltung mit `orders.manage`+Mitglieds-Scope (Altreservierungen ohne Festpreis nicht; `private, no-store`).
  - Preisfeststellung zeigt Vorschau (Produkte, Bestellungen/Forderungen/Fälligkeiten, Summe) und bindet Token an Revision/Tagesdatum; gemischte Alt-/Neu-Kampagnen blockiert.
  - Korrektur bestätigter Bestellungen nutzt `OrderAmendment`/`OrderItemCorrection` (Fixpreis inkl. Positionen hinzufügen/entfernen; variabel nach
    Preisfeststellung nur bestehende Positionen zum Endpreis) mit Vorschau-Token und unveränderten Original-Snapshots.
  - Altbestand klar als „Unverbindlicher Altbestand (Preis ausstehend)“ in Detail/Export; Kampagnenstorno mit Altreservierungen prüft den Mitglieds-Scope jedes Altmitglieds vor jeder Mutation.
  - `orders.0006`–`0008` additiv.
- **B06:** `public_location` im Inventarformular „Öffentlicher Standort (Mitgliederansicht, optional)“, Mitglieder sehen nur dieses Feld; private
  Standort-/Verbleibsfreitexte und Ausgabefreitexte nur im engen Scope (siehe B06-Bullet oben). Bestätigungen binden Leih-ID/Frist/Revision
  (`LoanTransfer.due_at`); Friständerung setzt `accepted` auf `pending` zurück und leert Bestätigungsdaten/Nachweis. A→B→A-Intervalle nicht überlappend.
  Portal-Aufgaben wie oben; ohne vollständige Mitglieds-Scopes beider Beteiligter keine Gerätewart-Zählung. `equipment.0006`/`0007` additiv.
- **B07:** 10-Jahres-Fenster je unmittelbar folgendem Wiedereintritt (`date_visible`/`following_rejoin`); spätere Wiedereintritte reaktivieren ältere
  abgelaufene Zeiträume nicht. Regelmäßige Sichten blenden nur betroffene Zeiträume (und ggf. „Mitglied seit“/Ersteintritt) aus; die reguläre Detailseite
  enthält kein eingebettetes Archiv mehr, sondern nur den Link „Vollständige Historie (Archiv)“ auf die geschützte Archivroute
  `/verwaltung/mitglieder/<uuid>/historie/archiv/` (`members.manage`); reines `members.read` erhält keinen Zugriff. Historie/Audit bleiben unverändert
  gespeichert.

### Vierte Review-Runde 26.12.2026 (B04/B05/B06 – Präzisierung)

- **B04:** Die 30.09.-Ausnahme für Neuaufnahme/Erhöhung ist ausschließlich Verwaltungsentscheidung; Mitgliederformulare zeigen kein Ausnahme-Häkchen, eigene
  Neuaufnahme/Erhöhung nach dem 30.09. wird auch innerhalb einer späteren konfigurierten Frist fail-closed abgelehnt (Verweis auf Mitgliederverwaltung bzw. im
  integrierten Abrechnungsflow auf den Änderungsantrag, den die Verwaltung mit Begründung entscheidet). Vor dem 30.09. bleibt die normale eigene Erhöhung
  möglich; Senkungen, unveränderte Zahlen und reine Versicherungs-/Tarifänderungen bleiben im erlaubten Rahmen ohne 30.09.-Ausnahme; Verwaltungsnachmeldungen
  bleiben mit Grund/Ausnahme möglich. Externe Fristen (01.01./31.03./konfigurierte Meldefrist) unverändert.
- **B05:** Die druckbare Rechnung trennt Ursprungsbeleg, Korrekturen/Nachtrag, Gutschriften/Fehlmengen, weitere Forderungsanpassungen (z. B. Storno) und
  aktuellen Ledger-/Zahlungsstand; Status- und Dokumentlabels unterscheiden „Offen / unbezahlt“, „Teilweise gutgeschrieben · …“, „Durch Gutschrift ausgeglichen“
  und „Storniert“ („Stornierter Rechnungsbeleg“), nach Storno/Gutschrift ohne fälschliche Zahlungsfälligkeit. Nicht sichtbare Kampagnentitel erscheinen als
  „Geschützte Kampagne“; Altgutschriften ohne historischen Nachweis als „Bestand ohne historischen Nachweis“. `orders.0007` backfillt Altgutschriften als
  `legacy_without_evidence=True` ohne erfundene Belege; `orders.0008` prüft Amendment-/Positions-/Forderungskonsistenz per deferred DB-Trigger.
- **B06:** Der Filter `?weiterverleihungen=1` („Nur entscheidbare Weiterverleihungen“) zeigt nur aktive Ausleihen mit entscheidbarer angenommener Übernahme
  (`accepted`) und beiden Mitglieds-Scopes – identisch zur Zählerlogik; wartende Übernahmen (`pending`) erscheinen beim Zielmitglied, im Ausleihdetail und in
  der Telefonerfassung. Die Migration `equipment.0006` setzt offene Bestätigungen als Automatik mit Migrationsherkunft (`actor=None`,
  `automatic_migration=True`, `migration="0006_b06_transfer_due_binding"`) zurück, nicht mit dem früheren Meldekonto als Akteur.

Monolith, PostgreSQL, keine zusätzlichen Dienste. Schnittstellen und Migrationseigentum vor Parallelentwicklung vereinbaren; keine zwei Agenten an denselben Migrationen.

| Vertrag | Eigentümer | Konsumenten |
|---|---|---|
| AuthZ/QuerySet-Scope, trusted actor/member/object context | accounts #39 | alle Views/API/Dateien/Exporte/Feeds/Navigation |
| Membership/Office/Colony effective-dated snapshot | members #36/#89/#43 | Beiträge, Bestellungen, Geräte, Events, Statistik |
| Receivable/Payment/Allocation | payments #61 v0.3 | #94, #54, spätere Provider #58–63, Bank #126, Kasse #66 |
| Durable job/outbox | notifications #45/#47 v0.3 | Einladungen/Anträge, Erinnerungen, Zahlungen, Jahresablauf |
| Portal navigation/dashboard adapters | #166/#41/#123 | alle Fachmodule |
| Geräteinventar/-reservierungen/-ausleihen | equipment #78/#87 | Mitgliederbereich, Verwaltung, Portal-Tasks, Outbox |
| Rich text, media and typed internal links | website #31-core/#33; UI-Verfeinerung #166 | CMS #31, Rundschreiben #48 (alle aktiven Mitglieder mit E-Mail oder mehrere aktive, nicht archivierte Rollen als deduplizierte ODER-Vereinigung; keine fiktiven Konten; E-Mail-sichere Ausgabe ohne Medienpfade), spätere Fachziele |
| Gemeinsame Status-/Publikations-/Form-Komponenten | website #166 | alle Module mit entsprechendem Workflow |

Finanzbasis #61 vor Beitrags- und Bestellmigrationen: stabile source key, Mitglied, Fälligkeit, Währung/EUR, exakte Cent, unveränderliche Forderungspositionen
und Korrekturen, eindeutige Zahlung/Allocation/Refund-Identität, atomare Buchung, Sperren, Audit, offene Salden ableiten. Mehrfachzuordnung, Teilzahlung,
Überzahlung/unzugeordnetes Guthaben, Rückbuchung, Erstattung und Storno ohne Überschreiben; unklare Fälle zur autorisierten Prüfung, keine automatische
Auszahlung/Erlass. Provider-Adapter kennen Ledger, Ledger kennt keinen PayPal-spezifischen Vertrag; Provider-Capture/Events und Integrationstests #59/#60/#63
v0.6. #94 und #54 nutzen dieselbe API, keine zweite Buchungstabelle. Abgaben an Verband getrennt von Mitgliedszahlungen.

Jobs: transaktionale Outbox in derselben DB-Transaktion wie fachliches Ereignis, erst nach Commit verarbeitbar; eindeutiger fachlicher Dedup-Key, Zeitplan
UTC/Anzeige Europe/Berlin, begrenzte Batches/Laufzeit/Versuche, Lease/Lock und Wiederanlauf nach Crash, Backoff, Dead-letter/manueller Retry, Status/Fehler
redigiert, Cleanup nach freigegebener Frist. Externe Seiteneffekte bei unklarem Ausgang nach Möglichkeit idempotent abgleichen; SMTP kann keine
Exactly-once-Zustellung garantieren, keine blinden Wiederholungen bei unklarem Versand, dokumentierte Duplikatrisiken. Gemeinsamer Scheduler (kein
Redis/Celery), keine Jobs während konsistenter Backup-Schreibpause.

Dashboard/Navigation: Modul registriert stabile Route/Label/Gruppe, serverseitig autorisierte Abfrage und optional persönliche Frist/Status/Aktionslink;
getrennte persönliche und aggregierte Vorstandsdaten, Berechtigung vor Aggregation; keine sensiblen Details aus unberechtigten Summen, keine Platzhalter.
Adapter mit Modulrelease, keine Import-Abhängigkeit auf zukünftige Apps; deaktiviertes Modul fehlt. Linkresolver aus #33 prüft Zielrechte separat, GET führt
keine Mutation aus.

#49 persönlicher ICS-Feed: Owner-genehmigte eng begrenzte Ausnahme von der
sitzungsgebundenen MFA ausschließlich für diesen lesenden Feed, einschließlich
berechtigter Vorstandstermine. Token nur nach gültiger MFA-Portalsitzung
ausstellen/erneuern/widerrufen, zufällig und nur als Digest gespeichert, gültig
bis Widerruf oder Erneuerung. Aktuelle Kontobindung, Mitgliedschaft, Geräte-
und Grant-/Objektscope-Prüfung bei jedem Abruf; kein anderer Endpunkt akzeptiert
den Token als Autorisierung. Keine Teilnehmerlisten oder Secrets in Logs,
Referrer und Caches; Linkoffenlegung als Datenschutzrisiko im UI erklären.
Die bei Ausstellung gespeicherten MFA-Epoch und Geräteidentität müssen aktuell
übereinstimmen; ungestempelte Alt-Links sind fail-closed. Geräteersatz,
Recovery oder eine anderweitige Epoch-Erhöhung erfordert eine Neuausstellung.

Listen/Exporte: gemeinsamer Policy-Adapter, Filter vor Pagination und Aggregation; gleiche fachliche Filter für Export, eigene Exportberechtigung, Audit,
begrenzte Rows/Dateigröße, CSV-Formelschutz. Stabile Sortierung und keine privaten Metadaten über Suchvorschläge/Fehler.

UI-Komponenten: vorhandene Portal-Templates, Statuslabels mit Symbol/Klartext, Tabellen und Aktionsleisten wiederverwenden. Bei Publikationsworkflows die Aktion
mit aktuellem Status oben neben dem gespeicherten Stand rendern; fachliche Freigabe- und Berechtigungsprüfung bleibt im jeweiligen Service. Identität ist eine
direkt wirksame Einstellung, keine eigene Publikationsstufe. Rich-Text-Konsumenten übernehmen die gemeinsame Werkzeugleiste und das validierte Schema;
Ausgabe-/Zieladapter und Medienrechte bleiben kanalspezifisch (insbesondere E-Mail #48).

Grundrollen-Vertrag (#34 → #39): `MEMBER` ist eine Vorlagenkennung, keine Berechtigungsentscheidung. #39 besitzt den realen Mitgliedschaftsadapter und die
ausdrücklich konfigurierte automatische Rollenzuweisung mit Herkunft, Audit, Eintritt/Wiedereintritt und Entzug; #44 und weitere Module konsumieren die zentrale
Policy, keine parallele Rechteverwaltung. Nichtprivilegierte interne Nachrichten, eigene Profildaten, `members.read` sowie
`documents.read_own`/`documents.read_shared` erlauben eine Passwort-Sitzung ohne MFA bei explizitem Recht (Owner-Präzisierung 26.12.2026); interne Dokumente
ausschließlich über #44 mit dessen Objekt-/Eigentümer-ACL und den privilegierten MFA-Rechten `documents.manage`/`documents.approve`.

Kontakt #34: `website.contact.deliver()` ist lokaler synchroner Adapter mit festem Testempfänger, kein produktiver Outbox-Ersatz. #45/#47 übernehmen den
zentralen Versandvertrag, produktive Empfängerkonfiguration, Zustell-/Retry-Verhalten, Datenschutz/Retention und Freigabe; kein Auto-Reply aus unbestätigter
Eingabe. Rate-Limit nutzt bestehende DB-Buckets mit eigenem Action-Key.

Kontakt-Konfiguration (Owner-Freigabe 15.12.2026): #45 implementiert unter Webseitenverwaltung → Kontakteinstellungen eine separat berechtigte, MFA-geschützte
und auditierte Konfiguration: ein oder mehrere validierte Empfänger, Aktivierung/Deaktivierung, editierbarer Bestätigungstext; optional konfigurierbare Anliegen
mit Empfängerzuordnung und festem Standardempfänger als Fallback.

Empfänger ausschließlich serverseitig aus freigegebener Konfiguration, keine frei übermittelten Adressen, keine Offenlegung von Empfängerlisten, kein Auto-Reply.

Fehlende/ungültige Konfiguration verweigert Annahme.

#47 bindet das Formular an die persistente Outbox an, bestätigt nur erfolgreich gespeicherte Annahme (nicht Zustellung), behandelt Wiederholungen und Fehler
nach zentralem Vertrag; keine blinden Wiederholungen bei unklarem SMTP-Ausgang.

SMTP-Zugangsdaten bleiben außerhalb der Inhaltsverwaltung.

Keine echten E-Mails vor Freigabe; lokale Mailpit-Tests, Datenschutz/Retention und Missbrauchsschutz bleiben Pflicht.

#37/#40/#75: gemeinsamer Mitglieder-Stammdaten-CSV-Vertrag mit stabiler Mitgliedsidentität, Feldmapping und expliziter Eintrittspräzision; Preview/Apply erneut
gegen aktuelle Daten validieren, idempotent und transaktional, konfliktbehaftete Zuordnungen explizit klären. Geteilte Alt-Kontakte niemals als Kontoidentität;
eigene verifizierte eindeutige E-Mail je Onlinekonto. Keine automatisch ausgelösten Einladungen, Veröffentlichungen, Forderungen oder Rollenzuweisungen durch
Import. Export- und Importrechte getrennt, kein vertraulicher Inhalt in öffentlichen Downloads. #111 baut später auf demselben Vertrag auf.

Interne Linkziele: vorhandene stabile typisierte IDs und serverseitige Resolver/ACL bleiben maßgeblich; Darstellungsmetadaten für Gruppen, Präfixe und lokale
Icons im gemeinsamen CMS-Picker. Sammelbestellungen, Geräteverleih und weitere Fachmodule müssen bei Implementierung eigene typisierte Linkziele mit passendem
Präfix/Icon, serverseitiger Zielauflösung, Zielgruppen-/Objektpolicy, Suchintegration, Copy/Paste-Validierung und Negativtests ergänzen. Keine Dummy-Links oder
frei konfigurierbaren Routen, keine Offenlegung geschützter Zieltitel.

#39 owns Member -> invitation -> verified User binding; reuse #28 token issue/accept/revoke services, extend expiry to thirty days (720 hours from issuance) for
new member invitations; already issued tokens keep their stored expiry. #40 consumes authorized status/last completed login projection and invokes #39's
explicit issue/reissue/reminder actions (single or confirmed bounded selection). #45/#47 own templates/outbox and delivery-state reporting; retries of same
event do not issue a new token, explicit reissue invalidates earlier token and suppresses superseded queued work. No bearer token in audit/logs; protect and
expire necessary queued secret, canonical HTTPS origin only. Import #37 does not trigger invitations. No new dependencies or cycles.

#36: `members.selectors.membership_snapshot(member, day)` liefert unabhängige Typ-/Status-/Ehrenintervalle oder None; `approved_type_version(type, day)` und
`honorary_policy(day)` lösen ausschließlich genehmigte zeitlich wirksame Versionen auf. Keine Autorisierungsentscheidung. #39 baut vertrauenswürdigen
Mitgliedschaftskontext und verifizierte Kontobindung erst über autorisierte transaktionale Dienste auf. #89 besitzt Freigabe-/Korrekturdienste (genehmigte
Historie nicht überschreiben), #37 stabile Identitätsvergabe und Import, #38 Application; kein direkter Admin-Schreibzugriff. #61 integriert
Verbandsgruppenschlüssel. Unbekannte Zeitgrenzen/Flags bleiben unbekannt.

#89: `membership_types.manage` ist nach Auftraggeberpräzisierung 16.12.2026 und Altcode-Entfernung 23.12.2026 das einzige operative MFA-Recht für
Mitgliedschaftstypen; der frühere Altcode `membership_types.approve` wurde vor Go-live mit `accounts.0029_remove_membership_types_approve` aus Katalog,
Rollenverwaltung und Datenbankconstraints entfernt (keine Altbestände in der frischen Pilotdatenbank; synthetische Zuordnungen bereinigt;
`RoleAuditEvent`-Historie unverändert).

Scope `membership_types`, Objekt-ID stabiler Typ-Key, Neuanlage nur global.

Lokale synthetische Guard-/Policy-Adapter wie CMS; kein produktiver Adapter vor #39/Board-Integration.

Deaktivierung betrifft künftige Zuordnungen, nicht rückwirkende Rechte/Abrechnung; #37/#39 prüfen aktive Typen bei neuen Zuordnungen.

Freigabe ausschließlich lokale Testregel; die rein lokale Ehrenmitgliedschaft und die Zuordnung `HONORARY` (aktiv, mit Bienen) / `HONORARY_NO_BEES` (passiv,
ohne Bienen) sind durch Owner-Präzisierung 26.12.2026 geklärt, der Portal-Verleihvorgang bleibt gesperrt; B03-Flags nullable, belegte
Satzungs-/Auftraggeberwerte als Vorschlag im Editor, Unbekannt ohne Vorauswahl.

#61 ersetzt vorgeschlagene Verbandsgruppen durch kontrollierte Referenzen.

#89: neue Regelentwürfe über den Dienst erfordern boolesche Werte für alle fünf Fachflags; alte NULL-Versionen bleiben historisch unverändert und sind ohne
vollständigen neuen Entwurf nicht freigabefähig. UI-Begriffe ohne Testzusatz, Local-only-Guard weiterhin verbindlich. Keine automatische fachliche
Regelübernahme oder Änderung der Board-Gates.

#37 CSV-Vertrag in `members.import_csv.COLUMNS`: Mitgliedsnummer, Nr., Anrede, Vorname, Name, Straße, PLZ, Ort, Telefon, Handy, E-Mail, Mitglied seit, Mitgliedschaftstyp, Status, Gültig ab.

UTF-8 mit optionalem BOM, Semikolon/Komma; Import unterstützt deutsche Aliase, exakte Header-Zuordnung und ignorierte Spalten.

#40 exportiert dieselben stabilen Schlüssel, keine unbekannte historische Präzision erfinden.

Import max. 256 KiB/500 Zeilen/32 Spalten, 10.000 Bestandsmitglieder; kein persistierter CSV-Zwischenspeicher.

Vorschau 15 Minuten, HMAC-Snapshot und signierter akteur-/sitzungsgebundener Token; beim Apply kurzlebigen Base64-Payload aus der no-store-Vorschau erneut
validieren, mit aktuellem Bestand unter RoleControl-/Member-Sperre neu validieren, atomare Übernahme.

#38/#39 müssen dieselbe Schreibsperre für Mitgliedsidentitäten/Historien beachten.

Keine automatischen Einladungen/Accounts, keine Überschreibung historischer Perioden.

#75 tatsächlicher Import erst nach Freigabe und Abgleich, #111 Portabilität/Import fremder stabiler Nummern separat.

#37 Owner-Präzisierung: jeder neue CSV-Datensatz erhält einen Mitgliedschaftstyp und Status. Pro Import auswählbarer aktiver Standardtyp (ORDINARY
vorausgewählt, sofern aktiv), Status Aktiv vorausgewählt und expliziter Gültigkeitsbeginn (heute vorausgewählt); vorhandene CSV-Werte haben Vorrang. Der
Gültigkeitsbeginn ist die bestätigte Zuordnung, kein erfundenes Eintrittsdatum. Defaults gelten nicht rückwirkend für bestehende Mitglieder und werden im
Vorschau-HMAC gebunden. Keine Konto-/Rechtezuweisung im Import; #39 weist bei geeigneter Kontobindung die ausdrücklich konfigurierte Grundrolle Mitglied zu.

#37 UI-Präzisierung: Schritt 1 Upload und Zuordnung, Schritt 2 separate Bestätigungsansicht. Die begrenzten CSV-Bytes werden nur als Base64 in der
autorisierten, nicht cachebaren Bestätigungsseite mitgeführt; keine Server-Zwischenablage. Apply validiert maximal 256 KiB dekodiert, signierten
sitzungsgebundenen Vorschau-HMAC und Bestand erneut; POST-Grenze 448 KiB für Transport. Sensible POST-Felder in Fehlerberichten maskieren. Kein globales
Bestätigungs-Kontrollkästchen: bewusster Import-POST ist Bestätigung, Einzeländerungen weiterhin explizit auswählen.

#45 `notifications.mail.message_for(kind, recipients, context, reply_to=...)` erzeugt fest definierte HTML/Text-Nachrichten (Kontakt, Antrag, Einladung,
Anmeldeerinnerung); `deliver` ausschließlich synchron lokal/isoliert, #47 besitzt persistenten Versand und Retry. Kanonischer Origin aus Konfiguration, keine
Request-Hosts, HTTPS außer isoliertem localhost. Persönliche Nachricht genau ein Empfänger, mehrere Kontaktziele via BCC. Kontaktkonfiguration DB-basiert,
erster Save ersetzt bisherigen lokalen .env-Fallback, keine automatische Antwort. Bestehender Passwortreset bleibt unverändert bis Integration; #38/#39 liefern
tatsächliche Token-/Statusdienste. Kein Live-SMTP.

#47: `notifications.outbox.enqueue_contact(data)` erstellt atomar einen verschlüsselten Mailauftrag mit HMAC des Formularereignisses und Inhalts; wiederholte
identische Submission erzeugt keinen zweiten Auftrag, anderer Inhalt mit gleichem Ereignis abgelehnt.

Kontaktbestätigung bedeutet persistente Annahme.

`run_batch()` max. 5 Aufträge, weiches Zeitbudget 20s, Lease 120s, PostgreSQL SKIP LOCKED; nur Fehler vor dem Sendeaufruf erhalten Backoff 60/300/1800s, max. 4
Versuche plus eine explizite Wiederholungsrunde für sicher fehlgeschlagene Verbindung.

Unklarer Ausgang oder verwaiste Lease nie automatisch/manuell erneut senden.

Konfiguration vor Versand erneut prüfen, geänderte Ziele nicht still umleiten. 24h Payload-Frist, terminale Inhalte löschen (sicher wiederholbare Dead-letter
bis Ablauf), technische Metadaten lokal 30 Tage.

Max. 500 gespeicherte Payloads, 32 KiB unverschlüsselt, keine Klartextinhalte oder Tokens in Status/Audit.

Verschlüsselung mit eigener abgeleiteter Fernet-Domäne und SECRET_KEY_FALLBACKS.

Neue Jobarten erst mit fachlichem Guard in #38/#39; kein Token-/Inbox-Adapter ohne Integrationsvertrag.

SMTP-Akzeptanz ist keine Zustellung, partielle Empfängerannahme kann durch Django SMTP nicht vollständig aufgeschlüsselt werden.

Ein bereits begonnener Versand kann nicht zurückgerufen werden.

#47 Scheduler: Compose-Dienst worker mit App-Image, keine neuen Abhängigkeiten; 55s Child-Timeout plus 5s Kill-Frist, 60s Pause, SIGTERM/70s Grace, leere
Durchläufe still. Produktion ohne freigegebenen Transport bleibt inaktiv. Lokaler Restore sperrt alte pending/sending/dead-connect-Jobs als
uncertain/restore_review und entfernt verschlüsselte Payloads; keine automatische Wiederholung.

#47/#49 Versandsperre: Alle Erzeuger verwenden `notifications.outbox.lock_enqueue()` innerhalb derselben Transaktion vor Kapazitätsprüfung und Einreihung. Bei
Sperre bleibt auch die letzte Übergabe an den Mailtransport blockiert, einschließlich Passwort-Reset und direkter Testeinladung. Der Restore erfordert eine neue
lokale Bestätigung nach Abgleich. Bei aktiver Sperre laufen keine Aktionen des gemeinsamen Workers. Nachweise, Grenzen und Upgrade siehe
[ADR-0021](adr/0021-calendar-history-and-mail-fence.md) und [LOCAL_DEVELOPMENT](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade).

#38: `members.applications.submit` legt Antrag und verschlüsselt gespeicherten `notifications.outbox.enqueue_application`-Auftrag atomar an. Einmal-Token nach
bestehendem Einladungs-Digest-Vertrag (256 Bit, SHA-256, 24h); GET überträgt nur Digest in Session, CSRF-POST verifiziert atomar, Token-Digest wird entfernt.
Versand prüft Antrag, Empfänger, Token und Ablauf vor SMTP und nochmals nach Connect. #39 bleibt einziger Aufnahme-/Kontobindungsdienst. Keine automatischen
Einladungen oder Rollen. Alle Anträge mit Name/E-Mail und Bestätigungs-/Versandstatus nur globales Recht/MFA; weitere Kontaktdaten erst nach Bestätigung. Eine
aktive/unbearbeitete Anfrage pro normalisierter E-Mail, identische öffentliche Rückmeldung; erneuter Antrag erst nach Ablauf bzw. späterem
Entscheidungsworkflow. Kein Abgleich/Kontobindung über E-Mail. Lokale Fristen: unbestätigte Anträge sieben Tage nach Ablauf bereinigen; bestätigte bleiben bis
fachlicher Retention-Freigabe. Produktion gesperrt.

#38 Owner-Korrektur: Antragsteller wählen keinen Mitgliedschaftstyp. Vorstand bestimmt Typ bei Aufnahme #39; historisches requested_type-Feld bleibt
nullable/read-only und wird nie ausgewertet. Globale MFA-geschützte Übersicht zeigt auch unbestätigte Anträge, Name/E-Mail, Bestätigung und redigierten
Versandstatus aus Outbox-Ereignis-HMAC; weitere Kontaktdaten erst bestätigt. Öffentliche Vereinsfunktionen über gemeinsame ACTION_TARGETS-Registry (Label,
Route, Availability-Guard), redaktionell als Funktion verlinkbar; deaktivierte Ziele nicht rendern/anbieten.

#39: separate Rechte members.accounts.read und members.invitations.send (MFA/Objektscope), Versand nur zusammen mit Kontostatus- und
Mitglieder-Lese-/Verwaltungsrecht. Normale Aufnahme nur aktive Typen mit Satzungszuordnung ordentlich/fördernd; Beschlussdatum und -referenz Pflicht, keine
implizite Ehrenverleihung. Vollständiger IAM-/Lifecycle-Adapter weiterhin offene Abnahme.

#39: gemeinsamer members.selectors.active_member/bound_account_allows für aktuelle reale Bindungen, von Einladung, Mitgliederverwaltung und zentralen
HTTP-Policy-/Scope-Einstiegen verwendet. Kein Produktionsadapter für ungebundene Konten; bestehende Local-only-Guards bleiben Pflicht.

#39 Lifecycle-Änderung benötigt members.manage plus members.lifecycle.manage am Objekt; aktive Verwaltungsautorität ist separat vor impliziter Entfernung
geschützt. Fällige Beendigung verarbeitet der bestehende lokale Scheduler in begrenzten Transaktionen; Gate für Produktion unverändert.

### Aktueller Stand Satzungs-/Driftabgleich (#39)
Die lokale Implementierung umfasst Beendigungs-/Wiederaufnahmeereignisse, fälligen Rechte-/Token-/Sitzungswiderruf, Recovery-Schutz, Personenart und
erforderliche Vertretungsnachweise. Reguläre Aufnahme und Typwechsel verwenden die explizite stabile Satzungszuordnung eines konfigurierbaren Typs
(ordentlich/fördernd), nicht dessen Namen oder Seed-Key. Die Ehrenmitgliedschaft ist rein lokal (kein IVR-/DIB-Ehrenstatus) und über HONORARY/HONORARY_NO_BEES
abgebildet; das Rechte-Ruhen bei Beitragsrückstand ist seit 26.12.2026 als eigenes manuelles Ruhen-Flag umgesetzt. Freigabe des Ehrenverleihvorgangs,
Berufungsrechtswirkung, Vertretungswechsel, vollständige produktive IAM-/Profiladapter und die Laufzeit-/Browserabnahme bleiben offen. Frühere Statusabschnitte
dokumentieren Zwischenstände; die neuen Migrationen und Regressionstests sind noch nicht ausgeführt. Keine Produktivfreigabe.

#39 Erneute Antragsbestätigung: explizite CSRF-POST-Aktion mit globalem Antragslese- und Mitgliederverwaltungsrecht/MFA. Atomar neuen Einmal-Token und 24h-Frist
für denselben unbestätigten Antrag setzen, alten Token entwerten und neuen Outbox-Auftrag speichern. Keine parallelen wartenden/laufenden Aufträge, keine
Wiederbelebung bei einem anderen gültigen Antrag derselben Adresse; bestehendes Pending-Limit, begrenzte manuelle Versandversuche. Vorherigen Versandstatus als
terminale Outbox-Metadaten nach bestehender Retention erhalten, alte Payload löschen; Übersicht zeigt neuesten Auftrag. Keine automatische Wiederholung eines
unklaren SMTP-Ergebnisses, keine Kontoeinladung oder Produktionsfreigabe.

#39 Intake v3: neue Onlineanträge verlangen Anschrift, E-Mail-Verifikation, Haltungsabsicht, bei bestehender Haltung positive Völkerzahl und getrennte
Satzungsanerkennung/Datenschutzkenntnisnahme; optionales Geburtsdatum nur natürliche Personen. Daten bei Aufnahme übernehmen, ursprüngliche Antragsangaben
erhalten, keine Typautomatik oder Jahresmeldung. Manuelle Aufnahme über autorisierten transaktionalen Dienst mit Papier-/Beschlussnachweis und optionaler
E-Mail; kein Versand, kein Konto. Formwirksamkeit und produktive Satzungs-/Datenschutzfassung bleiben offen.

#39 E-Mail-Wechsel: members.email_changes.begin/finish sind atomare eigene Konto-Services mit RoleControl und erneuter Auth-/Mitgliedsprüfung.
notifications.outbox.enqueue_email_change speichert verschlüsselten Verifikationsauftrag bzw. Altadresshinweis, Versand prüft aktuellen Nachweis und Empfänger
erneut. Kein neuer Nutzer, kein neuer Grant, keine Adressmutation im Import/Admin-Stammdaten-POST. Ablauf 24h, fünf Anfragen/24h plus bestehende Rate-Limits,
ausschließlich synthetische Zustellung.

Modulübergreifender Audit-Vertrag: jeder autorisierte schreibende Fachdienst protokolliert tatsächliche Änderungen atomar mit Akteur/Automatik, Ziel-ID, Zeit,
verständlicher Aktion und explizitem Feld-Delta. Referenz auf fachliche Revision statt redundanter großer Inhalte; vor der Anzeige eigene Objekt-/Feldrechte
prüfen. Technisches Logging, Rohdateien, Tokens, MFA-Secrets und vollständige Zahlungs-Payloads strikt getrennt. Altbestand nur mit vorhandener Evidenz
darstellen.

## Modulübergreifender Performance- und Qualitätsvertrag

Alle Module verwenden zentrale Policy, Selektoren und explizite gebündelte Leseprojektionen gemäß PERFORMANCE_GUIDELINES.md und CODE_QUALITY.md. Neue
Listen/Navigation/Dashboard-Adapter müssen begrenzte Datenmengen, deterministische Query-Budgets und Wachstumstests nachweisen; keine ORM-/Policy-Aufrufe pro
Tabellenzeile, kein generischer Auth-Cache. Direkte geschützte Objektzugriffe, Writes, MFA/Step-up und Widerruf bleiben frisch und unabhängig. Bestehende
UI-/Audit-/Fachdienste wiederverwenden; transaktionale Writes und Feld-/Historienrechte unverändert. Kein neuer Dienst ohne freigegebenen ADR. Lokale Vorprüfung
und kostenlose Standard-Runner-CI gemäß LOCAL_DEVELOPMENT/RELEASE_GATES; Push/PR/Merge/Deployment und kostenpflichtige Dienste bleiben freigabepflichtig.

#40 CSV-Export (erster Implementierungsschritt): globale Collection-Berechtigung `members.export` plus autorisierte Objektmenge aus `members.read` /
`members.manage`; keine Konto-/Einladungs-/Login-Spalten. Gemeinsame Suche vor Pagination und Export, deterministische Sortierung; explizite Spalten-Allowlist,
500 Zeilen und 256 KiB, kein Abschneiden. CSV-Maschinenheader aus COLUMNS, UTF-8-BOM/Semikolon, abschließende Spalte `imkerverein_csv_v1` mit Wert 1; reversible
Apostroph-Escapes für Formelpräfixe und ursprüngliche Apostrophe. Nur markierte Dateien werden vor normaler #37-Validierung dekodiert; kein Umgehen von
Formel-/Identitäts-/Historienprüfungen. Direkter Maschinen-Roundtrip, keine Garantie nach Bearbeitung in Tabellenkalkulation. Typ/Status am gewählten Stichtag,
übrige Stammdaten aktuell. Exportlauf mit minimiertem Audit ohne Datei, Suchtext oder personenbezogene Feldwerte. XLSX/PDF und weitere #40-Kriterien folgen im
selben Branch.

#40 weitere Exportformate und Filter: gemeinsamer begrenzter Datenprojektor (CSV-Schlüssel bzw. menschenlesbare XLSX-/Druck-Spalten). XLSX ausschließlich
Inline-Text, statisches OOXML-Paket ohne Makros, Formeln oder externe Beziehungen, kein neuer Parser. Serverseitiger PDF-Dateidownload mit Stichtag und
Filterangaben (nachfolgender PDF-Korrekturstand ist maßgeblich). Typ-/Statusfilter nutzen dieselben effektiven Perioden vor Pagination und Export, keine
Kontometadaten im Export. Keine Dateipersistenz. Auditformat CSV/XLSX/Druckansicht; menschliche Abnahme in Excel/LibreOffice und Browser-Druck noch offen.

#40 PDF-Format ersetzt den Browser-Druckexport: ReportLab ab 5.1.3, serverseitiger statischer Text-Canvas mit vertrauenswürdigem lokalem DejaVu-Font, keine
interpretierte Benutzer-Auszeichnung und keine externen Ressourcen. Gleiches autorisiertes QuerySet, Spaltenprojektion, Stichtag und Audit (Format pdf); PDF als
no-store Attachment, ohne temporäre Datei. A4/A3 je Mindestspaltenbreite, vollständiger Umbruch, Seitenkopf/-fuß, 500 Zeilen/100 Seiten/4 MiB, Fehler statt
Abschneiden; vorhandene Druck-Auditdaten bleiben lesbar.

#40 Konto-/Einladungsfilter sind ausschließlich aktuelle geschützte Listenfilter, zusätzlich zu den allgemeinen Stammdatenfiltern. Filter/Counts/Pagination
dürfen nur Kontofakten innerhalb des separaten Objekt-Scopes members.accounts.read berücksichtigen; ohne diesen Scope wird ein direkter Filterzugriff
verweigert. Export bleibt von Konto-/Einladungsdaten und Kontofiltern getrennt (expliziter UI-Hinweis). Neueste Einladung in deterministischer Reihenfolge wie
bestehender Listenprojektor; keine Änderung der Versand- oder Account-Schreibpfade.

#40 Exportvorlagen sind feste projektspezifische Spaltenlisten (Altlistenlayout, Kontaktliste, Mitgliedschaftsübersicht) neben freier Auswahl; serverseitig auf
dieselbe Spalten-Allowlist aufgelöst. Keine zusätzliche Speicherung, keine Berechtigungsänderung. Freie Standardauswahl enthält stabile Mitgliedsnummer für den
CSV-Roundtrip; Altlistenlayout enthält die frühere Referenz. Audit protokolliert tatsächlich exportierte Spalten.

#40 Einladungsversandstatus: optionale OneToOne-Referenz MemberInvitation.mail_event auf OutboxMessage, atomar beim Erzeugen der Einladung gesetzt. SET_NULL
beim normalen Outbox-Retention-Löschen; fehlender Status bleibt unbekannt. Migration 0020 ordnet eindeutige vorhandene HMAC-Treffer begrenzt zu. Aktueller
Status der jüngsten Einladung, kein Zustellnachweis, kein Zugriff auf Mailpayloads durch Liste/Filter, kein Export. SQL-Subquery und bestehender Objekt-Scope
vor Count/Pagination. Erinnerungsversand getrennt.

Auftraggeberentscheidung 16.12.2026: Die bestehende Rollenverwaltung ist die einzige operative Verwaltung zusätzlicher Portalrollen und Vereinsfunktionen
(Role.office_hint). Mitgliedschaft bleibt auch ohne E-Mail/Onlinekonto vollständig abbildbar; ohne Onlinekonto keine zusätzliche technische Rolle oder
Einzelrechte. Für zusätzliche Portalrollen ist zunächst ein aktiviertes, geeignetes Onlinekonto mit eindeutiger verifizierter E-Mail erforderlich; bestehende
Autorisierungs-, MFA-, Delegations- und Objektprüfungen bleiben maßgeblich. Keine fiktiven Konten. Mitgliedschaftstyp und satzungsmäßige Rechte bleiben davon
unberührt. Rollenname/Funktionshinweis ist weder ein Wahlbeschluss noch eine automatische Rechtevergabe. Keine separate Amtsverwaltung im MVP; tatsächliche
satzungsmäßige Amts-/Wahlhistorie ggf. anhand bestätigter Anforderungen später integrieren, nicht aus technischen Grants rekonstruieren.

#42 erster Block: eigener Profiladapter löst Member ausschließlich über aktuellen authentifizierten Account auf, verlangt aktive Mitgliedschaft und
profile.read_own, Schreibpfad zusätzlich profile.edit_own; vorhandener Local-Guard, Policy und MFA unverändert. Allowlist Straße/PLZ/Ort/Telefon/Mobil,
revisionsgeschützt und transaktional, MemberChange mit Vorher/Nachher und source=self_service. Keine Selbständerung stabiler Daten, Konto-E-Mail oder Rollen.
Gesicherter E-Mail-Wechsel bleibt separat. Genehmigungsworkflow für stabile Stammdaten folgt als eigener Teil von #42.

#42 geschützte Felder: ProfileChangeRequest speichert einzelne erlaubte Änderung mit Vorher-/Wunschwert, Begründung, Antragsteller, Entscheidung/Akteur/Zeit.
Teilunique verhindert parallele offene Wünsche je Mitglied/Feld. Bestehende Mitgliederverwaltung prüft Objekt-Scope, keine eigene Rolle, Selbstgenehmigung nur
mit passendem members.manage-Scope, keine Änderung bei veraltetem Wert oder ungültiger Bindung. Ablehnung verändert keine Stammdaten; Audit im selben Commit.
Nur natürliche/ungeklärte Personen; Organisation/Vertretungswechsel separat. Keine Benachrichtigung oder automatische Genehmigung.

#42 Portal-Aufgabenadapter: website.portal.register_task mit code-owned Navigationsschlüssel, Titel, Zielroute und autorisiertem Count-Provider. Ein
serverseitiger GET/HEAD-Request teilt die Projektion zwischen Dashboard, Navigation, Gruppen und lokalen Aktionen; keine Session-/Cross-Request-Caches, kein
Polling, keine Autorisierung von Schreiboperationen aus der Projektion. Aktuell bestätigte unentschiedene Mitgliedsanträge nur bei globalem members.manage plus
members.applications und bestehenden Guards; offene Profiländerungswünsche nur mit members.manage im Objekt-Scope, einschließlich eigener Anträge.
Erledigte/noch nicht entscheidbare Fälle nicht zählen. Zukünftige Aufgaben (z. B. Geräte, Finanzen, Freigaben) über denselben Adapter nach expliziter Prüfung
des Handlungsbedarfs, keine globale ungefilterte Zahl.

#42 ProfileChangeRequest: requester darf ausschließlich eigenen offenen Antrag bei aktueller eigener Profil-Lese-/Schreibfreigabe transaktional in withdrawn
überführen. decided_by=requester, decided_at und fester Rücknahmegrund, MemberChange-Audit, keine Stammdatenänderung. Genehmigung/Ablehnung und Rücknahme
schließen sich unter bestehendem Kontroll-Lock gegenseitig aus. Dashboard-Feedback nur autorisierte eigene Entscheidungen der letzten 30 Tage, maximal fünf,
ohne Aufgabenstatus; keine neue Notification-Infrastruktur.

#43 erster Block: ColonyReportingYear ist ausdrücklich konfigurierte Jahreskampagne mit Stichtag und inklusivem Meldefenster. ColonyCount eindeutig je
Mitglied/Jahr, ColonyCountRevision mit aufsteigender Nummer, Anzahl >=0, Stichtagssnapshot, Autor, Meldedatum und Grund. Aktueller Zeiger und Audit atomar unter
RoleControl/Member/Jahres-Lock; niemals vorhandene Revision überschreiben. Fehlende Meldung bleibt NULL, Aufnahmeangabe bleibt separat. Pflichtindikator nur aus
wirksamer freigegebener Typversion; keine öffentliche Datenfreigabe. Eigene Aufgaben via bestehende Registry während Frist. Vorstandsvorjahresvergleich,
Stichtagsexport und Folgeaufgaben außerhalb dieses ersten Blocks.

#43 Meldepflichtprojektion unterscheidet freigegebenes Ja, Nein und unbekannt; nur Ja erzeugt rote Aufgabe, offene freiwillig mögliche Meldung bei unbekannter
Pflicht ist eine Information. Gemeinsame Anfrageprojektion für Aufgaben/Dashboard; Leserecht steuert eigenes Menü, Schreibrecht zusätzlich Meldung. Keine
Änderung der Autorisierung oder automatische Typfreigabe.

#43 Meldepflicht-Grundregel je Mitgliedschaftstyp als konfigurierbarer nullable Wert (Migration 0025 seedet ausschließlich bekannte Standardtypen); effektive
freigegebene Typversion hat Vorrang. Fristablauf sperrt Eigenmeldung nicht mehr, Pflichtaufgabe bleibt bis zur Meldung sichtbar. Konfiguration Mail bei Anlage /
Vorlauf 0–30 Tage am Meldejahr; keine automatische produktive Transportfreigabe.

#43 Erinnerungen: dauerhafte eindeutige Ereignisse Mitglied/Jahr/Phase, verschlüsselte Outbox, bestehender Worker, erneute Prüfung von Pflicht/fehlender
Meldung/aktueller eindeutig verifizierter Adresse unmittelbar vor Versand. Keine automatischen E-Mails an Offline-Mitglieder ohne verifizierte Adresse oder
passive Mitglieder ohne Meldepflicht. Keine Nachhol-Mail nach Frist, keine Mehrfachmail am gleichen Tag. Zustellstatus ist bestehender SMTP-Annahmezustand,
keine garantierte Zustellung.

#61: payments.ledger (issue_receivable, adjust_receivable, record_manual_payment, allocate, release, record_refund), payments.balances (abgeleitete Salden),
payments.captures (expect, record_verified_capture).

Aufrufer autorisiert frisch und objektbezogen vor Zugriff; keine HTTP-Endpunkte, kein eigener Rollen-/Provideradapter, keine automatischen Auszahlungen.

Alle Buchungen hängen an unveränderlichen Quellschlüsseln, Grund und Akteur/Zeit; Mitgliedssperre serialisiert Änderungen, DB-Unique schützt auch mitgliedsübergreifende Quellkonflikte.

Bei nachgewiesener Erstattung/Rückbuchung können die betroffenen Zuordnungen ausdrücklich in derselben atomaren Buchung angegeben werden; der Dienst verknüpft Rücknahme und Rückbuchung.

Ohne Zuordnungsplan nur freies Guthaben.

Ein separater Zuordnungswechsel bleibt möglich.

Capture-Erwartung nur aus autoritativem Fachprozess; keine Browserdaten oder unbestätigten Providerdaten.

Abweichende Captures erzeugen Prüfdatensatz ohne Rohpayload.

Providerverifikation, Inbox und Prüfoberfläche folgen ihren Issues.

Offene Quarantäne ist bis dahin keine Portalaufgabe, da noch keine produktive Erfassung/Bedienung existiert.

#92: fees.catalog stellt lokal geschützte Entwurfsdienste bereit (globales fees.manage mit MFA; #93 differenziert die Rechte). Katalogdaten werden pro
Tarifposition gesnapshottet; Bearbeitung einer genehmigten Version ist gesperrt. Gebührenberechnung ist eine reine Vorschau ohne Ledger-Aufruf; fees.validation
liefert Freigabeblocker, #93 muss diese im gesperrten Freigabepfad erneut prüfen. Keine HTTP-Route, kein Aufgabe-Adapter bis #93. Verbandsgruppe ist unabhängig
und wird nicht automatisch aus dem Ortstyp abgeleitet. Optionale Varianten werden über einen exklusiven Optionsgruppenschlüssel ausgewählt;
Auswahlpersistenz/Mitgliedszuordnung folgen #94. Keine automatische Zuweisung.

#93: Verwaltung unter /verwaltung/beitraege/ mit globalen Katalog-/Freigaberechten, separaten HTTP-Endpunkten, Formularvalidierung, CSRF, erneuter
transaktionaler Freigabeprüfung und begrenzten Listen/Audit. Die gebündelte Navigation berücksichtigt nur globale Grants. Reine Vorschau verwendet Tarifversion,
gewählte Gruppen, Völkerzahl, optionale Tarife und eine bestätigte Typregel bzw. ausdrücklich bezeichnete Simulationsannahme. Keine Forderungen oder
Zuordnungen; #94 bleibt zuständig. Browser-, Sicherheits- und lokale Performanceabnahme ausstehend.

#93 Auftraggeberkorrektur: Neue/ungeprüfte Tarife verwenden ausschließlich matrix_mode=True und type-scoped Rate-Zeilen. Verbandsgruppen und frühere
Gruppentarife bleiben historische Referenz; keine Administration oder operative Zuordnung für neue Abrechnungen. Freigabe und Vorschau filtern typbasierte
Positionen, #94 folgt derselben Semantik. Legacy-Freigaben werden nicht umgedeutet.

#93: sechs Standardbeitragsarten laut Vorsitzendenmitteilung; #94 verwendet die genehmigte Typmatrix mit exakten Cent. Passive Meldepflicht bleibt aus; fehlende
Völkerzahl nicht automatisch null. Keine zusätzlichen Standardbeiträge, keine automatische Freigabe.

#89 (16.12.2026, Datumswahl ergänzt 2026-12-22): `members.type_admin.save_rules` ist der einzige neue Regel-Schreibpfad; atomare direkte Speicherung mit
`membership_types.manage`, gültigem Scope, MFA, Local-only-Guard, vollständigen Flags, gültigem Datum (auch rückwirkend in freien historischen Zeiträumen ohne
Überschneidung bestehender freigegebener Regeln) und Audit-Revision. `cancel_scheduled` verwendet dasselbe Verwaltungsrecht plus Grund/Bestätigung. Historische
Entwürfe bleiben nicht wirksam; die bisherige Freigabeaufgabenquelle und die Vorschau-/Entwurf-/Freigabe-POST-Aktionen entfallen. Kein automatischer
Grant-Transfer und kein Wegfall der fachlichen oder produktiven Freigabegates.

#95-base: Die berechtigte Versandklärung (Liste und Detail für Abrechnungen und Entscheidungen) erläutert bekannte aktuelle Gründe bei noch nicht eingeplanten
E-Mails: keine Kontaktadresse, durch den synthetischen Testbetrieb unzulässige Adresse und fehlendes Onlinekonto; mehrere Gründe werden gemeinsam angezeigt.
Sonst bleibt der bisherige Status bestehen. Keine zusätzlichen Datenbankabfragen je Zeile, keine Änderung der Versandberechtigung, Zustellhistorie, Aufgaben
oder Mailaufträge. Die Anzeige ersetzt keine Versandprüfung und wird nicht als historischer Nachweis gespeichert.

#89: Archivierung nutzt die gemeinsame RoleControl-/Typ-Sperre wie Mitgliedszuordnungen und Tarifadministration. Der Listenprojektor prüft die drei
Referenzarten mit gebündelten Exists-Annotationen; die Mutation prüft unabhängig frisch. Archivierte Typen sind nicht für neue Zuordnungen oder Tarife zulässig.
Keine zusätzliche Freigabeaufgabe; bestehender Tarifbestand bleibt unverändert.

#87 Geräteausleihvertrag: `equipment` ergänzt die vorhandenen Permission-Codes `equipment.loan.issue`/`equipment.loan.return` (keine neuen Codes) global oder
typ-/asset-gescoped; jede Aktion verlangt zusätzlich den Mitglieds-Scope `members.read`/`members.manage`, bevor Borrower-Daten erscheinen oder verändert werden.

`loan.issue` steuert Ausgabe und Verlängerungsantrag/-entscheidung, `loan.return` die vollständige Rückgabe; manuelle Leihmitteilungen dürfen mit einem der
beiden Leih-Scopes plus Mitglieds-Scope dokumentiert werden.

Ausgabe verlangt Pflicht-`due_at`, frische Eligibility, verfügbares Gerät und wirksame Höchstdauer; eine bestätigte Reservierung ist optional und muss zur
Ausleihe passen (`starts_at < due_at <= ends_at`), offene ReservationExtensions werden überholt, die Reservierung gilt danach als verbraucht und
Storno/Verlängerung sind für Reservierungen mit beliebigem verknüpften Loan gesperrt; ein bestätigter Reservierungskonflikt verlangt ausdrückliche Bestätigung
und wird begrenzt (5 Einträge plus Gesamtzahl/truncated) auditiert, ohne die Reservierung zu verändern; bestätigte Reservierungen bleiben untereinander durch
GiST überschneidungsfrei.

Eine aktive/überfällige Ausleihe sperrt neue Ausgaben bis zur tatsächlichen Rückgabe, Reservierungen bleiben bestehen.

Verlängerungen sind für aktive Ausleihen vor/nach Fälligkeit möglich, höchstens eine offene Anfrage, Gesamtdauer ab `issued_at` bzw. Reservierungsbeginn,
Genehmigung fail-closed bei Überschneidung oder nicht verfügbarem Gerät, Ablehnung mit Grund möglich; Rückgabe dokumentiert Soll/Ist,
Zustand/Zubehör/Notiz/optionalen Standort, aktualisiert nur den Gerätezustand (keine Wartung/Ausmusterung) und überholt offene
Verlängerungen/Überfälligkeitsaufgaben.

Keine Teilrückgabe, keine Zubehörpositionen, kein Schadens-/Entschädigungsworkflow.

`LoanEvent` ist unveränderliche Leihhistorie; `EquipmentAudit`/`EquipmentNotice` sind um Leihbezüge erweitert.

Neue Mail-Kinds `loan_issued`, `loan_returned`, `loan_extension_approved`, `loan_extension_rejected`, `loan_overdue` nutzen gemeinsame Templates,
Outbox-Fence/Retry/Restore, `delivery_allowed`, `_cancel_unavailable` (`loan_unavailable`) und `retain_terminal_history`; ohne sicheren Kanal oder bei QueueFull
entsteht genau eine manuelle Aufgabe.

Der Worker `mail_outbox --scheduled` ruft den bounded Überfälligkeitsscheduler auf (Restore-Fence, Fehlerisolation wie bestehende Scheduler); pro Ausleihe genau
eine Erinnerung, keine tägliche Wiederholung/Duplikate.

Portal-Tasks zählen berechtigt/gescopet überfällige Ausleihen (`?status=overdue`), offene Leihverlängerungen (`?verlaengerungen=1`) und offene Leihmitteilungen
(`?art=leihe`); bestehende #78-Tasks bleiben.

**Umsetzungsstand 26.12.2026:** B06 ist umgesetzt: Eingeloggte aktive gebundene Mitglieder sehen in Gerätekatalog und -detail bestätigte Reservierungen sowie
den aktuellen/letzten Ausleiher mit Anschrift, Wohnort und Kontaktdaten; die Weiterverleihung (Web oder telefonische Erfassung, Bestätigung Zielmitglied,
Entlastung Gerätewart, Frist unverändert, Erinnerungen an neuen Ausleiher) ist umgesetzt.

Verwaltungslisten/-details und Mitteilungen bleiben auf Geräte- und Mitglieds-Scope begrenzt.

Alle Writes unter `RoleControl`/Objekt-Lock mit frischer Scope-/MFA-/Status-/Revisionsprüfung und DB-Constraints (eine aktive Ausleihe pro Gerät, eine offene
Verlängerung, eindeutige Reservierungsbindung, einmalige Überfälligkeitserinnerung).

Migration additiv mit Reverse-Guard bei Leihdaten.

#78 Gerätevertrag: `equipment` besitzt Inventar (EquipmentType/EquipmentAsset) und Reservierungen (Reservation/ReservationExtension) plus append-only EquipmentAudit und EquipmentNotice.

Scope-Service und Schreibsperren wie PERMISSION_MODEL/#78.

Mitgliederverfügbarkeit liefert Gerätestatus, belegte Zeiträume und Geräteangaben; gemäß B06-Umsetzungsstand 26.12.2026 zusätzlich bestätigte Reservierungen und
aktuellen/letzten Ausleiher mit den freigegebenen Kontaktdaten, aber weiterhin keinen freien Standort oder Zustand.

Mitglieder sehen Bestandsänderungen im geschützten Portal; Offline-Mitteilungen werden manuell mit Nachweis erfasst, ohne Massenmail.

Benachrichtigungen nutzen die gemeinsame Outbox mit fünf neuen Mail-Kinds und `retain_terminal_history`; Entscheidungs-Audit, Revision, Verlängerung und Event
sind gebunden, Zustellprüfung und Transport laufen unter gemeinsamer `RoleControl`-Sperre mit Restore-Fence; ohne sicheren Kanal oder bei
handlungsbedürftigem/abgelaufenem Job entsteht genau eine manuelle Gerätewart-Aufgabe, versandte nach Purge bleibt nicht manuell abschließbar.

Portal-Tasks registrieren offene Anfragen/Verlängerungen/Mitteilungen/Bestandsänderungen; vorhandene Geräte-Grants werden in der gemeinsamen
Navigationsprojektion erkannt, nur dann wird die autoritative Scope-Projektion einmal je synchroner Anzeigeoperation gebündelt aufgelöst, ohne Geräte-Grant
entstehen keine Zusatzabfragen.

Navigations-, Mitgliedschafts- und Aufgabenprojektionen werden nicht requestweit gecacht; außerhalb eines aktiven synchronen Render-Scopes werten wiederholte
Prüfungen im selben GET/HEAD-Request Widerruf, MFA-Verlust und Mitgliedschaftsende frisch aus.

Innerhalb genau einer synchronen Dashboard-/Navigationsauswertung dürfen Render-Helfer denselben lesenden Snapshot teilen; er begründet keine
Schreib-/Objektrechte und wird nicht über Requests oder async Task-Grenzen geteilt (aktuell keine async Views).

Direkte Zugriffe prüfen frisch, Aufgabenlinks führen direkt auf die gefilterte Arbeitsliste, keine Autorisierung aus Zählern.

Das CMS-Erweiterungsziel `equipment:catalog` ist typisiert, nur für intern/Vorstand und aktive gebundene Mitglieder auflösbar, ohne Zielberechtigung zu erweitern.

`equipment.loan.issue`/`equipment.loan.return` bleiben für #87 reserviert; die eigentliche Ausgabe/Rückgabe ist nicht Teil von #78.

#46 Benachrichtigungen: `notifications.preferences` trennt Pflicht- von optionalen Kategorien.

Pflichtkategorien (Konto/Sicherheit, Zahlung/Beiträge, Leihpflichten/Gerätevertrag, gesetzliche/Vereinspflichten, transaktionale
Terminbestätigungen/-absagen/-änderungen/-entfernungen/-Nachrückungen sowie Rundschreiben nach #48) sind nie abbestellbar.

Optionale Kategorien sind `Termine` und `News` (standardmäßig aktiv; im Konto abbestellbar), werden nur unter `/konto/benachrichtigungen/` nach Login mit
CSRF/Revision/Audit verwaltet und nie über einen öffentlichen Abmeldelink.

Die frühere Kategorie `Rundschreiben` ist mit #48 entfernt (`notifications.0006`); bestehende Präferenzzeilen/-ereignisse bleiben erhalten.

Optionale Zustellung erfordert aktives gebundenes Mitglied, eine nicht abbestellte Kategorie (Standard aktiv) und eine aktuell verifizierte eindeutige
Konto-Adresse; ungeeignete/geteilte/unklare Adressen werden nie optional angeschrieben.

`event_reminder` nutzt die Kategorie `Termine` beim Planen und erneut beim Versand; künftige Terminankündigungen sowie News-Versand (#33) müssen dieselbe zentrale Gate-Funktion verwenden.

Pflichtmitteilungen bleiben unabhängig von Präferenzen.

#125 Suche und In-App-Benachrichtigungen (Owner-Freigabe 2026-12-20): Keine neuen Permission-Codes, kein externer Suchdienst, keine neue Suchmaschine und keine Suchindizes.

GET-only-Suche unter `/konto/suche/` (`accounts:search`) mit Login/Session/MFA wie Portal, `never_cache`/`no-store`, kein CSRF für GET, `q` 2–120 Zeichen,
HTML-Gesamtlimit 40/Modul 6 und JSON-Autocomplete 12/3, `truncated`-Kennzeichnung.

MFA-Rückkehrziel speichert nur den Pfad ohne Query; Suchtext wird nicht geloggt, auditiert, gespeichert oder gecacht (Django-Protokollredaktion für
`/konto/suche/?…` und `/konto/suche?…`; Caddy-Test-/Produktionskonfiguration redigieren per globalem offiziellem `log`/`format filter`/`regexp`-Filter alle
Query-Strings in `request>uri` und `Referer` durch `?[redacted]` sowie sensible Token-Pfade Einladung/E-Mail-Änderung/Passwort-Reset/Mitgliedsantrag/privater
Feed, auch im 502-Fehlerlog, ohne Route/Admin/ACME-Änderung).

Bestehende Modul-Policy-/Scope-Querysets und Code-owned `reverse()`-Links werden vor Treffer/Snippet/Vorschlag bzw. erneut beim Klick verwendet; Module ohne
Recht werden vor Datenabfrage übersprungen, Snippets sind normalisierter, autoescapter Klartext (max. 180 Zeichen, kein `mark_safe`, keine PII).

Adapter: Mitglieder, öffentliche/interne/Board-News (nur wirksame validierte Revisionen, geplante erst ab Wirksamkeit), nicht-restricted veröffentlichte Seiten,
geschützte Dokument-Metadaten, sichtbare Termine, Geräte (Bestandszustand getrennt von anonymisierter Belegung `Ausgeliehen`/`Reserviert`/`Verfügbar`/`Belegung
nicht sichtbar`; gekreuzte Scopes nie „frei“, Beschreibung nur Inventar-Scope, keine Ausleiherdaten), Bestellungen (eigene Bestellungen in SQL auf
Bestellnummer/Status/Datum und max. drei Positionsnamen projiziert, Anzeige max. zwei Namen; Kampagnentitel nur bei `visibility=members` und aktueller
Teilnahmeberechtigung, sonst niemals in Suche/Titel/Snippet/Orakel; Verwaltungs-Kampagnentreffer nur mit `orders.manage`-Scope), globale Beiträge/Finanzen und
redaktionelle Rundschreiben.

Optionale request-lokale Leseprojektion teilt frische Auth-/MFA-/Bindungsfakten nur innerhalb einer Such-GET-Anfrage; direkte Policy-Prüfungen außerhalb bleiben frisch.

Optionale JS-Vorschläge sind progressiv, entprellt, abbrechbar/versioniert, textbasiert, same-origin-geprüft, ARIA-Combobox/Listbox mit Tastaturführung sowie
Abbruch bei Fokusverlust und sichtbar versteckter leerer Liste.

#125 In-App-Benachrichtigungen: `notifications.0009_inapp_notification` ergänzt `InAppNotification` (UUID, User PROTECT, fester Kind-Katalog, HMAC-Dedup je
Konto/Ereignis, typisiertes Ziel, Zeit, nullable `read_at`, nullable `hidden_at`; Unique `(user,dedup_key)`, Ziel-/Dedup-Checks, Index
`(user,read_at,-created_at)`, max. 200 sichtbare plus max. 200 Tombstones/Konto als definiertes Replay-Fenster, Tombstone-Trim gebündelt/chunkweise mit
partitionierter Fensterabfrage statt N+1 je Empfänger; keine Inhalte/PII) sowie append-only `InAppNotificationAudit` (User, Notification-UUID ohne FK, Aktionen
`create`/`read`/`read_all`/`prune`/`opt_out`/`cancel`, Zeit; Unique `(notification_id,action)`, Update/Delete/`bulk_update`/`bulk_create(update_conflicts)`
verweigert, keine Inhalte/Suchtexte/PII) mit Reverse-Guard für beide Tabellen.

Zentraler idempotenter Dienst `notifications.inbox` mit statischem Textkatalog und frischer Zielauflösung; verdrängte/entfernte Ereignisse behalten versteckte
Dedup-Identität, Replay erzeugt keinen zweiten sichtbaren/ungelesenen Hinweis oder Create-Audit.

Zentrale unter `/konto/benachrichtigungen/zentrale/` (Pagination 25, Filter `status=unread` inkl. POST/Redirect/Formularen erhalten, filterbezogener
Leerzustand, GET schreibfrei); optionale `event_reminder`-Hinweise werden bei verlorenem Termin-Audience-Zugriff, unveröffentlichtem oder abgesagtem Termin vor
Liste/Unread-Zähler ausgeblendet (Zeile/Audit bleiben erhalten), Pflichtentscheidungen ohne Zielzugriff bleiben sichtbar ohne CTA.

POST-Aktionen (`mark_read`/`mark_all_read`) nutzen exakt dieselbe aktuelle Sichtbarkeit wie GET-Liste und Unread-Zähler (Event-Scopes für POST frisch über
nicht-GET-fähige Objekt-Scope-Prüfung; `mark_read` prüft die Zeile gegen den gefilterten Bestand und liefert sonst 404 ohne Read-Audit; `mark_all_read` markiert
nur sichtbare Zeilen).

CSRF-POST „Als gelesen“/„Alle als gelesen“ idempotent nur auf eigene sichtbare Zeilen, 404 bei fremden IDs; CTAs nur für code-owned Zieltypen und bei jedem
Rendern frisch autorisiert (Profil-/Beitragsrechte, Termin-/Geräte-/Bestellzuordnung, Bindung).

Hooks für Mitgliedschaft/Anträge/Profil, Beiträge, Termine, Geräte, Bestellungen/Abholung und bestätigte Rundschreiben (nur allgemeiner Hinweis ohne
Betreff/Inhalt); Aufgaben bleiben separat, keine Outbox-/Mail-Duplizierung.

Termin-In-App-Hinweise nutzen dieselben aktuellen `recipient_allowed`-/`notification_audience_allowed`-Gates wie der Mailpfad; optionale Erinnerungen zusätzlich
nur mit aktiver Termine-Präferenz; Opt-out versteckt eigene `event_reminder`-In-App-Einträge mit `opt_out`-Audit,
Terminabsage/-änderung/Erinnerungskonfiguration versteckt veraltete `event_reminder`-Einträge mit `cancel`-Audit; >50-Empfänger-Batches materialisieren
In-App-Hinweise erst im begrenzten Worker-Schritt.

Abgrenzung: #42-Profiländerungsworkflow/Audit bleibt unverändert maßgeblich; #125 ergänzt nur den statischen Entscheidungshinweis ohne Inhalte/Reason und ohne Mail.

#48-Rundschreibenversand bleibt unverändert maßgeblich (versiegelter Snapshot/Mail/Outbox); #125 ergänzt nur einen allgemeinen In-App-Hinweis, keine neue
Inhaltsansicht, keine Präferenzkategorie und keinen zweiten Versand.

Offene Punkte: formale Browser-/Zoom-/Tastatur-/Screenreader-Abnahme, Last/Pico/Restore/Produktion, unabhängiger kritischer Review, UX-Restpunkt Rundschreiben-CTA ohne eigene Inhaltsansicht.

#48 Rundschreiben: eigene App `circulars` mit Entwurf (`Circular`), unveränderlichem Versand-Snapshot (`CircularDispatch`, `CircularRecipient` mit
Mitgliedsreferenz und HMAC-Adressdigest, kein Klartext), append-only `CircularAudit`; additive Migrationen `circulars.0001_initial`,
`circulars.0002_dispatch_seal`, `circulars.0003_dispatch_scope_and_validation` und `circulars.0004_dispatch_validation_state` mit Reverse-Guards.

Snapshot-Schutz umfasst `save`/`delete`/`update`/`bulk_update`/`bulk_create(update_conflicts)` und normalisiert Feld-/Attnamen (`member`/`member_id`,
`dispatch`/`dispatch_id`, `event_id`, `email_digest`, `position`); die Empfängermenge wird atomar mit `sealed_at`/`recipient_digest` (inklusive Modus und
Rollen-Snapshot mit IDs/Namen/Empfängerzahlen) sowie separatem `recipient_scope_digest` versiegelt, nachträgliche Zeilenanlage auf bestätigten Dispatches
abgewiesen und Scope sowie versiegelte Menge (Anzahl/Positionen/Digest) vor jeder Modus-/Rollenverwendung bzw. Anzeige von Detail, Worker und Zustellung
geprüft; Detail prüft frisch, während der Worker bestätigte Snapshots fair rotierend in begrenzten Batches validiert und `validation_error`/`scope_checked_at`
persistiert.

Liste und Issue-Filter nutzen persistierte Prüfergebnisse plus bekannte Empfängerfehlerstatus (keine Vollhistorie-Prüfung pro Listenaufruf, konstante
Query-/Prüfaufrufe bei wachsendem Bestand); die Liste zeigt für bestätigte Dispatches grundsätzlich keine Rollennamen (nur Modus/Anzahl und generischen bzw. Fehlerstatus), bestätigte Rollennamen erscheinen nur im frisch geprüften Detail, Entwürfe zeigen ihre aktuellen Rollennamen.

Manipulierte Rollen-/Scope-Daten werden innerhalb fairer Validierungsläufe auffindbar, im Detail fail-closed behandelt, setzen Fehlerstatus/Issue-Filter und sperren den Versand.

Rechte: globales MFA-`content.edit` für Entwürfe, zusätzlich globales `content.publish` und neues globales privilegiertes `members.circulars.send` für
Bestätigung/Versand; rollenvergebene globale Rechte nutzen dieselben HTTP-Pfade, beendete/archivierte Mitgliedskonten werden abgewiesen, CSRF wird mit
vollständiger MFA-Sitzung durchgesetzt.

Empfängerplanung/-vorschau liefert nur Aggregatwerte je Rolle/Gesamt und Ausschlussgründe (keine Namen/Adressen); Rollenempfänger werden über aktive
Kontobindung und gültige Rollenzuordnung identifiziert, versendet wird immer an die gültige Mitgliedskontaktadresse (`Member.contact_email`), nicht an die
Login-Adresse; eine abweichende Kontoadresse wird nicht als verifiziert erfunden und blockiert die Mitgliedskontaktadresse nicht.

Dedup nach normalisierter Adresse.

Gerenderte HTML-/Textlängen (`MAX_HTML_LENGTH`/`MAX_TEXT_LENGTH`) werden vor Vorschau-Token, Anzeige und Snapshot geprüft; der Snapshot-Digest umfasst Betreff,
Dokument und tatsächlich gerenderte HTML-/Plain-Ausgabe und wird für Detail und Mail fail-closed geprüft (kein `mark_safe`, verifizierte Template-Ausgabe).

ClubLink-Ziele werden pro Render-/Textvorgang typisiert gebündelt (Seiten/News/Termine) aufgelöst; identische und unterschiedliche Ziele erzeugen keine
N+1-Abfragen; Editor erhält initiale `link_warnings` und der Linkprüfungs-Endpunkt nutzen dieselbe gebündelte Zielauflösung (konstante Abfragezahl bei
unterschiedlichen Zielen), Vorschau zeigt auch die Plain-Text-Alternative, große Rich-Entwürfe unterliegen nicht dem Fallback-Längenlimit.

Bestätigung bindet Revision, Inhalt, Empfänger-Digest, gerenderte Ausgabe und zufällige persistente Restore-Kennung (`notifications.0007`/`0008`, bei jedem
Restore neu auch bei Neuanlage der Sperrzeile) im Preview-Token, lehnt Abweichungen (Linkzieländerung/Restore) fail-closed ab und speichert exakt die geprüfte
Ausgabe; atomar entstehen Snapshot und erste Outbox-Aufträge.

Bounded Materialisierung (`MAX_ITEMS_PER_RUN`, Queue-Kapazität, `skip_locked`, deterministische Event-ID/Dedup-Key) wird vom gemeinsamen Worker (`mail_outbox
--scheduled`) fortgesetzt, validiert ausstehende Dispatches fair rotierend über `validation_checked_at` in begrenzten Batches (`MAX_DISPATCH_CHECKS`) auch
hinter vollen Fenstern, isoliert Zeilen-/Dispatch-/Planerfehler (kein Head-of-Line-Blocking) und markiert beschädigte/manipulierte/übergroße Snapshots sichtbar
terminal (`invalid_snapshot`, unerwartete Zeilenfehler `materialization_error`); gültige Zeilen bleiben bei voller Queue sichtbar wartend.

Die Liste nutzt `only`-Projektionen ohne große Dispatch-/Inhaltsfelder; der Worker lädt Empfänger ohne Dispatch-Inhalte und den Dispatch-Inhalt einmal je
geprüftem Dispatch; die Zustellung liest die vollständige Empfängermenge und den Dispatch-Inhalt einmal je Nachricht und revalidiert Mitglied/Adresse/Rolle
projektionsbasiert unter `RoleControl`.

Neues Mail-Kind `circular` mit gemeinsamen HTML/Text-Vorlagen, kanonischem Link ohne Benutzer-Token, `delivery_allowed`-Revalidierung (aktives Mitglied,
unveränderte zustellbare Adresse, versiegelte Menge und mindestens eine aktive ausgewählte Rollenzuordnung im Intervall) vor Einreihung und unter `RoleControl`
vor SMTP, `_cancel_unavailable` (`circular_unavailable`) sowie `role_unavailable` bei Rollenentzug, `retain_terminal_history`, Restore-Fence/Transportgate; die
Restore-/Quarantäne-Generation entwertet alte Vorschau-Tokens.

UI unter Vereinsverwaltung → Rundschreiben mit Liste/Detail/Entwurf/Vorschau/Historie, Suche/Filter/Pagination, gemeinsamen Portal-/Editor-Komponenten
(E-Mail-Modus ohne Bild-Upload/Bildwerkzeuge, initiale Linkwarnungen, Plain-Text-Vorschau) und ausdrücklicher Bestätigung; GET bleibt lesend, Writes
CSRF/atomar/Revision/Audit.

#88 Gerätewart-Übersicht/Export/Audit: `/verwaltung/geraete/` erweitert die bestehende Übersicht innerhalb frischer Geräte-Scopes um Kennzahlen
(verfügbar/reserviert/verliehen/überfällig/Wartung-defekt/ausgemustert), Suche/Filter mit Pagination und bevorstehende Rückgaben (begrenzt/paginiert).

„Defekt“ bleibt `maintenance` mit Grund/Zustand.

Ausleihername/Kontakt nur bei frischem Mitglieds-Scope als `mailto:`/`tel:`-Entwurf, nie automatischer Versand; ohne Scope keine Fremdnamen und keine Exportformulare.

CSV-Export Inventar nur mit `equipment.inventory.manage` im Objekt-Scope, Ausleihen nur mit frischem fachlichem Leih-Scope UND frischem Mitglieds-Scope (sonst
fail-closed), nur gescopte Objekte, Formelschutz, begrenzte Zeilen/Dateigröße, `no-store`.

Keine neuen Permission-Codes.

Audit der fachlichen Änderungen bleibt über die bestehenden gescopten Typ-/Asset-/Reservierungs-/Leih-Sichten erreichbar; `EquipmentExportRun` hat in diesem
Batch keinen UI-/HTTP-Lesepfad; keine Leihdaten/-links in Reservierungsdetails ohne Leih-Scope und keine Reservierungszeiten in Leihdetails ohne
Reservierungs-Scope.

Scheduler: einmalig `loan_due_soon` im konfigurierten Vorlauf, `loan_overdue` ab Fälligkeit und je Wiederholungsintervall (Deterministische
Zyklus-/Slot-Unique-Constraints, `RoleControl`, Lock, bounded, Restore-Fence, Worker-Fehlerisolation); je Erinnerung genau eine Outbox-Mail bei freigegebenem
Kanal, sonst genau eine manuelle Gerätewart-Aufgabe, auch ohne `transport_ready`.

Globale Einstellungen unter `/verwaltung/geraete/einstellungen/` nur mit globalem Scope eines bestehenden Geräteverwaltungsrechts, MFA, CSRF, Revision und Audit
(Defaults 24 h / 7 Tage; 1–168 h / 1–30 Tage).

Verlängerung überholt offene Erinnerungen und setzt neue Fälligkeit neu an; Rückgabe beendet/überholt sie.

#87-Garantien bleiben erhalten; Migration additiv mit Reverse-Guard.

#46/#88 Präzisierung nach unabhängigem Review: Widerruf der optionalen Kategorie Termine beendet wartende `event_reminder`-Outbox-Aufträge terminal (Payload
gelöscht) und überholt offene manuelle Erinnerungsaufgaben; erneutes Aktivieren belebt keinen alten Auftrag, der Worker erzeugt keine manuelle Ersatzaufgabe,
und `record_manual_notice` prüft die aktuelle Präferenz.

Bestätigte Anmeldung allein löst keine optionale Erinnerung aus; transaktionale Terminantworten bleiben Pflicht.

Übersicht klassifiziert Belegung anonymisiert aus Geräte-Scopes und weist fehlende Sicht als „Belegung nicht sichtbar“ (`unclear`) aus, nie „kein sichtbarer
Vorgang = frei“; Suche darf nur sichtbare Felder (Beschreibung nur inventarberechtigt) nutzen.

Reservierungsdetails zeigen fremde Ausleihfälligkeiten nur mit frischem Mitglieds-Scope des tatsächlichen Ausleihers.

Vorlauf-Erinnerungen laufen zur Fälligkeit aus/werden überholt (ein wirksamer Handlungsbedarf).

Ein unbekannter Exportstatus wird fail-closed abgelehnt; Exportformulare übernehmen Such-/Statusfilter, Inventar-CSV nutzt effektive Höchstleihdauer inkl. Typ-Vererbung; erfolgreiche POST-Exporte werden ohne PII/Suchtext in `EquipmentExportRun` auditiert.

Migration nutzt historische `LoanEvent`-Evidenz und lässt nur migrationsmarkierte (`legacy_reminder`) gültige wartende #87-Alt-Aufträge explizit zu, ohne überholte/terminale wiederzubeleben.

#46/#88 Nachreview-Präzisierung: Ein Termin-Opt-out revoziert den konkreten Outbox-Auftrag dauerhaft (wartende/dead-connect → cancelled; beanspruchte `sending`
erhalten persistente Widerrufskennzeichnung und werden vor SMTP abgebrochen; abgelaufene/unklare `sending` bleiben `uncertain`), unabhängig von erneutem
Aktivieren; manuelle Erinnerungen prüfen aktive Mitgliedschaft wie der Abschlussdienst. Die Übersicht prüft Leih-/Reservierungssicht je Gerät (gekreuzte Scopes
→ `unclear`). Die Legacy-Payload-Ausnahme gilt nur für migrationsmarkierte #87-Altmeldungen (`legacy_reminder`). Inventar-CSV trennt Bestandsstatus und
Belegungsstatus. Exporte sind autorisierte, CSRF-geschützte POST-Aktionen (Autorisierung vor Filtervalidierung; GET 405) mit minimalem
`EquipmentExportRun`-Audit ohne PII/Suchtext und ohne UI-Lesepfad in diesem Batch; `EquipmentExportRun` ist in `equipment.0003` enthalten.

#46/#88 Drittnachreview-Präzisierung: Die Retry-Transition nach einem Verbindungsfehler beim Öffnen des Transports sperrt die Auftragszeile und respektiert eine
zwischenzeitliche Widerrufskennzeichnung atomar; ein widerrufener Auftrag wird terminal `cancelled` mit gelöschter Nutzlast, nicht wieder `pending`/`dead`, und
ein nachweisbar nicht übergebener Auftrag wird nicht fälschlich `uncertain`. Der Reverse-Guard von `equipment.0003` schützt auch einzelne neue nicht-legacy
#88-Überfälligkeitserinnerungen sowie `due_soon_reminder`-Leihhistorie; gültige echte #87-Altmeldungen bleiben erhalten und werden beim erneuten Upgrade nicht
falsch als Legacy reklassifiziert.

#53–#57 Sammelbestellungen (`orders`): eigene App/Migrationen, keine Änderung vorhandener Migrationen oder Permission-Codes (`orders.manage` bleibt der einzige privilegierte Code).

Katalogpflege und Kampagnenneuanlage benötigen globales `orders.manage`; objektgescopte Grants gelten für genau eine Kampagnen-UUID
(Bearbeiten/Veröffentlichen/Status/Produkte/Bestellungen/Auswertung im Scope).

Mitglieder bestellen/bestätigen und sehen Katalog/Kampagnendetail ohne privilegiertes Recht nur als aktive gebundene Mitglieder, sofern die wirksame genehmigte
`MembershipTypeVersion` am Stichtag `collective_orders_eligible=True` setzt (alle Typen gleichwertig; NULL/False/unaufgelöst verweigert; Zahlungsrückstand
sperrt nicht automatisch, das manuelle Ruhen-Flag B03 sperrt Sammelbestellungen); eigene Bestellhistorie/-detail zeigt eigene Snapshots auch für
Board-/Offline-Bestellungen, aber keine fremden oder weiteren Kampagneninhalte.

Offline-Erfassung, Korrektur, Bestätigung, Storno, Abholung und Einsicht in fremde Bestellungen verlangen `orders.manage` im Kampagnen-Scope UND frischen
Mitglieds-Objekt-Scope (`members.read`/`members.manage`); ohne Mitglieds-Scope werden keine Mitgliederdaten/Bestelllisten offengelegt.

Mitglieder sehen ausschließlich eigene Bestellungen; fremde Objektzugriffe sind deny-by-default.

Schreibpfade sind CSRF-geschützt, atomar unter `RoleControl` (plus Kampagnen-/Mitglieds-/Bestellzeilen-Sperren), prüfen
Rechte/MFA/Scope/Eligibility/Frist/Status/Revision frisch und schreiben `OrderAudit` in derselben Transaktion.

Halboffenes Bestellfenster `[order_opens_at, order_closes_at)`; Statusfolge Kampagne `DRAFT→OPEN→CLOSED→FULFILLING→COMPLETED`, `CANCELLED` nur vor
Preisfeststellung/ohne neue verbindliche Bestellungen (storniert Altreservierungen old-style mit Audit); Bestellung `RESERVED→CONFIRMED→FULFILLED`, `CANCELLED`;
Abholung `NOT_READY→READY→COLLECTED` getrennt vom Zahlungsstatus (aus Ledger-Saldo abgeleitet).

Fixpreis bestellt sofort verbindlich mit exaktem Cent-Snapshot und Forderung; variable Bestellungen sind seit 26.12.2026 ebenfalls bereits beim Absenden
verbindlich (`reserved` = „Verbindlich bestellt (Preis ausstehend)“, `binding=True`), zeigen die Preisspanne „von–bis“ und verlangen vor Abschluss einen
serverseitig gebundenen Vorschau-Token (auch ohne JavaScript als Zweischritt); nach Bestellschluss werden nur neue verbindliche Bestellungen automatisch mit
exaktem Endpreis bestätigt und als Forderung gebucht (Altreservierungen `binding=False` bleiben ungebunden und werden ausdrücklich alt-bestätigt;
Endpreis/Forderung unveränderlich, keine nachträgliche Mitgliederbestätigung für neue Bestellungen).

Mitglieder ändern/stornieren eigene Bestellungen bis Bestellschluss (variable Bestellungen nach Preisfeststellung nicht mehr; bei ruhenden Rechten gesperrt,
Verwaltung bleibt möglich); danach korrigiert offene Bestellungen vor Preisfeststellung bzw. bestätigte variable Bestellungen nach Preisfeststellung mit
Grund/Mengenkorrektur zu festgestellten Endpreisen (Ledger-Anpassung `orders:amend`; gesperrt nach Abholbeginn, zugeordneter Forderung oder
Fehlmengen-Gutschrift) bzw. storniert die berechtigte Verwaltung mit Grund/Audit (Forderungskorrektur über das Ledger, keine automatische Erstattung).

Storno einer Bestellung mit Forderung verringert die Forderung automatisch über `payments.ledger.adjust_receivable` (negativer Delta, stabile Quelle
`orders:cancel`, idempotent, atomar, keine automatische Erstattung/Auszahlung); bereits zugeordnete/bezahlte Forderungen blockieren das Storno fail-closed.

Unveränderliche, idempotente `OrderShortfallCredit`-Belege (`orders:shortfall`) mindern bestätigte/abgeholte Bestellungen mit Grund/Bestätigung/Audit und geben
ggf. Zuordnungen von neuesten beginnend als Guthaben frei (keine automatische Auszahlung; Originalbestand/Staffel unverändert; danach Storno/Änderung gesperrt).

Keine Provider-/Bank-/PayPal-Integration, nur manuelle Überweisung/Barzahlung über das gemeinsame Ledger.

Keine neuen E-Mail-Pfade in diesem Batch (bestehende Outbox/Restore-Fence unverändert).

CMS-Linkziel `campaign:<UUID>` ist typisiert; die Zielsuche im Redaktionspicker steht für `content.edit`/`content.publish`-Berechtigte offen und listet nur
aktive geöffnete `members`-Sichtbarkeits-Kampagnen (keine Board-/abgelaufenen/geschlossenen/geheimen), Titel nur im Redaktionskontext.

Auflösung/Anzeige erfolgen nur für aktive gebundene teilnahmeberechtigte Mitglieder in internen/Vorstandsinhalten; öffentliche Inhalte, Unberechtigte und nicht
aktive/abgelaufene/geschlossene/nicht sichtbare Kampagnen erhalten keine Titel-/Statusoffenlegung.

Aggregation je Kampagne/Produkt/Lieferant/Einheit trennt „verbindlich bestellt (Preis ausstehend)“, bestätigt, davon bezahlt, davon offen/unbezahlt und
storniert und gruppiert/exportiert nach historischen OrderItem-Snapshots statt aktuellem Katalog; als Bestellmenge gilt die bestätigte Menge einschließlich
offener Zahlungen.

CSV-Exporte sind CSRF-geschützte POST-Aktionen (GET 405), im Kampagnen-Scope, formelgeschützt, auf 500 Zeilen/256 KiB begrenzt (explizite Fehler statt stiller
Teilausgabe) und werden ohne PII/Suchtext in `OrderExportRun` auditiert.

Order-Audits im Kampagnen-Audit werden ohne passenden frischen Mitglieds-Scope ausgefiltert und `orders_count` auf sichtbare Mitglieder begrenzt.

Idempotente `submission_id`-Replays binden an den unveränderlich gespeicherten Digest des ursprünglichen Payloads (Mitglied/Kampagne/Quelle/Mengen) vor
Eligibility-/Frist-/Statusprüfungen; identische Wiederholungen liefern auch über HTTP-Pfade nach Schluss/Frist/Statuswechsel/Storno/Eligibility-Änderung die
bestehende Bestellung, fremde/abweichende Payloads fail-closed.

Bestätigte Order-/OrderItem-Snapshots und finalisierte CampaignProduct-Preise/-Mengen sind auf Modell-/QuerySet-Pfad gegen Update/Delete/Bulk-Update geschützt.

Portal-Tasks (`orders-member`, `orders-admin`) sind berechtigungs-/scopegebunden, bounded und begründen keine Autorisierung.

Migration additiv mit Reverse-Guard; vollständige Browser-/Performance-/Review-Abnahme bleibt offen (siehe `docs/ORDERS_IMPLEMENTATION.md`).

#64/#65 Lieferantenbestellung, Wareneingang und Abholung (`fulfillment`): Eigene App mit additiven Migrationen `fulfillment.0001_initial`,
`fulfillment.0002_goodsreceiptline_kind_constraints` und `fulfillment.0003_orderpickuplegacy_ordernotice_close_reason_and_more` (alle Reverse-Guard; `0002`
backfilled Positionsbelegart/DB-Checks; `0003` backfilled Legacy-Abholprojektion, Abschlussgründe, operative Digests ohne Zahlungsanteil, FK-Konsistenz und
DB-Insert-Trigger) und ohne neue Permission-Codes; `orders.manage` global bzw. auf eine Kampagnen-UUID gescopet bleibt der einzige privilegierte Code.

Lieferantenbestellungen, Wareneingänge/Korrekturen, Export/Druck benötigen `orders.manage` im Kampagnen-Scope; Abholung, Abholkorrekturen,
Abholmitteilungsliste/-abschluss und Mitgliederprojektionen zusätzlich frischen Mitglieds-Objekt-Scope (`members.read`/`members.manage`).

`payments.*` bleibt getrennt; weder Wareneingang noch Abholung lösen Zahlung/Erstattung aus oder hängen still vom Zahlungsstatus ab.

Lieferantenbestellungen aggregieren bestätigte (`confirmed`/`fulfilled`) Bestellungen einer Kampagne im Status `closed`/`fulfilling` mit Fixpreis bzw. festgestellten Endpreisen je historischem OrderItem-Snapshot (Lieferant/Produkt/Kategorie/Einheit) und trennen bestätigte inkl. offener Zahlungen (konservative
B05-Annahme) in bezahlt/offen/unbezahlt.

Bestätigte `SupplierOrder` ist unveränderlich/versioniert; die Bestätigung bindet fail-closed an Pflicht-`preview_digest` und `expected_campaign_revision`,
zeigt bei Konflikten eine frische Vorschau und lehnt fehlende/veraltete Vorschauen ohne Bestellung ab; identische `submission_id`-Wiederholung liefert die
bestehende Bestellung, abweichende/fremde Replays und unveränderte Neuversionen werden abgelehnt; neue Version nur mit Grund und verändertem Bestand.

Versionierung und Digest binden nur operative Mengen-/Snapshot-Felder; die Zahlungsaufteilung ist historisch bei Bestätigung gekennzeichnet und löst keine neue Version aus.

`supplier`-FK nur bei historisch konsistenter Namensauflösung, sonst NULL.

Aggregierte Mengen über `MAX_QUANTITY` werden vor Vorschau/Bestätigung abgelehnt.

Korrekturen (Bestellmenge, Wareneingang, Abholung) sind eigene unveränderliche Belege mit Grund/Akteur/Zeit/Audit; bestehende Belege und OrderItem-Snapshots werden nie editiert.

ORM-Positionsanlagen sind nur über den kontrollierten Belegpfad möglich; DB-Insert-Trigger und Modell-/QuerySet-Prüfungen erzwingen Belegartkonsistenz und aggregierte Nichtnegativität.

Wareneingänge addieren sich je `SupplierOrderLine` (mehrere Belege, 0 als Fehllieferung, Überlieferung sichtbar, negative Korrektur fail-closed) und zeigen Soll/Ist/Offen/Überlieferung.

Abholung je Order/OrderItem mit Teil- und Vollabholung: Teilabholung bleibt `confirmed`/`ready` mit offenen Mengen, vollständige Abholung setzt
`fulfilled`/`collected`; normale Übergabe darf die bestellte Menge nicht überschreiten, ausdrückliche Korrektur kann berichtigen/Überabholung
dokumentieren/wieder öffnen (Wiederöffnen bei completed/cancelled Kampagne fail-closed); `record_pickup`/`correct_pickup` verlangen eine ausdrückliche
`submission_id`; die bestehenden Pfade `orders.services.mark_pickup_ready`/`mark_collected` bleiben integriert (letzterer belegt nach Teilabholung nur die
offenen Restmengen und schreibt Positionsdeltas ins Audit).

Jede dokumentierte (Teil-)Abholung sperrt Storno fail-closed unter Erhalt der Forderung; vor #65 vollständig abgeholte Bestellungen nutzen die explizit
markierte Legacy-Projektion „Abholung vor #65 dokumentiert“ mit konsistenten Korrekturen.

Storno und vollständige Abholung schließen offene Abholmitteilungen konsistent (Lock-Reihenfolge Outbox vor Notice) und beenden wartende/sendende/tote
Mailaufträge, ohne unklare/angenommene/abgelaufene Historie zu überschreiben; stornierte Bestellungen zeigen keine irreführenden Restmengen, Abholbeleg-Historie
bleibt sichtbar.

Abholbereitschaft erzeugt genau eine `OrderNotice`/Bestellung: mit verifizierter eindeutiger Adresse und freigegebenem lokalen Transport genau einen
deterministischen Outbox-Auftrag `order_pickup_ready` mit deutschen HTML/TXT-Vorlagen und kanonischem Link zur eigenen Bestellung; `delivery_allowed` prüft
Bindung/Adresse/Status/Kontext vor Einreihung und unter `RoleControl` vor SMTP; Restore-Fence/Transportgate/Retry/Dead/Uncertain/Terminalstatus und
`retain_terminal_history` bleiben wirksam; ohne E-Mail/Transport/Restore-Sperre/QueueFull oder bei terminalem Fehlversand entsteht genau eine manuelle
Bestellwart-Aufgabe statt stiller Doppel-/Fehlmails.

Abholmitteilungsliste paginiert/scopegebunden, unterscheidet „unklar“ von „nicht zugestellt“, Abschluss mit Nachweis/Bestätigung/Revision/Audit bricht
wartende/fehlgeschlagene Aufträge ab und verhindert Doppelversand; aktive/sent Aufträge sind nicht still abschließbar; Benachrichtigungsstatus folgt dem
tatsächlichen Bestellstatus/demzufolge `manual_order_notices` (nach Wiederöffnen „Abholung wieder geöffnet“ statt „Manuell dokumentiert“), Akteurs- und
Empfängeranzeigen sind autorisiert bzw. deutsch; Mitglieder-Historien zeigen keine internen Bestellwart-Nachweise/Empfänger-/Bearbeitungsdetails.

CSV-Exporte sind CSRF-POST (GET 405), formelgeschützt, auf 500 Positionen/256 KiB begrenzt und weisen Original/Korrektur/maßgebliche Bestellmenge, Kunden
bezahlt/offen, Geliefert, Offen/Fehlmenge und Überlieferung getrennt aus; ohne PII/Suchtext in `FulfillmentExportRun` auditiert; Druckansicht ist
schreibgeschütztes GET.

Portal-Detail (Mitglied/Verwaltung) zeigt Abholstatus und Soll/Ist/offene Teilmengen; der fest registrierte Portal-Task `fulfillment-notices` (Navigation
`fulfillment-admin`, Route `fulfillment_admin:notice_list`) ist berechtigungs-/scopegebunden, bounded und begründet keine Autorisierung.

B03/B05 sind durch Auftraggeberfestlegung 26.12.2026 fachlich geklärt und am 26.12.2026 umgesetzt; Fehlmengen werden über die dokumentierte unveränderliche
Fehlmengen-Gutschrift im Bestellmodul behandelt, Nichtabholung bleibt ohne Automatik.

Keine Bank-/PayPal-/Provider-Integration, keine echten Mails.

Details: `docs/FULFILLMENT_IMPLEMENTATION.md`.

## Kassierer-Dashboard, Kasse und Finanzexport (#66/#66-cash/#67)

- Eigene App `cashbook` für manuelle Bank-/Barkassenkonten, unveränderliche Belege/Transfers/Storno/Korrektur,jahres-/kontobezogene Abschlussereignisse mit
  Wiedereröffnung, Kassenabgleiche ohne Import, Audit und minimiertes Export-Audit. Additive Migration `cashbook.0001_initial` (Reverse-Guard) und
  `accounts.0027_payments_export_permission` (globales privilegiertes Collection-Recht `payments.export`, Reverse-Guard). Keine Änderung bestehender
  Ledger-Tabellen, keine automatische Buchung aus Ledger/Bestellungen/Wareneingang/Abholung, keine Bank-/PayPal-/Provider-Anbindung.
- Ledger und Kasse bleiben getrennt: Ledger ist Quelle für Forderungen/Zahlungen/Zuordnungen/Guthaben/Spenden/Refund; Kassenbewegungen dokumentieren
  tatsächliche Bestände (sonstige Einnahmen/Ausgaben, neutrale Transfers, Anfangsbestand, belegte Storno/Korrekturen). Optionale Zuordnung
  `CashEntry.payment/refund` ist eindeutig (partielle Unique-Constraints), betrags-/richtungsgebunden, über unveränderliche `CashLedgerLink`-Zeilen (vollständig
  immutable, Freigabe nur durch exaktes Storno) geführt und wird in Dashboard/Export getrennt ausgewiesen; keine doppelte Einnahmenzählung, keine automatische
  Verrechnung. Transfers sind neutral (zwei verknüpfte Zeilen; Summe Zugänge = Summe Abgänge).
- Schreibregeln: globales `payments.manage` mit MFA, CSRF, `RoleControl`-Sperre plus Kontosperren in PK-Reihenfolge, eindeutige `submission_id`-Idempotenz (auch
  nach Umbenennung/Deaktivierung), unveränderliche Historie, exakte Cent, positive Beträge, keine negativen Tagesendbestände und Höchstbetragsüberschreitungen,
  gemeinsame kanonische Belegreihenfolge (Eingänge vor Ausgängen je Tag) in Schreibpfad/Anzeige/Export, Jahreskette (abgeschlossene Jahre sperren auch frühere
  Perioden), Abschlussvorschau mit signiertem Token/Balance-Fingerprint/Zustands-Digest, Wiedereröffnung an konkretes Abschlussereignis gebunden, Belegnachweis
  bei Kontoanlage, aktive Ledger-Zuordnung je Payment/Refund mit Freigabe bei Storno und Neuzuordnung, DB-Trigger für vollständige Transferbeine; Abweichungen
  von Abschlussnachweisen/überholte Abgleiche werden ausdrücklich gekennzeichnet. Audit atomar ohne PII/Secrets.
- Lesen: globales `payments.read` oder `payments.manage` mit gültiger sitzungsgebundener MFA (frische Scope-/Policy-Prüfung; gescopte Grants werden nicht zu
  globalen Finanzrechten). GET bleibt schreibfrei; keine Autorisierung aus Zählern; keine Einzelmitglieds-/Spender-/Kontodaten im Dashboard.
- Kassierer-Dashboard `/verwaltung/finanzen/dashboard/` (#66): aggregierte offene Forderungen (überfällig/fällig), freie Guthaben, Zahlungen (Brutto;
  Gebühr/Netto ausdrücklich unbekannt statt 0), Spenden, Rückbuchungen, Dubletten/Quarantäne, offene Verbandsverbindlichkeiten aus `fees`-Abrechnungsdaten (ohne
  Ortsvereinsbeitrag, Soll/Ist/Offen aus Abführungsnachweisen, gruppiert nach historischem Empfänger aus dem unveränderlichen Abrechnungs-Snapshot statt
  heutigem Katalogposten oder exakter Schreibweise, normalisiert für Groß-/Kleinschreibung/Leerraum; bei Auswertungsgrenze/unbekanntem Jahr unbekannt,
  Überzahlungen formatiert), Kassenbestände und Abweichungen Buch/Ist (bei >100 Konten unvollständig/unbekannt), getrennte Ledger-/Kassenausweisung;
  Forderungs-/Guthabenformeln zentral aus `payments.balances` und vollständig in SQL aggregiert (Fehler → unbekannt statt Teilsumme); Abgleichsprojektion per
  korrelierter SQL-Summe; bounded Queries und Wachstumstests.
- Finanzexport `/verwaltung/finanzen/export/` (#67): zusätzlich zu globalem `payments.read`/`payments.manage` das globale privilegierte MFA-Recht
  `payments.export` (gescopte Grants genügen nicht); beide Rechte frisch und gemeinsam in einer unter `RoleControl` serialisierten Autorisierungstransaktion vor
  dem Export-Snapshot (Widerruf in beide Richtungen → 403 ohne Export/Audit; ein Widerruf nach Abschluss der Autorisierungstransaktion wirkt auf Folgeanfragen,
  nicht mehr auf den laufenden Export), CSRF-POST, GET-Formular lesend (inkl. `jahr`-Alias).
  - Stichtagsbezogener deterministischer CSV-/XLSX-Export mit fester 20-Spalten-Allowlist (`MAX_COLUMNS=20`), Abschnitten für
    Forderungen/Revisionen/Korrekturen, Zahlungen (Brutto/Gebühr/Netto/Währung; unbekannt statt 0), Zuordnungen/Rücknahmen, Guthaben/Spenden, Rückbuchungen,
    Kontokorrekturen/Dubletten/Prüffälle, Kassenkonten (inkl. `opening_reference`)/Belege/laufende Salden/Transfers/Bestände/Abschlüsse/Abgleiche (gespeicherte
    Soll/Ist/Differenz, überholt/aktueller Buchbestand getrennt markiert), Verbands-Soll/Ist (normalisierte Empfängeridentität) und Summenabgleich;
    Ledger-/Allokations-/Refund-/Verbandswerte nur aus bis zum Stichtag wirksamen Ereignissen (Forderungsanlage `created_at`, Abschluss-/Reopen-Ereignisse,
    Refund mit atomarer Rücknahme am Refund-Wirksamkeitsdatum nur gemeinsam mit einbezogener Allocation; rückdatierte Rücknahme vor Zahlung/Allocation im
    Schreibpfad abgelehnt), Verbandsverbindlichkeiten je historischem Snapshot-Empfänger ohne Verrechnung von Überzahlungen; Jahr- oder Zeitraumfilter (nicht
    kombiniert, nicht zukünftig, offene Zeiträume sicher), optionaler Kontofilter für Kassenbuch-Abschnitte; max. 2000 Zeilen/20 Spalten/100 Konten/100
    Verbandsempfänger/20 Beitragsjahre, CSV 2 MiB, XLSX 4 MiB mit Fehler statt Teildatei; Formelschutz (CSV bestehende Allowlist, XLSX statisch Inline-Text ohne
    Formeln); keine strukturierten Mitgliedsnamen/Kontakte/Spendernamen/Bankdaten/Secrets/Rohpayloads/`CashEntry.counterparty`, UUID-Kennungen (auch kompakte
    32-Hex-Formate) werden durch deterministische Pseudonyme `ID-<hash>` ersetzt (keine rohen UUIDs, kein pauschales `[UUID-redigiert]`, joinbar über
    Payment/Kassenbeleg/Zuordnung/Rücknahme/Rückbuchung/Guthaben/Umbuchung/Beitragsreferenz; Dublettenkandidaten werden auf die pseudonymisierte
    Payment-Referenz abgebildet), Freitextfelder als potenziell PII-haltige operatorgepflegte Geschäftsdaten dokumentiert und UI-Aussage angeglichen;
    `FinanceExportRun`-Audit ohne Dateiinhalt/PII; Export+Audit atomar in PostgreSQL-`REPEATABLE READ`-Transaktion (ein Widerruf nach Abschluss der
    Autorisierungstransaktion wirkt auf Folgeanfragen, nicht mehr auf den laufenden Export); keine echten Bank-/PayPal-Daten.
- UI: gemeinsame Portal-Komponenten/Tables/Status/Forms/Pagination, Deutsch, Tastatur, 360px, keine doppelten IDs; bestehende Navigation „Finanzen“ deckt
  Kassenrouten ab; bewusst kein neuer Task-Adapter (keine Doppelzählung mit Zahlungserinnerungen). Details/Annahmen/offene Punkte:
  `docs/FINANCE_CASHBOOK_IMPLEMENTATION.md`.
