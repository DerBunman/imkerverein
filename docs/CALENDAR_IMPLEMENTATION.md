# Kalender #49: Umsetzungsstand und offene Abnahme

Stand 18.12.2026: Entwicklungsumfang mit öffentlicher/Portal-Ansicht, Serien, persönlichem Feed, Benachrichtigungen, Erinnerungen, Auditdarstellung, Zustellnachweis-Korrektur und CMS-Linkziel; keine Abnahme- oder Releasefreigabe.
Basis `2043c350e91c9dca66909028371659f26251bc99`. Die nachfolgenden
Auftraggeberentscheidungen ersetzen keine Berechtigungs-, Datenschutz- oder
Releaseprüfung.

## Fachliche Leitplanken

- Termine besitzen eine ausdrückliche Zielgruppe und Veröffentlichung. Öffentlich,
  Mitglied und Vorstand sind gestaffelt; tatsächliche Berechtigungen und Scope
  entscheiden, nicht Rollennamen. Private Termine gelangen weder in öffentliche
  Suche noch in öffentliche Feeds.
- Anmeldungen benötigen transaktionale Kapazitätskontrolle und FIFO-Warteliste.
  Automatisches Nachrücken erfolgt ausschließlich bei tatsächlich freiem Platz.
  Berechtigte Veranstaltende dürfen Mitglieder ausdrücklich manuell bestätigt
  hinzufügen, auch über die Kapazität hinaus. Diese Ausnahme muss verständlich
  angezeigt und mit Akteur sowie tatsächlicher Änderung auditiert werden;
  Vorziehen von der Warteliste einschließlich Reihenfolgeausnahme. Solange voll
  oder überbucht, weder Selbstanmeldung bestätigen noch automatisch nachrücken.
  Keine doppelten Teilnahmen; die Objektberechtigung und gegebenenfalls MFA
  werden beim Schreiben frisch geprüft. Änderungen der Kapazität müssen dieselben
  Regeln unter konkurrierenden Transaktionen wahren. Hinweise auf Benachrichtigung
  erlauben keinen ungenehmigten externen Versand.
- Zugriffsberechtigte Terminlesende sehen Namen bestätigter Teilnehmender inklusive
  manuell erfasster Gäste; Wartelisten sind auf eigene Einträge und berechtigte
  Verwaltung begrenzt. Öffentliche Ansichten und Feeds enthalten keine Namen.
- Serien sind durch Enddatum oder Anzahl begrenzt. Einzeländerung, Änderung
  dieses und folgender sowie aller zukünftigen Termine erhalten Vergangenheit
  und Historie. Absagen bleiben sichtbar, benachrichtigen Teilnehmende und
  Wartende und lösen kein Nachrücken aus.
- Berliner Ortszeiten werden bei der Eingabe geprüft: nicht existierende Zeiten
  sind ungültig, doppelte benötigen eine ausdrückliche Wahl. Speicherung und
  Zeitplanung erfolgen in UTC. `events.local_time` wird vom Einzelterminformular
  und vom ersten wöchentlichen Seriendienst für diese Umrechnung verwendet.
- Persönliche Feeds benötigen widerrufbare geheime Tokens und aktuelle
  Berechtigungsprüfung; keine Teilnehmerlisten, Token-Logs oder Secret-Caches.
  Erinnerungen sind je Termin optional und nur für bestätigte Teilnehmende;
  Aufträge gehören in die bestehende transaktionale Outbox. Kein Live-SMTP.

## Erster Service-Baustein

