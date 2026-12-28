# Vorstands-Dashboard und Vereinsstatistik (#123)

## Einordnung

Das bestehende Portal-Dashboard unter `/konto/` zeigt zusätzlich zu den
persönlichen Aufgaben und Nachrichten berechtigungsgefilterte, aggregierte
Statistiksektionen. Es gibt **keine neuen Permission-Codes, keine Migrationen
und keine Schemaänderungen**. Die Sektionen sind informative Kennzahlen und
werden getrennt von den roten Aufgaben-/Task-Zählern dargestellt; sie erzeugen
keine neuen Aufgaben und keine neuen Task-Adapter und ändern keine bestehenden
Task- oder Navigationsprojektionen. Informative Kennzahlen können bewusst
dieselbe Zahl wie ein bestehender Aufgaben-Zähler zeigen (z. B. offene
Zahlungserinnerungen oder Änderungsanträge), bleiben aber rein informativ,
autorisationsfrei und ohne rote Aufgabenmarkierung.

Verbindliche Grundlagen bleiben
[UI_GUIDELINES.md](UI_GUIDELINES.md),
[PERFORMANCE_GUIDELINES.md](PERFORMANCE_GUIDELINES.md),
[PERMISSION_MODEL.md](PERMISSION_MODEL.md) und
[MODULE_CONTRACTS.md](MODULE_CONTRACTS.md). Insbesondere gelten die dortigen
Regeln zu serverseitiger Autorisierung vor Aggregation, linkzielen mit eigener
Prüfung, gemeinsamen Portal-Komponenten, Query-Budgets und Datenschutz.

## Gemeinsame Guards und Aktualität

- Der Dashboard-Endpunkt prüft wie bisher Authentifizierung, Sitzung und
  ggf. MFA (`accounts.views.home`, `website.portal.dashboard_sections`).
- Restricted-, inaktive oder technische Konten ohne gebundene aktive
  Mitgliedschaft erhalten keine Vorstandssektionen. Der bestehende Guard in
  `website.portal._dashboard_sections` (`render_membership_allows`) bleibt
  erhalten; zusätzlich werden die neuen Sektionen nur für eine tatsächlich
  gebundene aktive Mitgliedschaft (`_current_bound_member`) aufgebaut.
- Die Modul-Adapter prüfen den gebundenen Mitgliedsstatus über den gemeinsamen
  Guard `website.dashboard.board_member`/`board_member_allowed` auch beim
  Direktaufruf fail-closed: `mfa.current_account` prüft aktiven Benutzer,
  Session-Auth-Hash und Login-Zulässigkeit; `bound_account_state` prüft aktive
  Mitgliedschaft und Bindung. Direkt übergebene Flags, Scopes, Projektionen
  oder `bound_member`-Werte autorisieren nicht und werden ignoriert; ohne
  aktuelle Grants, gültige Session/MFA und aktives gebundenes Mitglied
  liefern die Adapter `None` bzw. leere Linklisten. Der HTTP-Pfad teilt
  ausschließlich innerhalb einer expliziten synchronen GET/HEAD-Auswertung
  (`policy_projection_scope`/`read_projection`) frisch verifizierte
  Projektionen; außerhalb dieses Scopes ist jeder Aufruf frisch.
- Rechte und Scopes werden pro Request über die bestehenden
  Policy-/Modulprojektionen frisch ermittelt. MFA wird gemäß Modul-Policy
  durchgesetzt (privilegierte Rechte und Konten mit MFA-Pflicht erfordern
  eine verifizierte Sitzung; `events.read_member` folgt der bestehenden
  Kalender-/Access-Policy und ist ohne MFA-Pflicht wie im Kalender
  zugänglich). Innerhalb genau einer synchronen GET/HEAD-Dashboard-Auswertung
  dürfen vorhandene Request-lokale Leseprojektionen (`read_projection`,
  Navigationsprojektion, Mitglieder-/Geräte-/Bestell-/Event-Scopes,
  `read_cached`) geteilt werden. Es gibt keinen globalen oder
  nutzerübergreifenden Berechtigungs-Cache. Widerruf, MFA-Verlust und
  Mitgliedschaftsende greifen beim nächsten Request; direkte Endpunkte und
  Schreibpfade prüfen weiterhin unabhängig.
