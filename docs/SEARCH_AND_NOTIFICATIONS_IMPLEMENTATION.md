# Zentrale Suche und In-App-Benachrichtigungen (#125)

**Statusnotiz 26.12.2026 (Auftraggeberfestlegung B06):** **Umsetzungsstand 26.12.2026:** B06 ist für Gerätekatalog und Gerätedetail umgesetzt; eingeloggte aktive gebundene Mitglieder sehen dort bestätigte Reservierungen sowie den letzten/aktuellen Ausleiher einschließlich Anschrift/Wohnort/Kontaktdaten. Die zentrale Suche wurde in diesem Paket nicht um Ausleiher-Kontaktdaten erweitert; die nachfolgende Beschreibung der anonymisierten Belegung in Suchtreffern beschreibt weiterhin den aktuellen Such-Adapter und ist kein Widerspruch zur Geräteansicht.

Diese Dokumentation beschreibt die Umsetzung von Issue #125 auf Basis der
Owner-Freigaben vom 2026-12-20 (siehe [`docs/agents/DECISIONS.md`](agents/DECISIONS.md))
und den verbindlichen Verträgen in [`docs/PERMISSION_MODEL.md`](PERMISSION_MODEL.md),
[`docs/UI_GUIDELINES.md`](UI_GUIDELINES.md),
[`docs/PERFORMANCE_GUIDELINES.md`](PERFORMANCE_GUIDELINES.md),
[`docs/MODULE_CONTRACTS.md`](MODULE_CONTRACTS.md), [`docs/DATA_MODEL.md`](DATA_MODEL.md)
und den aktiven Agentenregeln (`AGENTS.md`). Es werden keine neuen Permission-Codes,
keine externen Suchdienste, kein Cache mit fremden Daten, keine Index- oder
PostgreSQL-Erweiterung für die Suche und keine Roadmap-/Gate-Schließung
vorgenommen.

## A. Zentrale PostgreSQL-Suche

### Route und Verhalten

- Read-only-GET-Route `/konto/suche/` (`accounts:search`) im eingeloggten Portal;
  Login-, Session- und MFA-Pflicht wie im übrigen Portal (`mfa.current_account`,
  Weiterleitung zu MFA, falls erforderlich), `never_cache`/`no-store`, kein CSRF
  für GET, POST wird mit 405 abgewiesen. Bei einer MFA-Weiterleitung wird nur der
  Pfad `/konto/suche/` ohne Query in der Session als Rückkehrziel vorgemerkt;
  der Suchbegriff gelangt nicht in die Session.
- `q` wird auf 2–120 Zeichen begrenzt und bereinigt; zu kurze oder leere Eingaben
  führen zu einem leeren Zustand ohne Modulabfragen. Es gibt kein Audit, keinen
  Logeintrag, keine Speicherung und keinen Cache des Suchtexts.
- **Proxy-/Caddy-Redaktion:** Django redigiert `/konto/suche/?…` und
  `/konto/suche?…` in seinen Logs. Zusätzlich filtern die eingecheckten
  Test- und Produktionskonfigurationen (`deploy/ci/Caddyfile`,
  `deploy/caddy/Caddyfile`) im globalen Default-Logger per offiziellem Caddy
  `log`/`format filter`/`regexp`-Filter (`multi_regexp` bei mehreren Regeln je
  Feld) sowohl `request>uri` als auch den `Referer`-Header: **jeder Query-String
  wird vollständig durch `?[redacted]` ersetzt** (nicht nur `q`, sondern auch
  beliebige Parameter wie `supplier`), und sensible Pfad-Token werden
  unkenntlich gemacht: `/konto/einladung/link/<token>/`,
  `/konto/email-aendern/link/<token>/`,
  `/konto/passwort-zuruecksetzen/<uidb64>/<token>/`,
  `/mitglied-werden/link/<token>/` und `/termine/abo/<token>/`. Die JSON-Ausgabe
  bleibt erhalten. Damit wird auch der Fehlerpfad bei App-Upstream-Ausfall/HTTP
  502 (`http.log.error.request.uri`/Referer) ohne Suchtext, beliebige
  Query-Werte oder Pfad-Token protokolliert. Caddy-Route, `admin off`, ACME/TLS
  und Berechtigungen bleiben unverändert; es gibt keine neue Caddy-Erweiterung
  und keine zusätzlichen Logdaten. Ein statischer Deploy-Test prüft beide
  Konfigurationen; ein separater 502-Laufzeittest startet Caddy mit der
  eingecheckten Testkonfiguration, erzwingt HTTP 502 für Token-Pfade,
  beliebige Query-Parameter und `q`/Referer und prüft, dass keiner der
  synthetischen Werte im Log erscheint. Die offizielle
  Caddy-Logfilter-Dokumentation (`regexp`/`multi_regexp`/`query`) wurde gemäß R5
  über Context7/offizielle Quellen geprüft (Version 2.11.9; Context7 ohne
  versionsspezifischen Index, daher zusätzlich gegen die gepinnte
  Caddy-2.11.9-Konfiguration validiert).
