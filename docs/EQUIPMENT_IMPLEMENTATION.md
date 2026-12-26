# Geräteinventar, Reservierungen, Ausleihen und Benachrichtigungen (#78/#87/#46/#88)

**Statusnotiz 26.12.2026 (Auftraggeberfestlegung B06):** **Umsetzungsstand 26.12.2026 (inkl. vierter Review-Runde):** B06 ist im Code umgesetzt. Eingeloggte aktive gebundene Mitglieder sehen in Gerätekatalog und Gerätedetail bestätigte aktuelle/zukünftige Reservierungen mit Name, Kontaktangaben und Zeitraum sowie den aktuellen oder letzten Ausleiher mit Name, Anschrift, Wohnort und Kontaktdaten im freigegebenen Rahmen; abgelaufene Reservierungen und ausgeschiedene/archivierte Mitglieder erscheinen ohne volle Kontaktdaten („Kontaktdaten nicht freigegeben“). Ein vom Gerätewart ausdrücklich freigegebener öffentlicher Gerätestandort (`public_location`) wird als „Öffentlicher Standort“ gezeigt; private Standort-/Verbleibsfreitexte (`storage_location`, `return_location`) werden Mitgliedern nicht angezeigt. Ausgabefreitexte (`issue_condition`, `issue_accessories`, `issue_note`) sind nur für den damaligen/originalen Ausleiher bzw. die Verwaltung mit Mitglieds-Scope des damaligen Ausleihers sichtbar; andere sehen einen Hinweis, und das Rückgabeformular übernimmt ohne diesen Scope keine Fremdtexte. Die Weiterverleihung von Mitglied zu Mitglied ist umgesetzt: Der bisherige Ausleiher meldet sie über die Ausleihdetailseite per Web; der Gerätewart kann eine telefonische Meldung erfassen. Das neue aktive, ausleihberechtigte Zielmitglied bestätigt oder lehnt die Übernahme unter „Weiterverleihungen“ ab; kann es nicht online bestätigen, dokumentiert der Gerätewart die tatsächlich erklärte Übernahme mit Pflicht-Nachweis („Offline-Übernahme durch Gerätewart dokumentieren“), danach bleibt die separate Gerätewart-Entlastung erforderlich. Bestätigungen/Entscheidungen binden Leih-ID, aktuelle Rückgabefrist und Revision; eine Friständerung (z. B. genehmigte Verlängerung) setzt offene Bestätigungen auf `pending` zurück und verlangt eine erneute Bestätigung. Der Gerätewart bestätigt die Entlastung oder lehnt mit Grund ab. Die Verantwortung wechselt erst mit der Gerätewart-Bestätigung, die Rückgabefrist bleibt unverändert, offene Erinnerungen/Verlängerungsanträge des bisherigen Ausleihers werden überholt und weitere Erinnerungen sind an den aktuellen Ausleiher gebunden (erledigte Erinnerungen des Altausleihers blockieren eine neue Erinnerung an den neuen Ausleiher im selben Zyklus nicht). Verantwortungsintervalle werden auch bei A→B→A korrekt getrennt; Altausleiher behalten ihre eigene Entlastungs-/Vergangenheitsansicht, neue Ausleiher sehen keine fremden früheren Transferversuche/Notizen, die Verwaltung sieht je nach Mitglieds-Scope ggf. redigierte Historien, und eine offene Weiterverleihung wird nur mit beiden Mitglieds-Scopes angezeigt/entschieden. Portal-Aufgaben: „Offene Geräteübernahmen“ für das Zielmitglied (Link `/konto/geraete/weiterverleihungen/`) und „Offene Weiterverleihungs-Entlastungen“ für den Gerätewart (gescoped, Link `/verwaltung/geraete/ausleihen/?weiterverleihungen=1`); ohne vollständige Mitglieds-Scopes beider Beteiligter (globaler Scope genügt) entsteht keine Zählung; die Geräteverwaltungsübersicht bleibt unter `/verwaltung/geraete/`. Die Verwaltungsliste filtert über „Nur entscheidbare Weiterverleihungen“ (`?weiterverleihungen=1`) und zeigt nur aktive Ausleihen mit entscheidbarer angenommener Übernahme und beiden Mitglieds-Scopes (identisch zur Zählerlogik); wartende Übernahmen erscheinen beim Zielmitglied, im Ausleihdetail und in der Telefonerfassung. Das Ausleihdetail zeigt Telefonerfassung, Offline-Bestätigung, Entscheidung und Historie; die Migration `0006_b06_transfer_due_binding` setzt offene Bestätigungen als Automatik mit Migrationsherkunft (`actor=None`, `automatic_migration=True`) zurück, nicht mit dem früheren Meldekonto als Akteur. Die früheren Abschnitte mit anonymisierter Mitgliederansicht oder pauschal sichtbaren Standort-/Verbleibsfreitexten beschreiben den historischen Implementierungsstand und sind durch diesen Umsetzungsstand abgelöst. Offen bleiben die weiteren Leihfrist-/Verlängerungs-, Defekt-/Verlust-/Entschädigungsfragen, formale Freigaben und die lokale Browser-/Screenshot-Abnahme.

### Review-Fixes B06 (26.12.2026)

