# Lokale Pilotumgebung mit echten Daten

Diese Anleitung beschreibt die **lokale, produktionsnahe Pilotinstanz** auf dem eigenen Rechner. Sie nutzt echte Konten und kann echte Vereinsdaten aufnehmen, bleibt aber bewusst auf `localhost` beschränkt und ist **keine öffentliche Produktionsfreigabe**. Die formalen Gates G1–G5, die Release-Qualifikation (#141), der unabhängige Review (R28) und die Datenschutz-/Betriebsfreigaben bleiben eigenständig zu dokumentieren.

**Abgrenzung zum VPS-Pilot:** Dieselbe `compose.pilot.yaml` wird seit der Owner-Freigabe vom 23.12.2026 auch für den technischen Pilot auf `iv-brohltal.bunnybase.de` verwendet; dort werden Caddy-Bindung, Caddyfile, Mailpit-Webroot/Hosts und Images per Variablen umgestellt. Die lokalen Defaults (`127.0.0.1`, `deploy/caddy/Caddyfile`, `.env.pilot`, Build der Pilot-Images) bleiben unverändert. VPS-Einrichtung, Secrets, `deploy-pilot.yml` und Serverwechsel stehen in [`INSTALLATION.md`](INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23) und [`ADMINISTRATION.md`](ADMINISTRATION.md#8-pilot-deployment-auf-eigenem-vps).

## Zweck und Abgrenzung

- Eigene Compose-Konfiguration `compose.pilot.yaml` mit `DEBUG=0`, eigener PostgreSQL-Datenbank und persistenten Volumes.
- Getrennt von der lokalen Entwicklungsumgebung (`imkerverein-dev`), damit echte Daten nicht mit synthetischen Demo-Daten vermischt werden.
- Echte Konten und Verwaltungsfunktionen werden über den ausdrücklich aktivierten Pilotmodus freigeschaltet (`IMKERVEREIN_OPERATIONS_ENABLED=1`).
- **Mailpit ist aktiv:** Alle Einladungen, Erinnerungen, Passwort-Reset- und sonstigen Benachrichtigungsmails werden ausschließlich an den lokalen Mailpit-Container übergeben. Es verlässt **keine Mail** den Rechner. Die Mailpit-Oberfläche ist nur an `127.0.0.1:8026` erreichbar.
- Echte Empfängeradressen werden im Pilotmodus akzeptiert, damit die Mailabläufe realistisch getestet werden können. Die Mails werden nicht extern zugestellt.
- Die Daten bleiben in den Docker-Volumes `imkerverein-pilot_*`; Backups werden als portables Verzeichnis unter `backups/pilot-*` erzeugt.

## Voraussetzungen

- Linux mit Docker Engine und Compose v2, Make, POSIX-Shell und Python 3.
- Die Ports `80` und `443` auf `127.0.0.1` sowie der Mailpit-Port `8026` müssen frei sein. Der lokale Dev-Stack nutzt standardmäßig `8000`/`8025` und stört nicht.
- Keine echten Zugangsdaten in Git, Tickets, Chats oder Agentenprompts legen. `.env.pilot` und `backups/` sind gitignored.

## Installation und erster Start

```sh
make pilot-init
make pilot-bootstrap-admin
```

`make pilot-init` erzeugt bei Bedarf `.env.pilot` mit zufälligen Secrets, baut die Pilot-Images, legt die persistenten Volumes an, führt die Migrationen aus und startet Datenbank, App, Worker, Mailpit und Caddy.

`make pilot-bootstrap-admin` fragt interaktiv nach der E-Mail-Adresse und dem Passwort des ersten Recovery-Administrators. Das Passwort wird nicht angezeigt und nicht in der Shell-Historie gespeichert. Der Bootstrap ist einmalig; bei bereits initialisierter Instanz wird er verweigert. Eine `@example.invalid`-Adresse ist dafür nicht zulässig.

Danach:

1. `https://localhost` im Browser öffnen. Caddy verwendet für `localhost` ein lokales Zertifikat; die Browserwarnung kann akzeptiert oder das lokale Caddy-Root-Zertifikat importiert werden.
2. Mit dem angelegten Konto anmelden und unter `/konto/mfa/einrichten/` MFA einrichten. Verwaltungsfunktionen verlangen eine MFA-bestätigte Anmeldung.
3. Unter „Administration → Rollen und Rechte“ Rollen/Rechte anlegen und dem eigenen Konto die benötigten fachlichen Rechte zuweisen.
4. Mailpit unter <http://127.0.0.1:8026> öffnen. Dort erscheinen alle Testmails; die UI nicht öffentlich zugänglich machen.

## Echte Daten einpflegen

- Mitglieder können über die Verwaltungsoberfläche (`/verwaltung/mitglieder/`, CSV-Import unter `/verwaltung/mitglieder/import/`) oder manuell gepflegt werden.
- Vor der ersten echten Dateneingabe und vor größeren Änderungen ein Backup erstellen und verifizieren.
- Echte Daten niemals in Repository, Tests, Fixtures, Agentenprompts oder Tickets übernehmen. Tests bleiben synthetisch.
- Finanzielle Echtbuchungen und Live-Zahlungen bleiben bis #182, G3 und ausdrücklicher Freigabe gesperrt. Die Pilotinstanz dient zunächst der Mitglieder-, Inhalts- und Ablaufprüfung.
- Echte E-Mail-Zustellung an Mitglieder ist nicht aktiviert; Einladungen und Passwort-Resets landen ausschließlich in Mailpit. Für echten Versand ist eine separate SMTP-Freigabe erforderlich.

## Mitgliedsanträge im Pilot testen

Im Pilot-Mailpit-Modus ist die öffentliche Seite „Mitglied werden“ (`/mitglied-werden/`, erreichbar über den CTA auf der Startseite; auf einer veröffentlichten CMS-Seite „Mitglied werden“ zusätzlich über `/verein/join/`) für synthetische Testanträge freigeschaltet. Formular und Annahme akzeptieren ausschließlich `@example.invalid`-Adressen; echte Antragsdaten sind nicht zulässig. Die Bestätigungsmail wird ausschließlich in Mailpit gesammelt und nicht extern zugestellt.

1. Auf der Startseite „Mitgliedsantrag stellen“ oder direkt `/mitglied-werden/` öffnen.
2. Synthetische Daten und eine `@example.invalid`-Adresse verwenden und den Antrag absenden.
3. Im Mailpit-Postfach (lokal `http://127.0.0.1:8026`, auf dem VPS `/mail/` mit Basic Auth) die Bestätigungsmail öffnen und den Link bestätigen.
4. Für die Antragsübersicht unter „Vereinsverwaltung → Mitgliedsanträge“ (`/verwaltung/mitgliedsantraege/`) benötigt ein berechtigtes Verwaltungskonto das globale, MFA-geschützte Recht „Mitgliedsanträge einsehen“; für Entscheidungen zusätzlich „Mitglieder verwalten“.
5. Ein Antrag ist keine Mitgliedschaft und erzeugt kein Konto; die Aufnahmeentscheidung bleibt ein getrennter, ausdrücklich bestätigter Vorgang.

Die Freischaltung gilt ausschließlich bei explizit aktivem Pilot-Mailpit-Modus (`IMKERVEREIN_OPERATIONS_ENABLED=1` und `IMKERVEREIN_MAILPIT=1`). Ohne diesen Modus und in der Produktion bleibt der Mitgliedsantrag deaktiviert. Produktive Datenschutz-/Aufbewahrungsregeln, Formwirksamkeit sowie G1/G2/G5a bleiben offen.

## Betrieb

```sh
make pilot-status      # Container, /readyz/, Mailpit-Port, Volumes, Plattenplatz
make pilot-logs        # Logs der Pilotdienste
make pilot-up          # Stack starten
make pilot-down        # Stack stoppen; Volumes und Daten bleiben erhalten
make pilot-update      # App-Image neu bauen, Migrationen ausführen, Stack neu starten
make pilot-mail-status # Mail-Outbox-Status
```

Vor `make pilot-update` zuerst ein Backup erstellen. Es gibt keinen automatischen Produktions-Update- oder Rollback-Mechanismus.

## Backup, Verifikation und Umzug auf einen anderen Server

```sh
make pilot-backup
make pilot-backup-verify [BACKUP=backups/pilot-...]
make pilot-restore BACKUP=backups/pilot-... CONFIRM=pilot-local
```

- Ein Backup enthält `database.dump` (PostgreSQL-Custom-Format), `media.tar` (öffentliche und private Medien), `SHA256SUMS` und `README.txt`.
- **Secrets sind nicht im Backup enthalten.** `.env.pilot` enthält unter anderem `DJANGO_SECRET_KEY`, `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` und Datenbankpasswörter und muss getrennt, verschlüsselt und zugriffsgeschützt aufbewahrt bzw. übertragen werden. Ohne passenden HMAC-Schlüsselring sind bestehende Mitgliedsbericht-Nachweise nicht mehr prüfbar.
- `make pilot-restore` ist destruktiv (`CONFIRM=pilot-local`), prüft Checksummen und Dump, stoppt App/Worker, stellt Datenbank und Medien wieder her, verifiziert die Migrationen und aktiviert die Mail-Restore-Sperre. Der Worker bleibt danach absichtlich gestoppt, bis die Mail-Sperre geprüft und freigegeben wurde.
- Für einen Umzug auf einen anderen Server: gleiche Repository-Version verwenden, Backup-Verzeichnis und `.env.pilot` über einen sicheren Kanal übertragen, dort `make pilot-init` mit der bestehenden `.env.pilot` ausführen und anschließend `make pilot-restore ... CONFIRM=pilot-local` ausführen. Die Zielumgebung muss die gleichen Datenbank-/Volume-Namen und die gleiche Anwendungskonfiguration bereitstellen. Für eine öffentliche Produktionsumgebung gelten zusätzlich die Gates aus [`RELEASE_GATES.md`](RELEASE_GATES.md) und das Produktions-Runbook #73.

## Grenzen und offene Punkte

- Diese Instanz bindet Caddy und Mailpit nur an `127.0.0.1` und ist nicht als öffentlich erreichbarer Server konfiguriert.
- Kein produktiver SMTP-Versand, keine echten Zahlungen, kein Offsite-Backup und kein automatisches Deployment.
- Release-Qualifikation (#141), Runtime-CVE-Entscheidungen, #182, Datenschutz-/G4-/G5a-Freigaben und der unabhängige OpenAI-Review (R28) bleiben ausdrücklich offen; dies ist eine lokale Pilotvorbereitung, keine Produktivfreigabe.
- Bei Problemen: `make pilot-status`, `make pilot-logs`, Portkonflikte auf `80`/`443`/`8026` prüfen, Browserzertifikatswarnung für `localhost` akzeptieren. Siehe auch [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).