- HTML-Ausgabe und optionales `format=json` für Autocomplete nutzen denselben
  serverseitigen Suchdienst. HTML zeigt höchstens 40 Treffer (6 pro Modul), JSON
  höchstens 12 (3 pro Modul). Unautorisierte Module werden vor der Datenabfrage
  übersprungen; es werden weder Modulnamen noch Trefferzahlen nicht sichtbarer
  Bereiche offengelegt. Die Gesamtgrenzen werden zentral abgeschnitten und als
  `truncated` gekennzeichnet.
- Gemeinsame Portal-Komponenten, Suchformular in der Portalnavigation (auch ohne
  JavaScript nutzbar), deutsche Labels, Leer-/Fehler-/zu-kurz-Zustände, eindeutige
  IDs und GET-Formular. Die optionale Vorschlagsliste (`static/website/search.js`)
  ist reine Progressive Enhancement: 350 ms entprellt, bricht überholte Anfragen
  ab und verwirft veraltete Antworten anhand einer Request-Version, verbirgt alte
  Vorschläge/Status vor jeder neuen Anfrage, zeigt einen Ladezustand („Vorschläge
  werden geladen …“), prüft Origin/JSON, verwendet ausschließlich `textContent`
  (kein HTML-Insert) und bietet ARIA-Combobox/Listbox (`aria-expanded`,
  `aria-activedescendant`, `aria-selected`) sowie Pfeiltasten, Enter, Escape und
  Tab-Führung. Bei Fokusverlust (Tab auf Suchen, Klick außerhalb, Blur) werden
  Timer/Request abgebrochen, sodass eine verspätete Antwort die Liste nicht mehr
  öffnet; „Keine Vorschläge gefunden.“ bleibt als Leerzustand erhalten und wird
  nicht sofort überschrieben. `.portal-search-suggestions[hidden]` erzwingt
  `display:none` auch bei `display:grid`. Es gibt kein Hintergrund-Polling und
  keine Browserspeicherung. Eine echte Browserprüfung der Tastatur-/Fokuspfade
  bleibt offen und ist in den offenen Punkten dokumentiert.

### Moduladapter und ACL-Regeln (ACL vor Suche/Snippet/Autocomplete)

Die Adapter in `website/search.py` verwenden die bestehenden Policy-/Scope-
Querysets und prüfen die aktuelle Sitzung, MFA und Mitgliedsbindung vor der
Datenabfrage. Eine optionale, rein request-lokale Leseprojektion
(`accounts.read_snapshot`, ContextVar) teilt die frischen Konto-/MFA-/Bindungs-
fakten nur innerhalb genau einer synchronen Such-GET-Anfrage; sie ist kein
requestübergreifender Cache und wird nicht für Writes, Sperren oder Step-up
verwendet. Außerhalb dieses Scopes bleiben alle direkten Policy-Prüfungen frisch.
Zusätzlich werden aktive Grants einmalig für die fail-closed-Modulvorprüfung
gelesen; die eigentliche Objekt-/Scope-Autorisierung erfolgt weiterhin über die
bestehenden Modulfunktionen.

