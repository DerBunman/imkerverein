# Geräteinventar und Reservierungen (#78)

Implementierungsstand des Issue #78: **Inventar und Reservierungen**. Die
tatsächliche Ausgabe/Rückgabe, Überfälligkeit und Folge-Reservierungssperren
(#87) sind bewusst **nicht** implementiert; der Anschluss ist über die
vorhandenen Permission-Codes `equipment.loan.issue`/`equipment.loan.return` und
die getrennten Modelle offen gehalten.

## Umfang

- Neue Django-App `equipment` mit zwei URL-Bäumen:
  - `/konto/geraete/` (Mitgliederbereich, Namespace `equipment`)
  - `/verwaltung/geraete/` (Verwaltung, Namespace `equipment_admin`)
- Neues privilegiertes, objektbezogenes Recht `equipment.reservation.manage`
  (Ressource `equipment`), Migration `accounts.0025`. Bestehende Codes
  `equipment.inventory.manage`, `equipment.loan.issue`, `equipment.loan.return`
  bleiben unverändert. Keine Erweiterung bestehender Verwaltungsrechte.
- Portal-Navigation, Dashboard-Aufgaben-Registry und lokales Icon (`wrench`).

## Datenmodell

Alle Zeitstempel UTC, Anzeige Europe/Berlin. UUID-Primärschlüssel, `PROTECT`
Fremdschlüssel, CheckConstraints und Indizes. PostgreSQL-GiST-Ausschluss
(`btree_gist`) verhindert sich überschneidende **bestätigte** Reservierungen
desselben Geräts auch bei parallelen Schreibzugriffen.

| Modell | Felder / Invarianten |
|---|---|
| `EquipmentType` | Name (case-insensitive eindeutig, nicht leer), Beschreibung, `max_loan_days` nullable (1..3650), Revision |
| `EquipmentAsset` | Typ (PROTECT), Inventarnummer (case-insensitive eindeutig), Zustand, Zubehör, Standort, Status available/maintenance/retired, `status_reason` (bei maintenance/retired nicht leer), `max_loan_days` nullable Override, Revision |
| `Reservation` | Gerät + Mitglied (PROTECT), `[starts_at, ends_at)` mit `starts < ends`, Status requested/confirmed/rejected/cancelled, Quelle member/steward, Entscheidungs-/Stornierungsfelder gepaart, Revision. ExclusionConstraint auf `(asset, TSTZRANGE '[)')` bei `status='confirmed'` |
| `ReservationExtension` | Reservierung, `proposed_end`, Status requested/approved/rejected/superseded, höchstens eine offene pro Reservierung (partieller UniqueConstraint) |
| `EquipmentAudit` | append-only; `type`/`asset`/`reservation` (mindestens eines), Akteur, Aktion, `details`-JSON-Allowlist mit historischen Typ-/Inventarnummer-/Namens-Snapshots, optionaler Bezug `communicated_change` |
| `EquipmentNotice` | Zustellpflicht/Aufgabe: Reservierung, gebundener Entscheidungs-Audit `decision`, optionale `extension`, `decision_revision`, `kind`, `recipient_kind` member/steward, Status pending/done/superseded, eindeutiges `mail_event`, `mail_state` (terminaler Mailverlauf), gepaarter Abschlussnachweis |

Wirksame Höchstleihdauer: Asset-Override, sonst Typ, sonst unbegrenzt
(`selectors.effective_max_loan_days`). Ausmusterung (`retired`) ist endgültig;
`maintenance -> available` ist möglich.

## Berechtigung und Scope

- `equipment.inventory.manage`: global oder scoped auf Typ- oder Asset-UUID.
  Typ-Neuanlage nur global; Asset-Neuanlage global oder Typ-Scope; Typ-/Asset-
  Bearbeitung im passenden Typ-/Asset-Scope.
- `equipment.reservation.manage`: global oder scoped auf Typ-/Asset-UUID. Für
  Entscheidungen und Offline-Erfassung wird zusätzlich der Objekt-Scope des
  Mitglieds über `members.read`/`members.manage` geprüft; Borrower-Daten sind
  nur dann sichtbar.
- Normale Mitglieder nutzen den Mitgliederservice **ohne** privilegiertes Recht,
  aber nur als aktive, gebundene, leihberechtigte Mitglieder. Die Navigation
  und der direkte Zugriff prüfen diese Kontobindung unabhängig von
  `profile.read_own`; eine requestübergreifende oder versteckte Request-
  Autorisierungsprojektion wird nicht verwendet.
- Alle Schreibvorgänge sind `deny-by-default`, unter `RoleControl`-Sperre,
  mit frischer Rollen-/Objekt-/MFA-Prüfung und erwarteter Revision serialisiert.
  Einzelgeräte-Scopes dürfen die eigene Inventarseite bearbeiten, sehen die
  Typauswahl jedoch nur mit dem aktuellen Typ und dürfen keine Geräte anlegen.
  Scopes, direkte Daten-/Detailprojektionen und Navigation prüfen außerhalb
  eines aktiven Render-Scopes bei jedem Aufruf frisch; Widerruf, MFA-Verlust
  und Mitgliedschaftsende wirken dort auch im selben GET/HEAD-Request. Die
  gemeinsame Portal-Navigations-/Aufgabenprojektion wird innerhalb genau einer
  synchronen Anzeigeoperation (Dashboard-Ansicht mit Navigation) als bewusst
  lesender Snapshot gebündelt und danach verworfen; sie wird nicht auf dem
  Request gespeichert, nicht zwischen Requests oder async Tasks geteilt und
  begründet keine Schreib- oder Objektrechte. Innerhalb dieses Render-Scopes
  werden öffentliche Frischprüfungen nicht nachträglich in den Snapshot
  gespiegelt; künftige Aufrufer dürfen dort keine Autorisierungsänderung
  erwarten oder Mutationen ableiten. Außerhalb des Scopes bleiben alle
  Frischprüfungen des Vertrags unverändert.
- Entscheidungen binden das konkrete Objekt und eine geprüfte `outcome`-Auswahl
  (`approve`/`reject`); Verlängerungsentscheidungen müssen zur Reservierung
  gehören. Formularfehler bleiben am gebundenen Formular sichtbar (HTTP 400).
- Bestätigen, Verlängern und Verlängerungsgenehmigungen prüfen frische
  Mitgliedschafts-Eligibility (explizit `True`), Gerätestatus und Zeitregeln
  unter derselben Sperre. Abgelehnt werden dürfen offene Anfragen/Verlängerungen
  auch nach Ablauf, um Aufgaben fail-closed abschließen zu können; eine
  Genehmigung ist dann ausgeschlossen. Storno- und Änderungs-POSTs tragen die
  erwartete Revision der Reservierung und überschreiben keine zwischenzeitliche
  Verlängerung.
- **Zeitregeln (synthetisch, B06 nicht abschließend abgenommen):** Anfragen
  müssen zukünftig beginnen und enden; eine offene Anfrage ist nach Beginn
  nicht mehr bestätigbar. Eigene und verwaltende Stornierungen sind nur vor
  Beginn zulässig. Eine Verlängerung ist für bestätigte Reservierungen bis vor
  dem bisherigen Ende beantragbar und entscheidbar (also auch während eines
  laufenden Zeitraums), abgelaufen nicht mehr. Eine Genehmigung bleibt an
  aktuelle Eligibility, freien Zeitraum, verfügbares Gerät, Höchstdauer und
  Revision gebunden. Die offene Owner-/B06-Klärung zu Leihfristen und
  Verlängerung bleibt vor Produktivfreigabe bestehen.

### Ausleihberechtigung (`equipment.eligibility`)

`equipment_loans_eligible` wird ausschließlich aus einer **genehmigten**
`MembershipTypeVersion` am heutigen Tag aufgelöst; nur explizit `True` berechtigt.
`False`/`NULL`/ungeklärte Policy und fehlende aktive Mitgliedschaft/Status
bedeuten „nicht berechtigt". Keine Seeds, keine automatischen Grants, keine
Änderung von Bestandstypen.

## Services (`equipment.services`)

Alle Dienste sind transaktional und unter `RoleControl` serialisiert:

- Inventar: `create_type` (global), `update_type`, `create_asset`,
  `update_asset`, `set_asset_status` (maintenance/available/retired mit Grund
  und Zustand; `retired` endgültig).
- Reservierungen: `request_reservation` (Mitglied), `create_offline_reservation`
  (Gerätewart, beide Scopes + Mitgliedsscope), `confirm_reservation`,
  `reject_reservation`, `cancel_reservation` (Gerätewart mit Grund),
  `cancel_own_reservation` (Mitglied, vor Beginn, bestätigt/offen).
- Verlängerungen: `request_extension` (Mitglied eigen oder Gerätewart im Scope),
  `decide_extension` (nur Gerätewart). Genehmigung prüft Gerät verfügbar, freien
  Zeitraum und aktuelle Höchstdauer atomar unter Sperren + ExclusionConstraint.
- Mitteilungen: `record_manual_notice` (Abschluss mit Nachweis),
  `record_inventory_communication` (Offline-Nachweis zu einer Bestandsänderung).

Bestätigung nur bei zukünftigem freiem Zeitraum + `available` + frischer
Eligibility + aktueller Höchstdauer + erwarteter Revision. Unbestätigte Anfragen
blockieren den Zeitraum nicht. Parallele Bestätigungen/
Verlängerungen: genau eine gewinnt, die andere erhält einen sauberen
Validierungsfehler (keine Teiltransaktionen); `QueueFull` rollt die fachliche
Aktion nicht zurück.

## Benachrichtigungen (`equipment.notifications`)

Entscheidungen (Bestätigung/Ablehnung, Verlängerungsgenehmigung/-ablehnung)
benachrichtigen das Mitglied:

- sicherer Online-Mailkanal + Queue/Transport ok → durable Outbox-Mail (neue
  feste deutsche Templates HTML+Text, Link auf die eigene Reservierungsseite)
  über die gemeinsame Outbox-/Fence-/Retry-Semantik;
- sonst (Offline/NULL/ungültig/QueueFull/Konfigfehler) → genau eine manuelle
  Aufgabe für den Gerätewart (`recipient_kind="member"`, ohne `mail_event`).

Jede `EquipmentNotice` ist an den konkreten Entscheidungs-Audit, die Revision,
die optionale Verlängerung und eine eindeutige `mail_event`-UUID gebunden.
Dadurch bleiben mehrere Verlängerungsentscheidungen derselben Reservierung
einzeln unterscheidbar. Die manuelle Arbeitsliste zeigt nur aktuelle,
tatsächlich handlungsbedürftige Aufgaben: abgelaufene Pending-Aufträge werden
als Handlungsbedarf sichtbar und beim Abschluss fenced kontrolliert beendet;
bereits versandte Aufträge sind auch nach Metadaten-Purge (`mail_state="sent"`)
nicht manuell abschließbar. Status-, Revisions-, Event-, Entscheidungs- und
Verlängerungsbindung sowie `expected`/`decision` verhindern Replay und
fremde/veraltete Abschlüsse. Der Abschluss nimmt die Outbox-Sperre in
derselben Reihenfolge wie `maintain()`, prüft den Job erneut und ist idempotent
geschützt.

Mitglieder-Stornierung einer bestätigten Reservierung protokolliert und legt eine
Gerätewart-Aufgabe an (`recipient_kind="steward"`, `kind="cancellation"`).
Ältere offene Aufgaben werden beim Storno überholt. `delivery_guard` sperrt
die finale Zustellprüfung und den Transport unter `RoleControl`; Storno,
Verlängerung und andere Fachschreibvorgänge können daher nicht zwischen
Prüfung und Versand committen. `delivery_allowed`/`_cancel_unavailable` und die
Restore-Fence bleiben erhalten; keine Doppelversendung oder unendliche Retries.
Mail-Kinds: `reservation_confirmed`, `reservation_rejected`,
`reservation_cancelled`, `extension_approved`, `extension_rejected`.

## Bestandsänderungen und CMS-Link

- Mitglieder sehen im geschützten Portal eine paginierte Liste tatsächlicher
  Bestandsereignisse (Neuanlage, Statuswechsel, relevante Stammdatenänderung)
  mit Typ-/Inventarnummer-Snapshot und Zeitpunkt. Sie enthält keine Notizen,
  Empfängerdaten, Zustände oder freien Standorttexte. Für Mitglieder ohne
  Portalzugang legt der Gerätewart eine Aufgabe an und dokumentiert die
  tatsächlich erfolgte Offline-Information mit Nachweis. Echte Massenmail,
  Empfängerlisten und automatische Versandaktionen sind bewusst nicht Teil
  dieser Umsetzung; die konkrete Mitgliederinformation zu §12 bleibt als
  offener Prozess-/Ownerpunkt vor Produktivfreigabe dokumentiert.
- Ein gemeinsames, typisiertes CMS-Ziel `equipment:catalog` wird nur für
  interne/Vorstandsinhalte und ausschließlich bei aktuell aktiv gebundenem
  Mitglied aufgelöst. Öffentliche Inhalte erhalten keine Auflösung und keinen
  Rückschluss auf Mitgliedsdaten; die Zielberechtigung wird durch den Link nie
  erweitert. `news_projection.VALIDATION_VERSION` wurde wegen der erweiterten
  Zielprüfung auf `v2:` erhöht.
- Der freie Standort ist ein administratives Feld. Mitgliederkatalog und
  Gerätedetail geben weder Standort noch freien Zustand aus; nur Typ,
  Inventarnummer, Beschreibung, Zubehör, Status, verfügbare Belegungen und
  Höchstdauer werden projiziert. Die Admin-Ansicht bleibt berechtigt und zeigt
  diese Felder.

## UI

Mitgliedsbereich: Katalog mit Status und belegten Zeiträumen (keine fremden
Namen, auch nicht versteckt), Anfrageformular (Berlin-Ortszeit inkl. DST über
`events.local_time`), „Meine Reservierungen", Detail mit Storno/Verlängerung;
nicht berechtigte Typen werden erklärt. Verwaltung: Typ-/Geräteverwaltung,
Statuswechsel, Reservierungsarbeitsliste mit Filter/Suche/Pagination und
Task-Filter `?erweiterungen=1`, Offline-Erfassung mit berechtigter
Mitgliedersuche (native GET), Detail mit gebundenen Aktionen und Audit sowie
manuelle Mitteilungs- und Bestandsänderungsaufgaben. Gemeinsame
Portal-Komponenten (`portal_icon`, `status_inline`, `empty_state`,
`portal_pagination`, `audit_entries`, `form_fields`) werden wiederverwendet.
Mitgliederkatalog und Detail sind als Seiten mit 20 Geräten und je höchstens
drei der nächsten belegten Zeiträume (plus Hinweis „weitere") in SQL begrenzt;
dasselbe Limit gilt für die Detailseite.

Das Änderungsprotokoll speichert historische Typ-/Inventarnummer-Snapshots,
den Mitgliedsnamen zum Ereigniszeitpunkt und den konkreten Entscheidungs-/
Änderungsbezug. Ein Audit-Eintrag zeigt keine nachträglich umbenannten
aktuellen IDs/Namen anstelle der historischen Fakten. Aktuelle Akteursnamen
werden wie in den bestehenden Modulen nur über die aktuelle Mitglieds-Scope-
Bindung aufgelöst (`members.audit_history.actor_labels`); ohne diese Sicht
bleibt die stabile Konto-Kennung `Konto #id` ohne E-Mail oder Fremdnamen.
Bei eigener Mitgliederaktion bleibt der historische Name-Snapshot mit der
Konto-Kennung erhalten. Audit-Zugriffe prüfen die aktuelle Inventar-/
Reservierungs-/Mitglieder-Scope-Bindung und geben keine ungebundenen
Reservierungsdaten aus.

## Aufgaben-Registry

Vier privilegierte, scoped Zähler auf `equipment_admin`: offene Anfragen,
offene Verlängerungen, handlungsbedürftige Mitteilungen und unquittierte
Bestandsänderungen. Die gemeinsame Portal-Navigationsprojektion erkennt
vorhandene Geräte-Grants in den ohnehin ausgeführten Grant-Abfragen; nur bei
vorhandener Berechtigung wird die autoritative Scope-Projektion einmal
gebündelt aufgelöst und für alle vier Aufgabenquellen geteilt. Ohne Geräte-
Grant entstehen weder Navigations- noch Aufgaben-Zusatzabfragen; Seiten ohne
Berechtigung rendern keine Geräte-Aufgaben oder Filterlinks. Aufgabenlinks
zeigen direkt auf die gefilterte Arbeitsliste (`?status=requested`,
`?erweiterungen=1`, Mitteilungen, Bestandsänderungen). Keine Autorisierung aus
Zählern; Widerruf, MFA-Verlust und Mitgliedschaftsende werden bei der nächsten
Prüfung frisch ausgewertet.

## Tests

`tests/integration/website_cms/test_equipment.py` deckt Inventar-Scope (global/
Typ/Asset/fremd/MFA), Berechtigung (True/False/NULL/inaktiv/offline),
Verfügbarkeit/Privatsphäre, Anfrage/Entscheidung/Ablehnung/Storno (vor/nach
Beginn, eigen/fremd), Verlängerung (Dauer/Überschneidung/Ausmusterung),
echte parallele Konkurrenz, Ausmusterung bestehende sichtbar, Audit-Deltas,
Mail/QueueFull/manuelle Aufgaben, Task-Zähler/Navigation und Query-Wachstum.
`tests/integration/website_cms/test_equipment_regressions.py` reproduziert auf
PostgreSQL alle Review-Befunde: Typ-/Asset-Scope per HTTP (Liste, Detail,
Bestätigung, Inventarformular, Widerruf/MFA), frische Autorisierung mit echtem
Grant-Widerruf/MFA-Verlust/Mitgliedschaftsende im selben GET-Request für
Access, Selektoren, `render_navigation_permissions`,
`render_membership_allows`, `pending_tasks`, `navigation_context` und
Aufgaben, falsche Extension-Objekte
und ungültige Outcomes, abgelaufene/begonnene Zeiträume, NULL/false Eligibility
und Statuswechsel, stale Revisionen, Worker-gegen-Storno unter gemeinsamem
`RoleControl`-Lock (unabhängige Connections, Lock-Timeout), echte
GiST-Überschneidung und Rollback, getrennte Mitteilungsaufgaben, Replay- und
Bound-Data-Schutz, abgelaufene Jobs, Versand/Purge und Restore-Quarantäne,
Aufgaben-Scope/Nullzustand, Audit-Akteur-Auflösung ohne unberechtigte
Offenlegung, eindeutige Formular-IDs in der Reservierungsdetailansicht,
UI-Tasks/CMS-/Katalogdatenschutz sowie Query-Wachstum (1→9 Zeilen konstant).
`tests/integration/test_equipment_migration.py` prüft auf befüllter isolierter
PostgreSQL den Up-Downgrade, beide Grant-Guards (Direkt und Rolle), Belegdaten-
fail-closed-Schutz, Erhalt von Altbestand und gemeinsame `btree_gist`-
Schemafragen. `tests/integration/test_authorization_matrix.py` ist um den
neuen Code ergänzt.

## Migrationen und Rollback

- `accounts.0025` erweitert nur die feste Auswahl; der Reverse-Guard läuft
  **vor** dem Entfernen der Constraints und prüft Direkt- und Rollengrants auf
  `equipment.reservation.manage`. Sind solche Grants vorhanden, failt der
  Rollback atomar ohne Teilabbau.
- `equipment.0001` hängt von `accounts.0025` ab, legt `btree_gist` nur per
  `CREATE EXTENSION IF NOT EXISTS` an und entfernt es beim Rückbau **nicht**
  (gemeinsam genutzt von anderen Exclusion-Constraints). Sein vorgeschalteter
  Reverse-Guard prüft Grants und sämtliche Gerätedaten, bevor DDL läuft.
- Die gemeinsame `btree_gist`-Erweiterung bleibt erhalten; getestet mit befüllten
  synthetischen Typ-/Geräte-/Audit-/Grant-Daten und erneutem Upgrade.

## Offene Punkte / Grenzen

- B06 (Leihfristen, Verlängerung, Defekt/Verlust, Folge-Reservierung, Offline-
  Mitglieder, transaktionale Verfügbarkeit) ist weiterhin nicht abschließend
  owner-abgenommen. Die oben dokumentierten Zeitregeln sind sichere
  Implementierungsentscheidungen, keine Release-Abnahme.
- Die Mitteilung von Bestandsänderungen an Mitglieder ohne Portalzugang bleibt
  ein manuell zu organisierender und zu belegender Prozess. Eine automatische
  Mitglieder-Massenmail wurde wegen offener Empfänger-/Einwilligungs- und
  Betriebsgrenzen nicht implementiert.
- Ausgabe/Rückgabe, Überfälligkeit und Folge-Reservierungssperre bleiben #87.
- Browser-Nachprüfung 19.12.2026 (isolierter synthetischer Stack `127.0.0.1:8765`, Migrationen bis `equipment.0001`/`accounts.0025`): Gerätetyp und Einzelgerät über die Verwaltungsoberfläche angelegt; Mitgliederkatalog, Verfügbarkeit/Anfrage, eigene Reservierungen, Bestätigung, Verlängerungsantrag und -genehmigung, Fehlerzustand bei ungültigem Zeitraum, Änderungsprotokoll per Tastatur sowie Desktop/360-px-Ansichten von Katalog, Reservierung, Gerätedetail und Mitteilungen ohne globalen horizontalen Überlauf geprüft; keine Standort-/Zustandsdaten und keine fremden Namen im Mitgliedskatalog, keine doppelten Formular-IDs. Screenshots: `/tmp/opencode/equip78-type-detail-desktop.png`, `equip78-asset-detail-desktop.png`, `equip78-catalog-desktop.png`, `equip78-reservation-list-desktop.png`, `equip78-reservation-detail-desktop.png`, `equip78-reservation-confirmed-desktop.png`, `equip78-extension-approved-desktop.png`, `equip78-request-error-desktop.png`, `equip78-catalog-360.png`, `equip78-reservation-360.png`, `equip78-asset-360.png`, `equip78-notices-360.png`.
- Noch offen: vollständige Browser-/Tastatur-/Zoom-/Fehlermatrix für alle Rollen und Zustände, Mailpit-/SMTP-Ende-zu-Ende, Produktions-/Restore-/Lastnachweis; keine Releasefreigabe.

## Fachliche Annahmen (bewusst getroffene Minimalentscheidungen)

1. Ausleihberechtigung wird **auch bei Offline-Erfassung und
   Verlängerungsanträgen** geprüft („gleichwertig erfassen" = gleiche fachliche
   Regeln, keine Umgehung des Typ-Flags).
2. Ein Mitglied kann auch eine noch **nicht bestätigte** („sinnvoll offene")
   Reservierung vor Beginn stornieren.
3. Ein Gerätewart kann offene Anfragen und bestätigte Reservierungen **vor
   Beginn** stornieren; der Grund ist dabei Pflicht, benachrichtigt wird das
   Mitglied nur bei einer bestätigten Reservierung. Nach Beginn ist ein Storno
   gesperrt, da #87 die tatsächliche Ausgabe/Rückgabe besitzt.
4. `EquipmentNotice` dient als einheitlicher „Zustellungsbeleg": bei Mail wird
   die Outbox-Job-ID als `mail_event` geführt und der terminale Ausgang als
   `mail_state` erhalten; ohne Mail ist dieselbe Zeile die manuelle Aufgabe.
5. `retired` ist endgültig; eine Reaktivierung ist nur `maintenance -> available`.
6. Abgelehnt werden dürfen überfällige offene Anfragen/Verlängerungen, um die
   Arbeitsliste bereinigen zu können; bestätigt/genehmigt wird nur ein
   zukünftiger freier Zeitraum mit frischer Eligibility.