- Gezeigte Links führen ausschließlich in bereits autorisierte Fachlisten;
  die Zielrouten prüfen Rechte, Objekt-Scope und MFA erneut.

## Sektionen, Rechte und Scopes

| Sektion (Schlüssel) | Anzeige nur bei | Inhalte | Linkziele |
|---|---|---|---|
| Mitglieder/Völker (`club-memberships`, `club-colonies` bestehend; `board-members` bei eingeschränktem Mitglieds-Scope) | Aktive gebundene Mitgliedschaft. Die bestehenden Vereinsaggregate bleiben gemäß Owner-Entscheidung #43/#44 für aktive gebundene Mitglieder sichtbar; Mitgliederlisten-Links erscheinen nur mit `members.read`/`members.manage`. Bei eingeschränktem Mitglieds-Scope wird zusätzlich eine Scope-Sektion mit Mitglieder-/Völkerstatistik und Stichtag angezeigt. | Aktive Mitgliedschaften nach Typ, gemeldete Völker, eingegangene Meldungen, Vorjahresvergleich; fehlende/unklare Werte als `unbekannt` statt `0`, keine Namen/UUIDs. | `member_admin:index`, `member_admin:colony_index` (Scope-Filterung in der Route) |
| Finanzen (`board-finances`) | Globales `payments.read` **oder** `payments.manage` (privilegiert, MFA); gescopte Payments-Grants öffnen die Sektion nicht. | Wiederverwendete Projektionen aus `payments.dashboard`: offene/überfällige/fällige Forderungen, freies Guthaben, Quarantäne/Prüffälle, Ledger-Summen, offene Verbandsverbindlichkeiten und Kassenbestand; Ledger und Kasse getrennt, keine Einzelmitglieds-, Spender- oder Kontodaten. | `payments:cashier_dashboard`, `cashbook:index`, `payments:index`, Guthabenfilter; mit `payments.manage` zusätzlich `payments:fee_reminders` |
| Beiträge (`board-fees`) | Tarifkennzahlen bei globalem `fees.catalog.manage` oder `fees.schedule.approve`; offene Änderungsanträge bei globalem `fees.assessments.adjust` und vorhandenem Mitglieds-Scope; die Erinnerungskennzahl wird nur zusätzlich bei globalem `payments.manage` ergänzt (und die Sektion nur angezeigt, wenn mindestens eine Kennzahl entsteht). `fees.assessments.generate` allein öffnet die Sektion nicht. Die Tarif-Leermeldung erscheint nur, wenn keine weiteren Kennzahlen die Sektion sichtbar machen. Die Scope-Anzeige unterscheidet wie `members.dashboard.scope_state` global (mindestens ein Mitgliedsrecht ist global, auch bei leerem Gegenrecht) von tatsächlich eingeschränktem Mitglieds-Scope. | Anzahl Tarifversionen (gesamt/freigegeben/Entwurf), fällige Zahlungserinnerungen (bestehende Projektion), offene Änderungsanträge; Aufgaben bleiben separat. | `fees:index`, `payments:fee_reminders`, `member_admin:colony_batch?aenderungsantraege=1` |
| Geräte (`board-equipment`) | Mindestens ein wirksamer Geräte-Scope/globales Recht aus `equipment.inventory.manage`, `equipment.reservation.manage`, `equipment.loan.issue`/`equipment.loan.return`. | Statusmetriken aus der bestehenden `equipment.selectors.admin_overview`-Klassifikation im eigenen Objekt-Scope; gekreuzte/unvollständige Scopes erscheinen als `unclear`/„Belegung nicht sichtbar“ statt „verfügbar“ und setzen die Warnung „Belegung teilweise nicht sichtbar – Scope unvollständig“ auch bei formal vorhandenen, aber nicht deckungsgleichen Scopes. Keine Ausleiher-, Kontakt- oder Einzelgerätedaten. | `equipment_admin:index` (ggf. `?status=unclear`), je nach Scope `asset_list`, `reservation_list`, `loan_list` |
| Bestellungen (`board-orders`) | `orders.manage` global oder auf Kampagnen-Scope. | Gescopte Kampagnenzahlen (gesamt, Entwürfe, bestellbar, Handlungsbedarf); „bestellbar“ nutzt den gemeinsamen Filter `orderable_campaign_filter`/`campaign_is_orderable` (offenes Zeitfenster, Preise nicht finalisiert) und zählt abgelaufene offene Kampagnen nicht. Keine fremden Bestell-, Mitglieder- oder Zahlungsdaten und keine Kampagnen-UUIDs. | `orders_admin:index`, `orders_admin:campaign_list?action=1`, `orders_admin:aggregation` |
| Termine (`board-events`) | Mindestens ein Event-Scope aus `events.manage`, `events.read_member` oder `events.read_board`; MFA gemäß bestehender Kalender-/Access-Policy (privilegierte Rechte und Konten mit MFA-Pflicht ja, `events.read_member` ohne MFA-Pflicht wie im Kalender). | Anzahl kommender veröffentlichter, nicht abgesagter Termine und frühester Termin im sichtbaren Audience-Scope (öffentlich; Mitglieder/Vorstand nur mit passendem Scope). Keine Titel, UUIDs oder Teilnehmerdaten. | `events:calendar` |