`events` besitzt ein erstes Schema für einzelne Termine, eindeutige
Mitgliedsanmeldungen, manuell erfasste Gäste und transaktionales Audit. Erstellung und explizite
Veröffentlichung erfolgen nur lokal mit globalem beziehungsweise objektbezogenem
`events.manage` und MFA. Selbstanmeldung ist für aktive gebundene Mitglieder
bei veröffentlichten Terminen innerhalb des tatsächlichen Zielgruppenrechts
verfügbar. `events.read_member` erlaubt Mitgliedstermine, `events.read_board`
erlaubt Vorstands- und Mitgliedstermine; Vorstand benötigt MFA, keine Ableitung
aus Rollennamen. `events.manage` allein erlaubt keine internen Inhalte.
Berechtigte Verwaltung kann Mitglieder manuell bestätigen und Überbuchungen ausdrücklich
freigeben. Änderungen sperren zunächst die bestehende RoleControl-Zeile und
anschließend die jeweils beteiligten Datensätze; die Terminzeile serialisiert
Kapazitätsentscheidungen. Die Wartelistenreihenfolge ist `created_at, pk`; nach
Abmeldung und erneuter Anmeldung beginnt die Wartezeit neu. Ein gesenkter
Grenzwert verändert bestätigte Anmeldungen nicht. Selbst- und Verwaltungsabmeldung
und Kapazitätserhöhung rücken bei freiem Platz FIFO nach; Gäste zählen zur
Kapazität, auch bei Überbuchung. Automatische Übergänge und tatsächliche Deltas
werden auditgeschützt festgehalten. Für Nachrückungen und Absagen wird ein
verschlüsselter, beim Versand erneut geprüfter Outbox-Auftrag pro Mitglied
innerhalb derselben Transaktion erzeugt; ausschließlich verifizierte synthetische
Empfänger. Für interne Termine prüft ein eigener frischer Grant-/Objektscope-
Check die aktuelle Berechtigung vor Einreihung und unmittelbar vor Versand;
privilegierte Rechte setzen ein eingerichtetes MFA-Gerät voraus. Das ist keine
Sitzungs- oder MFA-Bestätigung und erteilt keinen Zugriff auf geschützte Inhalte.
Die generische Nachricht enthält weder Titel noch Teilnehmerliste. Veraltete
Anmeldungsstände und entzogene Grants entwerten frühere Aufträge.
Selbstanmeldung benötigt ein aktives gebundenes Konto; die separate manuelle
Verwaltungsaktion kann auch ein aktives Offline-Mitglied erfassen. FIFO gilt
für automatisches Nachrücken; eine ausdrückliche manuelle Vorziehung oder
Überbuchung ist eine protokollierte Auftraggeberausnahme, kein FIFO-Automatismus.

Fehlt ein sicherer synthetischer Zustellkanal, entsteht stattdessen eine
objektbezogen autorisierte Aufgabe für persönliche, telefonische oder postalische
Mitteilung. Gäste bei Terminabsage erhalten dieselbe Aufgabe. Erst ein
ausdrücklicher Nachweis mit Zustellweg, Hinweis, Akteur und Zeitpunkt erledigt sie;
überholte Aufgaben bleiben auditierbar. Der Task-Adapter zeigt nur aktuell
berechtigte offene Vorgänge in Navigation und Dashboard.
Terminabsagen und Serienänderungen mit mehr als 50 Betroffenen erzeugen statt
der bisherigen Sperre einen dauerhaften, begrenzt abarbeitbaren
Empfängersnapshot (`EventNoticeBatch`/`EventNoticeBatchItem`) atomar im selben
Fachvorgang. Fachzustand (Absage/Änderung, Audit, Überholung bestehender
Zustellaufgaben) und Snapshot einschließlich Anmeldegeneration, Terminrevision
und Anlass werden gemeinsam committet; ein Abbruch verliert nichts.

### Wiederanlauf für große Änderungen