| Adapter | Sichtbare Daten | ACL-/Sicherheitsgrenze | Zielroute (erneut geprüft) |
|---|---|---|---|
| Mitglieder | Name, Mitgliedsnummer | `members.read`/`members.manage` im Objekt-Scope; keine Kontakt-, Adress- oder Geburtsdaten in Suche/Snippet | `member_admin:detail` |
| Öffentliche Nachrichten | validierte wirksame öffentliche Revision (Titel, Kurzbeschreibung) | nur `published`/wirksame öffentliche Revision, keine Entwürfe/geschützten Zielgruppen; geplante künftige Revisionen erst ab Wirksamkeit | `website:news_detail` |
| Interne Nachrichten | validierte wirksame Revision im passenden Audience-Scope | `content.read_internal`/`content.read_board` inkl. Objekt-Scope; Entwürfe nie | `website:news_internal_detail` |
| Seiten/CMS | validierte veröffentlichte Seiten (Titel, Klartext-Auszug) | nur veröffentlichte, nicht archivierte, nicht restricted Seiten; Entwürfe/restricted Seiten nie | `website:page`/`website:home` |
| Geschützte Dokumente | Titel und Typ-Metadaten, keine PDF-Bytes/Inhalte | Eigentümer-/Shared-Scope (`documents.read_own`/`documents.read_shared`) mit aktiver Mitgliedsbindung bzw. Verwaltungs-Scope (`documents.manage`/`documents.approve`); Metadatenabfragen ohne Payloadspalten | `protected_docs:download` bzw. `protected_docs:detail` |
| Termine | Titel, Datum/Uhrzeit, ggf. „abgesagt“ | sichtbarer Audience-Scope, `published`/Manager-Regeln; keine Teilnehmerdaten | `events:detail` |
| Geräte | **Bestand** (Verfügbar/Wartung) getrennt von **anonymisierter Belegung** (`Ausgeliehen`/`Reserviert`/`Verfügbar`/`Belegung nicht sichtbar`); Gerätetyp, Inventarnummer; Beschreibung nur mit `equipment.inventory.manage`-Scope; eigene Reservierungen/Ausleihen mit Status | Katalog nur für aktive gebundene Mitglieder; Inventar-/Reservierungs-/Leih-Scopes für Verwaltung. Inventarstatus ist nicht Verfügbarkeit: aktive Ausleihen und künftige bestätigte Reservierungen werden ohne Ausleiherdaten ausgewertet; fehlende Leih-/Reservierungssicht (auch gekreuzte Scopes) ergibt „Belegung nicht sichtbar“, nie „Verfügbar/frei“. | `equipment:asset_detail`, passende Verwaltungsliste bzw. eigene Detailroute |
| Bestellungen/Kampagnen | teilnahmeberechtigte/offene `members`-Kampagnen; eigene Bestellungen nur sichere Snapshot-Felder (Bestellnummer, Status, Erstelldatum, eigene Positionsnamen); Verwaltung nur `orders.manage`-Kampagnenscope | Kampagnentitel nur, wenn die bestehende Mitglieder-Sichtbarkeit (`visibility=members`) und Teilnahmeberechtigung ihn zeigt; board-/nicht teilnahmeberechtigte Titel niemals in Suche, Titel, Snippet oder Orakel; eigene Bestellungen bleiben über sichere Felder auffindbar; keine fremden Bestellungen/Mitgliedsdaten/UUIDs in Snippets | `orders:campaign_detail`/`orders:order_detail` bzw. `orders_admin:campaign_detail` |
| Beiträge/Finanzen | Jahrestarife, Beitragsarten, Empfänger, Kassenkonten als Referenzdaten | nur globale `fees.*`- bzw. `payments.read`/`payments.manage`-Rechte; keine Einzelbelege/fremden Mitgliedsdaten; Suchtext wird nicht auditiert/protokolliert | `fees:detail`, `fees:catalog`, `cashbook:account_detail` |
| Rundschreiben | Betreff | nur globale Redaktionsrechte (`content.edit`/`content.publish`), keine Empfänger-/Maildaten | `circulars_admin:detail` |

Snippets werden serverseitig aus den bereits autorisierten, begrenzten Zeilen
erzeugt: Steuerzeichen werden normalisiert, Länge auf 180 Zeichen begrenzt, es
gibt kein `mark_safe`, kein HTML/Highlighting und keine Einbettung des Suchtexts.
Die Templates autoescapen; JSON-Vorschläge werden im Client nur als Text und
geprüfte same-origin-Ziele gerendert. Alle Links entstehen über `reverse()`
(code-owned); die Zielrouten prüfen ihre Berechtigung beim Klick erneut.

Eigene Bestellungen werden in SQL projiziert: Der Bestelltreffer lädt nur die
benötigten Bestellfelder sowie maximal drei Positionsnamen (`ArraySubquery` mit
`LIMIT 3`, Anzeige von höchstens zwei Namen plus Ellipse) und bei sichtbarer
Kampagne den Titel-/Sichtbarkeits-Ausdruck; es werden weder vollständige
Kampagnendatensätze noch alle OrderItems geladen. Der Test mit 2 und 61
Positionen hält die Query-Anzahl konstant (123 inkl. Portal-Shell für das
gemischte Konto mit `orders.manage`; Budget ≤130) und bestätigt die begrenzte
Snippet-Ausgabe.

### Query-Budget und Messwerte