Die Sektionen werden von Modul-Adaptern im jeweiligen Modul geliefert:
`members.dashboard`, `payments.dashboard`, `fees.dashboard`,
`equipment.dashboard`, `orders.dashboard`, `events.dashboard`. Die
gemeinsamen Datenklassen und das Template (`website.dashboard`,
`accounts/templates/accounts/home.html`) rendern Kennzahlen mit
`metric.html`/`portal-metrics`, Tabellen in `portal-table-card` mit
scrollbarem `portal-table-wrap`, Status über `status_inline` und Leerzustände
über `empty_state`. Alle Sektionen zeigen einen Stichtag und deutsche Labels.

## Daten- und Query-Grenzen

- Jede Modulsektion bündelt ihre Scope-Projektion und führt keine Abfrage pro
  Zeile/Tabellenzeile aus. Mitglieder/Völker nutzt die bestehenden
  gebündelten Aggregatfunktionen (`club_membership_summary`,
  `club_history`); Finanzen nutzt die vorhandenen `payments.dashboard`-Helfer;
  Geräte nutzt die gemeinsame `overview_status_counts`-Logik; Bestellungen
  aggregiert in einer Query; Termine aggregiert in einer Query.
- Gescopte Mitglieder-/Völkerzahlen nutzen die bestehende Scope-Filterung
  (`visible_from_scopes`, `club_membership_summary(..., members=...)`,
  `club_history(..., members=...)`) und laufen in höchstens drei
  Aggregatabfragen.
- Das bestehende deterministische Dashboard-Budget von 75 Queries in
  `tests/integration/website_cms/test_performance_queries.py` bleibt
  unverändert; der repräsentative Lauf bleibt mit 63 Queries darunter. Die
  Wachstumstests in `test_board_dashboard.py` prüfen zwei Fixtures mit realem
  Argon2-Hasher, tatsächlich wachsendem **sichtbarem** Mitgliedsbestand
  (6 → 106 sichtbare Mitglieder im Mitglieds-Scope) und engen deterministischen
  Grenzen:
  - gebundenes Konto mit eingeschränktem `members.read`-Scope (Sektion
    `board-members`): gemessen 91/91 Queries bei 6 bzw. 106 sichtbaren
    Mitgliedern, Testgrenze 93;
  - gebundenes Konto mit eingeschränktem `members.read`-Scope und allen
    übrigen Board-Rechten (`board-finances`, `board-fees`, `board-equipment`,
    `board-orders`, `board-events`, `board-members`): gemessen 156/156 Queries
    bei 6 bzw. 106 sichtbaren Mitgliedern, Testgrenze 158 (für `board-members`
    nutzt dieses Fixture nur einen eingeschränkten `members.read`-Scope, kein
    globales Mitgliedsrecht).
  Beide Fixtures sind ohne Zeilenwachstum konstant. Die Erhöhung gegenüber dem
  früheren Zwischenstand folgt aus der gehärteten frischen Direktaufruf-
  Prüfung (Session/Auth-Hash, gebundenes Mitglied, MFA-/Policy-Frischprüfung)
  und der Angleichung der Termin-Policy an den Kalender; die 75er-Grenze des
  bestehenden Fixtures wurde nicht erhöht.