Die Auslieferung erfolgt später in begrenzten, idempotenten, nach
`(batch, position)` schlüsselgeordneten Schritten (`select_for_update
skip_locked`, eindeutige Position, atomares `processed_at`) über den bestehenden
lokalen Mailworker (`events.batches.schedule_due`) und eine begrenzte,
autorisierte „Verarbeiten“-Aktion in der Zustellarbeitsliste
(`events.batches.process_authorized`). Spätere Abmeldungen, weitere
Serienänderungen und entzogene Rechte entwerten veraltete Einträge
(Generation, Terminrevision, Objekt-/Zielgruppen-/MFA-Prüfung unmittelbar vor
Einreihung); Warteschlangenüberlauf lässt Einträge offen statt sie als erledigt
zu markieren, ein Crash oder paralleler Wiederanlauf erzeugt weder doppelte
Zustellaufträge noch doppelte Auditzeilen. Offene Verarbeitung ist zusätzlich zu
den manuellen Zustellaufgaben in der gemeinsamen Aufgabenregistrierung sichtbar
(`website.portal` zählt beides) und mit frischer Objekt-, Zielgruppen- und
MFA-Prüfung erreichbar. Keine automatischen externen Sendungen, keine
Klartext-Inhalte in Logs. Migration `events.0012` legt die beiden
Snapshot-Tabellen an und ergänzt `ManualNotice.occasion_at`, damit eine vor der
Auslieferung erfolgte tatsächliche Zustellung mit dem zuverlässigen
Snapshot-Zeitpunkt statt des späteren Materialisierungszeitpunkts nachweisbar
bleibt. Benachrichtigungen bei manueller Bestätigung/Abmeldung und elektronische Gästenachrichten (nur bei synthetisch hinterlegter Gast-E-Mail; sonst manuelle Zustellaufgabe) sowie optionale Erinnerungen je Termin sind am 18.12.2026 ergänzt. Die Outbox nutzt nur lokale Testzustellung, keine Live-SMTP-Freigabe. Auditwerte sind geschützte Fachdaten, keine technischen Logs.
Die Teilnehmerprojektion ist auf je 100 bestätigte Mitglieder, Gäste und
gegebenenfalls Wartende begrenzt und kennzeichnet Abschneidung; sie ist noch
keine paginierte Oberfläche. Nur aktive gebundene Mitglieder oder für den Termin
autorisierte Verwaltung erhalten bestätigte Namen, nur Verwaltung die fremde
Warteliste. Das Portal liegt unter `/verwaltung/termine/`, die Zustellarbeitsliste
unter `/verwaltung/termine/zustellung/`. Anlegen, Veröffentlichen, eigene
An-/Abmeldung, Absage, Gästeaufnahme, Mitgliederanmeldung und
Kapazitätsänderung sind erste UI-Pfade. Die Mitgliedersuche beachtet zusätzlich
den aktuellen Mitgliederdaten-Scope und nutzt den gemeinsamen Live-Listenhelfer
mit regulärem GET-Fallback. Öffentliche Suche und Details liegen unter
`/termine/`, der ausschließlich öffentliche ICS-Feed unter
`/termine/kalender.ics`; bei mehr als 500 Terminen antwortet er mit Fehler statt
einen unvollständigen Kalender auszugeben.

Migrationen `events.0001`–`0004` legen ausschließlich neue Kalenderdaten an;
`accounts.0024` erweitert den festen Rechtekatalog ohne Grants und verweigert
Rückmigration, solange neue Rechte zugewiesen sind.
`0002` ergänzt den Abmeldestatus und eine Revisionsnummer für die
Versandprüfung. Kein Seed und keine Änderung bestehender Mitgliederdaten.
Rückmigration nach Nutzung könnte Kalenderdaten verlieren und benötigt eine
gesonderte Daten-/Freigabeprüfung. Die Verwendung von RoleControl serialisiert
derzeit sämtliche Kalenderwrites mit anderen geschützten Schreibdiensten;
Auswirkungen auf Last und Wartezeiten sind noch nicht gemessen.

`events.0005` ergänzt stabile Serienidentität und eindeutige Positionsnummern;
`events.0006` erhält den Outbox-Zustand für manuelle Ersatzaufgaben.
`events.0007` versioniert geänderte Termine, `0008`/`0010` speichern den
Feed-Digest und deduplizieren Ausstellungsvorgänge, `0009` ergänzt Frequenz
und Seriengrenze. Alte Seriengrenzen bleiben unbekannt statt erfunden.
Tägliche, wöchentliche, monatliche und jährliche Serien erfordern genau eine
Begrenzung (Anzahl oder Enddatum), maximal 100 Termine und Berliner Ortszeit.
Monatlich fällt ein fehlender Tag auf den Monatsletzten, danach gilt wieder
der ursprüngliche Tag; jährlich wird der 29. Februar in Nichtschaltjahren
zum 28. Februar und im nächsten Schaltjahr wieder zum 29. Februar.
Nicht existierende Ortszeiten werden abgelehnt; doppelte benötigen eine
ausdrückliche Wahl. Titel, Ortszeiten, Datumsverschiebung, Zielgruppe und
Kapazität sowie Veröffentlichung/Absage unterstützen Einzeltermin, diesen
und folgende oder alle zukünftigen Termine. IDs und vergangene Termine bleiben
erhalten; vor dem UI-Schreibvorgang wird eine auf historisch sichtbare und
verwaltbare Vorkommen begrenzte Revision erneut geprüft. Änderungen an
sichtbaren, aber nicht betroffenen Vorkommen veralten ein Formular nicht;
verborgene Ziele und fehlende historische Einsicht in das gewählte Vorkommen
werden fail-closed abgelehnt. Betroffene bestätigte und wartende Mitglieder erhalten einen
geschützten Outbox-Auftrag oder eine manuelle Aufgabe; Gäste eine manuelle
Aufgabe. Absagen und Änderungen mit mehr als 50 Betroffenen erzeugen einen
dauerhaften Empfängersnapshot, der begrenzt und wiederanlauffähig über den
bestehenden Mailworker beziehungsweise die autorisierte Zustellaktion
abgearbeitet wird (siehe oben). Abgesagte Vorkommen werden nicht nachträglich
geändert.