Für die Suche gibt es keine neuen Indizes (PostgreSQL-Standardabfragen über die
bestehenden ACL-geführten Querysets; Perf-06). Die Suche ist auf feste Modul-/Gesamtlimits
begrenzt und wächst nicht mit der Trefferzahl. Lokal gemessen mit synthetischen
Daten auf PostgreSQL (Testclient, inkl. Portal-Navigation/Aufgabenprojektion):

- Typischer Verwaltungs-Scope (`members.read`/`members.manage`, 12+ passende
  Mitglieder): HTML **67** Queries, JSON **15** Queries; unverändert bei 12→40
  passenden Datensätzen (Testbudget HTML ≤ 90, JSON ≤ 50).
- Aktives gebundenes Konto mit allen Rechten (Maximalfall, 12+ Treffer): HTML
  **179** Queries (davon 125 Portal-Shell/Navigation), JSON **73** Queries;
  zu kurze Suche **125** Queries ohne Modulabfragen.
- Eigene Bestellprojektion (gemischtes Konto mit aktivem Mitglied und
  `orders.manage`): **123** Queries konstant bei 2 und 61 Positionen (Testbudget
  ≤130); nur eine SQL-Abfrage berührt `orders_orderitem` (projizierte
  Array-Subquery statt Prefetch aller Positionen).
- Automatisierter Wachstumstest: lediglich der typische Verwaltungs-Scope
  (Mitglieder 12→40) prüft konstante HTML-/JSON-Queryzahlen (HTML ≤ 90, JSON ≤ 50);
  die Maximalfall-/Portal-Shell-Zahlen sind eine getrennte synthetische
  Testclient-Messung, kein automatisierter Wachstumsnachweis. Zusätzlich prüfen
  die Tests Autocomplete-Limits, `no-store`, zu kurz/zu lang, Escaping,
  Snippet-Länge, geplante News, restricted Pages, >40-Truncation und die
  Bestellpositions-Projektion.

## B. In-App-Benachrichtigungszentrale

### Datenmodell und Migration

Additive Migration `notifications.0009_inapp_notification` (Reverse-Guard verweigert
den Rückbau, solange Benachrichtigungen **oder Audit-Einträge** existieren) ergänzt
`notifications.InAppNotification` und `notifications.InAppNotificationAudit`:

- `InAppNotification`: UUID-Primärschlüssel, `user` FK (`PROTECT`), `kind`
  (Allowlist), `dedup_key` (HMAC-Digest je Domänenereignis), typisierte
  Zielreferenz `target_kind`/`target_id`, `created_at`, `read_at` nullable,
  `hidden_at` nullable. `hidden_at` trennt die sichtbare 200er-Anzeige von der
  Ereignisidentität: Retention, Opt-out oder Terminbereinigung verstecken Zeilen
  statt sie sofort zu löschen; der Dedup-Schlüssel bleibt erhalten.
- `UniqueConstraint(user, dedup_key)` verhindert Duplikate je Konto/Ereignis;
  CheckConstraints erzwingen bekannte Kinds/Target-Kinds, Zielpaar-Regeln und
  nichtleeren Dedup-Key; Index `(user, read_at, -created_at)`. Dieser Index ist
  der einzige neue Index und gehört zur Benachrichtigungszentrale, nicht zur Suche.
- Es werden **keine** Titel, Texte, Mailinhalte, URLs, Token, E-Mail-Adressen
  oder sonstigen PII in Benachrichtigungen gespeichert. Die Anzeige leitet sich
  aus dem festen Kind-Katalog ab; Ziele sind nur die Allowlist in
  `notifications.inbox`.
- `InAppNotificationAudit`: minimale append-only Ereignistabelle mit UUID-ID,
  `user` FK (`PROTECT`), `notification_id` als UUID **ohne** FK (damit Audit auch
  nach Retention-Löschung, Opt-out oder Stornierung erhalten bleibt), `action`
  (`create`, `read`, `read_all`, `prune`, `opt_out`, `cancel`), `created_at`;
  UniqueConstraint `(notification_id, action)`, CheckConstraint auf die
  Aktions-Allowlist und Index `(user, created_at)`. Modell/QuerySet verweigern
  `save` auf bestehenden Zeilen, `update`, `delete`, `bulk_update` und
  `bulk_create(update_conflicts=True)` (auch positional); `ignore_conflicts` für
  idempotente Insert-Deduplizierung bleibt als Append-only-Insert zulässig. Die
  Tabelle enthält keine Inhalte, Suchtexte, Titel, Mail- oder Personendaten.