- **Mitgliedertransparenz und Kontaktgrenzen:** `equipment.selectors` projiziert für eingeloggte aktive gebundene Mitglieder nur Name, Anschrift, Ort, Telefon/Mobil und E-Mail (keine Geburtsdaten, Mitgliedsnummern, Bank- oder Loginmetadaten). Bestätigte Reservierungen werden nur aktuell/zukünftig mit Zeitraum angezeigt; bei abgelaufenen Reservierungen, ausgeschiedenen oder archivierten Mitgliedern bleiben Name (soweit vorhanden) und Zeitraum sichtbar, die vollen Kontaktdaten werden jedoch als „Kontaktdaten nicht freigegeben“ unterdrückt. Der aktuelle Ausleiher erscheint mit Name und nur bei aktiver Mitgliedschaft mit Kontaktdaten; der letzte Ausleiher wird nur bei aktivem Mitglied angezeigt. Fehlende Kontaktdaten bleiben „nicht gepflegt“. Die Projektion ist stabil gegen zwischenzeitlich stornierte Reservierungen (keine positionsbasierte Fehlpaarung) und liest keine versteckten Zustands-/Notizfelder.
- **Gerätestandort/Verbleib:** Diese Aussage ist durch die dritte Review-Runde abgelöst: Mitgliedern wird ausschließlich das eigene Feld `public_location` als „Öffentlicher Standort“ gezeigt, niemals die privaten Freitexte `storage_location` oder `return_location`. Die dritte Review-Runde steht unten.
- **Weiterverleihung und Offline-Bestätigung:** `LoanTransfer` (`equipment.0004_b06_loan_transfers`, Reverse-Guard bei vorhandenen Transferdaten) verlangt einen aktiven, ausleihberechtigten Ziel-Ausleiher (B03-Ruhen-Flag sperrt), höchstens eine offene Weiterverleihung je Ausleihe und bindet an Revision/Ausleihe/Ausleihstatus. Web- und Telefonmeldung wechseln die Verantwortung erst mit `decide_loan_transfer` (Bestätigung durch Zielmitglied bei Status `accepted` erforderlich; Ablehnung mit Grund; Abbruch durch Altausleiher oder Gerätewart). `confirm_loan_transfer_offline` dokumentiert eine tatsächlich erklärte Übernahme durch Gerätewart (beide Mitglieds-Scopes und Leih-Scope erforderlich) mit Pflicht-Nachweis (`confirmation_note`, „Nachweis der Übernahme (z. B. Telefonat, Rückruf, Zustimmung)“, Bestätigung „Offline-Übernahme ausdrücklich dokumentieren“); der Status wechselt nur auf `accepted` (`confirmed_offline=True`, Audit/`LoanEvent transfer_offline_confirmed`), die separate Entlastungsentscheidung bleibt fail-closed erforderlich. `equipment.0005_b06_review_hardening` ergänzt `confirmed_offline`/`confirmation_note` samt DB-Constraint, bindet Erinnerungen über `EquipmentNotice.member` und schützt Rückbau bei Offline-Bestätigungen oder doppelten Erinnerungszyklen.
- **Mitgliedsgebundene Erinnerungen:** Erinnerungs-Slots, Unique-Constraints und Scheduler-Abfragen binden an `loan` + `member` + Fälligkeitszyklus; die Migration backfillt `EquipmentNotice.member` aus historischen Reservierungs-/Ausleih-/Weiterverleihdaten (genehmigte Übernahme mit `decided_at`). Beim Wechsel werden offene Erinnerungsaufträge/Verlängerungsanträge des Altausleihers überholt (wartende Outbox-Jobs terminal `cancelled` mit `loan_unavailable`), und erledigte Erinnerungen des Altausleihers blockieren eine neue Erinnerung an den neuen Ausleiher im selben Zyklus nicht.
- **Historien- und Scope-Filterung:** Mitglieder sehen nur Weiterverleihungen und Leihereignisse, die sie als Beteiligte betreffen (`from_member`/`to_member`, eigene Verantwortungsspanne); neue Ausleiher sehen keine fremden früheren Transferversuche/Notizen, Altausleiher behalten ihre Entlastungs-/Vergangenheitsansicht ohne spätere Ereignisse des neuen Ausleihers. In der Verwaltung sind Ausleihdetail, Weiterverleihungen, Offene-Entscheidung, Ereignis-/Audit-Historie und Akteursnamen an die frischen Mitglieds-Scopes beider Beteiligter gebunden; fehlt ein Scope, werden Namen/Notizen/Gründe redigiert oder ausgeblendet, und offene Weiterverleihungen sind ohne beide Member-Scopes weder sichtbar noch entscheidbar. `equipment.0005` ist additiv mit Reverse-Guard; die Tests `test_equipment_transfers.py`, `test_equipment_transfers_migration.py` und Regressionsfälle in `test_equipment.py`/`test_equipment_loans*.py` decken die Grenzen ab. Offen bleiben lokale Browser-/Tastatur-/Zoom-Abnahme der neuen Bereiche, formale Freigaben und die weiteren B06-Restfragen (Leihfrist/Verlängerung, Defekt/Verlust/Entschädigung).

### Dritte Review-Runde B06 (26.12.2026)

- **Öffentlicher Gerätestandort:** `equipment.0007_equipmentasset_public_location` ergänzt `EquipmentAsset.public_location` (optional, max. 200 Zeichen). Das Inventarformular zeigt das Feld „Öffentlicher Standort (Mitgliederansicht, optional)“; Getter/Owner-Validierung und Audit erfassen Änderungen wie andere Stammdaten, private `storage_location` bleibt getrennt. Mitgliederkatalog und -detail zeigen nur bei gesetztem Wert „Öffentlicher Standort“ (Detail zusätzlich „Vom Gerätewart ausdrücklich für Mitglieder freigegebene Standortangabe.“) und niemals private `storage_location`-/`return_location`-Freitexte, Notizen oder inneren Zustand. Die Verwaltung sieht den privaten Lagerstandort/Verbleib weiter im Inventar bzw. Ausleihdetail.
- **Ausgabefreitexte und Reservierungs-Scope:** `issue_free_text_visible`/`issue_note_visible` sind nur für das Mitglied wahr, das zum damaligen/originalen Ausleiher gehört (erster Transfer-`from_member` bzw. `Loan.member_id`), sowie in der Verwaltung nur, wenn der frische Mitglieds-Scope des damaligen Ausleihers vorliegt (`visibility.allows`). Andere Mitglieder sehen statt der Ausgabedetails den Hinweis „Historische Freitexte nur für den damaligen Ausleiher sichtbar.“; eingeschränkte Verwaltung sieht „Historische Freitexte nur im Mitglieds-Scope des damaligen Ausleihers sichtbar.“. Das Rückgabeformular übernimmt Vorbelegungen aus `issue_condition`/`issue_accessories` nur bei sichtbarem Ausgabefreitext, sonst leer (keine Fremdtexte). Die verknüpfte Originalreservierung ist im Verwaltungs-Ausleihdetail nur mit Reservierungs-Scope **und** Mitglieds-Scope des Reservierungsmitglieds sichtbar; sonst erscheint nur der Hinweis „Verknüpfte Reservierung (nur mit Reservierungsberechtigung sichtbar)“.
- **Bindung der Weiterverleihung an Leih-ID, Frist und Revision:** `equipment.0006_b06_transfer_due_binding` ergänzt `LoanTransfer.due_at` (Backfill/Migration prüft offene Transfers fail-closed; bereits akzeptierte Bestätigungen werden bei Fristbindung zurückgesetzt und als Automatik mit Migrationsherkunft auditiert: `actor=None`, `details.automatic_migration=True`, `migration="0006_b06_transfer_due_binding"`, nicht mit dem früheren Meldekonto als Akteur). `accept_loan_transfer`, `reject_loan_transfer_by_target`, `confirm_loan_transfer_offline` und `decide_loan_transfer` prüfen die übermittelte Leih-ID gegen die Transferbindung, die aktuelle Frist (`due_at`) und die erwartete Revision; abweichende Fristen/IDs/Revisionen scheitern fail-closed. Eine genehmigte Verlängerung/Friständerung setzt offene Weiterverleihungen per `_invalidate_open_transfers_for_due_change` zurück: `accepted` wird wieder `pending`, Bestätigungsdaten/Offline-Nachweis werden geleert, Revision erhöht und `loan_transfer_due_changed` auditiert; eine erneute Bestätigung ist erforderlich. Formulare (Mitglied und Verwaltung) senden die versteckte Leih-ID mit.
- **A→B→A-Verantwortungsintervalle:** `selectors.member_responsibility_intervals` berechnet chronologische, nicht überlappende Intervalle je Mitglied; `member_loan_extensions`, Leihhistorie und Entlastungsansicht filtern danach. Bei A→B→A erhält A zwei getrennte Intervalle, B ein dazwischenliegendes; spätere Ereignisse des jeweils anderen Verantwortlichen bleiben ausgeblendet.
- **Portal-Aufgaben:** Registrierte Aufgaben `equipment-member_transfers` (Titel „Offene Geräteübernahmen“, Route `equipment:my_transfers` = `/konto/geraete/weiterverleihungen/`, Beschreibung „Übernahme einer Weiterverleihung bestätigen oder ablehnen.“) und `equipment-loan_transfers` (Titel „Offene Weiterverleihungs-Entlastungen“, Route `equipment_admin:loan_list` mit `?weiterverleihungen=1`, Beschreibung „Bestätigte Übernahmen prüfen und Entlastung entscheiden.“). Die Gerätewart-Zählung zählt nur akzeptierte Transfers aktiver, im Geräte-/Mitglieds-Scope sichtbarer Ausleihen und verlangt die vollständigen Mitglieds-Scopes beider Beteiligter (globale Member-Scopes genügen); ohne sie keine Zählung. Der Filter `?weiterverleihungen=1` („Nur entscheidbare Weiterverleihungen“) nutzt dieselbe Bedingung (aktive Ausleihe, Status `accepted`, beide Mitglieds-Scopes) und zeigt daher dieselben entscheidbaren Fälle wie der Zähler; wartende Übernahmen (`pending`) erscheinen beim Zielmitglied, im Ausleihdetail und in der Telefonerfassung. Zähler sind keine Autorisierung. Die Geräteverwaltungsübersicht bleibt unter `/verwaltung/geraete/`.
- **Migrationen/Tests:** `equipment.0006`/`0007` sind additiv; `0007` hat keinen Reverse-Guard, `0006` migriert historische Fristen aus `LoanEvent`/`Loan.due_at` und erzeugt `loan_transfer_due_changed`-Audits als Automatik mit Migrationsherkunft (`actor=None`, `automatic_migration=True`, `migration="0006_b06_transfer_due_binding"`, nicht früheres Meldekonto als Akteur). Die Regressionsfälle stehen in `tests/integration/website_cms/test_equipment_transfers.py` (`test_transfer_confirmation_binds_due_date_loan_and_revision`, `test_return_transfer_chain_keeps_non_overlapping_responsibility_windows`, `test_linked_reservation_time_requires_original_member_scope`, `test_explicit_public_location_is_shown_while_private_storage_stays_hidden`, `test_portal_tasks_for_member_takeover_and_steward_relief`, `test_migration_due_audit_displays_automatic_migration_and_keeps_historical_ids`). Offen bleiben lokale Browser-/Screenshot-Abnahme der neuen Hinweise/Formulare, formale Freigaben und die B06-Restfragen.