Persönlicher ICS-Feed: Ausstellung, Erneuerung und Widerruf erfordern eine
gültige MFA-Portalsitzung und CSRF. Der Link hat kein zeitliches Ablaufdatum,
ist nur einmal sichtbar und wird ausschließlich als Digest gespeichert.
Eine wiederholte Ausstellungskennung erzeugt keinen weiteren Token. Abrufe
prüfen Konto, aktuelle Mitgliedsbindung, verifizierte eindeutige Adresse,
MFA-Gerät und aktuelle objektspezifische Grants; der Feed selbst ist die
vom Owner genehmigte eng begrenzte MFA-Ausnahme, kein anderer Endpunkt erhält
dadurch Zugriff. Kein Teilnehmerverzeichnis, kein Secret in Auditdaten;
lokale Django-Logfilter, konfigurierte Caddy-/Gunicorn-Logs und no-store /
no-referrer sind Teil des Schutzes. Vorgelagerte externe Proxys und echte
Kalenderclients sind vor Freigabe separat zu prüfen.

Migration `events.0011` bindet neu ausgestellte Links an die aktuelle
MFA-Epoch und Geräteidentität. Bereits vorhandene Links ohne nachweisbare
Bindung bleiben ungültig und müssen nach MFA-Bestätigung neu ausgestellt
werden; es erfolgt kein spekulativer Backfill. Gerätewechsel, Recovery und
andere Epoch-Erhöhungen entwerten Links dauerhaft. Die bestehende Prüfung auf
ein geeignetes Mitgliedskonto mit eindeutiger verifizierter E-Mail bleibt
unverändert. Der Kalender bietet die Verwaltung nur bei erfüllten
Voraussetzungen und bestätigter MFA-Sitzung an.

Nach Sicherheitsreview prüfen Mitgliedsbestätigung und Verwaltungsabmeldung
den aktuellen Mitgliedsobjektscope erneut im transaktionalen Fachdienst.
Gast-UUID-Konflikte werden auch bei konkurrierender Neuanlage sicher behandelt.
Absage-Mails bleiben nach Terminbeginn zustellbar. Fehlgeschlagene, widerrufene
oder abgelaufene Mailaufträge erzeugen über den vorhandenen zugeordneten
Zustellvorgang eine sichtbare manuelle Aufgabe; angenommene Mails bleiben auch
nach Outbox-Bereinigung als angenommen erkennbar. Keine automatische Wiederholung.

## Noch umzusetzen und nachzuweisen

### Korrekturen nach unabhängigem Review #49 (19.12.2026)

Entwicklungsstand `feature/49-calendar-remediation`, Basis `2629cc7`. Die unabhängige Prüfung hat die Korrekturen bestätigt; es wurden keine verbliebenen harten Produkt-, Datenleck- oder Restore-Blocker innerhalb der lokalen Anwendungsgrenzen reproduziert. Vollständige Abnahme und menschliche Freigabe bleiben davon getrennt.