Retention/Boundedness und Replay-Schutz: maximal **200 sichtbare**
Benachrichtigungen je Konto; neue Einträge verstecken ältere deterministisch
(`hidden_at`, nicht sofortiges Löschen) und auditieren `prune` je entferntem
sichtbarem Eintrag. Zusätzlich werden höchstens **200 Tombstones** je Konto
behalten; ältere Tombstones werden endgültig gelöscht. Die Tombstone-Bereinigung
erfolgt gebündelt/chunkweise (max. 500 Nutzer) mit einer partitionierten
Fensterabfrage (`ROW_NUMBER` je `user_id`) und einem Delete statt einer
Einzelabfrage je Empfänger; damit bleibt die Bereinigung bei Terminabsagen für
2 und 52 Empfänger query-konstant (lokal gemessen jeweils **7** Queries inkl.
Transaktions-Savepoint, Testbudget ≤10). Damit gilt ein definiertes Replay-Fenster von
den letzten 200 verdrängten/entfernten Ereignisidentitäten je Konto: eine
sofortige Wiederholung eines verdrängten Ereignisses erzeugt weder einen neuen
sichtbaren/ungelesenen Hinweis noch einen zweiten `create`-Audit; erst nach
Verlassen des Tombstone-Fensters kann dieselbe Ereignisidentität neu angelegt
werden. Die Zentrale paginiert mit 25 sichtbaren Einträgen und nutzt
ausschließlich eigene Zeilen. Kein Hintergrund-Polling, keine globalen Caches.

Audit-/Datenschutzentscheidung: Jede Erstellung, Lesemarkierung, Retention-
Verdrängung sowie Opt-out-/Stornierungsbereinigung schreibt genau einen
minimalen Audit-Datensatz je betroffenem Hinweis. Die fachlichen Ereignisse
bleiben zusätzlich über die Append-only-Audits der Fachmodule belegt. Lesestatus
ist reine Anzeige und niemals Autorisierung; Zielrechte werden beim Rendern und
erneut an der Zielroute geprüft.

### Dienst und Empfängergrenze

`notifications.inbox` ist der zentrale, idempotente Dienst:

- Empfänger sind ausschließlich aktive, gebundene Mitglieder mit aktivem,
  nutzbarem Onlinekonto (`recipient_user`); ungebundene Konten, deaktivierte
  Konten, beendete Mitgliedschaften und Offline-Mitglieder werden nicht mit
  erfundenen Bindungen versorgt.
- `record`/`notify_member` deduplizieren über einen HMAC-Digest des stabilen
  Ereignisschlüssels; Wiederholungen erzeugen keine zweiten Zeilen oder
  Create-Audits, auch wenn der Hinweis bereits verdrängt/versteckt wurde.
- `notify_circular_dispatch` materialisiert bestätigte Rundschreiben-Hinweise in
  begrenzten Batches für aktive Onlinekonten der Empfängermenge.
- Hooks laufen innerhalb der erfolgreichen Fachtransaktion, nur nach erfolgter
  Domänenänderung und ohne zusätzlichen Mailauftrag (keine E-Mail-Duplizierung,
  keine Outbox-Erweiterung; bestehende Fachmails/Outbox bleiben unverändert).
- Termin-In-App-Hinweise verwenden dieselben aktuellen Gates wie der Mailpfad:
  `recipient_allowed` (aktive gebundene, verifizierte eindeutige Adresse),
  Audience-/Benachrichtigungsberechtigung `notification_audience_allowed` und bei
  optionalen Erinnerungen zusätzlich die aktive `Termine`-Präferenz. Schlägt ein
  Gate fehl, entsteht nur die bestehende manuelle Aufgabe bzw. kein In-App-Hinweis.
  Bei Termin-Opt-out werden optionale `event_reminder`-In-App-Einträge versteckt
  und als `opt_out` auditiert; bei Terminabsage, Terminänderung oder Änderung der
  Erinnerungskonfiguration werden veraltete `event_reminder`-Einträge versteckt
  und als `cancel` auditiert. Es entstehen dadurch keine zusätzlichen Mails.

### Eingebundene Ereignisse

