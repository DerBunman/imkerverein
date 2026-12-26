# Administration und laufender Betrieb

Dieses Dokument beschreibt den laufenden Betrieb, wiederkehrende Wartung, Benutzer-/Adminwege, Updates/Rollback-Grenzen und die Betriebsübergabe. Es unterscheidet strikt zwischen **lokaler Entwicklung/Test** (synthetische Daten) und **Produktion** (gesperrt bis G5a/#73, siehe [`RELEASE_GATES.md`](RELEASE_GATES.md)). Grundlagen: [`OPERATIONS.md`](OPERATIONS.md), [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md), [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md), [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md).

## 1. Geltungsbereich und Status

- Lokal sind Start/Stopp, Logs, Wartung, Backup/Restore und synthetische Testkonten über `make` sicher nutzbar.
- Produktion ist **nicht freigegeben**. `compose.production.yaml` ist ein geprüfter Scaffold mit Guards; die #73-Werkzeuge `deploy/production/provision.sh` und `deploy/production/ops.sh` (Lock/Write-Pause, verschlüsseltes Backup, Deploy, Restore, schema-kompatibler Rollback, Smoke) sind implementiert, aber nur in einer isolierten synthetischen Umgebung praktisch getestet, nicht auf Ziel-VPS/Produktion validiert. Details: [`../deploy/production/README.md`](../deploy/production/README.md).
- Keine echten Mitglieds-, Zahlungs- oder Produktionsdaten in lokalen Umgebungen. Keine Demo-Seeds in Produktion.

## 2. Laufender Betrieb

### Lokale Befehle (synthetisch)

Alle lokalen Wartungsbefehle laufen über `make`/`deploy/dev/dev.sh`; direkte `docker compose up`-Aufrufe umgehen die Startprüfung für Worker, Mailpit und Migrationsstand und sind zu vermeiden.

| Aufgabe | Befehl | Hinweise |
|---|---|---|
| Status, Health, Volumes, freier Plattenplatz | `make status` | Zeigt `ps`, `/healthz/`-/`/readyz/`-Ergebnis (falls `curl` vorhanden), lokale Volumes und freien Platz. |
| Start | `make up` | Stoppt Worker/Mailpit, prüft `migrate --check` und `mail_outbox --restore-state`; bei `open` startet alles, bei `blocked` nur App. |
| Stoppen | `make down` | Stoppt Container, behält persistente Volumes (`pgdata`, `media_public`, `media_private`). Kein Datenverlust. |
| Neu bauen/migrieren/seed | `make update` | Stoppt Worker/App/Mailpit, baut App/DB neu (`--pull`), migriert, ergänzt fehlende Demo-Konten, führt lokalen `backfill_news_validation` aus, startet über `start_stack`. Git-Pull separat. |
| Logs | `make logs` | Folgt den Logs (tail 100). |
| Seed | `make seed` | Legt nur fehlende synthetische Demo-Konten an; überschreibt nichts. |
| Mailstatus | `make mail-status` | Zeigt Sperrzeitpunkt, Zustände und bis zu 20 `dead`/`uncertain`-Aufträge mit Fehlercode. Benötigt freien lokalen Mailtransport (in Dev der Fall). |
| Manueller Mailbatch | `make mail-run` | Verarbeitet bis zu 5 fällige Aufträge; verweigert bei Sperre/fehlendem Transport. |
| Offline-Zahlungsmock | `make payment-mock` | Deterministischer Demo-Beleg, kein echtes Geld, kein Provider. |

Explizite lokale Compose-Aufrufe (wie in `dev.sh`):

```sh
docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml ps
docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml logs --tail=100 -f app worker db mailpit
```

Dienste und persistente lokale Daten:

- `db` (PostgreSQL 17, Volume `imkerverein-dev_pgdata`), `app` (Django/Gunicorn bzw. Dev-Server, Volumes `imkerverein-dev_media_public`, `imkerverein-dev_media_private`), `worker` (gleiches App-Image, `/bin/sh src/notifications/worker.sh`), `mailpit` (nur lokal/Test).
- Lokale Backups liegen unter `backups/` (gitignored); Zugriff nur über `make backup*`/`make restore`.
- Test-Stack (`compose.test.yaml`) nutzt tmpfs, eigene DB/User/Netz und wird automatisch aufgeräumt.

### Produktion (vorbereitet, gesperrt)

Voraussetzungen: freigegebene Digest-Images, provisionierte Volumes/Marker/Cluster, geschützte Umgebungsdatei außerhalb Git, #73-Runbook. Befehle nur im freigegebenen Wartungsfenster und nach [`INSTALLATION.md`](INSTALLATION.md) Abschnitt 3:

```sh
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml ps
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml logs --tail=100 app worker db caddy
sh deploy/production/preflight.sh
```

- Caddy veröffentlicht nur TCP 80/443 und UDP 443; App/Worker/DB veröffentlichen keine Ports. `db` liegt im internen Netz `backend`.
- `compose.production.yaml` baut nichts und erwartet ausschließlich die expliziten GHCR-Digest-Referenzen.
- **Worker-Hinweis:** Dokumentation und Kommentare bezeichnen den Produktions-Worker ohne freigegebenen Mailtransport als „inaktiv“. Tatsächlich führt `mail_outbox --scheduled` auch ohne Transport `lifecycle.process_due()` und `equipment_reminders.schedule_due()` aus; nur SMTP-/Outbox-Versand und die übrigen Planer sind an den Transport gebunden. Ob dieses Verhalten für den Produktivbetrieb beabsichtigt/abgenommen ist, ist offen. Vor Backup/Wartung/Migration/Restore muss der Worker trotzdem gestoppt und die Schreibpause sichergestellt werden.
- Ein eigener Compose-Healthcheck besteht für App (`/readyz/`), DB (`pg_isready`) und Caddy (hängt an App healthy); Worker hat keinen eigenen Healthcheck. Worker-Fehler erscheinen auf stdout/stderr in `docker compose ... logs worker`.
- Logrotation ist im Produktions-Compose nicht implementiert (Container-stdout/stderr); die Pilot-Compose begrenzt `json-file` auf `10m` × `3`; Host-Logrotation bleibt Betriebsaufgabe. Gunicorn/Caddy/Django redigieren Tokens/Querys wie in [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md) beschrieben.

## 3. Wiederkehrende Wartung (kleine Vereinsrealität)

Empfohlener, bewusst schlanker Rhythmus; keine automatische Ausführung im Repository:

| Rhythmus | Aufgaben |
|---|---|
| Täglich / bei Betrieb | Erreichbarkeit `/healthz/` und `/readyz/` prüfen, Logs auf Fehler/Neustarts sichten, freien Plattenplatz prüfen, Mail-/Outbox-Zustände prüfen (`make mail-status` lokal; in Produktion `mail_outbox --status` — siehe Hinweis unten), Backup-Erfolg und -Alter kontrollieren. |
| Wöchentlich | Sicherheits-/Dependency-Updates und Renovate-Dashboard/CI-Alarme prüfen, Logs/Disk-Wachstum bewerten, lokale bzw. offsite Backup-Integrität stichprobenartig verifizieren, Docker-Ressourcen (`docker stats`, OOM) prüfen. |
| Monatlich | README/`CHANGELOG.md`/Release-Hinweise und offene Punkte durchsehen, Retention der Backups gemäß festgelegter Frist prüfen, Zugriffe/Konten und ausstehende Freigaben prüfen, Zertifikats-/Domainstatus prüfen. |
| Quartalsweise / anlassbezogen | Restore-Probe in isolierter Umgebung (lokal mit synthetischen Daten; produktiv nach freigegebenem #73-Verfahren), Schlüsselrotation planen (getrennte Custody!), Sicherheits-/Datenschutzprüfung, Kapazitäts-/Budgetprüfung. |

Wichtige Einschränkungen:

- `mail_outbox --status` prüft im Code zuerst `mail.transport_ready()`. In der Produktion ist der Transport deaktiviert; der Statusbefehl kann daher dort mit „Mailtransport nicht freigegeben“ abbrechen. `--restore-state` funktioniert ohne Transport. Ein eigener produktiver Diagnoseweg ist offen.
- `audit_cms_media` ist rein lesend; `audit_cms_media --check` scheitert bei fehlenden/beschädigten Referenzen. `audit_payment_ledger` und `audit_finance_integrity` sind read-only JSON-Prüfungen ohne Reparatur.
- Keine automatischen Disk-Alarme, Backup-Altersalarme oder Monitoring-Stack im Repository (Planwerte 75 %/85 % Disk). Siehe [`MONITORING.md`](MONITORING.md).
- `make backup-prune KEEP=<n> CONFIRM=local-dev` löscht ältere lokale Backups. **Destruktiv**, nur lokal; vorher `make backup-list` prüfen. Details und Validierungsergebnisse: [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md#64-praktische-lokale-validierung-isoliert-synthetisch).

## 4. Benutzer- und Adminverwaltung

### Vorhandene lokale Wege (nur synthetische Konten)

- Demo-Konten: `demo.anna@example.invalid`, `demo.ben@example.invalid`, `demo.clara@example.invalid` (unbrauchbare Passwörter; Passwort interaktiv setzen):
  ```sh
  docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml exec app python src/manage.py changepassword demo.anna@example.invalid
  ```
- Einladungstest: `demo_invitation <email> [--port]` sendet nur lokal über Mailpit an `@example.invalid` (48 h gültig, verweigert bei Mail-Quarantäne).
- Erste Recovery-Administration (einmalig, lokal): `demo_role_admin <email>`; erfordert vorhandenes Konto mit Passwort und eingerichtetem MFA. Danach Rollen/Rechte unter „Administration → Rollen und Rechte“ (MFA-geschützt, delegiert, auditierbar).
- MFA: TOTP + Wiederherstellungscodes; kein Zurücksetzen nur per E-Mail; sensible Aktionen (z. B. Verwaltungsdelegation) verlangen kürzlich bestätigte MFA.

### Produktive Sperren und Lücken

- Die `demo_*`-Commands sind serverseitig auf `config.settings_dev` + `IMKERVEREIN_LOCAL_DEVELOPMENT=1` + DB `imkerverein_dev` + `@example.invalid` begrenzt. Die Rollenverwaltung ist nur im explizit aktivierten Pilot-/Produktionsbetrieb (`IMKERVEREIN_OPERATIONS_ENABLED=1`, `config.settings`, `DEBUG=False`) für geeignete reale Konten freigeschaltet; ohne diesen Schalter bleibt sie fail-closed. Produktive Rollenfreigaben und Datenschutzprozesse bleiben offen.
- `/admin/` (Django-Built-in) ist absichtlich nicht eingebunden (404). Ein Django-Superuser hätte keine fachlichen Rechte und keine Admin-Oberfläche.
- Der erste Recovery-Administrator kann nach ausdrücklicher Aktivierung von `IMKERVEREIN_OPERATIONS_ENABLED=1` und laufender App interaktiv über `ops.sh bootstrap-admin <EMAIL>` (`bootstrap_recovery_admin`) eingerichtet werden; ein vollständiges produktives Konto-/Mitglieds-Provisioning, produktive Rollenfreigabe und Datenschutzprozesse bleiben offen (#39, #77-prep, #73).
- Mitgliederimporte, echte Datenübernahme, Kontoausstellung per Mail, Kontaktformular und Passwort-Reset-Versand sind produktiv gesperrt/deaktiviert. Mitgliedsanträge sind ausschließlich im explizit aktivierten Pilot-Mailpit-Modus für synthetische `@example.invalid`-Adressen freigeschaltet; produktiv bleiben sie gesperrt.
- Konten niemals teilen; getrennte Konten je Person; Adminrechte minimal und zweckgebunden vergeben; Austritt/Amtsende rechtzeitig entziehen (lokal über Verwaltungsfunktionen; produktiv Prozess noch freizugeben).

## 5. Updates, Releases und Versionierung

### Aktueller Stand

- Anwendungsversion: `pyproject.toml` `version = "0.1.0"`; `frontend/package.json` `0.1.0`.
- Git-Tags: **keine** (`git tag -l` leer). Kein Git-Release/Produktions-Release-Stand; technisch qualifizierte private GHCR-Images vom 22.12.2026 (Run 51185397579, `main` `fe510e2`, Tag `sha-fe510e2...`) sind in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22) dokumentiert.
- `CHANGELOG.md`: Abschnitt `## Unreleased` (u. a. Open-Source-Ausrichtung, `CLUB_*`-Variablen, Multi-Arch-CI/OCI-Manifeste, Betriebsdokumentation) sowie `## 0.1.0` (Initialspezifikationen).
- Release-Workflow (`.github/workflows/release.yml`): manueller Dispatch auf `main` oder Version-Tag `vX.Y.Z(-pre)` aus `main`-Historie; ruft die vollständige CI mit `release: true` auf; `publish` lädt nur bei `release_ready == true` die validierten AMD64-/ARM64-Images, prüft Architektur und OCI-Source-Label, veröffentlicht private GHCR-Pakete mit Tag `sha-<Commit>` und erstellt Multi-Arch-Manifeste (kein `latest`); Push-/Manifest-Schritte haben eine begrenzte Fail-closed-Retry-Logik für intermittierende GHCR-`unknown blob`-Fehler.
- **Blockade:** Die technische Release-Qualifikation und private GHCR-Publikation sind für `fe510e2` nachgewiesen; unabhängiger Review (R28), G4/#141/#96, #73-Runbook, Offsite-Backup, SMTP/Recht und G5a/G5b bleiben offen. Die veröffentlichten Images sind nicht produktions- oder pilotfreigegeben. Historische Workflow-Sperren und Owner-Freigaben gemäß [`RELEASE_GATES.md`](RELEASE_GATES.md) beachten.

### Lokales Update

1. Vorher `git status --short` prüfen, fremde Änderungen nicht überschreiben.
2. Release-/Änderungshinweise lesen: `CHANGELOG.md`, betroffene Migrationshinweise (z. B. [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md) zu #166, #176, PDF/qpdf) und [`CONFIGURATION.md`](CONFIGURATION.md) bei Konfigurationsänderungen.
3. Bei Datenbank-/Medienänderungen zuvor `make backup` (erzeugt lokales Backup; prüft Medienkonsistenz) und optional `make backup-verify`.
4. `git pull --ff-only` (nur bei sauberem Baum; lokale `.env`/`backups/` bleiben unversioniert).
5. `make update` baut, migriert, ergänzt Demo-Konten und startet über die Guards (`migrate --check`, Mail-Sperre).
6. `make test` bzw. je nach Änderung `make check`/`make check-all`; `make status` und Browser-/Funktionsprüfung.

### Vorbereiteter Produktions-Updateablauf (synthetisch validiert, weiterhin gesperrt)

`deploy/production/ops.sh` setzt den Ablauf als Skript um (Details: [`../deploy/production/README.md`](../deploy/production/README.md)); die Validierung erfolgte nur isoliert/synthetisch mit lokalen Test-Images und temporären Volumes. Pro Release bleibt ein genehmigtes Wartungsfenster und die Owner-/Gate-Freigabe erforderlich; das Skript enthält:

1. Preflight/Compose-Prüfung, exklusiven `flock` in `PRODUCTION_STATE_DIR`, Image-Digest- und Volumenprüfung.
2. Ankündigung/Wartungsfenster; Worker-/App-Stopp als Write-Pause (`stop_grace_period` Worker 70 s).
3. Verschlüsseltes OpenSSL-Backup von PostgreSQL, Medien und Caddy-Zustand plus HMAC-/Plaintext-Verifikation; bei Backupfehler **Abbruch vor Migration**, Writer bleiben gestoppt.
4. Immutable Bilder (Digest) sicherstellen; Migrationen genau einmal (`migrate --noinput`); keine parallelen Writer verschiedener Schemaversionen.
5. Dienste starten; `/healthz/`, `/readyz/`, `migrate --check`, `audit_cms_media --check` als Smoke-Checks; erst danach Schreibfreigabe; Worker bleibt ohne freigegebenen Transport/SMTP entsprechend gesperrt.
6. Release-Records (`release.current.json`/`release.previous.json`) mit Image-Digests und DB-Migrationsliste; Restore aktiviert Mail-Fence und startet nur App/Caddy; Rollback nur schema-kompatibel.
7. Noch manuell/extern: `.env.production`- und HMAC-Schlüssel-Custody, Offsite-Transport-/Retention-Freigabe, Monitoring/Alarme, Reconciliation und Verantwortlichkeiten.

### Migrationen, Worker/Outbox und ADR-0021

- `migrate --check` ist Pflicht; `/readyz/` prüft nur `SELECT 1` und keinen Migrationsstand.
- PostgreSQL-Major bleibt 17. Ein Major-Upgrade ist ein separates, freigabepflichtiges Verfahren (getestetes `pg_upgrade` oder logischer Dump/Restore in neues Volume, alte Daten behalten); niemals einen neuen Major auf ein altes Datenverzeichnis zeigen lassen und keine Kollationswarnung durch Neuinitialisierung eines bestehenden Volumes „lösen“ ([`../deploy/production/README.md`](../deploy/production/README.md)).
- Der gemeinsame Worker ist der einzige Scheduler (kein Host-Cron/systemd). Bei Backup/Restore/Migration/Wartung zuerst Worker stoppen, dann Schreibpause. Nach lokalem Restore/Upgrade ist die Mail-Sperre (`notifications_restorequarantine` + Trigger `notifications_mail_fence`) aktiv; `make up` startet dann nur die App, Worker und Mailpit bleiben gestoppt. Aufheben nur lokal nach Prüfung mit `mail_outbox --clear-restore-quarantine --confirm-reviewed '<Zeitstempel>'` (siehe [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade)). Produktiv ist eine externe Reconciliation und Freigabe nach #73 zwingend; kein automatischer Replay von `pending`/`sending`/`dead`-Aufträgen, `uncertain` nie automatisch wiederholen. Details: [`adr/0021-calendar-history-and-mail-fence.md`](adr/0021-calendar-history-and-mail-fence.md).
- Rückmigrationen können fail-closed blockieren (z. B. `events.0015`/`0016` bei vorhandenem Kalenderbestand) und Datenbankmigrationen sind grundsätzlich nicht rückwärts garantiert.

### Rollback-Verfahren (keine Garantie)

| Ebene | Vorgehen | Grenzen |
|---|---|---|
| Image/Anwendung | Altes freigegebenes Image-Digest erneut deployen, sofern Schema und Konfiguration kompatibel sind. | Nur bei schemakompatiblen Änderungen; keine Rollback-Garantie ohne vorherige Prüfung. |
| Konfiguration/Secrets | Vorherige Env-Datei/Fassung wiederherstellen (aus sicherer Ablage), Dienste neu erstellen. | Geänderte Datenbankpasswörter/Rollen und Schlüsselrotationen sind nicht automatisch rückgängig; HMAC-Schlüssel nicht löschen, solange Digests darauf verweisen. |
| Datenbankmigration | Nur wenn eine geprüfte Rückmigration existiert und Bestandsschutzgreifen nicht blockieren; vorrangig Forward-Fix. | Migrationsketten sind nicht generell rückwärts; ADR-0021 sperrt Rückmigration bei Kalenderbestand; kein automatisches Zurück. |
| Daten/Medien | Restore aus verifiziertem Backup mit Schreibpause, Mail-Fence und Reconciliation. | Datenverlust seit Backup möglich (RPO); externe Seiteneffekte (bereits versandte Mails, Zahlungen/Webhooks) sind nicht rückholbar; DB und Medien nicht atomar; produktiver Restore nur mit freigegebenem Verfahren/Gates, kein ungetestetes Rollback. |

## 6. Wartungsfenster

- Kurze geplante Downtime ist laut [`OPERATIONS.md`](OPERATIONS.md) akzeptabel. Vorab Zeitpunkt, Dauer, Auswirkung (Portal/Website nicht erreichbar, Worker pausiert) und Notfallkontakt festlegen; Mitglieder/Redaktion rechtzeitig informieren.
- Während des Fensters: Worker stoppen, Schreibpause, Backup verifizieren, Änderung durchführen, Health-/Smoke-Prüfungen, Freigabe. Keine gleichzeitigen manuellen und automatisierten Änderungen; ein Lock/eine verantwortliche Person.
- Keine echten Zahlungen, Mitgliederimporte oder Datenlöschung ohne Freigabe (R6); kein autonomer Produktivbetrieb.

## 7. Betriebsübergabe-Checkliste

Sichere Übergabe ohne Zugangsdaten, Schlüssel oder echte personenbezogene Daten im Repository, in Tickets oder Chats. Werte über einen getrennten, freigegebenen Kanal bzw. Password-/Secret-Manager übergeben und den Übergang protokollieren.

- [ ] **Hosting:** Anbieter/Vertrag, Standort/AVV, Tarif und Kostenfreigabe (VPS + Domain ≤ 35 EUR/Jahr brutto als Ziel), Ressourcen (1 vCPU/1 GiB/30 GB), vertragliche Kündigungsfristen, Supportwege.
- [ ] **Domain/DNS/TLS:** Domaininhaber, DNS-Zugang, Nameserver, A/AAAA-Einträge, Caddy/ACME-Zustand, Erneuerung, Mail-/SPF-/DMARC-Status (falls später Mail).
- [ ] **Serverzugänge:** Hosting-Login, SSH-Schlüssel/Rollen, Firewall-Regeln (nur 80/443 TCP/UDP, SSH eingeschränkt), Docker-Socket-Zugriff (root-äquivalent!), Patch-/Reboot-Prozess, Notfallzugang. Zugangsdaten sicher getrennt übergeben.
- [ ] **Admin-/Recovery-Konten:** aktuelle Betreiberkonten, MFA-Geräte/Wiederherstellungscodes (getrennt gesichert), Recovery-Prozess; produktive Erst-Admin-/Recovery-Lücke benennen und vor Go-live schließen.
- [ ] **Backup-Speicher:** Ziel, Verschlüsselung, Credentials getrennt vom Server, Recovery-Schlüssel-Custody, Retention, letzter erfolgreicher Lauf, Verifikations-/Restore-Probe, Zuständigkeit; #73-Backup-/Restore-Skripte vorhanden und nur synthetisch validiert, Offsite-Transport/Custody/Retention offen kennzeichnen.
- [ ] **Secrets/Schlüssel:** `DJANGO_SECRET_KEY`, `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` (inkl. alter Schlüssel-IDs für Prüfungen), DB-Passwörter, `.env.production`-Aufbewahrung, Rotationsplan, erfolgte Custody-/Restore-Freigabe (#96).
- [ ] **E-Mail:** Status „Live-SMTP nicht implementiert/gesperrt“, Mailpit nur lokal; geplante SMTP-Freigabe, Absenderdomain, Missbrauchs-/Zustellkonzept als offene Aufgabe markieren; keine Zugangsdaten im Repository.
- [ ] **Externe Dienste:** Renovate/GitHub, GHCR-Paketsichtbarkeit/Zugriffe, Actions-Quoten, ggf. spätere Zahlungs-/Verbands-Schnittstellen (nicht aktiv), Kostenfreigaben; keine reinen KI-/Tool-Abhängigkeiten für den Betrieb.
- [ ] **Version und Konfiguration:** aktueller Commit/Branch, `pyproject`-Version `0.1.0`, `CHANGELOG`-Stand, Image-Digests (falls später veröffentlicht), Env-Datei-Struktur, Abweichungen zu `.env.production.example`, `CLUB_*`-Werte.
- [ ] **Offene Probleme/Risiken:** offene Gates/G1–G5, #73/#141/#96/#182/#208, bekannte Doku-/Konfigurationslücken (Worker „inaktiv“ vs. laufende Planer, 832 vs. 750 MiB Containerlimits, optionale Settings nicht im Produktions-Compose durchgereicht), fehlende Praxisnachweise, Restrisiken.
- [ ] **Ansprechpartner:** Vorstand/Owner, technische Verantwortung, Datenschutz/AVV-Ansprechpartner, Redaktion, Backup-/Notfallkontakt, Vertretung; Übergabedatum und Abnahme dokumentieren.

Weitere Sicherheits- und Datenschutzpflichten: [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md); Freigaben: [`RELEASE_GATES.md`](RELEASE_GATES.md).

## 8. Pilot-Deployment auf eigenem VPS

Der technische Pilot ist seit der Owner-Freigabe vom 23.12.2026 für `iv-brohltal.bunnybase.de` (1 vCPU / 2 GB RAM, Debian 13, AMD64) mit HTTPS über Caddy/Let's Encrypt und Mailpit ausschließlich unter `/mail/` (Basic Auth, Benutzer `imkerverein`) vorbereitet; der erste erfolgreiche Workflow-/ACME-/VPS-Lauf ist nach Merge/Deploy nachzuweisen. Die vollständige reproduzierbare Einrichtung (Docker, `deploy`-Benutzer, separater Deploy-Key, Firewall, 1 GB Swap, `.env`, Caddyfile, `.env`-/Secret-Handling, erster Start, Serverwechsel) steht in [`INSTALLATION.md`](INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23). Es bleibt ein **technischer Pilot**: kein Live-SMTP, keine echten Zahlungen, keine echten Mitgliederimporte, keine Produktionsfreigabe; G1–G5a/G5b und der unabhängige Review bleiben offen.

- **Deployment:** [`../.github/workflows/deploy-pilot.yml`](../.github/workflows/deploy-pilot.yml) wird bei `push` auf `main` und per `workflow_dispatch` (nur `main`) ausgelöst. Der Build nutzt das bestehende `infrastructure.yml` (Entwicklungs-Scanmodus, keine Release-Qualifikation), veröffentlicht `app`/`postgres`/`caddy` als private GHCR-Multi-Arch-Images mit Tag `sha-<commit>` (kein `latest`) und deployt digest-gepinnt per SSH als `deploy` gegen `VPS_KNOWN_HOSTS` (`StrictHostKeyChecking=yes`). Der Server erhält nur Compose-Datei und Pilot-Caddyfile; `/opt/imkerverein/.env` bleibt unangetastet und muss `chmod 600`/Eigentümer `deploy` sein. Vor der Migration werden laufende `worker`/`app`-Container gestoppt (kurze Schreibpause); eine Offsite-Sicherung vor der Migration gibt es im Pilot nicht (offener Punkt).
- **Sicherheit:** Kein Root-SSH im Deployment, kein `StrictHostKeyChecking=no`, kein Secret in Logs/Kommandoargumenten, kein dauerhafter GHCR-Login (kurzlebiges `GITHUB_TOKEN`, danach `docker logout`), Mailpit nicht öffentlich; Basic Auth ist Pflicht. Die Workflow-/Publish-Änderung ist eine dokumentierte Owner-Ausnahme; ein unabhängiger Security-Review nach R28/CI_SECURITY bleibt offen.
- **Mailpit-Passwort ändern:** Als `deploy` auf dem Server in `/opt/imkerverein` per laufendem Caddy-Container einen neuen bcrypt-Hash erzeugen, in `.env` mit `$$` escapen, `.env` sichern/atomar ersetzen (`chmod 600`) und mit den laufenden GHCR-Digests in `APP_IMAGE`/`POSTGRES_IMAGE`/`CADDY_IMAGE` sowie `--no-deps` `docker compose ... up -d --force-recreate --no-deps caddy` ausführen; `https://iv-brohltal.bunnybase.de/mail/` muss ohne Login 401 liefern. Die vollständigen Befehle, Backup-/Rollback-Hinweise und der Umgang mit der Root-Datei `/root/imkerverein-pilot-mailpit-password` stehen in [`INSTALLATION.md`](INSTALLATION.md#mailpit-passwort-später-selbst-ändern). Der Deploy-Workflow überschreibt `.env` nicht; keine Passwörter in Git, Logs oder Shell-Historien.
- **Betrieb:** Logs/Status als `deploy`-Benutzer mit `docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f /opt/imkerverein/compose.pilot.yaml ps|logs` prüfen; Health unter `/healthz/`, `/readyz/`; `/mail/` muss ohne Zugangsdaten 401 liefern. Der erste Recovery-Administrator wird einmalig interaktiv per `bootstrap_recovery_admin` auf dem Server angelegt; keine Passwörter in Argumenten/Logs.
- **Mitgliedsanträge:** Im Pilot-Mailpit-Modus ist `/mitglied-werden/` für synthetische `@example.invalid`-Testanträge freigeschaltet; die Bestätigungsmail bleibt im geschützten Mailpit unter `/mail/`. Die Antragsliste unter `/verwaltung/mitgliedsantraege/` erfordert das globale, MFA-geschützte Recht „Mitgliedsanträge einsehen“; für Entscheidungen zusätzlich „Mitglieder verwalten“. Keine echten Antragsdaten, keine Aufnahme automatisch durch Bestätigung; Details in [`PILOT_LOCAL.md`](PILOT_LOCAL.md#mitgliedsanträge-im-pilot-testen).
- **Ressourcen:** Gunicorn 1 Sync-Worker; PostgreSQL `shared_buffers=128MB`, `work_mem=4MB`, `max_connections=20`; App-Limit 384 MiB, DB 320 MiB, Worker/Caddy/Mailpit je 128 MiB; Docker-Logrotation `10m` × `3`; 1 GB Swap als Notreserve. Der 1-vCPU-Host bleibt bei parallelen Admin-Anfragen langsam (siehe [`HOSTING_VPS_FEASIBILITY.md`](HOSTING_VPS_FEASIBILITY.md)); keine 2-Worker-Konfiguration ohne eigenen Speicher-/Lastnachweis.
- **Rollback:** Kein automatischer Rollback. Bei Bedarf den vorherigen digest-gepinnten Image-Satz manuell einsetzen (nur schema-kompatibel); vorher Daten sichern, keine destruktiven Migrationen/Restores ohne Freigabe.
- **Serverwechsel:** Neuen Server nach `INSTALLATION.md` Abschnitt 5 vorbereiten, `.env` sicher übertragen, `VPS_HOST`/`VPS_KNOWN_HOSTS` (ggf. `VPS_SSH_KEY`/`VPS_USER`) in GitHub Secrets aktualisieren, DNS umstellen, `deploy-pilot.yml` manuell per `workflow_dispatch` auslösen und alten Server erst nach erfolgreicher Verifikation abschalten.
- **Offener Punkt Backup:** Es gibt **keine produktive Backup-/Offsite-Lösung** für den VPS-Pilot; `deploy/pilot/pilot.sh` erzeugt nur lokale/synthetische Backups. Vor echten Vereinsdaten ist eine freigegebene Backup-/Restore-Lösung mit getrennter Schlüsselablage und Retention erforderlich (#71/#73/#96).