- Qualitätsvergleich: Gegen die genehmigte Basis `4ace6a7` ergibt der
  Ruff-Extended-Vergleich **0 neu / 0 entfernt** (2365 → 2365). Der ältere
  feste Qualitätscheckpoint `ef334a9` ist vorbestehend rot (laut unabhängigem
  Review 1300/143; hier nicht neu als grün gemessen) und bleibt zur
  Owner-Klärung offen; dieses Paket behauptet keine grüne Abnahme gegen
  `ef334a9` und enthält dafür keinen Codefix.
- Keine der Sektionen gibt Einzelmitglieds-, Spender-, Ausleiher-, Kontakt-,
  Bestell-, Termin- oder Meldedaten aus. Unbekannte Summen (z. B.
  Währungsmehrdeutigkeit, Auswertungsgrenzen, Kassenüberlauf) werden als
  `unbekannt` ausgewiesen und nicht als `0`.

## Tests und offene Punkte

Automatisiert abgedeckt in
`tests/integration/website_cms/test_board_dashboard.py`:

- fehlende/gescopte/widerrufene Rechte, MFA, inaktive Mitgliedschaft sowie
  ungebundene/technische Konten je Sektion;
- aggregierte Kennzahlen, Stichtage, `unbekannt`-Zustände (inklusive
  unbekannter Kreisrückvergütung, Währungsmehrdeutigkeit und
  Aggregationsfehlern), keine fremden Einzel-/Kontaktdaten; für Geräte und
  Bestellungen werden echte synthetische Ausleihen, Reservierungen, Besteller
  und Bestellungen mit PII-Sentinels angelegt und deren Abwesenheit geprüft;
- gekreuzte Geräte-Scopes mit `unclear`-Warnstatus, globale Mitgliedsrechte
  mit leerem Gegenrecht ohne falsches Scope-Label, abgelaufene offene
  Bestellkampagnen nicht als „bestellbar“, und kein Tarif-Leerzustand, wenn
  die Beitragssektion wegen anderer Kennzahlen sichtbar ist;
- Termin-Policy: `events.read_member` ohne MFA-Pflicht wie im Kalender
  sichtbar, `events.read_board`/privilegierte Fälle mit MFA-Pflicht;
- direkte Adapter-Aufrufe: ungebundenes/inaktives Konto, aktives gebundenes
  Konto ohne Grants mit injizierten Flags/Scopes/Projektionen, inaktiver
  Benutzer bei aktivem Mitglied, entfernte MFA-Markierung, Epoch-/Session-
  Widerruf und widerrufene Mitgliedsbindung liefern `None`/leer;
- Linkziele mit erneuter Berechtigungsprüfung;
- leere/gefüllte Zustände, kein unerreichbarer Finanzen-Leerzustand,
  Template-Struktur (eindeutige IDs, semantische Tabellen/Kopfzeilen,
  fokussierbare Links, `role="region"` an scrollbaren Tabellen);
- fail-closed `sections()`-Testhelfer und Provider-Fehlertest;
- konstantes Query-Wachstum bei wachsendem sichtbarem Mitgliedsbestand
  (6 → 106) für die gescopte Mitgliedssektion (91/91, Grenze 93) und das
  Vollrechte-Fixture (156/156, Grenze 158); das bestehende Budget- und
  Modul-Testpaket bleibt erhalten. Die Board-Dashboard-Tests verwenden für
  Auth-/MFA-Pfade den echten Argon2-Passworthasher (kein
  `fast_fixture_passwords`).

Browser-Nachprüfung 21.12.2026 auf frisch migriertem synthetischem Stack
(`127.0.0.1:8003`, Migrationen inkl. Board-Dashboard, synthetischer aktiver
gebundener Vorstandsaccount mit MFA und Board-Rechten, ein veröffentlichter
Mitgliedertermin): Dashboard mit allen neuen Sektionen (Mitglieder/Völker,
Finanzen, Beiträge, Geräte, Bestellungen, Termine), Stichtag, „unbekannt“-
Hinweisen, Fachlinks, aggregierten Tabellen und Leerzuständen; Desktop und
360 px ohne globalen horizontalen Überlauf und ohne doppelte Formular-IDs;
Tastaturbedienung begonnen (Tab erreicht das Menü-Summary). Screenshots:
`/tmp/opencode/board123-dashboard-desktop.png`,
`/tmp/opencode/board123-dashboard-360.png`.

Offen und nicht durch automatisierte Tests ersetzt:

- Vollständige visuelle Browserabnahme auf Desktop und ca. 360 px inklusive
  Tastaturbedienung, Fokus, Zoom und Rechte-/Fehlerzuständen mit synthetischen
  Daten (über die dokumentierte Nachprüfung hinaus);