| Bereich | Ereignis / Hook | Kinds (Auszug) | Typisiertes Ziel |
|---|---|---|---|
| Mitgliedschaft/Anträge | `ProfileChangeRequest`-Entscheidung, Lifecycle-Typwechsel/Wiederaufnahme/vorgemerkte Kündigung/Korrekturen, `ApplicationDecision` nur bei tatsächlich gebundenem Konto | `profile_request_*`, `membership_*`, `application_*` | `profile_requests`, `profile` |
| Beiträge | Jahresabrechnungs-/Korrekturarchivierung, Entscheidung zu Änderungsanträgen | `fee_assessment_issued`, `fee_correction_billed`, `fee_change_*` | `fee_assessment` (Jahr), `colony_year` |
| Termine | eigene Anmeldung/Absage, Verwaltungsbestätigung/-abmeldung/-absage/-änderung, optionale Erinnerung im bestehenden Scheduler; Gäste nur bestehende Mail; Gates wie Mailpfad | `event_*` | `event` |
| Geräte | Reservierungsentscheidung/-storno/-verlängerung, Ausgabe/Rückgabe/Leihverlängerung, Fälligkeits-/Überfälligkeitserinnerung | `equipment_*` | `equipment_reservation`, `equipment_loan` |
| Bestellungen | Bestätigung (auch sofortige Fixpreisbestellung), Storno (einzeln/Kampagne), Abholbereitschaft | `order_confirmed`, `order_cancelled`, `order_pickup_ready` | `order` |
| Rundschreiben | bestätigter Versand an aktive Onlinekonten der Empfängermenge; nur allgemeiner Hinweis ohne Betreff/Inhalt | `circular_notice` | `notification_center` |
| Aufgaben | separat: bestehende Portal-Task-Registry bleibt unverändert, keine doppelten roten Aufgaben | – | – |

Bei großen Termin-Absagen/-Änderungen (>50 Empfänger) entstehen die In-App-Hinweise
erst beim materialisierenden Batch-Schritt, damit veraltete Snapshots weiterhin
fail-closed übersprungen werden und keine unbounded Massenanlage im Absage-Request
erfolgt. Der Integrationstest deckt >50 Empfänger über beide Worker-Pässe und
Idempotenz ab.

Abgrenzung zu #42 und #48: Der #42-Profiländerungsworkflow mit Objekt-Scope,
Entscheidung und Audit bleibt unverändert maßgeblich; #125 ergänzt nur den
statischen Entscheidungshinweis ohne Antragsinhalt/Begründung und ohne Mail.
Der #48-Rundschreibenversand mit versiegeltem Snapshot, Outbox und
Revalidierung bleibt unverändert maßgeblich; #125 ergänzt nur einen allgemeinen
In-App-Hinweis ohne Betreff/Inhalt, ohne neue Rundschreiben-Inhaltsansicht,
ohne Präferenzkategorie und ohne zweiten Versand.

### Zentrale, Lesestatus und sichere CTAs

- Route `/konto/benachrichtigungen/zentrale/` (`accounts:notification_center`)
  erweitert den bestehenden Bereich „Mein Konto“; die Präferenzseite
  `/konto/benachrichtigungen/` bleibt erhalten und verlinkt auf die Zentrale.
  Keine neue Permission, keine neue Hauptnavigation.
- Die Liste lädt ausschließlich sichtbare eigene Zeilen (`hidden_at is null`)
  und filtert optionale Terminerinnerungen (`event_reminder`) vor Pagination und
  Zählung gegen die aktuelle Termin-Sichtbarkeit: Widerruf von
  `events.read_member`/`events.read_board` bzw. Audience-Wechsel, unveröffentlichte
  oder abgesagte Termine blenden den optionalen Erinnerungshinweis aus Liste und
  Unread-Zähler aus. Die Zeile und ihr Audit bleiben erhalten (getrennt von
  fachlicher Historie/Audit); Pflichtentscheidungen anderer Module bleiben auch
  ohne Zielzugriff sichtbar und verlieren nur den CTA. Die Zielauflösung prüft
  zusätzlich Existenz und Rechte beim Rendern. **POST-Aktionen nutzen exakt
  dieselbe aktuelle Sichtbarkeit wie GET-Liste und Unread-Zähler:** Die
  Event-Scope-Projektion verwendet für GET/HEAD die explizite Leseprojektion,
  für POST die frische nicht-GET-fähige `object_scopes_batch_request`-Prüfung;
  `mark_read` prüft die Zielzeile zusätzlich gegen den gefilterten
  `center_queryset` (404 ohne Read-Audit bei ausgeblendetem/verweigertem
  Hinweis), `mark_all_read` markiert nur die aktuell sichtbaren Zeilen. Tests
  decken öffentliche+interne Erinnerungen mit Zugriff, Widerruf mit einzeln
  abgelehntem POST und partiellem `mark_all_read` sowie späteren
  Rechte-Wiederherstellung ab.
