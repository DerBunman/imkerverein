# Lokale Entwicklung
Voraussetzungen: Git, Make, Docker Engine mit Compose v2, POSIX-Shell und übliche Linux-Werkzeuge (od, awk, sha256sum, cmp, mktemp). Lokaler Standard-Docker-Socket /var/run/docker.sock; Remote-Docker-Kontexte werden bewusst nicht verwendet. Kein Python/uv auf dem Host, keine Cloud-Anmeldung.

```sh
make init
make up
make test
```

Django: http://127.0.0.1:8000/healthz/ und /readyz/. Mailpit: http://127.0.0.1:8025/. SMTP nur intern mailpit:1025, keine Weiterleitung. PostgreSQL hat keinen Host-Port. Source-Mount/Hot Reload. .env wird exklusiv mit drei unabhängigen Zufallswerten erstellt; bestehende Werte bleiben erhalten. Bei älterer .env mit 64-stelligen Hex-Secrets ergänzt init das fehlende Testpasswort. Andere alte Formate nicht automatisch umschreiben; lokale bestehende DB-Zugangsdaten nicht rotieren. Ports DEV_PORT/MAILPIT_PORT können geändert werden. .env nie committen.

| Befehl | Wirkung |
|---|---|
| make init | Images bauen, lokale DB starten/migrieren, fehlende Demo-Konten erzeugen |
| make up | Stack mit Mailpit starten |
| make update | Aktuellen Checkout bauen, DB migrieren, fehlende Demo-Konten ergänzen und neu starten; Git pull separat |
| make seed | Nur fehlende synthetische Konten, keine Änderung vorhandener Werte |
| make test | Separate PostgreSQL-Testinstanz (tmpfs, eigener Benutzer/Passwort/Netz), pytest, Cleanup |
| make lint | Ruff im lokalen App-Container |
| make logs / down | Logs verfolgen / lokale Container stoppen, persistente Volumes behalten |
| make backup | Lokaler DB-Dump und Medienarchiv plus SHA256-Prüfsummen; App kurz gestoppt |
| make restore BACKUP=backups/local-... CONFIRM=local-dev | Prüft Archiv/Hashes, erstellt vorher Sicherheitskopie, ersetzt Dump-Objekte und Medien |
| make reset CONFIRM=local-dev | Löscht ausschließlich geprüfte lokale Compose-Volumes; danach init/up |
| make payment-mock | Deterministischer Offline-Demo-Beleg, kein echtes Geld und keine Providerintegration |

Demo-Konten: demo.anna@example.invalid, demo.ben@example.invalid, demo.clara@example.invalid; normale Konten mit unbrauchbaren Passwörtern. Login ist unter http://127.0.0.1:8000/konto/anmelden/ erreichbar. Bestehende Demo-Passwörter werden durch Updates nicht überschrieben; für einen lokalen Test ein Passwort interaktiv setzen (siehe unten). Mitgliedschaftsdatensätze, Rollenverwaltung, MFA und echte Payment-Adapter folgen ihren eigenen Issues. Der Payment-Mock ist nur ein lokales Testwerkzeug, keine Zahlungsbuchung, kein HTTP-Endpunkt und kein PayPal-Sandbox-Aufruf. Mailpit ist nur lokal/test, keine Live-Email.

Backup/Restore ausschließlich für synthetische Daten. Restore ist bei gleicher Schema-Version vorgesehen: pg_restore --clean ersetzt im Dump enthaltene Objekte, nicht beliebige zusätzliche Tabellen; DB und Medien sind nicht gemeinsam atomar. Bei Fehler bleibt der App-Container gestoppt (Sicherheitskopie vorhanden, manuell prüfen). Keine echten Daten/Secrets. Die produktive verschlüsselte Offsite-Sicherung, konsistente Recovery und Freigabe bleiben getrennt. Kein make reset/restore gegen Produktion, keine Docker-Prune-Befehle.

Äquivalent zu up/down: docker compose --env-file .env -p imkerverein-dev -f compose.yaml up -d --wait bzw. down. Für destructive Operationen ausschließlich die dokumentierten Make-Guards verwenden.

## Anmeldung und Passwort-Reset (#26)
Nach `make update` im lokalen Repository bei laufendem Stack:

```sh
docker compose exec app python src/manage.py changepassword demo.anna@example.invalid
```

Ein selbst gewähltes Testpasswort interaktiv eingeben. Kein festes Standardpasswort und kein Passwort in Shell-Historie oder Git. Anmeldung: http://127.0.0.1:8000/konto/anmelden/. Passwort vergessen: http://127.0.0.1:8000/konto/passwort-vergessen/, Reset-Mail in http://127.0.0.1:8025/. Das Konto muss ein verwendbares Passwort haben; unaktivierte Demo-Konten erhalten keine Reset-Mail. Link 30 Minuten gültig. Abmeldung ausschließlich POST mit CSRF. Nach Anmeldung das persönliche Dashboard; eine Anmeldung allein gewährt keine Vereinsdaten oder Adminrechte. Die Startseite / verwendet ab #30 das gemeinsame Designsystem; echte freigegebene Inhalte folgen im CMS.

## Zwei-Faktor-Authentifizierung (#27)
Nach `make update` und Anmeldung unter „Mein Konto → Passwort und Sicherheit“ die Zwei-Faktor-Authentifizierung einrichten, Passwort bestätigen, QR-Code lokal mit einer Authenticator-App scannen und sechsstelligen Code bestätigen. Acht Wiederherstellungscodes sicher notieren; ausschließlich synthetische Konten verwenden. Nach Abmeldung erneut mit Passwort und frischem TOTP oder einem unbenutzten Wiederherstellungscode anmelden. Ein bereits genutzter TOTP-Code wird auch innerhalb desselben 30-Sekunden-Intervalls abgelehnt. Austausch und Abmeldung anderer Sitzungen erfordern kürzlich bestätigte MFA und Passwort. Kein Zurücksetzen des Faktors nur per E-Mail. Keine Screenshots von QR-Codes/Schlüsseln oder Wiederherstellungscodes teilen.

## Einladungen (#28)
Nach `make update` im lokalen Stack:

```sh
docker compose exec app python src/manage.py demo_invitation demo.neu@example.invalid
```