- **Historische Sichtbarkeit:** Für die gesamte Historie eines Vorkommens gilt dessen strengste bisherige Zielgruppe. Das gilt auch für die Serienansicht, offene und dokumentierte Zustellungen, Zähler, manuelle Verarbeitung und Korrekturen. Ein Wechsel zu öffentlich gibt geschützte Namen, Titel und Nachweise nicht frei. Für aktuell bestätigte Teilnehmende gilt weiterhin die eigenständige, oben beschriebene Teilnehmerregel. `events.0016` prüft den Verlauf innerhalb der ausgebenden SQL-Anweisung, nach Audit-ID unter der bestehenden Schreibserialisierung. Fehlende Anlage, lückenhafte oder widersprüchliche Zielgruppenwechsel, abweichender Endstand oder Revisionszahl sperren die Historie auch bei Zeitgleichheit. Allgemeine Serienänderungen ohne Zielgruppenwechsel halten dies ab jetzt explizit fest. Für frühere allgemeine Änderungen ohne positive Evidenz bleibt die Historie gesperrt; keine erfundene Rückbefüllung. Reine Titeländerungen sind gesondert identifizierbar. Die verborgene `expected_audit`-Revision wird ausschließlich aus historisch sichtbaren und verwaltbaren Vorkommen gebildet; geprüft werden die tatsächlich betroffenen Ziele. Änderungen an anderen sichtbaren Vorkommen oder verborgenen Vorkommen veralten ein sichtbares Formular nicht, während Änderungen am Ziel und jeder Versuch auf einem nicht historisch sichtbaren Ziel fail-closed scheitern. Für das gewählte, historisch nicht sichtbare Vorkommen bleibt die Serienseite lesend. Betriebsgrenzen siehe [ADR-0021](adr/0021-calendar-history-and-mail-fence.md).
- **Durable Absage/Serienänderung bei voller Outbox:** Absage und Serienänderung mit ≤ 50 Betroffenen rollen bei voller Warteschlange nicht mehr zurück; der Rest wird als dauerhafter Snapshot gesichert. `QueueFull` ist als eigener Fehlertyp von Konfigurations-/Empfängerfehlern getrennt — nur die volle Warteschlange wird zurückgestellt, Konfigurationsfehler werden zur manuellen Aufgabe statt irreführend wiederholt.
- **Einzelaktionen bei voller Outbox:** Bestätigung, Abmeldung und FIFO-Nachrücken einschließlich Kapazitätserhöhung legen je eine manuelle Zustellaufgabe mit Audit an.
- **Alte Änderungsbatch-Gastaufgaben:** Nach einer Absage werden Gast-Einträge aus einem früheren Änderungs-Snapshot überholt statt materialisiert.
- **Rotation:** `events.0015` ergänzt `EventNoticeBatchItem.deferred_at` (nullable). Sortiert wird nach letztem erfolglosem Versuch bzw. Erstellungszeit des Stapels, dann Stapel, Position und ID. Bei jedem erfolglosen Versuch rückt der Eintrag wieder nach hinten. Damit werden auch später zu manuellen Aufgaben gewordene Empfänger erneut geprüft.
- **Batchliste/Scope-Konsistenz:** Sammelzustellungen erscheinen nur dann in Arbeitsliste und Zähler, wenn alle offenen Einträge im aktuellen Scope liegen.
- **Erinnerungen:** Vor dem Limit werden tatsächliche Fälligkeit je Vorlauf und fehlender gemeinsamer Datensatz für Anmeldung, Generation, Terminrevision und Erinnerungsversion geprüft. Bis zu 100 Kandidaten, maximal 50 neue Verpflichtungen je Durchlauf. Bei ungültigem Mail-Ursprung entsteht einmalig eine manuelle Aufgabe. Bei voller Queue bleibt die Erinnerung bis zum Beginn für spätere Läufe fällig.
- **Zustellnachweis-Korrektur fail-closed:** Die erwarteten Werte (`expected_*`) sind **verpflichtend**; fehlende Werte und zwischenzeitliche Änderungen werden abgewiesen (Konflikt statt stillem Überschreiben).
- **Restore/Upgrade:** `notifications.0003`/`0004` sperren neuerliche Auftragserzeugung, Übernahme, Versand und automatische Abarbeitung. Der lokale Restore startet nur die Anwendung. Kontrollierter Wiederanlauf und technische Grenzen: [lokale Anleitung](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade) und [Betrieb](OPERATIONS.md). Keine Produktionsfreigabe.
- **Migrationen 0014–0016/Rückmigration:** Die Rückmigrationssperre greift bereits am Beginn von `events.0016` und zusätzlich am Ende von `events.0015` (Rückreihenfolge zuerst), bevor Historienfunktion, `deferred_at` oder Erinnerungsfelder abgebaut werden. Bei vorhandenen Terminen oder Erinnerungen bricht ein Rollback auf `events.0013` ohne Schemaänderung ab; leere Kalendertabellen bleiben rückmigrierbar. Die Tabellen werden dazu exklusiv gesperrt. Django/PostgreSQL führen jede Migration in einer eigenen Transaktion aus; ein späterer Rollback kann nicht rückwirkend vor `events.0016` schützen. Künftige nach `0016` eingefügte Migrationen benötigen denselben frühen Guard oder eine separate geprüfte Rückmigrationsstrategie. Direkte SQL-Änderungen oder manipulierte Migrationsverläufe sind nicht abgesichert. Ausgangspunkt für den Upgrade-Pfad ist der gemergte Stand `events.0014`/`notifications.0002`. Unveröffentlichte Zwischenstände mit einer anderen Spaltendefinition in `0015` vor einer Migration separat prüfen.