### Vierte Review-Runde B06 (26.12.2026)

- **Aufgabenliste und Zähler:** Der Filter `?weiterverleihungen=1` heißt in der Ausleihliste „Nur entscheidbare Weiterverleihungen“ und zeigt ausschließlich aktive Ausleihen mit Status `accepted` und frischem Mitglieds-Scope beider Beteiligter; das ist dieselbe Bedingung wie die Gerätewart-Zählung. Wartende Übernahmen (`pending`) erscheinen beim Zielmitglied unter „Offene Geräteübernahmen“, im Ausleihdetail und in der Telefonerfassung. Der Übersichtsbutton „Offene Weiterverleihungen“ verlinkt weiterhin auf denselben Filter.
- **Migrationsaudit:** Die Migration `0006_b06_transfer_due_binding` setzt bereits akzeptierte Bestätigungen beim Frist-Backfill auf `pending` zurück und schreibt `loan_transfer_due_changed` mit `actor=None`, `details.automatic_migration=True` und `migration="0006_b06_transfer_due_binding"`. Die Historie zeigt „Automatische Migration“ und führt die frühere Bestätigung im Details-Snapshot; das frühere Meldekonto wird nicht als ausführender Akteur eingesetzt.

Implementierungsstand des Issue #78: **Inventar und Reservierungen**. Die
tatsächliche Ausgabe/Rückgabe, Verlängerung, Überfälligkeit und
Folge-Reservierungssperren wurden anschließend in #87 ergänzt (siehe
[#87 Geräteausgabe, Rückgabe und Leihhistorie](#87-geräteausgabe-rückgabe-und-leihhistorie));
die #78-Funktionen und Invarianten bleiben unverändert erhalten. Der
Owner-freigegebene Integrationsbatch #46 + #88 ergänzt Benachrichtigungs-
einstellungen, die Gerätewart-Übersicht, konfigurierbare Rückgabeerinnerungen
sowie gescopte CSV-Exporte und Audit-Regressionen.

## #46 Benachrichtigungseinstellungen

- **Pflichtmitteilungen** sind nicht abbestellbar und unabhängig von
  Präferenzen: Konto/Sicherheit (Einladung, Anmeldeerinnerung, Antrags- und
  E-Mail-Wechsel-Bestätigung), Zahlung/Beiträge (Abrechnung, Korrektur,
  Zahlungserinnerung), Leihpflichten/Gerätevertrag (Reservierungs- und
  Leihausgabe, Rückgabe, Verlängerungsentscheidungen, Fälligkeits- und
  Überfälligkeitserinnerungen) sowie gesetzliche/Vereinspflichten
  (insbesondere Völkermeldung). Transaktionale Terminbestätigungen, -absagen,
  -änderungen, -entfernungen und Wartelisten-Nachrückungen bleiben
  Pflichtantworten auf die eigene Anmeldung.
- **Optionale Kategorien** sind `Termine` und `News` (die frühere Kategorie
  `Rundschreiben` ist mit #48 als Pflichtmitteilung entfallen).
  Sie sind standardmäßig **aktiv** (Owner-Entscheidung 2026-12-22) und im
  eigenen Konto abbestellbar. Die eigenen Einstellungen werden ausschließlich
  im angemeldeten Bereich unter `/konto/benachrichtigungen/` (Navigation
  „Mein Konto → Benachrichtigungen“) mit CSRF-Schutz, Revisionsprüfung,
  Änderungsprotokoll und ohne öffentlichen Abmeldelink verwaltet. Eine
  bestätigte Anmeldung kann eine optionale Terminerinnerung auslösen, solange
  die Kategorie nicht abbestellt ist; eine explizite Abbestellung wird
  gespeichert und beachtet. Die Pflichtantworten (Bestätigung, Absage,
  Änderung, Entfernung, Nachrücken) bleiben davon getrennt und werden nicht
  als optionale Erinnerungen ausgegeben.
- Optionale E-Mails gehen nur an eine aktuell verifizierte, eindeutig
  zugeordnete Konto-Adresse eines aktiven gebundenen Mitglieds
  (`notifications.preferences.optional_delivery_allowed`). Ungeeignete,
  geteilte, unverifizierte oder unklare Adressen erhalten keine optionale
  Mail. Termin-Erinnerungen prüfen die Präferenz beim Planen und erneut vor
  dem Versand (Widerruf bricht wartende Aufträge ab und bleibt auch bei einem
  Verbindungsfehler-Retry atomar wirksam); die Option bleibt für
  künftige Terminankündigungen vorbereitet. News-Präferenzen sind schon jetzt
  gespeichert und getestet, der tatsächliche Versandpfad folgt mit #33 und
  muss dieselbe zentrale Gate-Funktion verwenden. Rundschreiben (#48) sind
  Pflichtmitteilungen ohne Opt-in; `notifications.0006` entfernt die frühere
  Rundschreiben-Spalte, ohne Zeilen oder Ereignisse zu löschen.
- Migration `notifications.0005_notification_preferences` legt
  `NotificationPreference` (eindeutig je Konto, Revision) und das
  append-only `NotificationPreferenceEvent`-Audit an; der Reverse-Guard
  verweigert den Rückbau bei vorhandenen Präferenz- oder Auditdaten.

## #88 Gerätewart-Übersicht, Erinnerungen, Export und Audit

- **Übersicht** `/verwaltung/geraete/` bleibt die bestehende
  Verwaltungsübersicht und wird zur Gerätewart-Übersicht erweitert. Sie zeigt
  innerhalb der frischen Geräte-Scopes die Kennzahlen verfügbar, reserviert,
  verliehen, überfällig, Wartung/defekt und ausgemustert („defekt“ bleibt
  Status `maintenance` mit Grund/Zustand; kein neuer Gerätestatus), eine
  Suche-/Statusfilter-Tabelle mit Pagination sowie bevorstehende Rückgaben
  (aktive Ausleihen, früheste Fälligkeit zuerst, 10 je Seite). Belegung wird
  anonymisiert aus den Geräte-Scopes abgeleitet: Ein tatsächlich verliehenes
  oder reserviertes Gerät wird nie allein deshalb als „verfügbar“ gezählt,
  weil der Ausleiher außerhalb des Mitglieds-Scopes liegt. Fehlen für die
  Beurteilung notwendige Leih-/Reservierungs-Scopes, wird der Status
  ausdrücklich als „Belegung nicht sichtbar“ (`unclear`) ausgewiesen und weder
  als verfügbar noch als verliehen/reserviert gezählt. Die Abdeckung wird
  dabei **je Gerät** geprüft: Nur wenn Leih- und Reservierungssicht (oder ein
  globales Recht) dieses Gerät abdecken, darf es „verfügbar“ sein; gekreuzte
  Scopes (z. B. Leihrecht nur Gerät A, Reservierungsrecht nur Gerät B) führen
  für beide Geräte zu `unclear`, auch in CSV-Filter und Kennzahlen. Die Suche folgt der
  Feldfreigabe: Typ und Inventarnummer sind sichtbar, die
  Inventarbeschreibung wird nur für inventarberechtigte Geräte durchsucht.
  Ausleihername und Kontaktdaten erscheinen nur bei aktuellem
  Mitglieds-Objekt-Scope (`members.read`/`members.manage`) und ausschließlich
  als `mailto:`-/`tel:`-Entwurfslinks; es gibt keinen automatischen Versand.
  Ohne Mitglieds-Scope bleiben Ausleiherdaten und Exportformulare ausgeblendet,
  und die Rückgabenliste weist den fehlenden Mitglieds-Scope aus. Links und
  Exportformulare zu Inventar, Export, Einstellungen und Detailseiten werden
  nur bei passender Berechtigung gerendert; Exportformulare übernehmen die
  aktuelle Such-/Status-Auswahl. Kennzahlen sind keine Autorisierung.
- **Rückgabeerinnerungen** laufen über die gemeinsame Outbox bzw. bei
  fehlendem sicherem Kanal als genau eine manuelle Gerätewart-Aufgabe je
  Erinnerung. Standard sind einmalig 24 Stunden vor Fälligkeit
  (`loan_due_soon`) sowie ab Fälligkeit und danach alle 7 Tage
  (`loan_overdue`). Die globalen Werte konfiguriert die berechtigte Verwaltung
  mit globalem Scope eines bestehenden Geräteverwaltungsrechts
  (`equipment.inventory.manage`, `equipment.reservation.manage`,
  `equipment.loan.issue` oder `equipment.loan.return`), MFA, CSRF und Audit unter
  `/verwaltung/geraete/einstellungen/`; validiert
  sind 1–168 Stunden Vorlauf und 1–30 Tage Wiederholung. Die Erinnerungs-
  Slots sind deterministisch (Fälligkeitszyklus + Zeitpunkt) und durch
  `RoleControl`, Lock und Unique-Constraints gegen doppelte oder parallele
  Worker-Läufe gesichert. Auch ohne freigegebenen Mailtransport
  (`transport_ready=False`) erzeugt der Scheduler die manuelle Aufgabe; es
  wird nie automatisch versendet. Eine Vorlauf-Erinnerung (`loan_due_soon`)
  ist nur bis zur Fälligkeit wirksam: danach verschwindet sie aus der
  Arbeitsliste/Zählung, wird beim Erzeugen der ersten Überfälligkeitserinnerung
  überholt und ist nicht mehr manuell abschließbar; es bleibt genau ein
  wirksamer Handlungsbedarf (`loan_overdue`). Verlängerungsgenehmigungen mit
  neuer Fälligkeit überholen offene Erinnerungen und planen den neuen Zyklus
  neu; Rückgaben überholen offene Erinnerungen und beenden weitere Planung.
  Scheduler laufen bounded (Batch-/Zeitlimit), beachten die Restore-Fence und
  die bestehende Worker-Fehlerisolation. Migration `equipment.0003` ist
  additiv und nutzt für die Übernahme bestehender #87-Überfälligkeitsmeldungen
  historische Evidenz aus `LoanEvent` (Erinnerungsereignis bzw.
  Fälligkeitsverlauf zum Erinnerungszeitpunkt) statt der heutigen
  `Loan.due_at`; nur explizit migrationsmarkierte (`legacy_reminder`) gültige
  wartende #87-Alt-Aufträge ohne die neuen Payload-Zeitfelder bleiben über
  einen expliziten Übergang zustellbar. Neue #88-Slots ohne Zeitfelder werden
  abgelehnt; überholte/abgelaufene/unklare Aufträge werden nicht wiederbelebt.
  Der Reverse-Guard verweigert den Rückbau bei neuen Erinnerungs-,
  Einstellungs- oder Export-Auditdaten.
- **Exporte**: CSRF-geschützte POST-Formulare/Endpunkte unter
  `/verwaltung/geraete/export/inventar.csv` (nur `equipment.inventory.manage`
  im Objekt-Scope; Formelschutz, 500 Zeilen/256 KiB, Filter vor Export) und
  `/verwaltung/geraete/export/ausleihen.csv` (nur mit frischem fachlichem
  Leih-Scope UND frischem Mitglieds-Scope für Borrowerdaten; sonst
  fail-closed; nur sichtbare/gescopte Objekte; keine Fremdnamen). GET ist
  lesend und liefert für die Exportendpunkte 405. Zuerst erfolgt die frische
  Autorisierung (403), danach die Filtervalidierung; unbekannte Statusfilter
  werden abgelehnt (fail-closed, keine stille Verbreiterung), bekannte, nicht
  auf den Export anwendbare Übersichtsstatus liefern eine leere, gefilterte
  Datei. Exportformulare übernehmen die aktuelle Such-/Status-Auswahl der
  Übersicht. Die Inventar-CSV trennt `Bestandsstatus` und
  `Belegungsstatus` eindeutig (kein Widerspruch zwischen Filter und
  ausgegebenem Status) und gibt die effektive Höchstleihdauer inklusive
  Typ-Vererbung aus. Jeder erfolgreiche POST-Export wird ohne Suchtext, Datei
  oder personenbezogene Werte in `EquipmentExportRun` (Akteur, Art, Zeilen,
  Spalten-Allowlist, gefiltert/Status) auditiert; es gibt in diesem Batch
  keinen UI-/HTTP-Lesepfad für dieses Audit. Es werden keine neuen
  Permission-Codes eingeführt; Exportformulare erscheinen nur bei Berechtigung;
  Antworten sind `no-store`.
- **Audit**: Änderungsprotokolle bleiben über die bestehenden gescopten
  Audit-Sichten der Typ-/Geräte-/Reservierungs-/Leihdetails geschützt. Eine
  Reservierungsdetailansicht ohne Leih-Scope zeigt keine Leihdaten/-links und
  ohne frischen Mitglieds-Scope des tatsächlichen Ausleihers keine fremde
  Ausleihfälligkeit (nur anonymisierter Belegungshinweis); eine
  Leihdetailansicht ohne Reservierungs-Scope keine Reservierungszeiten;
  Inventar-Audit schließt weiterhin Reservierungs-/Leihbezüge aus. Die
  Negativtests prüfen die Trennung zwischen Typ-, Asset-, Reservierungs- und
  Leih-Scope.

## #87 Geräteausgabe, Rückgabe und Leihhistorie

#87 ergänzt die tatsächliche Ausleihe aufbauend auf #78. Die #78-Inventar-,
Reservierungs-, CMS- und Aufgabenverträge bleiben unverändert gültig; ein
Reservierungseintrag allein ist weiterhin keine Ausleihe.

### Datenmodell #87

- `Loan` (UUID): Gerät (`PROTECT`), Mitglied (`PROTECT`), optionale
  Reservierung (`PROTECT`, eindeutig je Reservierung), Status
  `active`/`returned`, `issued_at`, Pflicht-`due_at`, `returned_at` (nullable),
  `issued_by`/`returned_by`, Zustand/Zubehör/Notiz bei Ausgabe und Rückgabe,
  optionaler Freitext `return_location` (Standort/Verbleib), Revision und
  Zeitstempel. Partieller Unique-Constraint `equipment_loan_one_active_per_asset`
  erzwingt höchstens eine aktive Ausleihe pro Gerät; `due_at > issued_at` und
  gepaarte Rückgabefelder sind DB-Constraints.
- `LoanEvent` (append-only): Aktion (`issued`, `extension_requested`,
  `extension_approved`, `extension_rejected`, `extension_superseded`,
  `returned`, `overdue_reminder`), Akteur (nullable für Automatik), Details/
  Delta und Zeit. Modellseitige `save`/`delete` sperren nach der Anlage
  Änderungen und Löschungen; die Historie bleibt dauerhaft erhalten.
- `LoanExtension`: vorgeschlagene Fälligkeit, Status
  `requested`/`approved`/`rejected`/`superseded`, Antragsteller, Entscheider/
  Grund, Revision; partieller Unique-Constraint erlaubt höchstens eine offene
  Verlängerung je Ausleihe.
- `EquipmentAudit` erhält eine optionale `loan`-Verknüpfung (weiterhin
  mindestens ein Typ-/Geräte-/Reservierungs-/Leihziel) für Ausgabe-, Rückgabe-
  und Verlängerungsentscheidungen. `EquipmentNotice` erhält optionale
  `loan`-/`loan_extension`-Verknüpfungen; Reservierungsmeldungen bleiben
  unverändert gebunden, Leihmeldungen binden an Ausleihe/Entscheidung/
  Verlängerung, die einzelne Überfälligkeitserinnerung ohne Entscheidungs-Audit
  mit partiellem Unique-Constraint je Ausleihe (durch #88 auf
  Fälligkeitszyklus/Intervall-Slots erweitert).
- Bestehende GiST-Exclusion für bestätigte Reservierungen bleibt erhalten.
  Ausgabe und Verlängerung prüfen bestätigte Reservierungen unter derselben
  `RoleControl`-Serialisierung; ein Reservierungskonflikt bei der Ausgabe ist
  nur mit ausdrücklicher Bestätigung möglich und wird im Audit dokumentiert,
  während bestätigte Reservierungen untereinander weiterhin nie überlappen.
- Migration `equipment.0002_equipment_loans` ist additiv (neue Tabellen/Felder,
  Constraint-Erweiterungen) und enthält einen Reverse-Guard, der Rückbau bei
  vorhandenen Leihdaten fail-closed verweigert; `btree_gist` bleibt gemeinsam
  genutzt und wird nicht entfernt.

### Berechtigung und Scope #87

- Es werden **keine neuen Permission-Codes** eingeführt. Die bestehenden
  privilegierten, objektbezogenen Codes `equipment.loan.issue` und
  `equipment.loan.return` (Ressource `equipment`) wirken global oder gescoped
  auf Gerätetyp-/Asset-UUID wie #78.
- `equipment.loan.issue` steuert Ausgabe sowie Antragserfassung/-entscheidung
  für Verlängerungen; `equipment.loan.return` steuert die vollständige Rückgabe.
  Alle Aktionen erfordern zusätzlich den Objekt-Scope des Mitglieds über
  `members.read`/`members.manage`; Borrower-/Leihdaten und Leihhistorie werden
  nur in diesem Scope ausgegeben. Manuelle Leihmitteilungen können mit einem
  der beiden operativen Leih-Scopes zuzüglich Mitglieds-Scope dokumentiert
  werden. Es gibt keine Rechteableitung aus Rollennamen.
- Mitglieder sehen ausschließlich eigene aktive/historische Ausleihen,
  Verlängerungsentscheidungen und die eigene Verfügbarkeit; Katalog und
  Gerätedetail projizieren aktive Ausleihzeiträume ohne Namen, Notizen,
  Zustände oder Standorttexte. Fremde Ausleiher-Identitäten werden nicht
  offengelegt; die Konfliktwarnung im Ausgabeformular nennt nur Zeiträume.
- Writes laufen deny-by-default, unter `RoleControl`-Sperre, mit frischer
  Rollen-/Objekt-/MFA-/Eligibility-/Status- und Revisionsprüfung; parallele
  Ausgaben/Verlängerungen werden zusätzlich durch Constraints und
  Objekt-Locks geschützt.

### Services #87

- `issue_loan`: Ausgabe mit Pflicht-`due_at` (> Ausgabezeitpunkt), wirksamer
  Höchstleihdauer (Asset-Override, sonst Typ, sonst unbegrenzt; bei
  Reservierungsbezug ab Reservierungsbeginn), verfügbarem Gerät, frischer
  Ausleihberechtigung und Mitglieds-Scope. Ohne Reservierung oder mit
  bestätigter, passender, nicht abgelaufener und noch nicht verwendeter
  Reservierung desselben Geräts/Mitglieds; bei Reservierungsbezug muss
  `reservation.starts_at < due_at <= reservation.ends_at` gelten (keine
  stillen Überschreitungen über das Reservierungsende). Bestätigte
  Reservierungskonflikte verlangen `confirm_reservation_overlap=True`; die
  Anzeige/DB-Ladung und das Audit-Payload sind auf ein festes Limit
  (5 Konflikte) begrenzt und erhalten Gesamtzahl sowie `truncated`. Die
  Reservierung bleibt unverändert; offene `ReservationExtension`-Anträge
  werden beim Ausgeben fachlich überholt. Eine verknüpfte Reservierung gilt
  als verbraucht: Storno und Verlängerungsantrag/-entscheidung sind für
  Reservierungen mit beliebigem verknüpften Loan fail-closed gesperrt,
  Verwaltungs-/Mitgliedsdetail zeigen die übernommene Ausleihe statt
  Ausgabe-/Storno-/Verlängerungsaktionen. Eine laufende/überfällige Ausleihe
  sperrt eine neue Ausgabe bis zur tatsächlichen Rückgabe; die nächste
  bestätigte Reservierung bleibt bestehen und löst Aufgaben/Handlungsbedarf
  aus.
  Die Fälligkeitsangabe einer reservierungsbezogenen Ausgabe wird zusammen
  mit dem Reservierungsende im Audit/Ereignis dokumentiert.
- `return_loan`: vollständige Rückgabe nur mit `equipment.loan.return` im
  Geräte- und Mitglieds-Scope, frischer Revision und bestehendem Mitglieds-
  Scope. Dokumentiert Soll-/Ist-Zeitpunkt, Zustand, Zubehör, Notiz und
  optionalen Standort/Verbleib, setzt `returned`/`returned_at`/`returned_by`,
  aktualisiert den Gerätezustand (`asset.condition`) bei nichtleerer
  Zustandsangabe ohne automatische Wartung/Ausmusterung und schreibt
  `LoanEvent`/`EquipmentAudit`/Mitteilung. Keine Teilrückgabe, keine separaten
  Zubehörpositionen, kein Schadens-/Entschädigungsworkflow; offene
  Verlängerungen/Überfälligkeitsaufgaben werden überholt. Rückgabe bleibt bis
  zur tatsächlichen Rücknahme offen.
- Verlängerung: aktives gebundenes Mitglied (oder Gerätewart mit Issue- und
  Mitglieds-Scope für Offline-Mitglieder) beantragt für eine aktive Ausleihe
  vor/nach Fälligkeit eine neue Fälligkeit > aktuellem `due_at` und > jetzt;
  Gesamtdauer ab `issued_at` bzw. bei Reservierungsbezug ab ursprünglichem
  Reservierungsbeginn. Höchstens eine offene Verlängerung je Ausleihe,
  erwartete Revision und Objektbindung. Die Entscheidung ist nur bei aktiver
  Ausleihe, verfügbarem Gerät, frischer Ausleihberechtigung, Höchstdauer und
  ohne Überschneidung mit bestätigter Reservierung möglich (fail-closed);
  Ablehnung mit Grund bleibt auch bei Wartung/fehlender Eligibility möglich.
- `record_manual_notice` unterstützt Leihmitteilungen einschließlich der
  entscheidungslosen Überfälligkeitsaufgabe mit denselben Bindungs-,
  Revisions-, Job- und Abschlussprüfungen wie #78.

### Benachrichtigungen und Überfälligkeit #87

- Neue Outbox-/Mail-Kinds mit festen deutschen HTML-/Text-Templates:
  `loan_issued`, `loan_returned`, `loan_extension_approved`,
  `loan_extension_rejected`, `loan_overdue`. Persönliche Links führen auf
  `/konto/geraete/ausleihen/` (eigene Ausleihen) und enthalten keine fremden
  Daten. Bei sicherem Kanal entsteht eine durable Outbox-Mail über die
  gemeinsame Fence-/Retry-/Restore-Semantik, sonst genau eine manuelle
  `EquipmentNotice`-Aufgabe. `delivery_allowed`, `_cancel_unavailable`
  (`loan_unavailable`) und `retain_terminal_history` sind für die neuen Kinds
  erweitert; die gemeinsame `delivery_guard`-Sperre bleibt aktiv.
- Überfällig ist eine aktive Ausleihe mit `due_at < now`. Der Worker-Scheduler
  `mail_outbox --scheduled` ruft zusätzlich `equipment.reminders.schedule_due`
  auf (bounded, unter `RoleControl`, Restore-Fence beachtet,
  Fehlerisolation wie die übrigen Scheduler). Der ursprüngliche #87-Stand
  erzeugte einmalig eine Überfälligkeitserinnerung; #88 erweitert dies auf
  den konfigurierbaren Vorlauf-/Wiederholungszyklus (siehe oben). Pro
  Erinnerung entsteht genau eine Outbox-Mail bei sicherem Kanal, sonst genau
  eine manuelle Gerätewart-Aufgabe; kein automatischer Versand ohne
  Transportfreigabe.

### UI #87

- Mitglieder: „Meine Ausleihen“ mit aktiv/überfällig/zurückgegeben,
  Ausgabe-/Fälligkeits-/Rückgabedaten, Detailseite mit Verlauf und
  Verlängerungsantrag für aktive eigene Ausleihe; Links aus dem
  Gerätebereich. Katalog/Gerätedetail zeigen aktive Ausleihzeiträume als
  belegte Zeiträume ohne Namen.
- Verwaltung: Ausleih-Arbeitsliste mit Suche/Filter/Pagination
  (`status=active|overdue|returned`, `verlaengerungen=1`), Ausgabeformular mit
  Pflicht-Fälligkeit, Mitgliedersuche im Member-Scope, optionaler bestätigter
  Reservierung, Vorbelegung über „Ausgabe vorbereiten“ und
  Konfliktwarnung mit ausdrücklicher Bestätigung; Detailseite mit
  Rückgabeformular, Verlängerungsantrag/-entscheidung, unveränderlicher
  Leihhistorie (`LoanEvent`) und Änderungsprotokoll. Keine Teilrückgabe-UI.
  Mitteilungsliste unterstützt `?art=leihe`/`?art=reservierung`.
- Aufgaben-Registry/Nav: bestehende #78-Aufgaben bleiben; zusätzlich
  berechtigte, gescopte Zähler für überfällige Ausleihen (`?status=overdue`),
  offene Leihverlängerungen (`?verlaengerungen=1`) und offene
  Leihmitteilungen (`?art=leihe`). Zähler sind keine Autorisierung; Scope,
  Member-Scope, MFA, Widerruf und Nullzustand werden frisch ausgewertet und
  getestet.

### Tests und Grenzen #87

- `tests/integration/website_cms/test_equipment_loans.py` deckt Scope/Rechte/
  MFA/fremd, Eligibility/Offline, Ausgabe ohne/mit Reservierung,
  Fälligkeits-/Höchstdauerregeln inklusive Reservierungsgrenzen
  (`starts_at < due_at <= ends_at`), Konfliktwarnung mit Bestätigung und
  begrenzter Anzeige/Audit (30-Konflikt-Regression), verbrauchte/verknüpfte
  Reservierungen (Sperre für Storno/Verlängerung, überholte
  ReservationExtensions, UI ohne Prepare-/Storno-/Verlängerungsaktionen),
  parallele Ausgabe/Verlängerung, überfällige Sperre mit Folge-Reservierung,
  Rückgabe/Zustand/Standort/Historie/Unveränderlichkeit, Verlängerung
  (Grenzen/Überschneidung/stale/Objektbindung/Offline), Überfälligkeits-
  Scheduler (Mail/Manuell/QueueFull/Restore/Worker-Fehlerisolation),
  Loan-spezifischen Outbox-Retry/Dead-Letter/Retry-Test,
  Portal-/Task-/Nav-/UI-/Identitäts- und Query-Wachstumstests
  (`admin_index`, `loan_create` und weitere #87-Routen mit festen Budgets sowie
  Dashboard-Budget ≤75 mit realistischem Equipment-/Loan-Grant-Setup) ab.
  `tests/integration/website_cms/test_equipment_loans_auth.py` prüft die
  Auth-/MFA-Grenzen der neuen Endpunkte mit realem Argon2 (nicht im
  Fast-Fixture-Opt-in).
- `tests/integration/test_equipment_loans_migration.py` prüft auf befüllten
  PostgreSQL-Daten den #78→#87-Upgrade, Erhalt bestehender #78-Daten,
  Constraints/GiST, Reverse-Guard bei Leihdaten und erneuten Upgrade;
  `tests/integration/test_equipment_migration.py` wurde für den historischen
  Modellstand angepasst. Für #46/#88 kommen
  `tests/integration/website_cms/test_notification_preferences.py`,
  `tests/integration/test_notification_preferences_migration.py`,
  `tests/integration/website_cms/test_equipment_dashboard_reminders.py` und
  `tests/integration/test_equipment_reminders_migration.py`,
  `tests/integration/test_equipment_reminder_upgrade_delivery.py` hinzu (Präferenzen,
  Pflicht-/Optional-Gating, Termin-Erinnerungs-Abbestellung/Widerruf, Einstellungen,
  Fälligkeits-/Wiederholungsplanung, Parallelität, manueller Fallback ohne
  Transport, Verlängerung/Rückgabe, Übersicht/Kontaktschutz/CSV-Exporte/
  Audit-Scope, Migrationen). Die Regressionen decken zusätzlich Opt-out/
  erneutes Aktivieren/Worker/manuelle Abschlussprüfung, fremde Ausleihfälligkeit,
  anonymisierte Belegung vs. „nicht sichtbar“, Suchfeldfreigabe,
  Vorlauf-Ablauf, historische Upgrade-Evidenz/Legacy-Auftrag,
  Exportfilter/POST-Exportformulare/GET-405/Audit/effektive Höchstleihdauer ab.
- Der unabhängige Review (GPT-Sol) und eine lokale synthetische
  Browser-Nachprüfung (Desktop/360px, zentrale #87-Abläufe) sind abgeschlossen;
  automatisierte Tests und diese Nachprüfung ersetzen keine vollständige
  Browser-/Tastatur-/Zoom-/Fehlermatrix über alle Rollen und Zustände, keine
  Mailpit-/SMTP-Ende-zu-Ende-Abnahme und keine Freigabe.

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
| `EquipmentAudit` | append-only; `type`/`asset`/`reservation`/`loan`/`loan_extension` (mindestens eines), Akteur, Aktion, `details`-JSON-Allowlist mit historischen Typ-/Inventarnummer-/Namens-Snapshots, optionaler Bezug `communicated_change` |
| `EquipmentNotice` | Zustellpflicht/Aufgabe: Reservierung oder Ausleihe (`loan`) mit optionaler `loan_extension`, gebundener Entscheidungs-Audit `decision`, optionale `extension`, `decision_revision`, `kind` (Reservierungs-/Leih-Kinds), `recipient_kind` member/steward, Status pending/done/superseded, eindeutiges `mail_event`, `mail_state` (terminaler Mailverlauf), gepaarter Abschlussnachweis |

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
  Zielprüfung auf `v2:` und für das Kampagnenziel später auf `v3:` erhöht.
- Der freie Standort ist ein administratives Feld. Nach der B06-Zielregel (Umsetzungsstand 26.12.2026 inkl. vierter Review-Runde, siehe Statusnotiz) zeigen Mitgliederkatalog und -detail ausschließlich den ausdrücklich freigegebenen `public_location` als „Öffentlicher Standort“; private `storage_location`-/`return_location`-Freitexte, der freie Gerätezustand sowie Ausgabefreitexte bleiben der Verwaltung bzw. dem damaligen Ausleiher im Mitglieds-Scope vorbehalten. Ältere Aussagen zur vollständig ausgeblendeten Standortangabe beschreiben den historischen #78-Stand.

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
Bei eigener Mitgliederaktion wird der historische Name-Snapshot ohne
zusätzliche Konto-Kennung als `Name (Mitglied)` angezeigt. Audit-Zugriffe prüfen die aktuelle Inventar-/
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
neuen Code ergänzt. Für #87 kommen `tests/integration/website_cms/test_equipment_loans.py`
und `tests/integration/test_equipment_loans_migration.py` hinzu.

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
- `equipment.0002_equipment_loans` ist additiv und prüft beim Rückbau vor der
  DDL, ob Leihdaten (`Loan`, `LoanEvent`, `LoanExtension`, Leihbezüge in
  Audit/Notice) vorhanden sind; dann failt der Rollback atomar mit
  `loan data`, ohne #78-Daten zu verlieren. Bestehende #78-Notices bleiben
  gültig und werden beim Upgrade erhalten.
- `equipment.0003_reminder_settings_and_intervals` ergänzt Erinnerungsfelder
  an `EquipmentNotice`, `loan_due_soon`/`due_soon_reminder`,
  `EquipmentReminderSettings`, `EquipmentReminderSettingsAudit` und
  `EquipmentExportRun`, erweitert die Unique-Constraints auf
  Zyklus/Intervall und füllt bestehende #87-Überfälligkeitsmeldungen aus der
  historischen `LoanEvent`-Evidenz (Fallback: Fälligkeitsverlauf zum
  Erinnerungszeitpunkt, zuletzt `Loan.due_at`). Der Reverse-Guard verweigert
  den Rückbau bei vorhandenen Einstellungen, Einstellungs-/Export-Audit,
  Fälligkeitserinnerungen, `due_soon_reminder`-Leihhistorie, nicht als
  Legacy markierten #88-Überfälligkeitserinnerungen oder
  mehreren/abweichenden Überfälligkeitserinnerungen; eine einzelne
  bestehende #87-Meldung (`legacy_reminder=True`) bleibt beim Rückbau
  erhalten und wird beim erneuten Upgrade nicht falsch reklassifiziert.
- `notifications.0005_notification_preferences` ist additiv und schützt
  vorhandene Präferenz-/Auditdaten beim Rückbau durch einen Reverse-Guard.

## Offene Punkte / Grenzen

- B06 (Leihfristen, Verlängerung, Defekt/Verlust, Folge-Reservierung, Offline-
  Mitglieder, transaktionale Verfügbarkeit) ist weiterhin nicht abschließend
  owner-abgenommen. Die oben dokumentierten Zeitregeln sind sichere
  Implementierungsentscheidungen, keine Release-Abnahme.
- Die Mitteilung von Bestandsänderungen an Mitglieder ohne Portalzugang bleibt
  ein manuell zu organisierender und zu belegender Prozess. Eine automatische
  Mitglieder-Massenmail wurde wegen offener Empfänger-/Einwilligungs- und
  Betriebsgrenzen nicht implementiert.
- Ausgabe/Rückgabe, Verlängerung, Überfälligkeit und Folge-Reservierungssperre
  sind in #87 umgesetzt; unabhängige Reviews bestätigten keine harten
  Sicherheits-, Transaktions- oder Datenintegritätsblocker mehr. Verbleibende
  P3-Hinweise (technische `Angefragt durch`-Kennung in der bestehenden
  Reservierungsdetailansicht, vollständige Betriebs-/Mailpit-Abnahme) sind
  dokumentiert und nicht releasefreigebend. Die fachlichen #87-Grenzen (keine
  Teilrückgabe, kein Schadens-/Entschädigungsworkflow, Wartung bleibt separate
  Statusaktion, Rückgabe aktualisiert den Gerätezustand bei nichtleerer
  Zustandsangabe) sind dokumentiert.
- Browser-Nachprüfung #87 19.12.2026 (isolierter synthetischer Stack
  `127.0.0.1:8765`, Migrationen bis `equipment.0002`): bestehende bestätigte
  Reservierung über die Verwaltung in eine Ausleihe übernommen, Fälligkeit
  innerhalb des Reservierungszeitraums, Mitgliedsansicht „Meine Ausleihen“,
  Verlängerungsantrag durch Mitglied und Genehmigung durch Gerätewart,
  vollständige Rückgabe mit Zustand/Zubehör/Notiz/Standort; das
  Reservierungsdetail zeigte danach „in eine Ausleihe übernommen“ ohne
  Ausgabe-/Storno-/Verlängerungsaktionen; Leihhistorie und Änderungsprotokoll
  sichtbar. Desktop- und 360-px-Ansichten von Ausleihliste, Ausleihdetail,
  Ausgabeformular, Verwaltungsübersicht und „Meine Ausleihen“ ohne globalen
  horizontalen Überlauf und ohne doppelte Formular-IDs. Screenshots:
  `/tmp/opencode/equip87-loan-detail-desktop.png`,
  `equip87-loan-returned-desktop.png`, `equip87-my-loans-desktop.png`,
  `equip87-loan-list-360.png`, `equip87-loan-detail-360.png`,
  `equip87-member-loans-360.png`, `equip87-loan-create-360.png`,
  `equip87-admin-index-360.png`.
- Browser-Nachprüfung 19.12.2026 (isolierter synthetischer Stack `127.0.0.1:8765`, Migrationen bis `equipment.0001`/`accounts.0025`): Gerätetyp und Einzelgerät über die Verwaltungsoberfläche angelegt; Mitgliederkatalog, Verfügbarkeit/Anfrage, eigene Reservierungen, Bestätigung, Verlängerungsantrag und -genehmigung, Fehlerzustand bei ungültigem Zeitraum, Änderungsprotokoll per Tastatur sowie Desktop/360-px-Ansichten von Katalog, Reservierung, Gerätedetail und Mitteilungen ohne globalen horizontalen Überlauf geprüft; keine Standort-/Zustandsdaten und keine fremden Namen im Mitgliedskatalog, keine doppelten Formular-IDs. Screenshots: `/tmp/opencode/equip78-type-detail-desktop.png`, `equip78-asset-detail-desktop.png`, `equip78-catalog-desktop.png`, `equip78-reservation-list-desktop.png`, `equip78-reservation-detail-desktop.png`, `equip78-reservation-confirmed-desktop.png`, `equip78-extension-approved-desktop.png`, `equip78-request-error-desktop.png`, `equip78-catalog-360.png`, `equip78-reservation-360.png`, `equip78-asset-360.png`, `equip78-notices-360.png`.
- Noch offen: vollständige Browser-/Tastatur-/Zoom-/Fehlermatrix für alle Rollen und Zustände, Mailpit-/SMTP-Ende-zu-Ende, Produktions-/Restore-/Lastnachweis; keine Releasefreigabe.
- Browser-Nachprüfung #46/#88 20.12.2026 (isolierter synthetischer Stack `127.0.0.1:8765`, Migrationen bis `notifications.0005`/`equipment.0003`, synthetische Mitglieder/Geräte): Benachrichtigungsseite unter `/konto/benachrichtigungen/` mit anfänglichem Hinweis bei nicht verifizierter Adresse und nach verifizierter Test-Einladung mit aktivierbaren optionalen Kategorien; Umschalten `Termine` Aus → An → Aus gespeichert und im Änderungsprotokoll sichtbar. Erweiterte Gerätewart-Übersicht `/verwaltung/geraete/` mit Kennzahlen (verfügbar/reserviert/verliehen/überfällig/Wartung-defekt/ausgemustert), Suche/Statusfilter, auf den Member-Scope begrenzter Rückgabenliste mit E-Mail-/Telefonentwurf für das berechtigte Mitglied und ohne Fremddaten für das andere Mitglied sowie POST/CSRF-Exportformularen mit übernommener Such-/Statusauswahl; Browser-POST mit ungültigem Status lieferte 400, gültiger gefilterter Ausleihexport 200 als Attachment. Erinnerungseinstellungen `/verwaltung/geraete/einstellungen/` mit Defaults 24 h/7 Tage, Hinweis auf Grenzen 1–168 h/1–30 Tage und nativem Validierungsschutz gegen ungültige Werte. Desktop- und 360-px-Ansichten ohne globalen horizontalen Überlauf und ohne doppelte Formular-IDs; Screenshots: `/tmp/opencode/equip46-prefs-desktop.png`, `equip46-prefs-360.png`, `equip88-dashboard-desktop.png`, `equip88-admin-index-360.png`, `equip88-settings-desktop.png`, `equip88-settings-error-desktop.png`, `equip88-settings-360.png`. Offen bleiben vollständige Tastatur-/Zoom-/Rollen-/Fehlermatrix, Mailpit-/SMTP-Ende-zu-Ende, Produktions-/Restore-/Lastnachweis; keine Releasefreigabe.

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