- Last-/Ressourcenabnahme auf dem Pico-Zielsystem (Peak-RAM, p95 unter
  repräsentativer Last, Browser-Wasserfall); die Query-Zahlen sind
  deterministische Regressionstests, kein Produktionskapazitätsnachweis;
- Produktion, Deployment und echte Zahlungen/Daten bleiben gemäß
  Freigabegates gesperrt.

## Modulaufteilung des Portals (AUD-14, 2026-12-28)

`website.portal` bleibt die öffentliche Fassade und registriert beim Import weiterhin alle bisherigen 32 Navigationsadapter, 23 Aufgabenadapter und 9 Dashboard-Provider in derselben Reihenfolge. Registries (`NAVIGATION`, `DASHBOARD`, `TASKS`), Adaptertypen und die öffentlichen Funktionsnamen bleiben aus `website.portal` importierbar und behalten dieselben Objektidentitäten. Interne Modul-Globals sind keine zugesagten Monkeypatch-Ziele mehr (insbesondere `_READ_STATE` wird nicht reexportiert); geprüfte Registries/Seams bleiben stabil. Sichtbarkeits-/Rechteprojektionen, Aufgaben-/Dashboard-Zähler, Navigation/CTAs, Read-Projection- und MFA-Regeln, Query-Budgets und Fehlercodes wurden nicht verändert; die Aufteilung trennt nur die Verantwortlichkeiten:

- `portal.py`: stabile Fassade mit Reexports und einmaliger Registrierungsinitialisierung.
- `portal_registry.py`: `GROUPS`, `NavigationAdapter`, `TaskSource`, Registries, `register_*` und `route_matches`.
- `portal_state.py`: request-lokaler `read_projection`-Scope, Mitglieds-Scopes/Mitgliedschaftsprüfung und gebundenes Mitglied.
- `portal_navigation.py`: `navigation_permissions`, Sichtbarkeits-/MFA-Helfer, `content_route` und `navigation_context`.
- `portal_tasks.py`: alle autorisierten Task-Zählfunktionen sowie `pending_tasks`/`task_section`.
- `portal_dashboard.py`: Dashboard-Sektionskomposition, Board-/Feedback-/News-Provider und `dashboard_sections`.
- `portal_registration.py`: code-eigene Adapter- und Provider-Registrierung (Navigation vor Tasks vor Dashboards).

Vorher/Nachher-Metrik gegen `b911c23` (alle nicht genannten Funktionen AST-identisch; `content_route` behält dieselbe Semantik mit zusammengefassten Rückgaben; `_navigation_context` nutzt einen lokalen Import zur Vermeidung eines Zyklus; größte Komplexität unverändert `_tasks_for_state` 38 bzw. `_navigation_context` 30):

| Stand | Datei | Zeilen | Bytes |
|---|---|---:|---:|
| vorher | `portal.py` | 1.137 | 47.067 |
| nachher | `portal.py` (Fassade) | 97 | 6.230 |
| nachher | `portal_registry.py` | 74 | 2.223 |
| nachher | `portal_state.py` | 102 | 3.548 |
| nachher | `portal_navigation.py` | 192 | 8.194 |
| nachher | `portal_tasks.py` | 341 | 13.313 |
| nachher | `portal_dashboard.py` | 206 | 8.259 |
| nachher | `portal_registration.py` | 350 | 16.794 |

Die Fassade schrumpft um 1.040 Zeilen (−91,5 %), die größte Einzeldatei von 1.137 auf 350 Zeilen (−69,2 %). Gesamtzeilen steigen durch Modulrahmen/Reexports von 1.137 auf 1.362. Lokale Prüfungen: `py_compile`, `ruff check` (blockierend und ergänzend `C90,PLR,SIM,B,PERF,DJ,PIE`) ohne Befund, Import-/API-Regression `tests/unit/test_portal_fulfillment_api.py` (**5 passed**). Die PostgreSQL-Portal-/Rechte-/Aufgaben-/Query-/Audit-Suiten wurden wegen der Vorgabe „keine parallelen DB-Tests“ nicht in diesem Arbeitspaket ausgeführt und bleiben nach Integration nachzuweisen. Unabhängiger OpenAI-Review nach R28 steht aus.