- Paginierte Liste (25) mit Filter „nur ungelesene“, Lesestatus „Ungelesen“/
  „Gelesen“ (Text + Icon, nie nur Farbe), deutschen Labels, eindeutigen IDs und
  responsivem Layout (360px/Tastatur). Der Filter `status=unread` bleibt bei
  Markieren-Formularen, POST-Redirect und Pagination erhalten; der Leerzustand
  ist filterspezifisch.
- „Als gelesen“ und „Alle als gelesen“ sind CSRF-geschützte POST-Aktionen,
  idempotent, auf eigene sichtbare Zeilen begrenzt, mit
  `select_for_update`/begrenztem Update. GET bleibt vollständig schreibfrei;
  fremde IDs liefern 404 ohne Offenlegung.
- CTAs werden nur für code-owned Zieltypen erzeugt und bei jedem Anzeigen frisch
  geprüft: Existenz und aktuelle Berechtigung (Profil-/Beitragsrechte,
  Termin-Sichtbarkeit/Veröffentlichung, eigene Geräte-/Bestellzuordnung,
  Mitgliedschaftsbindung). Entfernte Ziele, Widerruf oder fehlende Bindung
  blenden die Aktion aus; die Zielroute weist bei direkten Aufrufen zusätzlich
  erneut ab. Die Rundschreiben-CTAs verweisen nur auf die Zentrale, nicht auf
  einen neuen Inhaltsbereich/Empfängerinhalt; die fehlende eigene
  Rundschreiben-Inhaltsansicht bleibt als UX-Restpunkt dokumentiert.
- Lokale Testclient-Messung (Profilrechte, Terminziel, synthetische Daten):
  Zentrale mit 5 und 30 Einträgen jeweils **68** Queries, `mark_read` **23**
  Queries inklusive aktueller Sichtbarkeitsprüfung und Audit-Insert; das
  Testbudget liegt bei ≤100 Queries und konstante Abfragezahl bei wachsendem
  Bestand ist getestet.

## Tests, Prüfungen und offene Punkte

- Neue Integrationstests: `tests/integration/website_cms/test_search.py`,
  `tests/integration/website_cms/test_notification_center.py`,
  `tests/integration/website_cms/test_notification_hooks.py` sowie
  `tests/integration/test_inapp_notification_migration.py` (Upgrade/Reverse-Guard
  für Benachrichtigungen und Audit, Constraints, ACL/Scope/MFA/Widerruf/Entwurf/
  Board/Public/Fremddaten, Bestell-Leak/Orakel, nicht teilnahmeberechtigte
  eigene Bestellungen, Bestellpositions-Projektion/Query-Konstanz, Snippet-
  Escaping/Länge/PII, geplante News, restricted Pages, Autocomplete-Limits/
  >40-Truncation/`no-store`/zu kurz/zu lang, Query-Wachstum, Suchtext nicht in
  MFA-Session, Logredaktion mit/ohne Slash, CSRF/GET-Schutz/Filtererhalt,
  Dedup/Retention/Replay/Tombstone-Cap/Audit-Append-only inkl. Bulk-Upsert-Schutz/
  Pagination, gebündelte Tombstone-Bereinigung mit konstanter Query-Anzahl für
  2 vs. 52 Empfänger, Audience-Widerruf/Unveröffentlicht/Abgesagt und Erhalt von
  Pflichtentscheidungen, POST-Liste/Zähler-Konsistenz für öffentliche+interne
  Erinnerungen sowie 404/No-op ohne Read-Audit nach Rechteentzug, Ziel-Widerruf
  inkl. isolierter `equipment_loan`-/`colony_year`-CTAs, Gerätebestand vs.
  anonymisierte Belegung inkl. gekreuzter Scopes, Termin-Gates/Opt-out/Absage/
  >50-Empfänger-Batch, keine Mail-Duplikation, Hooks je Modul). Die neuen Such-/
  Center-Module testen MFA-/CSRF-/Auth-Pfade mit dem echten Passwort-Hasher; die
  Geschäftstest-Hooks nutzen weiterhin das ausdrücklich opt-in schnelle Fixture
  nur für synthetische Domänenabläufe.