Browser-Nachprüfung 19.12.2026 (isolierter synthetischer Stack `127.0.0.1:8765`, Migrationen bis `events.0016`/`notifications.0004`, synthetische Daten): Termin- und Serienansicht ohne globalen horizontalen Überlauf bei 1280 px, 360 px und 640-px-Reflow; Änderungsprotokoll per Tastatur geöffnet. In der eingeschränkten Serienansicht fehlten Änderungsformulare und der historische Vorstandstitel im Protokoll; der aktuelle öffentliche Termin blieb sichtbar. Bei der Zustellnachweis-Korrektur wurde ein veralteter Formularstand mit sichtbarer Konfliktmeldung abgewiesen; eine aktuelle Korrektur zeigte Erfolgsstatus und neuen Audit-Eintrag. Screenshots: `/tmp/opencode/remediation-event-detail-desktop.png`, `remediation-series-restricted-audit-desktop.png`, `remediation-notices-desktop.png`, `remediation-notice-conflict-desktop.png`, `remediation-notice-corrected-desktop.png`, `remediation-notices-360.png`, `remediation-series-360.png`, `remediation-event-detail-640-reflow.png` und `remediation-restricted-event-audit-desktop.png`. Ein nativer 200-%-Browserzoom ließ sich mit dem Browse-Werkzeug nicht einstellen; geprüft wurde der 640-px-Reflow. Nativer Zoom, vollständige Rollen-/Fehl-/Rennmatrix und ein vollständiger Compose-Backup-/Restore-Lauf bleiben offen; keine Produktions- oder Releasefreigabe.