Öffne Mailpit (http://127.0.0.1:8025/), melde dich ggf. im Browser ab und öffne den Einladungslink. Passwort selbst festlegen; der Link gilt 48 Stunden und kann nur einmal zur Kontoanlage genutzt werden. Verwende bei erneutem Test eine neue synthetische Adresse oder stelle eine noch nicht angenommene Einladung erneut aus. Bei abweichendem DEV_PORT `--port <Port>` angeben. Bestehende Konten werden nicht überschrieben; keine automatische Vereinsmitgliedschaft oder Rolle, keine echten E-Mails. Links nicht teilen. Vorstandseinladungen folgen der abgesicherten Rollen-/Mitgliederverwaltung und SMTP-Freigabe.

## Rollenverwaltung (#85)
Nur im isolierten Entwicklungsstack mit synthetischen Konten. Das erste Recovery-Konto muss bereits ein verwendbares Passwort und einen eingerichteten Authenticator haben:

```sh
docker compose exec app python src/manage.py demo_role_admin demo.anna@example.invalid
```

Einmalige Initialisierung; keine automatische Rolle oder produktive Berechtigung. Danach anmelden, MFA bestätigen und unter „Administration → Rollen und Rechte“ die Rollenverwaltung öffnen. Normale Rollenänderungen benötigen eine gültige MFA-bestätigte Anmeldung (maximal acht Stunden, Ende beim Schließen des Browsers). Nur die Verwaltungsdelegation erfordert eine Bestätigung innerhalb der letzten 30 Minuten. Rollen bearbeiten oder neue Rollen anlegen, Rollen/Einzelrechte mit optionalem Ablaufdatum anderen Testkonten zuweisen, Zuordnungen widerrufen. Recovery-Administration kann andere MFA-Konten mit ausdrücklich begrenzten Verwaltungsrechten ausstatten. Recovery-Administratoren dürfen fachliche Rollen und Einzelrechte für alle zugelassenen Konten einschließlich des eigenen Kontos vergeben, bearbeiten und entziehen. Delegierte Administratoren dürfen weder eigene Rechte noch Rechte/Rollen von Verwaltungskonten ändern. Die eigene Verwaltungsdelegation bleibt geschützt; fachliche Rechte ersetzen keine Verwaltungsdelegation. Fünf Amtsvorlagen beginnen ohne Rechte. Zuordnungen werden mit 50 Einträgen je Seite angezeigt; das Änderungsprotokoll zeigt die letzten 50 Ereignisse. Produktiv bleibt die Verwaltung gesperrt, bis Mitgliedschaftsadapter und Freigabe vorliegen.

Mehrere Einzelrechte können gleichzeitig gewählt werden. Nicht mehr benötigte Rollen ohne aktuelle oder zukünftige Zuordnung lassen sich archivieren; die Historie bleibt erhalten. Bei leerer Delegationsauswahl ein zweites Testkonto mit Passwort und MFA einrichten. Die zusätzliche 30-Minuten-MFA-Prüfung gilt nur für die Verwaltungsdelegation und sicherheitskritische Kontoaktionen.

## Designsystem (#30)
Nach `make update` die Startseite http://localhost:8000/ öffnen. Die lokale Designvorschau wechselt die öffentliche Website zwischen A Natur & Heimat, B Honig & Charakter und C Klar & digital für dieselbe Browsersitzung; berechtigte Administrierende finden sie auch unter „Administration → Erscheinungsbild“. Das Portal behält seine Seitenleiste und sein unabhängiges Design. Die Sitzungsvorschau veröffentlicht keine Änderungen; persistente Designkonfiguration folgt der getrennten CMS-Entwurfs-/Publikationslogik. Inhalte sind Platzhalter bis G1. Bei 360px, Tastatur und Browserzoom testen.

## Webseitenverwaltung (#31)
Im lokalen Stack per Rollenverwaltung einem zweiten synthetischen Testkonto (z. B. Ben) die Rechte „Design bearbeiten“, „Design veröffentlichen“, „Inhalte bearbeiten“ und „Inhalte veröffentlichen“ zuweisen. MFA auf diesem Konto einrichten; mit Ben anmelden, „Webseitenverwaltung → Seiteninhalte“ oder „Administration → Erscheinungsbild“ öffnen. Rechte können getrennt vergeben werden. Entwurf speichern, öffentliche Vorschau prüfen, Veröffentlichung in der oberen Karte „Veröffentlichungsstatus“ ausdrücklich bestätigen. Früheren Stand als neuen Entwurf übernehmen und erneut veröffentlichen. Die temporäre Designvorschau auf der Startseite kann auf „Veröffentlichtes Design“ zurückgestellt werden. Keine echten personenbezogenen Daten, Rechtstexte, Amtsdaten oder Bilder; Uploads/WYSIWYG im lokalen Stand gemäß #33/#166; echte Freigaben bleiben offen. Produktion gesperrt.

## Redaktion und Medien (#33)
`make update` baut den lokal gebündelten Tiptap-Editor (Node ausschließlich im Build). Ben benötigt die bisherigen Design-/Inhaltsrechte; zwei zusätzliche explizite Leserechte „Interne Nachrichten lesen“ und „Vorstandsnachrichten lesen“ stehen zur Verfügung. Webseitenverwaltung → Nachrichten verwalten oder Seiteninhalte. Editor: Überschriften, Formatierung, Tabellen, HTTPS-Links, interne Ziele und Aktionsbuttons. JPEG/PNG auswählen oder einzeln hineinziehen; Browseroptimierung bis 20 MiB Original, serverseitig maximal 4 MiB Eingabe und 4 Megapixel. Alternativtext und Bildunterschrift sind optional; für informative Bilder einen aussagekräftigen Alternativtext empfehlen. Berechtigte Leser erreichen die internen Nachrichten über die Portalnavigation und das Dashboard. Vereinsidentität: eigene Bilder direkt beim jeweiligen Feld hochladen und sofort übernehmen; alternativ vorhandene Bilder auswählen und speichern. Theme-Einstellungen getrennt unter Erscheinungsbild. Nachricht mit Sichtbarkeit und optionalem Zukunftstermin veröffentlichen; Archivieren blendet sie inklusive Medien aus. Nur synthetische Testinhalte, keine Produktivpublikation. PDF/sonstige Anhänge noch gesperrt.

### Review-Härtung #33
- Für interne bzw. Vorstandsnachrichten benötigt die Redaktion zusätzlich zum Bearbeitungs-/Publikationsrecht das jeweilige Leserecht. Frühere vertrauliche Revisionen behalten ihren Schutz.
- Während einer gültigen MFA-bestätigten Anmeldung können Entwürfe gespeichert, Bilder hochgeladen und Veröffentlichungen durchgeführt werden. Bei abgelaufener Sitzung erneut anmelden; der JavaScript-Editor behält fehlgeschlagene Eingaben im geöffneten Fenster. Keine Browser-Lokalspeicherung vertraulicher Inhalte.
- Leere, unbenutzte Nachrichten können ausdrücklich verworfen werden. Gespeicherte Historien bleiben erhalten. Bei einem beabsichtigten Zielgruppenwechsel können vorhandene Bilder ausdrücklich kopiert werden; erst die Publikation macht neue öffentliche Bilder sichtbar.
- Medienkonsistenz rein lesend prüfen: `docker compose exec app python src/manage.py audit_cms_media --check`. Nicht verwendete Dateien werden gemeldet, nicht gelöscht. Backup/Restore bricht bei inkonsistenten Referenzen ab; bei einem fehlgeschlagenen Restore vor erneutem Start Ursache prüfen und gesicherte Ausgangslage verwenden.

Bestehende Artikel mit mehr als 32 internen Links bleiben gespeichert und lesbar; zusätzliche unterschiedliche Ziele werden bei der Darstellung neutral behandelt. Beim erneuten Bearbeiten/Publizieren gelten die neuen Linkgrenzen. Vor einem expliziten Restore wird auch ein inkonsistenter Ausgangsbestand separat gesichert; nach dem Restore ist eine erfolgreiche Konsistenzprüfung erforderlich.

Nachrichtendetails nutzen die verfügbare Breite; Fließtext bleibt lesefreundlich begrenzt, Bilder behalten ihr Seitenverhältnis. Die Auswahl der Sichtbarkeit nennt fehlende Zielgruppen-Leserechte ausdrücklich. Ohne interne Rechte wird bei neuen Entwürfen nicht automatisch auf öffentlich gewechselt.

Startseite: Die zwei neuesten veröffentlichten öffentlichen Meldungen erscheinen groß, bis zu vier ältere darunter in derselben einspaltigen Listenansicht wie unter „Alle Nachrichten“. Auf breiten Bildschirmen steht das Vorschaubild links neben dem Text, mobil darüber. Alle Nachrichtenkacheln (auch ältere Meldungen) verwenden das erste Bild der wirksamen Revision sowie die Kurzbeschreibung oder einen automatisch gekürzten Textauszug (max. 280 Zeichen). Ohne Bild wird kein Platzhalter angezeigt. Öffentliche und interne Nachrichtenübersichten sind einspaltig und zeigen zehn Beiträge pro Seite; Suchfilter bleiben bei der Seitennavigation erhalten.

Bildbedienung im Editor: „Bild einfügen“ enthält ausschließlich den Upload; optionale Bildtexte sind separat aufklappbar. Nach erfolgreichem Einfügen schließt sich der Uploadbereich. Vorhandene Bilder im Editor anklicken, um das getrennte Bearbeitungsfeld einzublenden. „Bildtexte übernehmen“ aktualisiert das ausgewählte Bild im Entwurf; wie gewohnt anschließend den Entwurf speichern.

Die veröffentlichte Seite „Mitglied werden“ wird auf der Startseite ausschließlich im Kontaktbereich verlinkt. Ist der Kontaktbereich in der Designkonfiguration deaktiviert, erscheint der Link ersatzweise unter „Unser Verein“, sofern dieser Bereich aktiviert ist. Die Inhaltsseiten bleiben eigenständig bearbeitbar; unveröffentlichte Mitgliedschaftsinformationen werden nicht verlinkt.

Nachrichtenübersichten zeigen die Anzahl der für die jeweilige Ansicht berechtigten und zur Suche passenden Nachrichten, den aktuellen Bereich und Seitenzahlen. Die Leseranzahl wird aus validierten wirksamen Revisionen ermittelt; nur die angezeigte Seite erhält Bild-Teaser. Berechtigte Redakteure können direkt aus „Interne Nachrichten“ einen Entwurf anlegen; dafür sind globale Erstellungsrechte und interne Leserechte erforderlich. Die bestehende MFA- und Publikationsprüfung bleibt unverändert.

## Vereinsportal (#166)

Nach Anmeldung erscheint das Dashboard unter `/konto/`. Vorhandene öffentliche und berechtigt sichtbare interne Nachrichten sind direkt verlinkt. Unter Mein Konto sind persönliche Daten und Passwort/MFA/Sicherheit getrennt erreichbar. Öffentliche Webseite steht als erster Navigationslink, Dashboard direkt danach. Administration enthält Vereinsidentität, Erscheinungsbild und Rollen/Rechte entsprechend der Berechtigung. Lokale SVG-Icons kennzeichnen Links und Gruppen. Seiteninhalte und Nachrichtenverwaltung sind getrennte Ziele; alte CMS-Übersicht leitet bei reinen Design-/News-Rechten auf das passende Ziel weiter. Öffentliche Themes beeinflussen das Portal nicht. Desktop: Abmelden bleibt unten in der Seitenleiste; mobil ist das Menü einklappbar. Für #166 lokal mit normalen Konten, Redaktion, Design- und Rollenadministration, 360px, Tastatur und Zoom prüfen. Künftige Ausleihen, Beiträge, Bestellungen und Termine kommen mit den fachlichen Modulen hinzu.

Adapter für Folgeaufgaben werden über `website.portal.register_navigation` und `register_dashboard` registriert; kein Modul ohne eigene serverseitige Policy. Verbindlich sind UI_GUIDELINES, PERMISSION_MODEL und MODULE_CONTRACTS. Ein sicherer interner Login-next-Pfad bleibt bis zum Abschluss der MFA erhalten. Historische Portalnavigation-Overrides werden bei öffentlichen Designänderungen nicht gelöscht.

Unter „Administration → Erscheinungsbild“ zeigen alle zehn Hex-Felder die effektive Farbe. Der native Farbknopf öffnet die Farbauswahl; Hex-Eingabe und Picker sind synchron. Leere Felder erben weiterhin die Vorlage (auch beim Wechsel zwischen A/B/C). Zum Entfernen eines individuellen Farbwerts das Hex-Feld leeren. Ohne JavaScript bleiben die Hex-Felder nutzbar. Farben stehen als letzter Einstellungsbereich. Änderungen speichern nur den Entwurf; serverseitige Farb-/Kontrastvalidierung und Veröffentlichung bleiben unverändert.

Vereinsbilder: Logo, Favicon und Titelbild haben jeweils einen eigenen Upload direkt unter der Auswahl und Vorschau. Ein Upload übernimmt nur das gewählte Bild direkt auf der öffentlichen Test-Webseite; gespeicherte Designwerte und ausstehende Designentwürfe bleiben getrennt erhalten. Auch vor dem ersten Entwurf möglich. Die Bildbibliothek zeigt vorhandene Bilder, Abmessungen, Datum und Verwendung. Andere ungesicherte Identitätsänderungen vorher speichern; JavaScript warnt vor deren Verwerfen. Veraltete Bearbeitungsstände werden nicht überschrieben.

Designbilder werden bei Bedarf im Browser vor dem Upload verkleinert bzw. komprimiert (JPEG/PNG, Original max. 20 MiB/40 MP, Ziel max. 1600 px und 4 MiB; PNG-Transparenz bleibt erhalten). Nach Erfolg zeigt die Vereinsidentitätsseite den Hinweis samt gespeicherter Größe und Auflösung. Servergrenzen und Mediensicherheitsprüfung bleiben unverändert. Ohne geeignete Browserfunktionen kleine Dateien verwenden; zu große Requests erhalten HTTP 413 mit verständlichem Rückweg zur Vereinsidentität.

Ab #166: Administration → Vereinsidentität übernimmt Vereinsname, Untertitel und Bildzuordnungen beim Speichern direkt auf der öffentlichen Test-Webseite. Einzeluploads übernehmen nur das gewählte Bild. Administration → Erscheinungsbild enthält die eigentliche Theme-Konfiguration mit Entwurf/Vorschau/Veröffentlichung. Beide bisherigen Designrechte werden für die Direktübernahme benötigt. Alte noch nicht öffentliche Identitätswerte sind auf der Identitätsseite vorausgewählt; gesondert speichern. Bestehende Designentwürfe bleiben unveröffentlicht; Reset und Restore des Themes ändern nicht die öffentliche Vereinsidentität.

Bildbibliothek: Alle aktuell nicht veröffentlicht zugeordneten Vereinsbilder können unter „Bild löschen → Endgültig löschen“ entfernt werden, auch wenn sie in früheren Versionen verwendet wurden. Aktuelles Logo, Favicon und Titelbild bleiben geschützt. Eine alte, noch nicht übernommene Bildauswahl wird bei Löschung in einer neuen Entwurfsrevision auf die aktuelle Zuordnung bzw. Standard zurückgesetzt; der übrige Entwurf bleibt erhalten. Historische Theme-Vorschauen und Wiederherstellungen verwenden die aktuelle Vereinsidentität. `audit_cms_media` prüft aktuelle Theme-Referenzen sowie alle historischen Seiten-/News-Referenzen. Rechte, MFA, CSRF, Löschung nach DB-Commit und Orphan-Protokollierung bleiben unverändert.

Rich-Text-Absätze im Nachrichten-/Seiteneditor behalten normalen Block- und Inline-Textfluss; die Grid-Regel für Formularabsätze darf nicht in die Schreibfläche hineinwirken. Fett, kursiv, unterstrichen und Links bleiben innerhalb des Absatzes.

Publizieren: Nachrichten, Seiteninhalte und Erscheinungsbild nutzen die obere Karte „Veröffentlichungsstatus“ neben dem gespeicherten Stand. Entwurf, live, geplant und archiviert sowie Zielgruppen sind getrennt erkennbar. Kein zweites Formular. Die Icon-Formatierungsleiste grenzt an die Schreibfläche; Tabellenwerkzeuge im Dropdown, Links und Bild-Upload separat. Aktive Formatierungen hervorgehoben. Die Vereinsidentität hat dagegen keinen regulären Entwurf und keine zusätzliche Publikationsaktion.

#166 Migration 0007: Vor dem Upgrade eine konsistente Datenbank- und Mediensicherung anlegen und Anwendungs-Schreibzugriffe stoppen. `make update` verwendet die neue Anwendung mit migriertem Schema. Für einen Rollback zuerst mit der neuen Codeversion die Migration auf `website 0006_publication_cancel_action` zurückführen (sie rekonstruiert neue kombinierte Theme-Payloads), danach erst die alte Anwendung starten. Keine gleichzeitigen Writer verschiedener Schemaversionen. Vorherigen DB-/Medienbackup behalten; Rollback nur nach erfolgreich geprüfter PostgreSQL-Migration.

PDF-Anhänge (#33) benötigen qpdf und prlimit (Debian: qpdf und util-linux). Die Dev-/Runtime-Images installieren die Distributionspakete; bei direkter Host-Entwicklung müssen sie vorhanden sein. Fehlt der Validator, werden PDF-Uploads abgelehnt. Kein zusätzliches Dateisystem-Volume oder Datenbankmigration; gemeinsame Medienquoten und audit_cms_media prüfen auch PDF-Referenzen. Vor dem Update Datenbank und Medien sichern.

## Kontaktformular (#34)
Nach `make update` öffentliche Navigation „Kontakt“ öffnen (alternativ `/kontakt/`), synthetische Nachricht absenden und Mailpit unter http://127.0.0.1:8025/ prüfen. Name und Betreff optional, E-Mail und Nachricht erforderlich. Standardempfänger `kontakt@example.invalid`; `CONTACT_RECIPIENT` in der lokalen `.env` kann eine andere `@example.invalid`-Adresse wählen; nach `make update` wird sie an den App-Container übergeben. Keine echten Adressen/Daten; kein Versand außerhalb Mailpit. Produktiv bleibt das Formular bis #45/#47 und Freigabe aus. Nach fünf POST-Anfragen je Quelle innerhalb eines 15-Minuten-Fensters greift das Limit.

## #47 Lokale Mailwarteschlange
Nach `make update` eine synthetische Kontaktanfrage abschicken. Die Nachricht wird jetzt in der DB angenommen; Mailpit erhält sie automatisch durch den Compose-Dienst worker (60s Pause zwischen Durchläufen). `make mail-status` zeigt aggregierte Zustände und maximal 20 fehlerhafte Auftrags-IDs mit festen Fehlercodes, ohne Inhalte. `make mail-run` verarbeitet bis zu fünf fällige Aufträge. Danach Mailpit auf localhost:8025 prüfen. Sichere Verbindungsfehler werden zeitversetzt erneut versucht; `docker compose exec app python src/manage.py mail_outbox --retry <UUID>` merkt genau eine zusätzliche Versuchsserie für einen noch nicht abgelaufenen `dead/connect`-Auftrag vor. `uncertain` niemals wiederholen; Mailpit/Transportzustand prüfen. Keine echten Adressen. Der Worker startet automatisch mit make up/update; make mail-run bleibt optional für sofortige Tests, make mail-status für Diagnose. Kein Host-Timer. Bei Backup/Update/Restore wird der Worker mit der App gestoppt; nach lokalem Restore werden alte ausstehende/unklare bzw. wiederholbare Jobs gegen versehentlichen Replay gesperrt.

## Mitgliedsanträge #38
Nach `make update` öffentliche Seite `/mitglied-werden/` öffnen. Ausschließlich synthetische Namen und `@example.invalid`-Adresse verwenden. Antrag absenden, Mailpit auf localhost:8025 prüfen (Worker automatisch, optional make mail-run), Link öffnen und ausdrücklich bestätigen. Berechtigung „Mitgliedsanträge einsehen“ für ein lokales Verwaltungskonto zuweisen, dann Vereinsverwaltung → Mitgliedsanträge öffnen. E-Mail-Bestätigung ist kein Beitritt; #39 übernimmt Aufnahme. Link 24h, keine zweite aktive Anfrage pro E-Mail; produktive Felder/Fristen/Datenschutz noch freizugeben.

#38: Formular ohne Typauswahl. Auch unbestätigte Anträge stehen in der Antragsliste. Mailstatus getrennt von E-Mail-Bestätigung; bei ausstehendem Versand `make mail-status`, `make mail-run`, `docker compose logs --tail=80 worker` und Mailpit prüfen. Links im Editor unter Vereinsfunktionen, direkter CTA auf Startseite. Ausschließlich synthetische Daten.

## Lokale CI-Vorprüfung (ohne Actions-Minuten)

- `make check`: Roadmap-Selbsttest, CI-/Vulnerability-Policy-Unit-Tests, Shell-Syntax, einmaliger lokaler Image-Build (inkl. Editor-Tests), Lockfile, Ruff, Migrationscheck und Migration auf separater tmpfs-PostgreSQL-Testinstanz, Django-Check und vollständiger pytest-Lauf. Abbruch bei Fehler; keine Migration/Seed im laufenden Dev-Stack. Python 3 auf dem Host und bestehendes `make init` erforderlich.
- `make check-security`: Bandit, pip-audit, Gitleaks (redacted), npm audit; Netz für aktuelle Advisory-Daten nötig, keine Live-Secrets oder Dev-Daten in Scancontainern.
- `make check-images`: baut App/Postgres/Caddy lokal, erzeugt Trivy-Reports und SBOMs, prüft dieselbe kontextuelle Vulnerability-Gate-Policy wie CI. Reportpfad wird ausgegeben; temporäre Reports/Cache bewusst behalten. Keine Freigabe, Publikation oder Deployment.
- `make check-all`: lokale Vorprüfung inklusive Security/Images, fail-fast bei Fehlern. Kein GitHub-Workflow. Nicht identisch mit der vollständigen Release-CI (insbesondere Restore, Caddy/Compose-Smoke, Last-/Browserqualifikation und exakte GHCR-Artefakte); die erforderliche aktuelle CI bleibt am Ende Pflicht. Kein `make reset` erforderlich.

`make benchmark` runs an opt-in synthetic PostgreSQL benchmark on isolated test containers (5/25/100 members, 50/250/1000 news; 1000 is deliberate stress beyond the present editor limit). It prints per-route query counts, SQL time, in-process response latency p50/p95, HTML bytes and Python peak RSS, without raw SQL or fixture contents. Run first on the baseline branch and then the candidate on the same host; record git SHA and Docker limits separately. In-process Django client timing is not HTTP/browser TTFB, LCP/CLS or whole-stack pico memory; qualify those separately using the existing resource-test environment and browser. Not part of ordinary CI.

#176: Migration 0009 adds derived news validation evidence only (no revision content change). `make update` refreshes existing local published/scheduled news after migrations; invalid revisions remain excluded and force the exhaustive compatibility path. New publications stamp the exact PostgreSQL JSONB payload. SQL count/slice is used only when all matching effective revisions have current evidence; returned payloads are validated again. Production backfill/qualification requires separate approval. Rollback removes only the derived column.

### Runtime smoke comparison

`make benchmark-runtime` builds disposable production-profile images and compares one sync worker, four gthread threads, and gthread with 60-second database connections at 1/4/20 concurrent HTTP requests. It uses its own Compose project, test database, loopback port 18080 and resource limits. It prints TTFB, total latency and a Docker memory snapshot; production feature guards remain enabled, so this is not a representative authenticated CMS load test. Use `make benchmark` for synthetic application query growth and the browser for actual network timings. Keep production defaults until representative load, memory and restore gates have been measured.

### Code quality preflight

`make quality-report` reports additional Ruff complexity, simplification, Python/Django correctness and performance rules (C90, PLR, SIM, B, PERF, DJ, PIE). It is deliberately separate from the current blocking lint gate: review findings before enabling additional rules, never blanket-ignore the repository. B006 (mutable argument defaults) joins blocking lint. `make check` runs lint over the whole repository. Existing images without variants continue serving their original data; new uploads and audience copies generate bounded 320/800 px JPEG/PNG derivatives only if smaller. Backfill of old media and WebP qualification are separate measurement tasks, not read-side effects.

The opt-in SQL benchmark also reports the top application call stacks for internal routes in a separate untimed request (no SQL text or parameters). Object-scope batches share fresh identity, membership and MFA checks only for explicitly grouped read projections; direct object checks and mutations remain independent. Compare the batch with fresh individual policy calls and test revocation on the same request.

Privileged object-scope projections group manual role and direct grants in two queries per resource; automatic base-role grants retain the individual non-privileged policy path. Theme navigation and member-detail action buttons use fresh read projections, not endpoint authorization. Regression tests compare scoped grants, revoked grants and visible controls with independent object checks.

The GET/HEAD portal menu also groups unscoped privileged collection permissions (contact configuration, member applications and import) and reuses the content list projection for downloads/news menu visibility. The registered endpoint guards and historical audience checks remain independent; collection projections reject scoped and automatic privileged grants.

Local GET/HEAD object-scope projections resolve the current synthetic account once per explicit batch and share the central policy's membership/MFA checks, without caching or accepting caller-supplied identity. Member/type projections require MFA even for any future non-privileged codes. POST paths and direct object authorization retain the existing checks. The member-list admission button reuses its list scope, while admission endpoints independently verify authority.

Measured fourth-round synthetic route counts were 13/7 public home/news and 81/81/95/131 dashboard/editor/member list/member detail at 5, 25 and 100 members. The normal deterministic tests now enforce initial budgets of 20/12/100/100/115/150 queries for the representative fixture, allowing modest headroom while retaining the existing growth tests. These are regression ceilings, not production capacity measurements. The optional profile additionally aggregates all captured queries by deepest application module. Detail presentation shares a fresh GET/HEAD scope projection for action buttons and audit actor visibility; direct object, account-data and POST guards remain independent.

Fifth-round measured route counts at all three fixture sizes were 13/7 public home/news and 60/60/74/104 dashboard/editor/member list/member detail; at 100 members and 1,000 news records, internal p95 values were 63.70/65.32/94.13/86.35 ms (seven samples each, local test client). Tightened deterministic internal query budgets to 75/75/90/120, retaining the public 20/12 limits and the query-growth tests. The CMS navigation includes board-reader scopes in its existing grouped GET/HEAD projection; no direct object or write policy changes. The tightened ceilings and new grouping still require local verification.

### SQL optimization measurement checkpoint (2026-12-15)

Local benchmark of `d436b8e`: all three scenarios passed in 13.12 s. Query counts were identical at 5/25/100 members with 50/250/1,000 news records. The following latency comparison uses the 100-member/1,000-news fixture and seven samples per route (nearest-rank p95, i.e. the maximum of seven observations).

| Route | Initial queries | Final queries | Initial p95 (ms) | Final p95 (ms) | Regression ceiling |
| --- | ---: | ---: | ---: | ---: | ---: |
| Public home | 13 | 13 | 39.79 | 37.66 | 20 |
| Public news | 7 | 7 | 34.18 | 37.76 | 12 |
| Dashboard | 208 | 60 | 153.83 | 60.71 | 75 |
| News editor | 211 | 60 | 153.76 | 64.22 | 75 |
| Member list | 301 | 68 | 227.44 | 89.25 | 90 |
| Member detail | 342 | 98 | 235.74 | 84.50 | 120 |

Combined internal route query counts decreased from 1,062 to 286 (73.1%). The measured member-detail count is below the optimization target of 100; no further SQL optimization is planned for this fixture unless a regression or new workload justifies it. Preserve the independent direct object, account-state, revocation and write guards rather than optimizing to an arbitrary number. The public news latency increase is a local timing observation, not a demonstrated SQL regression. Peak test-process RSS was 222,336 KiB; this is not production stack memory. The supplied log only proves the optional benchmark; current-head full functional/security checks, code-quality review and authenticated concurrent/runtime qualification remain separate acceptance evidence. No production capacity or security approval is implied.

### Code-quality review checkpoint (2026-12-15)

The extended Ruff report on the SQL checkpoint contained 1,216 findings: 1,048 PLR2004 comparisons (994 in tests), 35 C901 complexity reports, 33 DJ008 model display reports and 100 other findings. Review priorities are behavior/correctness, cohesive responsibility splits in long functions, then meaningful shared limits and model representations. Do not mechanically replace explicit expected test values with production constants or introduce wrappers solely to satisfy parameter/return counts. The first cleanup separates role/member audit entry construction from event-specific formatting and removes loop-variable closures. B007 and B023 join the blocking lint gate after the reported sites are corrected; the extended report remains visible and unchanged in scope. All audit labels, order, field visibility, historical fallbacks and transaction ownership are retained. Current-head local tests are still required.


## Verbindlicher Local-first-Ablauf (alle Arbeitspakete)

GitHub Actions ist die abschließende unabhängige Prüfung, nicht die Entwicklungsumgebung. Zwischenstände auf Feature-Branches sammeln; keine PR-Eröffnung/Updates, die CI auslösen, und kein manueller Dispatch/Rerun vor lokaler Abnahme und ausdrücklicher Owner-Freigabe. Bestehende automatische Pflicht- und Security-Checks niemals umgehen. Auch nach Ende #180 gilt diese Regel.

Agenten müssen vor jedem freiwilligen CI-Start ausdrücklich fragen: „Möchtest du zuerst lokal testen, damit wir GitHub-CI-Minuten sparen?“ Dazu den passenden kopierbaren Befehl mit &&, Branch/Head und manuelle Prüfschritte liefern. Wenn der Agent die Tests selbst lokal ausführen kann, tut er das zuerst; verbleibende Schritte bietet er dem Owner an. Fehlt lokale Ausführung, bittet er den Owner um die tatsächliche Ausgabe. Kein CI-Start während der Antwort oder lokaler Fehlersuche; lokales Grün ist nicht automatisch Freigabe. Bereits explizit freigegebene Kandidaten nicht erneut erfragen; erforderliche automatische Checks bleiben Pflicht.

| Schritt | Lokale Ausführung |
|---|---|
| Kleine Korrekturschleife | make lint; gezielte Tests, falls verfügbar; bei zusammenhängendem Stand make check |
| Funktionale Abnahme | git pull --ff-only && make check; danach make update für Browserprüfung |
| Performance/ORM/Policy/Navigation | make check && make benchmark; aktuelle Budgets und Wachstum prüfen |
| Runtime/Container/Ressourcen | make benchmark-runtime zusätzlich; repräsentative Last bei Qualifikation separat |
| Security/Abhängigkeiten/Images | make check-security bzw. make check-images gezielt; am Ende in make check-all enthalten |
| Finale Codeabnahme | make check-all (enthält make check, daher nicht nochmals direkt hintereinander); make quality-check QUALITY_BASE=<genehmigter-SHA>; relevante Benchmarks, Browserprüfung und make quality-report |

Bei reiner Dokumentation passende Doku-/Policy-Checks, Secret-Prüfung und Review; bei unklaren Änderungen vollständige Prüfung. Keine zusätzlichen GitHub-CI-Jobs für lokale Korrekturschleifen.

Beispiel für die laufende #180-Integration (Basis nach Bestätigung gemäß CODE_QUALITY.md):

```sh
git pull --ff-only && make check-all && make update && make benchmark && make benchmark-runtime && make quality-check QUALITY_BASE=ef334a95d35d4c83ba53b4a49cdb892591a804dd
```

Erweiterter vollständiger Report separat, damit bekannte Befunde andere Messungen nicht abbrechen:

```sh
make quality-report
```

Der Qualitätsvergleich benötigt einen sauberen Git-Arbeitsbaum, einen explizit festgelegten vollständigen Vorfahren-SHA, lokale Git-Objekte, Docker und initialisierte Dev-Konfiguration. Der Image-Build ist lokal; der Ruff-Scan selbst läuft ohne Netzwerk auf archivierten Git-Snapshots, ohne .env, Dev-/Produktivdaten oder Produktionsvolumes; beide Seiten mit demselben Ruff im lokalen Dev-Image und derselben Kandidatenkonfiguration. Ein Fehler oder ungültiger Report darf nicht als Erfolg interpretiert werden. Der Report ersetzt weder das blockierende Ruff-Profil noch Sicherheits- oder manuelle Review-Pflichten. Änderungen an Ruff-Konfiguration/Excludes und Grenzwerten bleiben freigabepflichtig.

Manuell vor CI: relevante Rollen (anonym, Mitglied, eingeschränkte Verwaltung und Redaktion), Rechteentzug, Fehlerzustände, Listen/Pagination, Mobilansicht ca. 360px, Tastatur/Zoom, Layout, Mailpit und bei Bedarf Migration/Restore prüfen. Nur synthetische Daten. `git rev-parse HEAD` und `git status --short` zur Zuordnung der Ergebnisse dokumentieren. Bei neuem Code-Commit betroffene Nachweise erneuern; für den finalen Kandidaten erforderliche Checks nachweisen, keine veralteten Ergebnisse übernehmen.

### Lifecycle refactoring checkpoint

Owner confirmed the fixed quality comparison ancestor `ef334a95d35d4c83ba53b4a49cdb892591a804dd` on 2026-12-15. The refactoring keeps lifecycle.apply as the sole transactional entry point and extracts appeal, termination, archive, type change and readmission operations. Existing effective-date rules, shared lock, direct permissions, account revocation and audit semantics are retained; membership snapshots are fetched only for operations that need them, after the pending-event guard (appeals retain their original exemption). A rollback regression exercises a failure after account and grant revocation and checks both domain and role audit. No domain rule, authorization policy or schema change. Verify the current head with make check and the fixed quality-check; neither has been executed by the editing agent.

Local quality comparison of 8f8d7af against the approved ef334a9 checkpoint succeeded: 1,208 baseline findings, 1,204 candidate findings, zero added, four removed. Full extended report still exits nonzero for the remaining findings (C901 32, PLR0912 18, PLR0915 13, PLR0911 10); no pytest result was included in this report. The subsequent cleanup separates historical correction operations and lifecycle form field/reference configuration, preserving the central transaction, validation order within each correction, role/account restoration constraints and audit facts. A new failure-after-record regression verifies correction rollback. The fixed baseline and lint policy are unchanged; local verification of this new candidate is pending.

### Batched maintainability checkpoint

The owner requested one combined local acceptance run rather than intermediate runs. The follow-up commits separate historical member corrections, CSV parsing/identity matching/import writes, rich-text validation and rendering, roadmap validation, mail delivery, publication/draft preparation, member admissions, classification, media upload/copy operations, theme overrides and PDF dictionary inspection. The unchanged fixed quality baseline is `ef334a95d35d4c83ba53b4a49cdb892591a804dd`. Existing authorization, transaction boundaries, schema, size limits, historical evidence, audit and fail-closed behavior are intended to remain unchanged; no CI has been started. The last independently reported comparison (8f8d7af) was 1,204 findings with 0 added and 4 removed. The new combined head is not yet locally verified: run the full suite, fixed-baseline comparison, security/image checks and benchmarks. Explicit expected numeric assertions, useful guard clauses, public interface parameter counts and model string representations are not automatically defects; avoid blanket suppressions or cosmetic changes that expose personal data. Further findings require review after the combined run; do not treat this refactoring as a completed release approval.

### Local acceptance and SQLite CLI review (2026-12-16)

At `7e9bb234c4695fcb2c5dec808909bec7fab33ec5`, local `make check-all` passed the 137-node roadmap self-test, 24 CI-policy tests, blocking Ruff, lockfile, migrations and Django checks; pytest: 538 passed, 3 optional benchmarks skipped, 157.99 s. Bandit identified no findings, pip-audit and npm audit reported no known vulnerabilities, Gitleaks scanned 395 commits without leaks, and all three production images built. The refreshed Trivy database introduced one unresolved HIGH CVE (CVE-2026-119586 in libsqlite3-0 3.46.1-7+deb13u2) in both app and PostgreSQL; neither image was release-ready. The owner approved the narrow non-reachability review on 2026-12-16, based on the upstream CLI-only scope and mandatory CLI/package absence assertions in the new production builds. This is not a fix or blanket SQLite exemption. First guarded build, new gate regression and repeated image scan remain to be verified locally. The previous application test evidence covers the unchanged application source; quality comparison against ef334a9 and both benchmarks still need results on the candidate. No CI triggered.


### Lokaler Abnahmenachweis vor CI (16.12.2026)

Integrationspaket #172–#180, Branch `feature/180-performance-quality`, main-Basis `c9bc20270b428eb1641bd6e422e3c7ce2c34bc0b`. Lokal geprüfter Kandidat `46c0ff56f2e6bb7646cf123d1ba32d027bf13252`; Anwendungscode seit `7e9bb234c4695fcb2c5dec808909bec7fab33ec5` unverändert. Die folgenden Nachweise stammen aus dem vom Owner bereitgestellten lokalen Konsolenprotokoll vom 16.12.2026. Dieser Abschlusscommit ergänzt ausschließlich diese Dokumentation.

| Prüfung | Ergebnis |
|---|---|
| make check-all am 7e9bb23 | 137 Roadmap-Knoten, 24 CI-Policy-Tests, Ruff, Lockfile, Migrationen und Django erfolgreich; 538 pytest bestanden, 3 optionale Benchmarks übersprungen (157,99 s); Bandit, pip-audit, npm audit und Gitleaks ohne neue Befunde (395 Commits). Initiales Image-Gate wegen CVE-2026-119586 fehlgeschlagen. |
| python3 -m unittest discover -s deploy/ci -p 'test_*.py' am 46c0ff5 | 25 Tests bestanden, einschließlich neuer enger CVE-Einstufung. |
| make check-images am 46c0ff5 | Alle drei Produktionsimages gebaut; neue SQLite-CLI-Abwesenheitsprüfungen in App und PostgreSQL tatsächlich ausgeführt und bestanden. App 212 report/0 accepted_risk, PostgreSQL 427/6, Caddy 8/1; alle review=0, block=0, RELEASE READY true. Sieben bedingte Restrisiken bleiben bestehen; CVE-2026-119586 ist nicht behoben, sondern im geprüften Kontext nicht erreichbar. Die älteren Hinweise auf einen noch ausstehenden ersten Build in den Review-Texten sind durch diesen Nachweis überholt. |
| make quality-check QUALITY_BASE=ef334a95d35d4c83ba53b4a49cdb892591a804dd | 1208 -> 1135, 0 hinzugefügt, 73 entfernt; feste Baseline unverändert. |
| make benchmark | 3 bestanden (13,23 s), PostgreSQL-Fix­tures mit 5/25/100 Mitgliedern und 50/250/1000 News, 7 Samples pro Route; Query-Anzahl konstant. |
| make benchmark-runtime | Alle drei Modi erfolgreich, je 100 öffentliche HTTP-Anfragen bei Parallelität 1/4/20. |
| make quality-report | 1135 verbleibende optionale Findings, Exit 1 erwartungsgemäß; kein Fehler des verpflichtenden Ratchets. |

| Route | SQL vorher | SQL aktuell | p95 aktuell bei 100 Mitgliedern / 1000 News (ms) |
|---|---:|---:|---:|
| Startseite | 13 | 13 | 39,20 |
| News | 7 | 7 | 34,11 |
| Dashboard | 208 | 60 | 61,44 |
| Redaktion | 211 | 60 | 59,34 |
| Mitgliederliste | 301 | 68 | 92,78 |
| Mitgliederdetail | 342 | 98 | 84,10 |

Interne Routen zusammen 1062 -> 286 Queries (-73,1 %). Query-Budgets und Sicherheitsgrenzen bleiben unverändert. Erweiterter Ruff-Report insgesamt 1216 -> 1135; C901 35 -> 10, PLR0912 20 -> 2, PLR0915 15 -> 6, B007/B023 null. Numerische Test-Sollwerte nicht mechanisch umschreiben. Restbefunde bleiben sichtbar und sind kein pauschal akzeptiertes Risiko.

| Gunicorn / DB-Modus | Summe Container-Memory (MiB) | p95 bei Parallelität 20 (ms) |
|---|---:|---:|
| sync | 110,73 | 280,52 |
| gthread | 118,71 | 290,96 |
| gthread persistent | 118,34 | 283,78 |

Sync mit einem Worker bleibt unverändert. Die Messung betrifft öffentliche HTTP-Anfragen und Speicher-Momentaufnahmen von App, PostgreSQL und Caddy auf der lokalen Testmaschine; kein Nachweis der maximalen Last oder des vollständigen pico-Produktionsspeicherbedarfs. Offen: dokumentierte Desktop-/Mobil-/Tastatur-/Browser-Abnahme inkl. Cold/Warm-Wasserfall, LCP/CLS und Medienvergleich, Altbestand/WebP-Qualifikation, repräsentative authentifizierte Mischlast inkl. Mailworker/OS und Ressourcenlimits sowie unabhängiger Review. Diese Nachweise sind nicht durch die bestandenen automatisierten Tests ersetzt. Keine Produktionsfreigabe, keine Schließung der Issues mit offenen Kriterien. Owner hat den abschließenden regulären PR-CI-Lauf freigegeben; Full-CI wird über den PR ausgelöst, kein zusätzlicher manueller Dispatch. Merge erst nach aktuellem CI-Ergebnis und menschlicher Freigabe.


### #40 – CSV-Export, erster lokaler Implementierungsschritt
Mit `members.export` zusätzlich zum Mitglieder-Lese- oder Verwaltungsrecht (MFA, Objekt-Scope) in „Vereinsverwaltung → Mitglieder → Mitglieder exportieren“ die Suchtreffer oder alle berechtigten Mitglieder exportieren. Spalten auswählen, CSV herunterladen und unter „Deine letzten Exporte“ prüfen. Kein Export fremder Objekte über manipulierte Formfelder. Die CSV besitzt stabile Import-Schlüssel und eine abschließende Formatkennung `imkerverein_csv_v1`; führende Formelzeichen werden für Tabellenkalkulationen maskiert, ursprüngliche Apostrophe reversibel escaped. Direkter Wiederimport über #37 dekodiert ausschließlich das gekennzeichnete Format und führt anschließend alle bisherigen Validierungen aus; unzulässige Bestandswerte/Archivkonflikte bleiben sichtbar, keine automatische Änderung. Stichtag betrifft nur effektive Typ-/Statusperioden; Kontaktdaten sind aktuell. Keine Login-Metadaten. Maximal 500 Zeilen/256 KiB; keine stille Kürzung. Audit speichert Akteur, Zeitpunkt, Format, Anzahl, Spalten, Stichtag und ob gefiltert, nicht Suchtext oder Datei. Migration 0019 fügt ausschließlich die Export-Audittabelle hinzu. Lokal: `git pull --ff-only && make check && make update`; CSV mit synthetischen Kontakten, +49, PLZ, Umlaute, Scope, MFA und Wiederimport prüfen. Tests und Query-Budget noch nicht auf PostgreSQL ausgeführt. XLSX, PDF, weitere Filter, historische Amtsdaten und Verbandsformat fehlen noch; kein abgeschlossener #40-Abnahmenachweis.

Login-Regression (im #40-Branch): `ClubLoginView` überlässt `site_name` dem gemeinsamen Kontext der veröffentlichten Vereinsidentität. Lokal abgemeldet `http://localhost:8000` aufrufen und zur Anmeldung wechseln; der Header zeigt den konfigurierten Vereinsnamen statt des Hosts, auch nach ungültiger Anmeldung. Keine Migration oder Änderung der Authentifizierung.

#40 weitere Exportformate: auf derselben Exportseite CSV, XLSX oder Druckansicht auswählen. XLSX ist ein bewusst beschränkter OOXML-Writer mit Standardbibliothek, ohne Import, Formeln, Makros, externe Verweise oder neue Abhängigkeiten; alle Zellen sind explizite Textwerte (PLZ, +49, Umlaute), Kopfzeile fixiert, Autofilter. Browser-Druckansicht zeigt alle exportierten Zeilen, Stichtag und Suche; über Browser als PDF speichern (noch kein serverseitiger PDF-Dateidownload). Format wird im Audit protokolliert. Vor Freigabe Excel/LibreOffice und PDF-Druck über mehrere Seiten prüfen. Keine Laufzeittests durch den Agenten.

#40 gemeinsame Filter: Suche, konfigurierbarer Typ und Mitgliedschaftsstatus werden vor Pagination/Export per EXISTS auf effektive Perioden angewandt. Liste heute, Export am gewählten Stichtag; Archivierung zählt ab ihrem lokalen Datum, unbekannter Status bleibt unbekannt. „Alle berechtigten“ ignoriert die Filter bewusst. Pagination und Rücklinks erhalten Filter. Filterwerte und historische Datumswechsel mit synthetischen Testfällen prüfen. Keine Auswertung technischer Konto-/Login-Felder in Exporten; weitere Konto-Filter waren zu diesem Zwischenstand offen; separate Amtsverwaltung siehe abschließende Konsolidierung.

Isolierter XLSX-Smoke 16.12.2026: kopierter Writer mit ersetzter Django-ValidationError-Klasse im Agentencontainer, openpyxl als unabhängiger Reader (keine Projektabhängigkeit), 500 synthetische Zeilen/8 Spalten, 501 einschließlich Header, 15.930 Bytes; führende Nullen, +49, Umlaute, XML-Sonderzeichen, Formelpräfixe als Text, Freeze A2 und Filter A1:H501 erfolgreich. Anschließend explizite WorkbookView ergänzt. Kein Nachweis der finalen Django-Integration, Excel-spezifischen Escape-Interpretation, Browserdruck oder Ressourcenmessung des Servers. Bei archivierten Datensätzen zeigt XLSX/Druck ab Archivierungsdatum „Archiviert“, CSV behält den importierbaren fachlichen Statuscode statt einen neuen Status zu erfinden.

#40 PDF-Korrektur: echter PDF-Dateidownload, keine Browser-Druckansicht. ReportLab 5.1.3 (Sicherheitsrelease 01.12.2026) mit bereits gesperrten transitiven Pillow/charset-normalizer-Abhängigkeiten; neuer Lock-Eintrag anhand offizieller PyPI-Datei-URLs und SHA-256 ergänzt, `uv lock --check` und Installation im echten Projekt noch offen. Debian-Paket fonts-dejavu-core in App-Image und CI (bei nativer Entwicklung ebenfalls installieren). Statischer Canvas ohne HTML/Markup, URLs, Anhänge oder Benutzerschriftpfade; eingebettete DejaVu-Schrift, feste Vereinsfarben, Vereinsname aus veröffentlichter Identität, Stichtag/Filter/Anzahl, mehrseitige Tabelle mit wiederholtem Kopf, Zeilenwechsel und Seitenzählung. Automatisch A4 hoch/quer bzw. A3 quer bei vielen Spalten; keine abgeschnittenen Werte, nicht unterstützte Glyphen mit verständlichem Fehler und XLSX-Fallback. Maximal 500 Mitglieder, 100 Seiten/4 MiB. Keine Dateiablage; vorhandene Autorisierung und Audit bleiben. Alt-Audits mit Format print bleiben erhalten. Tests ergänzt; vor Freigabe `make check`, `make update`, mehrseitigen PDF-Download und lokale Dependency-/Image-Sicherheitsprüfung. PDF-Layout und Schriftunterstützung in Zielumgebung noch abnehmen.

PDF-Layout-Review: isolierte Kopie des Canvas-Renderers unter der lokal vorhandenen ReportLab 4.4.9 mit 75 synthetischen Datensätzen/9 Spalten gerendert; PyMuPDF prüfte alle 75 Mitgliedsnummern, Seitenköpfe/-nummern, Umlaute und Text innerhalb des Seitenrands. Anschließend Spaltenbreiten und PDF-Kurzbezeichnungen optimiert (insbesondere Mitgliedsnummer, Mitgliedschaft, E-Mail). Die installierte Zielversion 5.1.3 und PostgreSQL-Integration müssen lokal separat geprüft werden. Keine echte Mitgliederdaten verwendet.

#40 Kontofilter: Mitgliederliste filtert zusätzlich Onlinekonto (ungebunden, fehlende E-Mail/Konto, aktiviert ohne/mit Login, gesperrt) und jüngste Einladung (keine, offen, abgelaufen, angenommen, widerrufen). Objektbezogenes Kontostatusrecht wird vor Zählung und Pagination eingeschränkt; ohne Recht kein Filterzugriff. Metadaten in der Liste nur mit demselben Recht. Stammdatenexport übernimmt bewusst keine Kontofilter und kennzeichnet das bei aktiven Filtern ausdrücklich. Keine neue Migration; Versandstatus der jüngsten Einladung angezeigt, separater Versandstatusfilter war zu diesem Zwischenstand offen (siehe Migration 0020); separate Amtsverwaltung siehe abschließende Konsolidierung. Keine Rekonstruktion historischer Ämter aus technischen Rollen. PostgreSQL-Regressionen und Browserabnahme noch ausstehend.

#40 Exportvorlagen: feste Spalten für bisherige Mitgliederliste (Altlistenreferenz „Nr.“), Kontaktliste und Mitgliedschaftsübersicht; freie Spaltenauswahl weiterhin Standard. Vorlage und freie Auswahl sind alternative Modi, keine persistierten persönlichen Vorlagen. Serverseitige Allowlist, Audit der aufgelösten Spalten und bisherige Scope-/Größenprüfungen für sämtliche Dateiformate. Altlistenlayout ohne stabile Mitgliedsnummer ausdrücklich nicht als Roundtrip-Vorauswahl verwenden. Tests ergänzt, lokal noch auszuführen.

#40 Versandstatusfilter: Migration 0020 verbindet Einladungsbindung optional direkt mit dem Outbox-Auftrag. Bestehende Zuordnung erfolgt in 200er-Batches anhand des bisherigen HMAC (aktiver und Fallback-Schlüssel, nur eindeutige Treffer), keine Entschlüsselung, kein Versand, keine Rekonstruktion gelöschter Protokolle. SET_NULL erhält die Einladungshistorie und die bestehende Outbox-Aufbewahrungsfrist. Neueste Einladung/zugehöriger Versandstatus wird vor Pagination nur im Kontostatus-Objekt-Scope gefiltert; fehlender Versandnachweis nur bei vorhandener Einladung, nicht bei nie Eingeladenen. SMTP-Annahme ist keine Zustellbestätigung. Nur Einladungsversand, nicht Erinnerungsmails. Listenprojektion lädt keinen verschlüsselten Mailinhalt und spart eine bisherige separate Outbox-Abfrage. Lokal Migration, Regressionen und Filter prüfen; keine Agenten-Laufzeittests.

#40 Konsolidierung 16.12.2026: separater Amts-Prototyp (0021_club_offices, OfficeAssignment, Amtslistenexport) vor Merge zurückgenommen. Bestehende Rollenverwaltung und alle Mitgliederexporte/Filter einschließlich Migration 0020 bleiben erhalten. Offline-Mitglieder bleiben fachlich vollwertige Mitglieder ohne Portalrollen. Falls die ausschließlich im ungemergten Entwicklungszweig vorhandene 0021 lokal bereits ausgeführt wurde: vor Wechsel auf den bereinigten Stand den alten Stand mit 0021 verwenden, Datenbank sichern und nur nach Prüfung/ausdrücklicher Bestätigung, dass keine benötigten Amtsdaten vorhanden sind, `docker compose run --rm --no-deps app python src/manage.py migrate members 0020_invitation_mail_event` ausführen. Kein Reset der Mitgliederdatenbank. Falls 0021 nicht ausgeführt wurde, normal aktualisieren. Keine produktive Migration durchgeführt.

#42 erster Profilblock: Mein Konto → Persönliche Daten verwendet den realen eigenen Member-Datensatz ausschließlich bei aktiver Mitgliedschaft und explizitem profile.read_own, Änderungen zusätzlich profile.edit_own. Selbstservice erlaubt Straße, PLZ, Ort, Telefon und Mobil; E-Mail weiterhin über bestehenden gesicherten Wechselprozess. Name, Anrede, Geburtsdatum, Personenart, Mitgliedsnummer, Eintritt, Typ/Status nur Anzeige (Änderungswünsche für stabile Daten folgen separat). Bestehender RoleControl-/Account-/Member-Lock, optimistische Stammdatenrevision, frische Policy/MFA-/Objektprüfung beim POST, detailliertes MemberChange-Audit nur bei tatsächlichen Änderungen. Ohne Konto-/Lesebindung nur eigenes Konto sichtbar. Keine Migration/neue Bibliothek, keine CI. Synthetische Regressionen für Leserecht, Bearbeitungsrecht, Revocation, CSRF, fremde/manipulierte Felder, veraltete Revision und No-op ergänzt; lokal noch auszuführen.

#42 Änderungswünsche: Migration 0022 (0021 war zurückgenommener Amtsprototyp, Nummer bewusst nicht wiederverwendet). Eigene aktive Mitglieder mit Profil-Lese-/Schreibrecht können Anrede, Vor-/Nachname und Geburtsdatum einzeln mit Begründung beantragen; juristische Personen/Vertretungswechsel separat. Eine offene Anfrage je Feld. Eigene letzten 20 Anfragen sichtbar. Mitgliederverwaltung → Änderungswünsche (nur members.manage im jeweiligen Objekt-Scope), Entscheidung mit Grund durch berechtigte Person, einschließlich eigener Anträge bei passendem Scope. Genehmigung prüft Kontobindung, aktive Mitgliedschaft und ursprünglichen Feldwert erneut; veraltete Anträge ablehnen und neu stellen. Keine Änderung von Nummer/Typ/Status/E-Mail. Audit und ursprüngliche Entscheidung bleiben erhalten. Keine Mailbenachrichtigung oder Rücknahmefunktion in diesem Block. Lokal Migration und Tests prüfen.

#42 Regressionen für Änderungswünsche ergänzt: eigener Objektbezug trotz manipuliertem POST, nur berechtigte Entscheidungsperson, Scope, doppelte/offene Anträge, unveränderte Stammdaten bis Genehmigung, veralteter Antrag, Ablehnung, gesperrte Felder und zukünftiges Geburtsdatum. Begründungen im Mitglieder-Audit nur mit Verwaltungsrecht sichtbar. Tests noch nicht ausgeführt.

#42 Handlungsbedarf im gesamten Portal: gemeinsame Aufgabenregistry mit rotem Zähler an Mitglieder-/Antragsnavigation, eingeklappter Gruppe/Mobilmenü, Button Änderungswünsche und priorisiertem Dashboard-Bereich. Mitgliedsanträge zählen nur nach E-Mail-Verifizierung vor Entscheidung, nur bei tatsächlichem Entscheidungsrecht (globales members.manage + members.applications); Dashboard verlinkt auf gefilterte offene Liste. Profilanträge nur im eigenen Verwaltungsobjekt-Scope, eigene Anträge mit passendem Scope eingeschlossen. Kein Polling, Zähler pro Seitenaufruf; gemeinsame read-only Requestprojektion. Keine Schemaänderung. Regressionen für Rechte, MFA, Scope, Abschluss, Nullzustand und konstante Abfragezahl ergänzt; lokale Tests und 360px-Browserabnahme noch offen.

#42 Korrektur gemäß Auftraggeber: eigene Profiländerungswünsche können mit members.manage im Objekt-Scope genehmigt oder abgelehnt werden. Arbeitsliste und Aufgabenregistry verwenden dieselbe Pending-Abfrage; keine Sonderfreigabe, unveränderte Validierung/MFA/Audit. Regression für eigene Genehmigung, fehlendes/entzogenes Recht und Zählerabschluss ergänzt; lokal noch nicht ausgeführt.

#42 Rücknahme und Rückmeldung: Migration 0023 ergänzt Status withdrawn ohne Löschen bestehender Anträge. Eigene offene Wünsche können mit bestehenden Profil-Lese-/Schreibrechten über einen CSRF-geschützten POST zurückgezogen werden; Account/Member/Antrag unter bestehendem Kontroll-Lock frisch prüfen. Unveränderte Stammdaten, Audit, offene Zähler sinken automatisch, erneuter Antrag möglich. Historie priorisiert offene Wünsche vor Entscheidungen (max. 20). Dashboard zeigt höchstens fünf eigene Genehmigungen/Ablehnungen der letzten 30 Tage als Information (ohne rote Zahl und ohne Lesebestätigung); ungebundene Konten erhalten keine zusätzliche Profilabfrage. Keine E-Mail-Benachrichtigung, kein Polling. Neue Tests für Scope, CSRF, Wiederholung, Zähler, Audit und SQL-Wachstum. Lokale Migration, Tests, Budget und UI-Abnahme noch offen. Ein Downgrade auf 0022 ist bei vorhandenen zurückgezogenen Anträgen nicht verlustfrei möglich; nicht ohne abgestimmte Datenmigration zurückrollen.

#43 erster Block: Migration 0024 legt ColonyReportingYear, ColonyCount und ColonyCountRevision an. Meldejahr/Stichtag/Meldebeginn/Frist explizit durch globale Mitgliederverwaltung eingerichtet, keine Seeds. Eigene Meldung über Profil-Lese-/Schreibrecht während der Frist und aktiver Mitgliedschaft am Stichtag; Verwaltung im bestehenden Mitgliederobjekt-Scope, inklusive Offline-Erfassung und nach Frist mit Grund. Revisionen ausschließlich angehängt, aktueller Zeiger transaktional, veralteter Stand abgelehnt; keine Umwandlung fehlend in null Völker. Übersicht mit Summe, fehlenden nachgewiesenen Pflichtmeldungen und Filter; noch keine Vorjahresauswertung, Stichtagsexport, nachträgliche Friständerung oder administrative Aufgaben nach Frist. Eigene offene Pflichtmeldung während Meldefenster in vorhandener Aufgabenregistry, nur bei bestätigter Typversion, keine E-Mail-Automatik. Keine produktive Policy/Forderung. Lokal Migration, Regressionen, Query-Budgets und Browser prüfen.

#43 Regressionen ergänzt: tatsächliche Nullmeldung und unveränderte alte Revision, Korrekturgrund/No-op/veralteter Stand, eigener Aufgabenabschluss, Zukunftsjahr verdeckt offene Meldung nicht, fremde ID/CSRF/Rechteentzug, Offline-Nachmeldung nach Frist, scoped Summen/Filter, unbekannte Meldepflicht und konstante Abfragezahl bei wachsenden Mitgliederlisten. Verwaltungsrevisionen mit berechtigungsgefiltertem Akteurnamen, eigene Historie ohne fremde Konto-E-Mail. Tests geschrieben, nicht ausgeführt.

#43 UX-Korrektur: Eigene Völkermeldungen haben einen eigenen berechtigungsgeprüften Menüpunkt im Mitgliederbereich, unabhängig von Verwaltungsrechten. Rote Zahl direkt dort sowie Offene Aufgaben im Dashboard und bisheriger Profillink. Bei offenem Meldejahr und fehlender Meldung mit unbekannter Pflicht zeigt Dashboard eine neutrale Information mit direktem Meldelink; bestätigtes Nein erzeugt keine Aufgabe, freiwillige Meldung bleibt möglich. Dreiwertige Pflichtprojektion aus gültiger freigegebener Typversion (Ja/Nein/NULL), gemeinsame request-lokale Zusammenfassung, keine automatische Policy-Freigabe. Erläuterung bei geschlossenem/noch nicht begonnenem Zeitraum und fehlendem Bearbeitungsrecht. Tests für Rollen statt Einzelrechte, Menügruppe, Aufgabenlink, unbekannte/optionale Pflicht und Rechteentzug ergänzt; lokal noch nicht ausgeführt.

#43 Migration 0025: Meldepflicht-Grundregel für ORDINARY/HONORARY Ja, PASSIVE Nein, weitere Typen ungeklärt; freigegebene Regelversionen unverändert/vorrangig. Konfiguration unter Mitgliedschaftstyp → Bezeichnung und Status. Fristablauf erlaubt weiterhin Eigen- und Verwaltungsnachmeldungen. Neue Meldejahre: Anlage-Mail und Vorlauf standardmäßig sieben Tage. Tests ergänzt, nicht ausgeführt. Ehrenmitgliedschaft in ROADMAP/B03 zur Vorstandsklärung.