- **Caddy/Deploy-Tests:** `deploy/ci/test_caddy_logging.py` prüft statisch beide
  eingecheckten Caddyfiles und startet bei vorhandenem Caddy-Image einen
  isolierten 502-Fehlerpfad-Test mit allen Query-Strings, beliebigen Parametern
  (u. a. `supplier`), `q`, Referer sowie Token-Pfaden für Einladung,
  E-Mail-Änderung, Passwort-Reset, Mitgliedsantrag und privaten Feed;
  `deploy/ci/check_reviewed_surface.py` bindet die erweiterte Produktions-
  konfiguration exakt. Der bestehende Infrastructure-Validate-Schritt führt den
  Laufzeittest mit `imkerverein-ci:caddy` aus; die vorhandenen Deploy-/CI-Tests
  bleiben erhalten und wurden lokal mit `python3 -m unittest discover -s deploy/ci
  -p 'test_*.py'` sowie `deploy/ci/test_caddy_logging.py` ausgeführt.
- **Qualitätscheckpoint:** Der vorbestehende Qualitätscheckpoint
  `ef334a95d35d4c83ba53b4a49cdb892591a804dd` ist rot (nicht durch #125
  verursacht). Der lokale Ruff-Extended-Snapshot-Vergleich dieses Arbeitsstands
  gegen `38e5787d6823db5752a3f3d59a33c4d03b8ff0b2` ergibt **0 neue / 0 entfernte**
  Findings (Basis 0/0-Delta).
- Bestehende Suites/Query-Budgets wurden nicht abgeschwächt. Die lokalen
  Messwerte oben sind Testclient-Orientierung, keine Produktions- oder
  Browserqualifikation.
- Browser-Nachprüfung 21.12.2026 auf frisch migriertem synthetischem Stack
  (`127.0.0.1:8004`, Migration inkl. `notifications.0009`, synthetisches aktives
  gebundenes Mitglied mit MFA, ein veröffentlichter Mitgliedertermin und drei
  In-App-Hinweise): Suche `/konto/suche/?q=Synthetisch` mit serverseitig
  gefiltertem Termintreffer, Autocomplete mit einem Vorschlag, Escape schließt
  die Liste, Desktop und 360 px ohne globalen horizontalen Überlauf und ohne
  doppelte IDs; Benachrichtigungszentrale mit drei ungelesenen Hinweisen,
  Typen/Texten, sicheren Links (Termin/Profil), „Alle als gelesen“ mit
  Erfolgsstatus und danach drei gelesenen Hinweisen, Desktop/360 px ohne
  Überlauf/Doppel-IDs. Screenshots: `/tmp/opencode/search125-search-desktop.png`,
  `search125-autocomplete-desktop.png`, `search125-search-360.png`,
  `search125-center-360.png`, `search125-center-desktop.png`. Die vollständige
  Browser-/Zoom-/Screenreader-Matrix bleibt offen.
- Unabhängiger OpenAI-Sol-Review des finalen Kandidaten nach abhängigem
  Flash-Max-Vorreview: die P1/P2/P3-Befunde (u. a. Order-Titel-Leak,
  MFA-Session, Event-Audience/Opt-out, append-only Audit, Retention/Replay,
  Sichtbarkeit der Lesemarkierungen, Tombstone-Batch, Geräteverfügbarkeit,
  Bestellpositions-Projektion, Caddy-Logredaktion) wurden behoben und im
  gezielten Nachreview ohne reproduzierbare P0/P1/P2-Restbefunde bestätigt;
  Details und Testnachweise stehen im PR.
- Bewusst offen bzw. nicht Teil dieses Auftrags: eigene Rundschreiben-
  Inhaltsansicht im Mitgliederbereich (kein neuer ACL-Bereich; Hinweis/CTA
  verweist nur auf die Zentrale), formale Browser-/Zoom-/Tastatur-/Screenreader-
  Abnahme (insbesondere Fokus-/ARIA-Pfade der Such-Combobox; statische Tests
  ersetzen keinen Browserlauf), Last-/Pico-/Restore-/Produktionsqualifikation,
  sowie die noch offenen Umsetzungs-/Formalfragen und Gates (B03/B04/B05/B06/B07 und die B08-Portal-Mitgliederübersicht sind durch die Auftraggeberfestlegung 26.12.2026 fachlich geklärt und am 26.12.2026 umgesetzt; B08-Löschung #71, G1/G2 und B09 als derzeit nicht softwarerelevant bleiben gesondert zu behandeln).
  Roadmap, Issues und Gates werden nicht geschlossen; keine Produktionsdaten
  oder echten Mails/Zahlungen. Die Caddy-Änderung betrifft nur die Logredaktion;
  Route, Admin-Sperre und ACME/TLS bleiben unverändert, bestehende CVE-/
  Risikoprüfungen sind bei Bedarf erneut zu prüfen.
