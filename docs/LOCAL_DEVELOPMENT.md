# Lokale Entwicklung

**Gültigkeit und Pflege:** Dieses Referenzdokument beschreibt den aktuellen lokalen Entwicklungs- und Prüfablauf. Datierte Status-, Mess-, Implementierungs- und
CI-Nachweise sind in den [Historienanhang](../CHANGELOG.md#historische-nachweise) verlagert; aktuell gültige Regeln bleiben hier. Pflege: Entwicklungs- und
Betriebsdokumentation; Befehle, Rechte- und Sicherheitsregeln bei Änderungen aktualisieren.

## Voraussetzungen

- Git, Make, Docker Engine mit Compose v2, POSIX-Shell, Python 3 (für lokale Hilfs- und Prüfskripte) und übliche Linux-Werkzeuge (od, awk, sha256sum, cmp, mktemp, flock).
- Lokaler Standard-Docker-Socket /var/run/docker.sock; Remote-Docker-Kontexte werden bewusst nicht verwendet.
- Kein uv oder Python-Paketmanagement auf dem Host erforderlich, keine Cloud-Anmeldung.

```sh
make init
make up
make test
```

## Lokaler Stack und `.env`

- Django: http://127.0.0.1:8000/healthz/ und /readyz/. Mailpit: http://127.0.0.1:8025/. SMTP nur intern mailpit:1025, keine Weiterleitung. PostgreSQL hat keinen Host-Port. Source-Mount/Hot Reload.
- `.env` wird exklusiv mit drei unabhängigen Zufallswerten erstellt; bestehende Werte bleiben erhalten. Bei älterer `.env` mit 64-stelligen Hex-Secrets ergänzt
  init das fehlende Testpasswort. Andere alte Formate nicht automatisch umschreiben; lokale bestehende DB-Zugangsdaten nicht rotieren.
- Ports `DEV_PORT`/`MAILPIT_PORT` können geändert werden. `.env` nie committen.

| Befehl | Wirkung |
|---|---|
| make init | Images bauen, lokale DB starten/migrieren, fehlende Demo-Konten erzeugen |
| make up | Stack mit Mailpit starten |
| make update | Aktuellen Checkout bauen, DB migrieren, fehlende Demo-Konten ergänzen und neu starten; Git pull separat |
| make seed | Nur fehlende synthetische Konten, keine Änderung vorhandener Werte |
| make test | Separate PostgreSQL-Testinstanz (tmpfs, eigener Benutzer/Passwort/Netz), vollständiges pytest mit CPU-basierter xdist-Workerzahl (`-n auto`), Cleanup |
| make test-smoke | Dieselbe isolierte Testinstanz und unveränderte gebaute Images; gezielte PostgreSQL-, HTTP-Health- und PDF-/Font-Tests. Kein Ersatz für make test oder make check. |
| make lint | Ruff im lokalen App-Container (nur Prüfung) |
| make lint-fix | Sichere Ruff-Autofixes in `src`, `tests`, `devtools`; bestehendes lokales Dev-Image, ohne Netzwerk/DB. Danach `git diff` und `make lint` prüfen. |
| make logs / down | Logs verfolgen / lokale Container stoppen, persistente Volumes behalten |
| make backup | Lokaler DB-Dump und Medienarchiv plus SHA256-Prüfsummen; App kurz gestoppt |
| make backup-verify [BACKUP=backups/local-...] | Prüft Prüfsummen, PostgreSQL-Archivliste und Medienarchiv eines lokalen Backups; ohne `BACKUP` das neueste |
| make backup-list | Listet vorhandene lokale Backups mit Größe, neueste zuerst; rein lesend |
| make backup-prune KEEP=7 CONFIRM=local-dev | Entfernt ältere lokale Backups bis auf die neuesten `KEEP`; Bestätigung erforderlich |
| make restore BACKUP=backups/local-... CONFIRM=local-dev | Prüft Archiv/Hashes, erstellt vorher Sicherheitskopie, ersetzt Dump-Objekte und Medien |
| make reset CONFIRM=local-dev | Löscht ausschließlich geprüfte lokale Compose-Volumes; danach init/up |
| make status | Zeigt lokale Container, Health-/Readiness-Status, lokale Volumes und freien Speicherplatz |
| make payment-mock | Deterministischer Offline-Demo-Beleg, kein echtes Geld und keine Providerintegration |

**Parallelität (`pytest-xdist`):**

- `make test` und der vollständige Pytest-Lauf in `make check` bzw. GitHub CI verwenden `pytest-xdist -n auto --dist load`. Worker erhalten über pytest-django
  getrennte PostgreSQL-Testdatenbanken; echte Thread-/Mehrverbindungstests und sämtliche Assertions bleiben aktiv. Es wird nicht mit `Kerne + 1` überbelegt.
- Für knappe RAM-Systeme kann die Workerzahl pro Aufruf auf einen kleineren Wert überschrieben werden, z. B. `PYTEST_XDIST_AUTO_NUM_WORKERS=1 make test`; ohne
  Override nutzt xdist die vom Prozess erkannte CPU-Zahl. Der Override ist eine explizite Workerzahl und sollte nicht größer als CPU-/RAM-Kapazität gesetzt
  werden.
- Der gezielte `make test-smoke`-Satz und Performance-Benchmark bleiben seriell, da sie klein bzw. vergleichsmessend sind.
- Lokaler ARM64-Vergleich mit dem gelockten xdist 3.9.0 (2 Worker): 736 bestanden/3 übersprungen in 504,06 s gegenüber 755,53 s seriell; ein einzelner Lauf ist
  kein allgemeiner Laptop-/CI-Kapazitätsnachweis.

Demo-Konten: demo.anna@example.invalid, demo.ben@example.invalid, demo.clara@example.invalid; normale Konten mit unbrauchbaren Passwörtern. Login ist unter
http://127.0.0.1:8000/konto/anmelden/ erreichbar. Bestehende Demo-Passwörter werden durch Updates nicht überschrieben; für einen lokalen Test ein Passwort
interaktiv setzen (siehe unten). Mitgliedschaftsdatensätze, Rollenverwaltung, MFA und echte Payment-Adapter folgen ihren eigenen Issues. Der Payment-Mock ist
nur ein lokales Testwerkzeug, keine Zahlungsbuchung, kein HTTP-Endpunkt und kein PayPal-Sandbox-Aufruf. Mailpit ist nur lokal/test, keine Live-Email.

Backup/Restore ausschließlich für synthetische Daten. `make backup-verify`, `make backup-list`, `make backup-prune` und `make status` ergänzen die lokale
Betriebsführung; destruktive Befehle verlangen weiterhin eine ausdrückliche Bestätigung und arbeiten nur auf dem isolierten lokalen Projekt. Restore ist bei
gleicher Schema-Version vorgesehen: pg_restore --clean ersetzt im Dump enthaltene Objekte, nicht beliebige zusätzliche Tabellen; DB und Medien sind nicht
gemeinsam atomar. Bei Fehler bleibt der App-Container gestoppt (Sicherheitskopie vorhanden, manuell prüfen). Keine echten Daten/Secrets. Die produktive
verschlüsselte Offsite-Sicherung, konsistente Recovery und Freigabe bleiben getrennt und sind bis zur Freigabe nicht als praktisch validiert dokumentiert (siehe
[BACKUP_RESTORE.md](BACKUP_RESTORE.md)). Kein make reset/restore gegen Produktion, keine Docker-Prune-Befehle.

Start, Wartung und Wiederanlauf ausschließlich mit den Make-Befehlen. Direkte Compose-Starts umgehen die Startprüfung für Worker und Mailpit.

### Lokaler Backup-/Restore-Drill (#72)

Der lokale Drill verwendet ausschließlich synthetische Daten und ersetzt weder die verschlüsselte Offsite-Sicherung noch den produktionsnahen Upgrade-/Restore-Nachweis aus #72/#73.

1. Ausgangsstand sichern: `make backup`. Das Skript prüft die Medienkonsistenz, stoppt App/Worker, erzeugt `database.dump`, `media.tar` und `SHA256SUMS` unter
   `backups/local-...` und startet den Stack anschließend wieder.
2. Nach dem Backup eine synthetische Änderung erzeugen, z. B. einen Testdatensatz und Markerdateien in `/app/media/public` und `/app/media/private`, damit der
   Restore nachweisbar auf den Sicherungsstand zurückführt.
3. Restore ausführen: `make restore BACKUP=backups/local-... CONFIRM=local-dev`. Das Skript prüft Pfad, Dateien, Checksums und Medienarchiv, erzeugt eine
   Recovery-Sicherung, stellt DB/Medien wieder her, prüft `migrate --check` und `audit_cms_media --check` und aktiviert die Mail-Sperre. Nach Erfolg läuft nur
   die App; Worker und Mailpit bleiben bis zur dokumentierten Prüfung und Freigabe gestoppt.
4. Nachkontrolle: Datenbestand und Medien-Hashes entsprechen dem Ausgangsstand, synthetische Marker sind entfernt, `make mail-status` zeigt die Sperre, `/healthz/` und `/readyz/` antworten ok.
5. Nur im synthetischen Testbetrieb: Sperre mit dem Zeitstempel aus `make mail-status` über `mail_outbox --clear-restore-quarantine --confirm-reviewed
   '<Zeitstempel>'` aufheben und mit `make up` den Stack wieder vollständig starten. Bei produktivem Wiederanlauf ist zusätzlich die externe Reconciliation nach
   #73 erforderlich.

Schlägt die Medienprüfung vor dem Dump fehl, bricht `make backup` vor der Sicherung ab; App/Worker bleiben bis zur Ursachenklärung gestoppt. Manipulierte
Checksums, Symlinks oder Archive ohne erwartete Mail-Sperre werden vor jedem Restore-Schritt abgewiesen.

Historischer lokaler Nachweis (22.12.2026, Basis `596096e`): siehe [Historienanhang](../CHANGELOG.md#historische-nachweise).

### Mail nach Restore oder Upgrade

`make restore` akzeptiert ausschließlich synthetische, schemagleiche Archive mit der Versandsperre. Es übernimmt keinen archivierten Freigabestatus. Nach Erfolg
startet nur die App. `make up`, `make update` und der Wiederanlauf nach `make backup` prüfen die Migrationen und die Sperre. Fehlt bei einem abgebrochenen
Restore die Sperrzeile, bleibt der Start blockiert: Ursache und Sicherung prüfen, Restore kontrolliert abschließen. Keine Zeile von Hand erzeugen.

`notifications.0004` sperrt auch beim Upgrade mit bestehenden Konten oder Aufträgen. Der Upgrade-Schritt erhält die bisherigen Aufträge. Während der Sperre
läuft der gemeinsame Worker einschließlich der zeitgesteuerten Mitgliedschaftsverarbeitung nicht. `make mail-status` zeigt den Sperrzeitpunkt. Vor Wiederanlauf
müssen die verantwortlichen lokalen Betreiber auch nach dem Backup bereits ausgeführte Vorgänge, unklare Annahmen, offene Kalenderstapel, Völker- und
Beitragsmeldungen sowie Erinnerungen abgleichen. Diese Prüfung ist außerhalb des Portals erforderlich. Ein Freigabebefehl ersetzt sie nicht.

Offene `pending`-, `sending`- und `dead/connect`-Aufträge blockieren die Freigabe. Beim Restore werden sie automatisch als unklar markiert und die
verschlüsselten Nutzdaten entfernt. Beim Upgrade nur mit ausdrücklicher Genehmigung nach Sicherung und Prüfung mit `docker compose exec -T app python
src/manage.py mail_outbox --quarantine-restored` so behandeln; sonst gesperrt lassen. Anschließend den aktuellen Sperrzeitpunkt erneut ablesen.

Nur nach ausdrücklicher Freigabe im isolierten synthetischen Testbetrieb: `docker compose exec -T app python src/manage.py mail_outbox
--clear-restore-quarantine --confirm-reviewed '<Zeitstempel aus make mail-status>'`, danach `make up`. Die Bestätigung gilt nur für die aktuelle Sperre. Ab dem
Aufheben können direkte Testmails wieder ausgelöst werden. Unklare Altaufträge bleiben gesperrt; fällige, bislang fehlende Fachaufträge können neu entstehen.
Kein automatischer Wiederanlauf mit älterem Code oder alten Archiven.

## Anmeldung und Passwort-Reset (#26)
Nach `make update` im lokalen Repository bei laufendem Stack:

```sh
docker compose exec app python src/manage.py changepassword demo.anna@example.invalid
```

Ein selbst gewähltes Testpasswort interaktiv eingeben. Kein festes Standardpasswort und kein Passwort in Shell-Historie oder Git. Anmeldung:
http://127.0.0.1:8000/konto/anmelden/. Passwort vergessen: http://127.0.0.1:8000/konto/passwort-vergessen/, Reset-Mail in http://127.0.0.1:8025/. Das Konto muss
ein verwendbares Passwort haben; unaktivierte Demo-Konten erhalten keine Reset-Mail. Link 30 Minuten gültig. Abmeldung ausschließlich POST mit CSRF. Nach
Anmeldung das persönliche Dashboard; eine Anmeldung allein gewährt keine Vereinsdaten oder Adminrechte. Die Startseite / verwendet ab #30 das gemeinsame
Designsystem; echte freigegebene Inhalte folgen im CMS.

## Zwei-Faktor-Authentifizierung (#27)
Nach `make update` und Anmeldung unter „Mein Konto → Passwort und Sicherheit“ die Zwei-Faktor-Authentifizierung einrichten, Passwort bestätigen, QR-Code lokal
mit einer Authenticator-App scannen und sechsstelligen Code bestätigen. Acht Wiederherstellungscodes sicher notieren; ausschließlich synthetische Konten
verwenden. Nach Abmeldung erneut mit Passwort und frischem TOTP oder einem unbenutzten Wiederherstellungscode anmelden. Ein bereits genutzter TOTP-Code wird
auch innerhalb desselben 30-Sekunden-Intervalls abgelehnt. Austausch und Abmeldung anderer Sitzungen erfordern kürzlich bestätigte MFA und Passwort. Kein
Zurücksetzen des Faktors nur per E-Mail. Keine Screenshots von QR-Codes/Schlüsseln oder Wiederherstellungscodes teilen.

## Einladungen (#28)
Nach `make update` im lokalen Stack:

```sh
docker compose exec app python src/manage.py demo_invitation demo.neu@example.invalid
```

Öffne Mailpit (http://127.0.0.1:8025/), melde dich ggf. im Browser ab und öffne den Einladungslink. Passwort selbst festlegen; der Link gilt 48 Stunden und kann
nur einmal zur Kontoanlage genutzt werden. Verwende bei erneutem Test eine neue synthetische Adresse oder stelle eine noch nicht angenommene Einladung erneut
aus. Bei abweichendem DEV_PORT `--port <Port>` angeben. Bestehende Konten werden nicht überschrieben; keine automatische Vereinsmitgliedschaft oder Rolle, keine
echten E-Mails. Links nicht teilen. Vorstandseinladungen folgen der abgesicherten Rollen-/Mitgliederverwaltung und SMTP-Freigabe.

## Rollenverwaltung (#85)
Nur im isolierten Entwicklungsstack mit synthetischen Konten. Das erste Recovery-Konto muss bereits ein verwendbares Passwort und einen eingerichteten Authenticator haben:

```sh
docker compose exec app python src/manage.py demo_role_admin demo.anna@example.invalid
```

Einmalige Initialisierung; keine automatische Rolle oder produktive Berechtigung. Danach anmelden, MFA bestätigen und unter „Administration → Rollen und Rechte“
die Rollenverwaltung öffnen. Normale Rollenänderungen benötigen eine gültige MFA-bestätigte Anmeldung (maximal acht Stunden, Ende beim Schließen des Browsers).
Im Rollenverwaltungskontext erfordert die Verwaltungsdelegation eine Bestätigung innerhalb der letzten 2 Stunden; global gilt das 2-Stunden-Fenster für alle frischen MFA-Pflichten (u. a. E-Mail-Wechsel, Recovery und Finanzmutationen). Rollen bearbeiten oder neue Rollen anlegen, Rollen/Einzelrechte mit
optionalem Ablaufdatum anderen Testkonten zuweisen, Zuordnungen widerrufen. Recovery-Administration kann andere MFA-Konten mit ausdrücklich begrenzten
Verwaltungsrechten ausstatten. Recovery-Administratoren dürfen fachliche Rollen und Einzelrechte für alle zugelassenen Konten einschließlich des eigenen Kontos
vergeben, bearbeiten und entziehen. Delegierte Administratoren dürfen weder eigene Rechte noch Rechte/Rollen von Verwaltungskonten ändern. Die eigene
Verwaltungsdelegation bleibt geschützt; fachliche Rechte ersetzen keine Verwaltungsdelegation. Fünf Amtsvorlagen beginnen ohne Rechte. Zuordnungen werden mit 50
Einträgen je Seite angezeigt; das Änderungsprotokoll zeigt die letzten 50 Ereignisse. Produktiv bleibt die Verwaltung gesperrt, bis Mitgliedschaftsadapter und
Freigabe vorliegen.

Mehrere Einzelrechte können gleichzeitig gewählt werden. Nicht mehr benötigte Rollen ohne aktuelle oder zukünftige Zuordnung lassen sich archivieren; die
Historie bleibt erhalten. Bei leerer Delegationsauswahl ein zweites Testkonto mit Passwort und MFA einrichten. Die zusätzliche 2-Stunden-MFA-Prüfung gilt für
die Verwaltungsdelegation und sicherheitskritische Kontoaktionen; global gilt das 2-Stunden-Fenster für alle frischen MFA-Pflichten einschließlich E-Mail-Wechsel, Recovery und bestätigter Finanzmutationen.

## Designsystem (#30)
Nach `make update` die Startseite http://localhost:8000/ öffnen. Die lokale Designvorschau wechselt die öffentliche Website zwischen A Natur & Heimat, B Honig &
Charakter und C Klar & digital für dieselbe Browsersitzung; berechtigte Administrierende finden sie auch unter „Administration → Erscheinungsbild“. Das Portal
behält seine Seitenleiste und sein unabhängiges Design. Die Sitzungsvorschau veröffentlicht keine Änderungen; persistente Designkonfiguration folgt der
getrennten CMS-Entwurfs-/Publikationslogik. Inhalte sind Platzhalter bis G1. Bei 360px, Tastatur und Browserzoom testen.

## Webseitenverwaltung (#31)
Im lokalen Stack per Rollenverwaltung einem zweiten synthetischen Testkonto (z. B. Ben) die Rechte „Design bearbeiten“, „Design veröffentlichen“, „Inhalte
bearbeiten“ und „Inhalte veröffentlichen“ zuweisen. MFA auf diesem Konto einrichten; mit Ben anmelden, „Webseitenverwaltung → Seiteninhalte“ oder
„Administration → Erscheinungsbild“ öffnen. Rechte können getrennt vergeben werden. Entwurf speichern, öffentliche Vorschau prüfen, Veröffentlichung in der
oberen Karte „Veröffentlichungsstatus“ ausdrücklich bestätigen. Früheren Stand als neuen Entwurf übernehmen und erneut veröffentlichen. Die temporäre
Designvorschau auf der Startseite kann auf „Veröffentlichtes Design“ zurückgestellt werden. Keine echten personenbezogenen Daten, Rechtstexte, Amtsdaten oder
Bilder; Uploads/WYSIWYG im lokalen Stand gemäß #33/#166; echte Freigaben bleiben offen. Produktion gesperrt.

## Redaktion und Medien (#33)
`make update` baut den lokal gebündelten Tiptap-Editor (Node ausschließlich im Build). Ben benötigt die bisherigen Design-/Inhaltsrechte; zwei zusätzliche
explizite Leserechte „Interne Nachrichten lesen“ und „Vorstandsnachrichten lesen“ stehen zur Verfügung. Webseitenverwaltung → Nachrichten verwalten oder
Seiteninhalte. Editor: Überschriften, Formatierung, Tabellen, HTTPS-Links, interne Ziele und Aktionsbuttons. JPEG/PNG auswählen oder einzeln hineinziehen;
Browseroptimierung bis 20 MiB Original, serverseitig maximal 4 MiB Eingabe und 4 Megapixel. Alternativtext und Bildunterschrift sind optional; für informative
Bilder einen aussagekräftigen Alternativtext empfehlen. Berechtigte Leser erreichen die internen Nachrichten über die Portalnavigation und das Dashboard.
Vereinsidentität: eigene Bilder direkt beim jeweiligen Feld hochladen und sofort übernehmen; alternativ vorhandene Bilder auswählen und speichern.
Theme-Einstellungen getrennt unter Erscheinungsbild. Nachricht mit Sichtbarkeit und optionalem Zukunftstermin veröffentlichen; Archivieren blendet sie inklusive
Medien aus. Nur synthetische Testinhalte, keine Produktivpublikation. PDF/sonstige Anhänge noch gesperrt.

### Review-Härtung #33
- Für interne bzw. Vorstandsnachrichten benötigt die Redaktion zusätzlich zum Bearbeitungs-/Publikationsrecht das jeweilige Leserecht. Frühere vertrauliche Revisionen behalten ihren Schutz.
- Während einer gültigen MFA-bestätigten Anmeldung können Entwürfe gespeichert, Bilder hochgeladen und Veröffentlichungen durchgeführt werden. Bei abgelaufener
  Sitzung erneut anmelden; der JavaScript-Editor behält fehlgeschlagene Eingaben im geöffneten Fenster. Keine Browser-Lokalspeicherung vertraulicher Inhalte.
- Leere, unbenutzte Nachrichten können ausdrücklich verworfen werden. Gespeicherte Historien bleiben erhalten. Bei einem beabsichtigten Zielgruppenwechsel
  können vorhandene Bilder ausdrücklich kopiert werden; erst die Publikation macht neue öffentliche Bilder sichtbar.
- Medienkonsistenz rein lesend prüfen: `docker compose exec app python src/manage.py audit_cms_media --check`. Nicht verwendete Dateien werden gemeldet, nicht
  gelöscht. Backup/Restore bricht bei inkonsistenten Referenzen ab; bei einem fehlgeschlagenen Restore vor erneutem Start Ursache prüfen und gesicherte
  Ausgangslage verwenden.

Bestehende Artikel mit mehr als 32 internen Links bleiben gespeichert und lesbar; zusätzliche unterschiedliche Ziele werden bei der Darstellung neutral
behandelt. Beim erneuten Bearbeiten/Publizieren gelten die neuen Linkgrenzen. Vor einem expliziten Restore wird auch ein inkonsistenter Ausgangsbestand separat
gesichert; nach dem Restore ist eine erfolgreiche Konsistenzprüfung erforderlich.

Nachrichtendetails nutzen die verfügbare Breite; Fließtext bleibt lesefreundlich begrenzt, Bilder behalten ihr Seitenverhältnis. Die Auswahl der Sichtbarkeit
nennt fehlende Zielgruppen-Leserechte ausdrücklich. Ohne interne Rechte wird bei neuen Entwürfen nicht automatisch auf öffentlich gewechselt.

Startseite: Die zwei neuesten veröffentlichten öffentlichen Meldungen erscheinen groß, bis zu vier ältere darunter in derselben einspaltigen Listenansicht wie
unter „Alle Nachrichten“. Auf breiten Bildschirmen steht das Vorschaubild links neben dem Text, mobil darüber. Alle Nachrichtenkacheln (auch ältere Meldungen)
verwenden das erste Bild der wirksamen Revision sowie die Kurzbeschreibung oder einen automatisch gekürzten Textauszug (max. 280 Zeichen). Ohne Bild wird kein
Platzhalter angezeigt. Öffentliche und interne Nachrichtenübersichten sind einspaltig und zeigen zehn Beiträge pro Seite; Suchfilter bleiben bei der
Seitennavigation erhalten.

Bildbedienung im Editor: „Bild einfügen“ enthält ausschließlich den Upload; optionale Bildtexte sind separat aufklappbar. Nach erfolgreichem Einfügen schließt
sich der Uploadbereich. Vorhandene Bilder im Editor anklicken, um das getrennte Bearbeitungsfeld einzublenden. „Bildtexte übernehmen“ aktualisiert das
ausgewählte Bild im Entwurf; wie gewohnt anschließend den Entwurf speichern.

Die veröffentlichte Seite „Mitglied werden“ wird auf der Startseite ausschließlich im Kontaktbereich verlinkt. Ist der Kontaktbereich in der Designkonfiguration
deaktiviert, erscheint der Link ersatzweise unter „Unser Verein“, sofern dieser Bereich aktiviert ist. Die Inhaltsseiten bleiben eigenständig bearbeitbar;
unveröffentlichte Mitgliedschaftsinformationen werden nicht verlinkt.

Nachrichtenübersichten zeigen die Anzahl der für die jeweilige Ansicht berechtigten und zur Suche passenden Nachrichten, den aktuellen Bereich und Seitenzahlen.
Die Leseranzahl wird aus validierten wirksamen Revisionen ermittelt; nur die angezeigte Seite erhält Bild-Teaser. Berechtigte Redakteure können direkt aus
„Interne Nachrichten“ einen Entwurf anlegen; dafür sind globale Erstellungsrechte und interne Leserechte erforderlich. Die bestehende MFA- und
Publikationsprüfung bleibt unverändert.

## Vereinsportal (#166)

Nach Anmeldung erscheint das Dashboard unter `/konto/`. Vorhandene öffentliche und berechtigt sichtbare interne Nachrichten sind direkt verlinkt. Unter Mein
Konto sind persönliche Daten und Passwort/MFA/Sicherheit getrennt erreichbar. Öffentliche Webseite steht als erster Navigationslink, Dashboard direkt danach.
Administration enthält Vereinsidentität, Erscheinungsbild und Rollen/Rechte entsprechend der Berechtigung. Lokale SVG-Icons kennzeichnen Links und Gruppen.
Seiteninhalte und Nachrichtenverwaltung sind getrennte Ziele; alte CMS-Übersicht leitet bei reinen Design-/News-Rechten auf das passende Ziel weiter.
Öffentliche Themes beeinflussen das Portal nicht. Desktop: Abmelden bleibt unten in der Seitenleiste; mobil ist das Menü einklappbar. Für #166 lokal mit
normalen Konten, Redaktion, Design- und Rollenadministration, 360px, Tastatur und Zoom prüfen. Künftige Ausleihen, Beiträge, Bestellungen und Termine kommen mit
den fachlichen Modulen hinzu.

Adapter für Folgeaufgaben werden über `website.portal.register_navigation` und `register_dashboard` registriert; kein Modul ohne eigene serverseitige Policy.
Verbindlich sind UI_GUIDELINES, PERMISSION_MODEL und MODULE_CONTRACTS. Ein sicherer interner Login-next-Pfad bleibt bis zum Abschluss der MFA erhalten.
Historische Portalnavigation-Overrides werden bei öffentlichen Designänderungen nicht gelöscht.

Unter „Administration → Erscheinungsbild“ zeigen alle zehn Hex-Felder die effektive Farbe. Der native Farbknopf öffnet die Farbauswahl; Hex-Eingabe und Picker
sind synchron. Leere Felder erben weiterhin die Vorlage (auch beim Wechsel zwischen A/B/C). Zum Entfernen eines individuellen Farbwerts das Hex-Feld leeren.
Ohne JavaScript bleiben die Hex-Felder nutzbar. Farben stehen als letzter Einstellungsbereich. Änderungen speichern nur den Entwurf; serverseitige
Farb-/Kontrastvalidierung und Veröffentlichung bleiben unverändert.

Vereinsbilder: Logo, Favicon und Titelbild haben jeweils einen eigenen Upload direkt unter der Auswahl und Vorschau. Ein Upload übernimmt nur das gewählte Bild
direkt auf der öffentlichen Test-Webseite; gespeicherte Designwerte und ausstehende Designentwürfe bleiben getrennt erhalten. Auch vor dem ersten Entwurf
möglich. Die Bildbibliothek zeigt vorhandene Bilder, Abmessungen, Datum und Verwendung. Andere ungesicherte Identitätsänderungen vorher speichern; JavaScript
warnt vor deren Verwerfen. Veraltete Bearbeitungsstände werden nicht überschrieben.

Designbilder werden bei Bedarf im Browser vor dem Upload verkleinert bzw. komprimiert (JPEG/PNG, Original max. 20 MiB/40 MP, Ziel max. 1600 px und 4 MiB;
PNG-Transparenz bleibt erhalten). Nach Erfolg zeigt die Vereinsidentitätsseite den Hinweis samt gespeicherter Größe und Auflösung. Servergrenzen und
Mediensicherheitsprüfung bleiben unverändert. Ohne geeignete Browserfunktionen kleine Dateien verwenden; zu große Requests erhalten HTTP 413 mit verständlichem
Rückweg zur Vereinsidentität.

Ab #166: Administration → Vereinsidentität übernimmt Vereinsname, Untertitel und Bildzuordnungen beim Speichern direkt auf der öffentlichen Test-Webseite.
Einzeluploads übernehmen nur das gewählte Bild. Administration → Erscheinungsbild enthält die eigentliche Theme-Konfiguration mit
Entwurf/Vorschau/Veröffentlichung. Beide bisherigen Designrechte werden für die Direktübernahme benötigt. Alte noch nicht öffentliche Identitätswerte sind auf
der Identitätsseite vorausgewählt; gesondert speichern. Bestehende Designentwürfe bleiben unveröffentlicht; Reset und Restore des Themes ändern nicht die
öffentliche Vereinsidentität.

Bildbibliothek: Alle aktuell nicht veröffentlicht zugeordneten Vereinsbilder können unter „Bild löschen → Endgültig löschen“ entfernt werden, auch wenn sie in
früheren Versionen verwendet wurden. Aktuelles Logo, Favicon und Titelbild bleiben geschützt. Eine alte, noch nicht übernommene Bildauswahl wird bei Löschung in
einer neuen Entwurfsrevision auf die aktuelle Zuordnung bzw. Standard zurückgesetzt; der übrige Entwurf bleibt erhalten. Historische Theme-Vorschauen und
Wiederherstellungen verwenden die aktuelle Vereinsidentität. `audit_cms_media` prüft aktuelle Theme-Referenzen sowie alle historischen Seiten-/News-Referenzen.
Rechte, MFA, CSRF, Löschung nach DB-Commit und Orphan-Protokollierung bleiben unverändert.

Rich-Text-Absätze im Nachrichten-/Seiteneditor behalten normalen Block- und Inline-Textfluss; die Grid-Regel für Formularabsätze darf nicht in die Schreibfläche
hineinwirken. Fett, kursiv, unterstrichen und Links bleiben innerhalb des Absatzes.

Publizieren: Nachrichten, Seiteninhalte und Erscheinungsbild nutzen die obere Karte „Veröffentlichungsstatus“ neben dem gespeicherten Stand. Entwurf, live,
geplant und archiviert sowie Zielgruppen sind getrennt erkennbar. Kein zweites Formular. Die Icon-Formatierungsleiste grenzt an die Schreibfläche;
Tabellenwerkzeuge im Dropdown, Links und Bild-Upload separat. Aktive Formatierungen hervorgehoben. Die Vereinsidentität hat dagegen keinen regulären Entwurf und
keine zusätzliche Publikationsaktion.

#166 Migration 0007: Vor dem Upgrade eine konsistente Datenbank- und Mediensicherung anlegen und Anwendungs-Schreibzugriffe stoppen. `make update` verwendet die
neue Anwendung mit migriertem Schema. Für einen Rollback zuerst mit der neuen Codeversion die Migration auf `website 0006_publication_cancel_action`
zurückführen (sie rekonstruiert neue kombinierte Theme-Payloads), danach erst die alte Anwendung starten. Keine gleichzeitigen Writer verschiedener
Schemaversionen. Vorherigen DB-/Medienbackup behalten; Rollback nur nach erfolgreich geprüfter PostgreSQL-Migration.

PDF-Anhänge (#33) benötigen qpdf und prlimit (Debian: qpdf und util-linux). Die Dev-/Runtime-Images installieren die Distributionspakete; bei direkter
Host-Entwicklung müssen sie vorhanden sein. Fehlt der Validator, werden PDF-Uploads abgelehnt. Kein zusätzliches Dateisystem-Volume oder Datenbankmigration;
gemeinsame Medienquoten und audit_cms_media prüfen auch PDF-Referenzen. Vor dem Update Datenbank und Medien sichern.

## Kontaktformular (#34)
Nach `make update` öffentliche Navigation „Kontakt“ öffnen (alternativ `/kontakt/`), synthetische Nachricht absenden und Mailpit unter http://127.0.0.1:8025/
prüfen. Name und Betreff optional, E-Mail und Nachricht erforderlich. Standardempfänger `kontakt@example.invalid`; `CONTACT_RECIPIENT` in der lokalen `.env`
kann eine andere `@example.invalid`-Adresse wählen; nach `make update` wird sie an den App-Container übergeben. Keine echten Adressen/Daten; kein Versand
außerhalb Mailpit. Produktiv bleibt das Formular bis #45/#47 und Freigabe aus. Nach fünf POST-Anfragen je Quelle innerhalb eines 15-Minuten-Fensters greift das
Limit.

## #47 Lokale Mailwarteschlange
Nach `make update` eine synthetische Kontaktanfrage abschicken. Die Nachricht wird jetzt in der DB angenommen; Mailpit erhält sie automatisch durch den
Compose-Dienst worker (60s Pause zwischen Durchläufen). `make mail-status` zeigt aggregierte Zustände und maximal 20 fehlerhafte Auftrags-IDs mit festen
Fehlercodes, ohne Inhalte. `make mail-run` verarbeitet bis zu fünf fällige Aufträge. Danach Mailpit auf localhost:8025 prüfen. Sichere Verbindungsfehler werden
zeitversetzt erneut versucht; `docker compose exec app python src/manage.py mail_outbox --retry <UUID>` merkt genau eine zusätzliche Versuchsserie für einen
noch nicht abgelaufenen `dead/connect`-Auftrag vor. `uncertain` niemals wiederholen; Mailpit/Transportzustand prüfen. Keine echten Adressen. Der Worker startet
automatisch mit make up/update; make mail-run bleibt optional für sofortige Tests, make mail-status für Diagnose. Kein Host-Timer. Bei Backup/Update/Restore
wird der Worker mit der App gestoppt; nach lokalem Restore werden alte ausstehende/unklare bzw. wiederholbare Jobs gegen versehentlichen Replay gesperrt.

## Rundschreiben (#48)

Nach `make update` im lokalen synthetischen Stack einem Testkonto mit MFA die globalen Rechte „Inhalte bearbeiten“, „Inhalte veröffentlichen“ und das neue
„Rundschreiben versenden“ über die Rollenverwaltung zuweisen. Unter Vereinsverwaltung → Rundschreiben (`/verwaltung/rundschreiben/`) einen Entwurf anlegen,
Betreff/Inhalt im gemeinsamen Editor (ohne Bildupload/Bildwerkzeuge, mit initialen Linkwarnungen) und die Empfängerauswahl „Alle aktiven Mitglieder mit
E-Mail-Adresse“ oder aktive, nicht archivierte Rollen (ODER, dedupliziert) speichern. Die Vorschau zeigt HTML-Inhalt samt Plain-Text-Alternative,
Empfängerzahlen je Rolle/Gesamt und aggregierte Ausschlussgründe, aber keine Namen/Adressen. Mit „Sofortversand bestätigen“ wird der unveränderliche,
versiegelte Empfängersnapshot gespeichert und exakt die geprüfte Vorschauausgabe in die bestehende Mailwarteschlange übernommen; `make mail-status`, `make
mail-run` bzw. der Compose-Worker und Mailpit (`localhost:8025`) zeigen den Zustand, ohne echte Mails zu versenden. Keine echten Adressen/Daten; Rollenempfänger
nur aktive gebundene Mitglieder, Offline-Mitglieder sind bei „Alle aktiven Mitglieder“ enthalten; zugestellt wird an die gültige Mitgliedskontaktadresse, nicht
an eine abweichende Konto-Login-Adresse; Rollenwiderruf/-archiv/-intervall stoppt den Versand vor Einreihung und vor SMTP. Ungültige/archivierte Rollen,
fehlende Rechte/MFA, CSRF, veraltete Vorschau, Linkzieländerung, Restore-Kennung (`notifications.0007`/`0008`, auch bei Neuanlage der Sperrzeile neu),
Größengrenzen, manipulierte Snapshots, Restore-Sperre und Transportgate fail-closed prüfen. `notifications.0006` entfernt die frühere Rundschreiben-Präferenz
per `RemoveField`; die Rückmigration ergänzt die Spalte mit Default false ohne Rekonstruktion alter Opt-in-Werte; leere historische #46-Ereignisse zur
Rundschreiben-Kategorie bleiben im Audit, erscheinen aber nicht als leere Einträge in der aktuellen Historie; unter Mein Konto → Benachrichtigungen bleiben nur
„Termine“ und „News“ als optionale Kategorien.

## Mitgliedsanträge #38
Nach `make update` öffentliche Seite `/mitglied-werden/` öffnen. Ausschließlich synthetische Namen und `@example.invalid`-Adresse verwenden. Antrag absenden,
Mailpit auf localhost:8025 prüfen (Worker automatisch, optional make mail-run), Link öffnen und ausdrücklich bestätigen. Berechtigung „Mitgliedsanträge
einsehen“ für ein lokales Verwaltungskonto zuweisen, dann Vereinsverwaltung → Mitgliedsanträge öffnen. E-Mail-Bestätigung ist kein Beitritt; #39 übernimmt
Aufnahme. Link 24h, keine zweite aktive Anfrage pro E-Mail; produktive Felder/Fristen/Datenschutz noch freizugeben.

#38: Formular ohne Typauswahl. Auch unbestätigte Anträge stehen in der Antragsliste. Mailstatus getrennt von E-Mail-Bestätigung; bei ausstehendem Versand `make
mail-status`, `make mail-run`, `docker compose logs --tail=80 worker` und Mailpit prüfen. Links im Editor unter Vereinsfunktionen, direkter CTA auf Startseite.
Ausschließlich synthetische Daten.

## Lokale CI-Vorprüfung

- `make check`: Roadmap-Selbsttest, CI-/Vulnerability-Policy-Unit-Tests, Shell-Syntax, einmaliger lokaler Image-Build (inkl. Editor-Tests), Lockfile, Ruff,
  Migrationscheck und Migration auf separater tmpfs-PostgreSQL-Testinstanz, Django-Check und vollständiger pytest-Lauf. Abbruch bei Fehler; keine Migration/Seed
  im laufenden Dev-Stack. Python 3 auf dem Host und bestehendes `make init` erforderlich.
- `make check-security`: Bandit, pip-audit über den fail-closed Gate-Wrapper mit exakter, ablaufender Owner-Ausnahme (vollständige Befunde bleiben sichtbar),
  Gitleaks (redacted), npm audit; Netz für aktuelle Advisory-Daten nötig, keine Live-Secrets oder Dev-Daten in Scancontainern.
- `make check-images`: baut App/Postgres/Caddy lokal und bewahrt Trivy-Rohberichte, kontextuelle Reports und SBOMs auf. Gültige prüfpflichtige CVE-Befunde
  warnen gemäß Ownerentscheidung 18.12.2026 und werden vor Release gebündelt geprüft; Scanner-, Berichts- und andere Gatefehler blockieren weiterhin. Reportpfad
  wird ausgegeben. Standardmäßig liegt der Scan unter `${XDG_CACHE_HOME:-$HOME/.cache}/imkerverein-scans`; `TMPDIR` überschreibt den Speicherort. Temporäre
  Image-Archive und Cache werden aufgeräumt. Keine Releasequalifikation, Publikation oder Deployment; die unabhängige AMD64-/ARM64-Releasequalifikation aller
  drei Images ist derzeit blockiert.
- `make check-all`: lokale Vorprüfung inklusive Security/Images, fail-fast bei Fehlern. Kein GitHub-Workflow. Nicht identisch mit der vollständigen Release-CI
  (insbesondere Restore, Caddy/Compose-Smoke, Last-/Browserqualifikation und exakte GHCR-Artefakte); die PR-CI bleibt Pflicht. Kein `make reset` erforderlich.

`make benchmark` runs the opt-in synthetic PostgreSQL benchmarks on isolated test containers: the route benchmark (5/25/100 members, 50/250/1000 news; 1000 is
deliberate stress beyond the present editor limit) and the finance integrity scanner benchmark (1,200 members, three reporting years, assessments/corrections,
ledger, cash book and association evidence; query count, scan/command latency, `tracemalloc` and process peak RSS, without raw SQL or fixture contents). Run
first on the baseline branch and then the candidate on the same host; record git SHA and Docker limits separately. In-process Django client timing is not
HTTP/browser TTFB, LCP/CLS or whole-stack pico memory; qualify those separately using the existing resource-test environment and browser. Not part of ordinary
CI.

#176: Migration 0009 adds derived news validation evidence only (no revision content change). `make update` refreshes existing local published/scheduled news
after migrations; invalid revisions remain excluded and force the exhaustive compatibility path. New publications stamp the exact PostgreSQL JSONB payload. SQL
count/slice is used only when all matching effective revisions have current evidence; returned payloads are validated again. Production backfill/qualification
requires separate approval. Rollback removes only the derived column.

### Runtime smoke comparison

`make benchmark-runtime` builds disposable production-profile images and compares one sync worker, four gthread threads, and gthread with 60-second database
connections at 1/4/20 concurrent HTTP requests. It uses its own Compose project, test database, loopback port 18080 and resource limits. It prints TTFB, total
latency and a Docker memory snapshot; production feature guards remain enabled, so this is not a representative authenticated CMS load test. Use `make
benchmark` for synthetic application query growth and the browser for actual network timings. Keep production defaults until representative load, memory and
restore gates have been measured.

### Code quality preflight

`make quality-report` reports additional Ruff complexity, simplification, Python/Django correctness and performance rules (C90, PLR, SIM, B, PERF, DJ, PIE). It
is deliberately separate from the current blocking lint gate: review findings before enabling additional rules, never blanket-ignore the repository. B006
(mutable argument defaults) joins blocking lint. `make check` runs lint over the whole repository. Existing images without variants continue serving their
original data; new uploads and audience copies generate bounded 320/800 px JPEG/PNG derivatives only if smaller. Backfill of old media and WebP qualification
are separate measurement tasks, not read-side effects.

The opt-in SQL benchmark also reports the top application call stacks for internal routes in a separate untimed request (no SQL text or parameters).
Object-scope batches share fresh identity, membership and MFA checks only for explicitly grouped read projections; direct object checks and mutations remain
independent. Compare the batch with fresh individual policy calls and test revocation on the same request.

Privileged object-scope projections group manual role and direct grants in two queries per resource; automatic base-role grants retain the individual
non-privileged policy path. Theme navigation and member-detail action buttons use fresh read projections, not endpoint authorization. Regression tests compare
scoped grants, revoked grants and visible controls with independent object checks.

The GET/HEAD portal menu also groups unscoped privileged collection permissions (contact configuration, member applications and import) and reuses the content
list projection for news and page-editor menu visibility. The registered endpoint guards and historical audience checks remain independent; collection
projections reject scoped and automatic privileged grants.

Local GET/HEAD object-scope projections resolve the current synthetic account once per explicit batch and share the central policy's membership/MFA checks,
without caching or accepting caller-supplied identity. Member/type projections require MFA even for any future non-privileged codes. POST paths and direct
object authorization retain the existing checks. The member-list admission button reuses its list scope, while admission endpoints independently verify
authority.

### Query-Budgets und Messhistorie

Die deterministischen Tests sichern aktuelle Regressionsobergrenzen ab: öffentlich Startseite/News 20/12; interne Routen
Dashboard/Redaktion/Mitgliederliste/Mitgliederdetail 75/75/90/120, jeweils mit den bestehenden Wachstumstests. Diese Werte sind Regressionsobergrenzen, keine
Produktionskapazitätsmessungen. Direkte Objekt-, Kontodaten- und POST-Prüfungen bleiben unabhängig; die CMS-Navigation nutzt die bestehende gruppierte
GET/HEAD-Projektion einschließlich Board-Lesescopes ohne Änderung an Schreib- oder Objekt-Policy. Die Messwerte der vierten und fünften Runde (2026-12) stehen
im [Historienanhang](../CHANGELOG.md#historische-nachweise).

### Historische Mess- und Review-Checkpoints

Die früheren SQL-, Code-Quality- und lokalen Abnahme-Checkpoints (2026-12-15/16) stehen unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise).

## Verbindlicher Local-first-Ablauf (alle Arbeitspakete)

GitHub Actions auf den kostenlosen Standard-Runnern des öffentlichen Repositories ist die abschließende unabhängige Prüfung und darf ohne zusätzliche Freigabe
für CI-Läufe, Reruns, Dispatch, Fehleranalyse und Fehlerbehebung genutzt werden. Lokale Prüfungen bleiben die erste Wahl. Zwischenstände auf Feature-Branches
sammeln und lokal abnehmen; Push, PR-Erstellung, Merge und Deployment bleiben nach den Freigaberegeln zustimmungsbedürftig. Unnötige doppelte CI-Läufe
vermeiden, überholte PR-Läufe abbrechen und bestehende automatische Pflicht- und Security-Checks niemals umgehen. Änderungen an Workflow-Sicherheitsgrenzen,
Gate-Logik oder Berechtigungen werden wie Sicherheitsänderungen geprüft. Keine kostenpflichtigen Runner oder Dienste ohne Freigabe.

Agenten nennen vor der Implementierung einen kopierbaren lokalen Prüfbefehl mit `&&`, exaktem Branch/Head und manuellen Prüfschritten. Wenn sie Tests lokal
ausführen können, tun sie das zuerst; verbleibende manuelle Schritte bieten sie dem Owner an. Fehlt lokale Ausführung, bitten sie den Owner um die tatsächliche
Ausgabe. CI-Läufe zur Validierung und Fehlerbehebung sind ohne zusätzliche Freigabe zulässig; unnötige Duplikate vermeiden. Lokales Grün ersetzt weder die
erforderliche PR-CI noch die Release-Gates.

| Schritt | Lokale Ausführung |
|---|---|
| Kleine Korrekturschleife | make lint; gezielte Tests, falls verfügbar; bei zusammenhängendem Stand make check |
| Funktionale Abnahme | git pull --ff-only && make check; danach make update für Browserprüfung |
| Performance/ORM/Policy/Navigation | make check && make benchmark; aktuelle Budgets und Wachstum prüfen |
| Runtime/Container/Ressourcen | make benchmark-runtime zusätzlich; repräsentative Last bei Qualifikation separat |
| Security/Abhängigkeiten/Images | make check-security bzw. make check-images gezielt; am Ende in make check-all enthalten |
| Finale Codeabnahme | make check-all (enthält make check, daher nicht nochmals direkt hintereinander); make quality-check QUALITY_BASE=<genehmigter-SHA>; relevante Benchmarks, Browserprüfung und make quality-report |

Bei reiner Dokumentation passende Doku-/Policy-Checks, Secret-Prüfung und Review; bei unklaren Änderungen vollständige Prüfung. Zusätzliche CI-Läufe zur
Validierung und Fehlerbehebung sind ohne Freigabe zulässig; unnötige Läufe und neue Workflows ohne Bedarf vermeiden.

Nach einem PR-Merge darf die Main-CI nur dann ihre PR-Prüfungen überspringen, wenn der Workflow dieselbe erfolgreiche CI-Ausführung für exakt dieselbe PR,
denselben Base-/Head-SHA und denselben resultierenden Git-Tree fail-closed nachweist. Fehlende, mehrdeutige, stale, fehlgeschlagene, übersprungene oder
abgebrochene Nachweise führen immer zur normalen Main-CI. Infrastruktur-/Release-Scans und Release-Qualifikation bleiben unverändert. Details und Testfälle:
ADR-0019.

Beispiel für die laufende #180-Integration (Basis nach Bestätigung gemäß CODE_QUALITY.md):

```sh
git pull --ff-only && make check-all && make update && make benchmark && make benchmark-runtime && make quality-check QUALITY_BASE=ef334a95d35d4c83ba53b4a49cdb892591a804dd
```

Erweiterter vollständiger Report separat, damit bekannte Befunde andere Messungen nicht abbrechen:

```sh
make quality-report
```

Der Qualitätsvergleich benötigt einen sauberen Git-Arbeitsbaum, einen explizit festgelegten vollständigen Vorfahren-SHA, lokale Git-Objekte, Docker und
initialisierte Dev-Konfiguration. Der Image-Build ist lokal; der Ruff-Scan selbst läuft ohne Netzwerk auf archivierten Git-Snapshots, ohne .env,
Dev-/Produktivdaten oder Produktionsvolumes; beide Seiten mit demselben Ruff im lokalen Dev-Image und derselben Kandidatenkonfiguration. Ein Fehler oder
ungültiger Report darf nicht als Erfolg interpretiert werden. Der Report ersetzt weder das blockierende Ruff-Profil noch Sicherheits- oder manuelle
Review-Pflichten. Änderungen an Ruff-Konfiguration/Excludes und Grenzwerten bleiben freigabepflichtig.

Manuell vor Übergabe und CI: relevante Rollen (anonym, Mitglied, eingeschränkte Verwaltung und Redaktion), Rechteentzug, Fehlerzustände, Listen/Pagination,
Mobilansicht ca. 360px, Tastatur/Zoom, Layout, Mailpit und bei Bedarf Migration/Restore prüfen. Nur synthetische Daten. `git rev-parse HEAD` und `git status
--short` zur Zuordnung der Ergebnisse dokumentieren. Bei neuem Code-Commit betroffene Nachweise erneuern; für den finalen Kandidaten erforderliche Checks
nachweisen, keine veralteten Ergebnisse übernehmen.

### Historische Refactoring- und Abnahmecheckpoints

Die Checkpoints zu Lifecycle-Refactoring, gebündelter Wartbarkeit, lokaler Abnahme/SQLite-CLI und zum lokalen Abnahmenachweis vor CI (2026-12-15/16) stehen
unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise).

### Historische Implementierungs- und Testnotizen (#40–#43)

Die Implementierungs-, Zwischenstands- und lokalen Testnotizen zu #40 (CSV-Export), #42 (Profil/Änderungswünsche) und #43 (Völkermeldung) einschließlich der
damaligen Messwerte und offenen Nachweise stehen unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise).

### Meldejahr bearbeiten (#43)

Nach `make update` in Vereinsverwaltung → Völkermeldungen das Jahr auswählen und „Meldejahr bearbeiten“ öffnen. Globale Mitgliederverwaltung mit MFA
erforderlich; begrenzte Mitgliedsrechte reichen nicht. Meldebeginn, Frist und Erinnerungen mit Grund ändern; Stichtag nur vor der ersten Meldung. Änderungen und
alte/neue Werte im Protokoll prüfen. Migration 0027 ergänzt ausschließlich eine Audit-Tabelle; bestehende Meldungen und freigegebene Typregeln bleiben
unverändert. Bereits vorgemerkte/versandte Erinnerungen behalten ihre Deduplizierung; veraltete noch wartende Nachrichten können abgebrochen werden, kein
automatischer Neuversand. Bei unerwartet null Pflichtmeldungen die Aufteilung nach Pflicht/freiwillig/ungeklärt und gültige Regelversion prüfen; ein
freigegebenes Nein überstimmt ein Ja der Grundregel. Neue Regelversion ausdrücklich freigeben, kein Meldejahr neu anlegen.

### Historische Implementierungsnotizen (#43/#89–#93)

Die früheren Implementierungs- und Testnotizen zu Mitgliedschaftstypen (#43/#89), geschützten Dokumenten (#44), Profilfreigaben (#86), Zahlungsledger (#61) und
Beitragsverwaltung (#92/#93) stehen unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise).

## Jahresmeldungen und Abrechnungen mit Testdatum (#94)
Nur im isolierten Entwicklungsstack mit synthetischen Daten: in der lokalen, nicht versionierten .env optional `DEV_ANNUAL_DATE=2027-01-02` ergänzen bzw. ändern
und `make up` ausführen (Compose übernimmt die Änderung durch Neuerstellung der betroffenen Container). Das Portal zeigt das simulierte Datum an.
Jahresmeldungen, Stichtagssperre für Einzel-/Sammelabrechnung, Nachmeldefrist und zugehörige Aufgaben verwenden das Datum; Mitgliedschaftsregeln werden
weiterhin am tatsächlichen Meldejahresstichtag geprüft. Authentifizierung, MFA, Sitzungsdauer, Berechtigungsablauf, Audit-/Buchungszeitstempel,
Zahlungseingangsdatum, Mailworker und übrige Module verwenden unverändert die reale Zeit. Freigegebener passender Tarif und gespeicherte Meldungen bleiben
erforderlich. Zum Beenden die Zeile entfernen oder `DEV_ANNUAL_DATE=` setzen und erneut `make up`. Die Simulation erzeugt selbst keine Daten, bereits bewusst
erzeugte lokale Testforderungen bleiben aber bestehen; bei Bedarf vorher `make backup`. Keine Änderung am Hostdatum, keine Produktionsoption. Ungültige
Datumsangaben verhindern den Start der Entwicklungseinstellungen.

### Historische Image-Sicherheits- und Issue-Testnachweise (Dezember 2026)

Die lokale Image-Sicherheitsprüfung vom 16.12.2026 und die früheren Issue-Testnotizen (u. a. #89/#94 Migration 0033) stehen unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise).

## CI-Deduplizierung (#158)

Die spätere CI-Umstellung parallelisiert Backend-, Frontend-, Security-, Build-, Scan- und Restore-Prüfungen auf nativen AMD64-/ARM64-Runnern mit laufgebundenem
Image-Transfer. Normale Full-CI nutzt im Clean-clone-Schritt `make test-smoke`; `make test` und `make check-all` behalten alle Tests. Die Release-CI behält den
vollständigen zusätzlichen Container-Testsuite-Lauf; kein Release-/Security-Gate, Scan, SBOM, Restore, Persistenztest, Produktionsimage- oder pico-Prüfschritt
entfällt. Ruff und Gate-Unit-Tests werden einmal im vorgeschalteten Checks-Workflow ausgeführt. Historische Ausgangsmessung, erster vollständiger CI-Lauf und
Zeitwerte stehen im [Historienanhang](../CHANGELOG.md#historische-nachweise).

### Laufzeitmessung (#158)

`make check-all` enthält die vollständige lokale Suite und Sicherheitsprüfung. Die 25 langsamsten Pytest-Abschnitte werden automatisch angezeigt. Für den
Vergleich vor/nach der Änderung auf identischer Hardware das vollständige Testergebnis und die Gesamtlaufzeit notieren (nicht nur warme Einzeltests). Schnelle
Passwort-Fixtures sind explizite Funktionsscope-Opt-ins in ausgewählten Fachtests; echte Authentifizierungs-/MFA-/Passwort- und Lifecycle-Tests behalten den
produktiven Hasher. CI-Läufe zur Validierung sind ohne zusätzliche Freigabe zulässig, unnötige Duplikate zu vermeiden. Docker-/Trivy-Caches und Parallelisierung
müssen Sicherheits- und Frischegrenzen einhalten; kein Cache alter apt-Updates oder Sicherheitsdaten.

## Manuelle Kasse, Kassierer-Dashboard und Finanzexport (#66/#66-cash/#67)

Nach `make update` als lokales synthetisches Konto mit MFA und globalem `payments.manage`:
- `Vereinsverwaltung → Finanzen → Kasse / Kassenbuch` (`/verwaltung/finanzen/kasse/`): Konto mit Anfangsbestand und Belegnachweis anlegen, Belege buchen,
  Storno/Korrektur, Umbuchung, Kassenabgleich, Abschluss mit Vorschau-Bestätigung/Wiedereröffnung und Jahresbericht
  (`/verwaltung/finanzen/kasse/jahresbericht/?jahr=<Jahr>`) prüfen. Ein abgeschlossenes Jahr/Konto sperrt neue Buchungen im Zeitraum und in früheren offenen
  Perioden; Abschluss-/Wiedereröffnungsbestätigungen sind an den angezeigten Stand gebunden, stale Bestätigungen werden mit frischer Vorschau abgelehnt.
  Rückdatierte Buchungen kennzeichnen frühere Abgleiche als überholt; Transfer-Stornos referenzieren die Ursprungs-UUID; `CashLedgerLink`-Freigaben sind
  vollständig unveränderlich und nur über exaktes Storno möglich.
- `Vereinsverwaltung → Finanzen → Kassierer-Dashboard` (`/verwaltung/finanzen/dashboard/`): aggregierte Ledger-/Kassenwerte, Verbandsverbindlichkeiten aus
  `fees`-Abrechnungen, Dubletten/Quarantäne, Abweichungen; keine Einzelmitgliedsdaten.
- `Finanzexport` (`/verwaltung/finanzen/export/`): zusätzlich zum globalen Finanzrecht das neue globale MFA-Recht `payments.export` über die Rollenverwaltung
  zuweisen; CSV/XLSX mit Jahr oder Zeitraum (nicht beides, keine Zukunftsangaben; offene Zeiträume möglich), optionalem Kassenkonto; Limits 2000 Zeilen/20
  Spalten/2 MiB CSV/4 MiB XLSX, 100 Konten/100 Verbandsempfänger/400 Abführungsschreibweisen/20 Beitragsjahre mit expliziten Overflow-Fehlern. Export ist
  stichtagsbezogen (Forderungsanlage `created_at`, Abschluss-/Reopen-Ereignisse, Ledger/Allokationen/Refunds mit atomarer Rücknahme nur mit einbezogener
  Allocation am Refund-Datum; Rückbuchungsdatum nicht vor Zahlung/Allocation, Verbandsnachweise je historischem Snapshot-Empfänger ohne Katalogauflösung),
  verrechnet Überzahlungen nicht mit offenen Positionen anderer Empfänger, exportiert `opening_reference`, gespeicherte Abgleichswerte mit getrennt markiertem
  aktuellem Buchbestand und pseudonymisiert UUID-Referenzen aller Formate inkl. kompakt deterministisch (`ID-<hash>`, joinbar, keine rohen UUIDs, kein
  pauschales `[UUID-redigiert]`, Dublettenkandidaten auf Payment-Referenz abgebildet); Export+Audit sind atomar und konsistent, beide Rechte werden frisch und
  gemeinsam unter `RoleControl` vor dem Snapshot geprüft (Widerruf beider Richtungen während der Autorisierungsprüfung → 403 ohne Audit; Widerruf nach deren
  Commit wirkt erst auf Folgeanfragen und nicht mehr auf den laufenden Export). Strukturierte PII/Bankdaten und Gegenparteitext werden
  nicht exportiert, Freitext nur mit notwendigen Angaben pflegen (kann PII enthalten). Migrationen `cashbook.0003`/`0004` prüfen bestehende
  Transfer-/Ledger-Konsistenz und `CashLedgerLink`-Unveränderlichkeit fail-closed und verstärken die Trigger.
- Migrationsprobe: `tests/integration/test_finance_cashbook_migration.py`; fachliche PostgreSQL-Suiten: `tests/integration/website_cms/test_cashbook.py`,
  `test_finance_dashboard.py`, `test_finance_export.py`. Keine echten Bank-/PayPal-/Mitgliedsdaten; keine Produktivfreigabe. B09 ist durch
  Auftraggeberfestlegung 26.12.2026 derzeit nicht softwarerelevant (bestehende manuelle Kassen-/Bankfunktionen unverändert), B03/B05 sind fachlich geklärt und
  am 26.12.2026 umgesetzt; G3/G4 bleiben offen.