Am 18.12.2026 ergänzt: gemeinsame Auditdarstellung (Termin- und Seriendetail mit Shared-Component und Pagination), Korrektur dokumentierter Zustellnachweise (Grund, atomarer Audit-Vorher/Nachher-Verlauf, keine Löschung), Benachrichtigungen/Erinnerungen (`events.0013`/`0014`, optionale Erinnerung mit Versionsschutz bei Vorlaufänderung, Gast-E-Mail optional, manuelle Bestätigung/Abmeldung), typisiertes CMS-Linkziel (`event:<uuid>`, `action:calendar`) und Task-Registry-Regressionstests. Ein unabhängiger Review fand keinen Security-/Autorisierungsblocker; der gefundene Reminder-Dedup-Fehler bei Vorlaufänderung wurde behoben und getestet. Der aktuelle Serien-Ausnahmenumfang genügt laut Owner-Entscheidung 18.12.2026. Die Feed-/Securityprüfung des persönlichen Feeds wurde unabhängig durchgeführt (keine reproduzierbaren Blocker; MFA-Epoch-Bindung anschließend gehärtet). Unabhängige Gesamtprüfung und vollständige Browserabnahme des finalen Kandidaten stehen noch aus.
Ein nach Einreihung entzogener Empfänger-Grant verhindert den Mailversand;
der zugeordnete offene Zustellvorgang wird danach zur manuellen Aufgabe. Bereits
abgelaufene Pending-Aufträge werden auch bei angehaltenem Worker als offen
erkannt; ein manueller Nachweis setzt den Auftrag transaktional auf abgelaufen.
Wer konkret eine Aufgabe im gemeinsamen Task-Register erhält und wann diese
erlischt, ist mit der Umsetzung jedes tatsächlichen Arbeitsablaufs festzulegen;
keine Platzhalterzählung. Insbesondere muss Benachrichtigung über Beförderung,
Absage oder manuelle Eintragung über die Outbox und etwaige ausstehende Aktionen
über den Task-Registry-Vertrag nachgewiesen werden. Die Zustellarbeitsliste wurde
lokal mit synthetischen Daten bei 1366 und 360 Pixeln geöffnet; ein Nachweis
wurde erfasst und der Leerzustand beobachtet. Screenshots:
`/tmp/opencode/event49-desktop.png`, `/tmp/opencode/event49-mobile-fixed.png`.
Tastatur, Zoom, Fehlermeldungen, lange Daten und weitere Rollen sind noch nicht
vollständig visuell abgenommen. Die Kalenderliste wurde bei 1366 und 360 Pixeln
geöffnet, die Gastaufnahme im Browser mit synthetischen Daten ausgeführt;
`/tmp/opencode/event49-calendar-desktop.png`, `event49-calendar-mobile-fixed.png`
und `event49-detail-mobile.png`. Weitere Zustände der Kalender-UI bleiben offen.
Die öffentliche Übersicht wurde mit synthetischen Daten bei 1366 und 360 Pixeln
geöffnet; Live-Suche, Leerzustand und Zurücksetzen wurden beobachtet. Eine
doppelte öffentliche Navigation wurde dabei korrigiert. Screenshots:
`/tmp/opencode/event49-public-desktop-fixed.png`,
`/tmp/opencode/event49-public-mobile-fixed.png` und
`/tmp/opencode/event49-public-empty-mobile.png`.
Die Mitgliedersuche, Kapazitäts- und Abmeldeaktionen sind noch nicht im Browser
geprüft. Insbesondere Tastatur/Zoom, schnelle Eingabe, verzögerte/fehlgeschlagene
Antworten, widerrufene Rechte, No-JS und lange Daten bleiben offen.
Serie anlegen, monatliche Datumsregel, Veröffentlichung, Titeländerung sowie
Ausstellen und Widerruf des persönlichen Abos wurden lokal mit synthetischen
Daten im Browser ausgeführt. Beim Test wurde ein `Origin: null`-CSRF-Konflikt
durch zu weit gefasstes `no-referrer` behoben; das Ausgabeergebnis allein trägt
`no-referrer` und enthält keine weiteren POST-Formulare. Screenshots ohne
Abo-Token: `/tmp/opencode/event49-series-create-desktop.png`,
`/tmp/opencode/event49-series-create-mobile.png`,
`/tmp/opencode/event49-series-edit-mobile.png`,
`/tmp/opencode/event49-feed-settings-desktop.png` und
`/tmp/opencode/event49-feed-settings-mobile.png`. Vollständige Browserabnahme,
insbesondere sämtliche Rollen, Zoom, Fehl- und Rennzustände, bleibt offen.

Vor Abnahme unter anderem PostgreSQL-Negativ-, Scope-, MFA-, Widerrufs-,
Parallelitäts-, Überbuchungs-, Kapazitätsabbau-, Audit-, DST-, Serien-,
Feed- und Datenschutztests sowie begrenzte Query-Wachstumstests durchführen.
Aktuelle Tool- und Versionsdokumentation vor Integration neuer Bibliotheks-APIs
prüfen. Browser-Evidenz 18.12.2026 (isolierter synthetischer Stack `127.0.0.1:8765`, synthetische Konten/Gastdaten, Migrationen bis `events.0014` angewandt):
Termin-Detailseite bei Desktop- und 360-px-Ansicht ohne globalen horizontalen Überlauf geprüft; Erinnerungsformular, Gast-E-Mail-Feld und Änderungsprotokoll sichtbar. Änderungsprotokoll per Tastatur (Fokus + Enter) geöffnet; Einträge mit Vorher/Nachher und Grund kontrolliert. Dokumentierte Nachweise enthielten eine Korrektur mit Pflichtgrund; die Korrektur wurde im Browser abgeschickt und erzeugte einen neuen Audit-Eintrag „Zustellnachweis korrigiert" mit Vorher/Nachher, Grund und Akteur; kein Mailversand. CMS-Linkpicker zeigte die Gruppe „Termine" und den öffentlichen Termin als Ziel. Screenshots: `/tmp/opencode/event49-audit-desktop.png`, `event49-audit-expanded-desktop.png`, `event49-detail-360-audit.png`, `event49-notices-desktop.png`, `event49-notices-360.png`.
Noch offen bleiben eine vollständige 200-%-Zoomprüfung, weitere Fehler-/Rennzustände und die volle Rollenmatrix der neuen Ansichten.
