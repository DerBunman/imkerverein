# Installation

**Gültigkeit und Pflege:** Aktuelle Installations- und Betriebsanleitung; die lokale Installation ist mit synthetischen Daten praktisch nutzbar, die
produktionsnahe Installation bleibt bis zu den genannten Gates gesperrt. Datierte Status- und Nachweisangaben sind historisch einzuordnen; historische Mess- und
Abnahmeblöcke stehen im [Historienanhang](../CHANGELOG.md#historische-nachweise). Pflege: Betriebs-/Release-Verantwortung; Befehle und Freigabegrenzen bei
Änderungen aktualisieren.

Diese Anleitung beschreibt die lokale Installation (praktisch nutzbar mit synthetischen Daten) und die **vorbereitete** produktionsnahe Installation. Der
Produktivbetrieb ist bis zu den Freigaben G1–G5b, insbesondere G4/G5a/G5b, gesperrt; siehe [`RELEASE_GATES.md`](RELEASE_GATES.md). Zusätzliche Planung und
Kostenfreigaben stehen in [`OPERATIONS.md`](OPERATIONS.md). Es gibt derzeit keinen freigegebenen Produktions-Release-Stand und keine Git-Tags; technisch
qualifizierte, private GHCR-Images vom 22.12.2026 sind mit Tag und Digests in
[`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22) dokumentiert, aber nicht produktionsfreigegeben.

> **Warnung Produktion:** Der aktuelle Stand ist ein technisches Gerüst mit Guards sowie den #73-Skripten (`deploy/production/provision.sh`,
`deploy/production/ops.sh`), die nur in einer isolierten synthetischen Umgebung validiert wurden. Vor jedem produktionsnahen Schritt sind G5a, #73-Freigabe,
#141 (CI-Qualifikation), #96 (Schlüssel-Custody/Wiederherstellung) und die übrigen Gates erforderlich. Keine echten Mitglieds-, Zahlungs- oder Produktionsdaten
verwenden; kein Lauf gegen einen echten Server ohne ausdrückliche Owner-Freigabe.

## 1. Systemvoraussetzungen

### Unterstützte Plattformen

- **Linux AMD64 und ARM64.** Die Anwendung ist für beide Architekturen vorgesehen; die produktive Zielumgebung des Imkervereins Brohltal ist ARM64 (siehe [`../README.md`](../README.md)).
- **Docker Engine mit Compose v2.** Eine belastbare Mindestversion ist im Repository nicht dokumentiert und wird hier nicht erfunden. Die CI-Workflows verwenden
  GitHub-gehostete `ubuntu-24.04`- bzw. `ubuntu-24.04-arm`-Runner mit vorinstalliertem Docker/Compose; ein konkreter Versionsnachweis für beliebige Hosts liegt
  nicht vor. „Getestet“ ist daher nur der Einsatz in diesen CI-/Entwicklungsumgebungen, nicht eine bestimmte Mindestversion.
- **Lokale Werkzeuge:** Git, Make, POSIX-Shell und übliche Linux-Werkzeuge (`od`, `awk`, `sha256sum`, `cmp`, `mktemp`, `flock`). Für `make status` werden
  zusätzlich `df` und – sofern installiert – `curl` genutzt.
- **Python 3 auf dem Host:** Für lokale Hilfs- und Prüfskripte wird Python 3 auf dem Host benötigt (`deploy/dev/dev.sh` ruft `python3
  src/config/report_keyring.py` auf; `make check`/`make check-agent-rules` nutzen `python3` für Roadmap- und CI-Policy-Tests). Eine Anwendungsruntime oder `uv`
  auf dem Host ist nicht nötig (Python 3.13 läuft im Container). Siehe [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md).
- **Docker-Socket:** Lokal wird ausschließlich der Standard-Socket `unix:///var/run/docker.sock` verwendet; Remote-Docker-Kontexte werden von `dev.sh` abgelehnt.

### Ressourcen (Planungsannahmen, keine Messung)

| Ressource | Zielwert | Einordnung |
|---|---|---|
| CPU | 1 vCPU | Hosting-Ziel netcup VPS pico; keine belastbare Lastmessung auf der Zielumgebung. |
| RAM | 1 GiB Host, normale Nutzung ≤ 750 MiB gesamt | Planungsziel aus [`OPERATIONS.md`](OPERATIONS.md). Die Summe der `mem_limit`-Werte in `compose.production.yaml` beträgt 320 + 256 + 128 + 128 = **832 MiB** und liegt damit über dem 750-MiB-Ziel; es sind Startwerte, keine Messung. Zusätzlich sind 1–2 GiB Swap nur als Notreserve vorgesehen. |
| Datenträger | 30 GB SSD | Planungsaufteilung in [`OPERATIONS.md`](OPERATIONS.md#resource-acceptance-and-cost-worksheet-7273); Disk-Warnung 75 %, kritisch 85 % als Planwerte, nicht automatisiert. |
| Architektur | ARM64 Zielumgebung, AMD64 ebenfalls unterstützt | Cross-Architektur-Restore ist im CI-Workflow-Code vorgesehen, aber nicht praktisch nachgewiesen. |

Lokale ergänzende Messung (2026-12-23, synthetisch, Produktionsprofil, AMD64, 100 Mitglieder/60 Nachrichten) samt Empfehlung: siehe
[Historienanhang](../CHANGELOG.md#historische-nachweise). Die schwere Admin-Abfrage und die Sync-Worker-Serialisierung begrenzen die Parallelität; Details:
[`HOSTING_VPS_FEASIBILITY.md`](HOSTING_VPS_FEASIBILITY.md).

### Ports und Dienste

| Umgebung | Veröffentlichte Ports | Hinweise |
|---|---|---|
| Produktion (vorgesehen) | Caddy: TCP 80, TCP 443, UDP 443 | App, Worker und PostgreSQL veröffentlichen **keinen** Port. PostgreSQL liegt im internen Netz `backend`. SSH ist Host-/Firewall-Sache („restricted SSH“ in [`OPERATIONS.md`](OPERATIONS.md)), nicht im Repository konfiguriert. |
| Lokale Entwicklung | App `127.0.0.1:${DEV_PORT:-8000}`, Mailpit `127.0.0.1:${MAILPIT_PORT:-8025}` | PostgreSQL ohne Host-Port; Test-Stack vollständig intern. |
| Test | keine Host-Ports | Eigene Compose-Datei `compose.test.yaml` mit tmpfs-PostgreSQL und internem Netz. |

**E-Mail:** Es sind **keine** SMTP-Variablen, kein SMTP-Port und kein produktiver Mailversand implementiert oder freigegeben. Lokal wird ausschließlich Mailpit
(`mailpit:1025` intern, Weboberfläche `127.0.0.1:8025`) verwendet. In Produktion sind `CONTACT_FORM_ENABLED`, `MEMBER_APPLICATIONS_ENABLED`,
`AUTH_RESET_EMAIL_ENABLED` deaktiviert; Live-SMTP ist gesperrt. Im explizit aktivierten Pilot-Mailpit-Modus (`IMKERVEREIN_OPERATIONS_ENABLED=1`,
`IMKERVEREIN_MAILPIT=1`) ist der Mitgliedsantrag ausschließlich für synthetische `@example.invalid`-Testadressen freigeschaltet; Bestätigungsmails landen
ausschließlich in Mailpit. Weitere Dienste (Redis, Celery, Monitoring-Stack, Zahlungs-Provider) sind nicht Teil des Stacks.

**Domain/DNS/TLS:** In Produktion terminiert Caddy HTTPS für `DOMAIN` (Caddyfile `deploy/caddy/Caddyfile`, automatische Zertifikatsverwaltung durch Caddy,
ACME-Zustand in den Caddy-Volumes). DNS-Einträge, Firewall und Zertifikatsbezug sind Host-/Betriebsaufgaben und im Repository nicht praktisch validiert.

## 2. Lokale Schnellinstallation (synthetisch, praktisch nutzbar)

Voraussetzungen: Git, Make, Docker Engine mit Compose v2, POSIX-Shell und Python 3 auf dem Host (siehe oben).

```sh
make init
make up
make test
```

- `make init` erzeugt bei Bedarf eine lokale `.env` mit unabhängigen Zufallswerten (Rechte `0600`), baut App- und PostgreSQL-Images, migriert die lokale Datenbank und legt fehlende Demo-Konten an.
- `make up` startet den Stack inklusive Mailpit und Worker; vorhandene Demo-Passwörter und Daten bleiben erhalten.
- `make test` startet eine separate PostgreSQL-Testinstanz auf tmpfs mit eigenem Benutzer/Passwort/Netz und führt die vollständige pytest-Suite aus.
- Django: <http://127.0.0.1:8000/> mit `/healthz/` und `/readyz/`. Mailpit: <http://127.0.0.1:8025/>.
- Weitere lokale Befehle, Demo-Konten, `.env`-Schutz und Tests: [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md). Konfiguration:
  [`CONFIGURATION.md`](CONFIGURATION.md). Betrieb: [`ADMINISTRATION.md`](ADMINISTRATION.md).

Die lokale Umgebung verwendet ausschließlich synthetische Daten und `@example.invalid`-Adressen. Keine echten Zugangsdaten oder personenbezogenen Daten eintragen.

### Was praktisch validiert ist und was offen bleibt

| Umfang | Stand |
|---|---|
| Lokaler Compose-Stack (`make init/up/test`, Demo-Daten, Mailpit, Offline-Zahlungsmock) | Implementiert; praktische Installation, Backup/Restore und lokale Admin-Befehle wurden in einer isolierten synthetischen Testumgebung validiert (Ergebnisse siehe [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md#64-praktische-lokale-validierung-isoliert-synthetisch) und Abschlussbericht). Zusätzliche Nachweise in [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md) und [`ROADMAP.md`](ROADMAP.md). |
| Backend-/PostgreSQL-Tests, Migrationen, Django-Check, Ruff, Security-Scans | Lokal über `make check`/`check-all` und als CI-Jobs vorgesehen. |
| Produktions-Container-Guards (Volumes, Marker, PostgreSQL-System-Identifier) und Compose-Konfiguration | Als Skripte und CI-Assertions vorhanden; CI prüft Fehlerpfade mit temporären synthetischen Volumes. |
| Native AMD64-/ARM64-Builds, parallele CI-Jobs, Multi-Arch-OCI-Manifeste, Cross-Arch-Restore | Workflow-Code vorhanden (`.github/workflows/checks.yml`, `infrastructure.yml`, `release.yml`), in [`CI_SECURITY.md`](CI_SECURITY.md) beschrieben. Der Release-Lauf 51185397579 (22.12.2026) hat den vollständigen Multi-Arch-Lauf, die strenge Qualifikation (`release_ready=true`) und die private GHCR-Publikation technisch nachgewiesen; unabhängiger Review, G4/#141 und Produktionsfreigabe bleiben offen. |
| Produktive Installation auf Ziel-VPS, ACME/TLS, Host-Härtung, Offsite-Backup, Monitoring, Lasttest auf pico | **Offen / gesperrt** (G5a, #73-Freigabe, EPIC-11/12). #73-Provisionierungs-/Operationsskripte sind nur synthetisch isoliert getestet; es existiert kein Produktivcluster und keine Freigabe. |

## 3. Produktionsnahe Installation (vorbereitet, derzeit gesperrt)

Die folgenden Schritte beschreiben den **vorhandenen** Stand und die erforderlichen manuellen Vorbereitungen. Sie sind **nicht im Repository automatisiert und
nicht praktisch validiert**. Sie dürfen erst nach G5a und im Rahmen des #73-Runbooks mit freigegebenen Images ausgeführt werden. Technisch qualifizierte private
GHCR-Images mit nachgewiesenem Digest existieren seit dem 22.12.2026 (siehe
[`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22)); sie sind ausdrücklich nicht produktionsfreigegeben.

### Schritt 0: Freigaben und Voraussetzungen

- G1–G5a erfüllt und dokumentiert ([`RELEASE_GATES.md`](RELEASE_GATES.md)); #73-Runbook, #141-CI-Qualifikation und #96-Schlüssel-/Recovery-Konzept geklärt.
- Host nach [`OPERATIONS.md`](OPERATIONS.md) und [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md) vorbereitet (Debian 13 minimal, gehärteter SSH-Zugang, Firewall).
- DNS/Domain und Ports 80/443 TCP/UDP geklärt.
- Externe Backup-Infrastruktur, Verschlüsselung, Recovery-Schlüssel und Aufbewahrung festgelegt. Volumes allein sind **kein** Backup.

### Schritt 1: Externe Volumes anlegen

`compose.production.yaml` erwartet fünf bereits vorhandene, extern benannte Volumes (`external: true`), die es niemals selbst anlegt:

- `imkerverein-prod-postgres`
- `imkerverein-prod-media-public`
- `imkerverein-prod-media-private`
- `imkerverein-prod-caddy-data`
- `imkerverein-prod-caddy-config`

Jedes Volume muss das Label `imkerverein.instance` mit der von `IMKERVEREIN_INSTANCE_ID` erwarteten Installationsidentität tragen. `preflight.sh` prüft die
Labels. Beispielsweise (Platzhalter; nur im freigegebenen Wartungsfenster):

```sh
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-postgres
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-media-public
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-media-private
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-caddy-data
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-caddy-config
```

### Schritt 2: Marker und Berechtigungen (UID/GID 10001)

`state-guard.sh` verlangt in den beiden Medien-Volumes sowie in den Caddy-Volumes jeweils eine Datei `.imkerverein-instance` im Wurzelverzeichnis mit exakt der
Instanz-ID. Medien und Caddy-Zustand müssen dem Benutzer/der Gruppe `10001:10001` gehören (App/Worker/Caddy laufen als `10001:10001`).

Die explizite Erstprovisionierung übernimmt Volumes, Labels, Marker, Eigentümerschaft und PG-Cluster mit dem fail-closed Skript `deploy/production/provision.sh`
(Details und synthetischer Nachweis in [`../deploy/production/README.md`](../deploy/production/README.md)). Bestehende Volumes mit falscher Identität oder
bestehende Daten ohne Marker werden verweigert; es gibt keine Lösch-, Reset- oder Prune-Pfade.

### Schritt 3: PostgreSQL-17-Cluster initialisieren und App-Rolle anlegen

`postgres-guard.sh` verweigert den Start, wenn `PGDATA/PG_VERSION` fehlt oder nicht exakt `17` ist oder wenn der `Database system identifier` nicht exakt zu
`POSTGRES_SYSTEM_IDENTIFIER` passt. Der Guard initialisiert daher nie selbst.

Nach dem Anlegen der geschützten `.env.production` (Schritt 4) initialisiert `provision.sh` bei leerem Volume einen PostgreSQL-17-Cluster (UTF-8, `C.UTF-8`,
lokale Trust-Authentifizierung, SCRAM für die private Compose-Netzverbindung), legt `POSTGRES_DB` und eine dedizierte Nicht-Superuser-Rolle `POSTGRES_USER` an,
vergibt Schema-Rechte und setzt die Restriktionen der Volumes/Marker:

```sh
export PRODUCTION_ENV_FILE=/pfad/.env.production
CONFIRM=provision-<IMKERVEREIN_INSTANCE_ID> sh deploy/production/provision.sh
```

Das Skript gibt bei neuer Initialisierung die PostgreSQL-System-ID aus; sie muss bewusst als `POSTGRES_SYSTEM_IDENTIFIER` in `.env.production` übernommen
werden. Ein zweiter Lauf ist idempotent und verweigert vorhandene fremde Identitäten. Die Rolle darf nicht als Superuser oder Datenbank-Eigentümer-Ersatz für
administrative Aufgaben dienen; Administrative/Recovery-Zugänge sind getrennt zu sichern.

### Schritt 4: Geschützte Produktionskonfiguration außerhalb Git

Eine Datei (z. B. `.env.production`) **außerhalb des Repositories und außerhalb von Git** aus [`../.env.production.example`](../.env.production.example)
ableiten, Rechte `0600` setzen und nicht ausgeben oder kopieren. Erforderliche Werte:

- `DOMAIN`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS`
- `IMKERVEREIN_INSTANCE_ID`, `POSTGRES_SYSTEM_IDENTIFIER`
- `APP_IMAGE`, `POSTGRES_IMAGE`, `CADDY_IMAGE` (jeweils digest-gepinnt)
- `IMKERVEREIN_OPERATIONS_ENABLED` nur bei ausdrücklich freigegebenem realem Betrieb auf `1` setzen; leer/aus bleibt fail-closed. `compose.production.yaml` reicht den Schalter aus der Umgebung durch.
- optional `CLUB_NAME`, `CLUB_TAGLINE`, `CLUB_HOME_EYEBROW` (Defaults sind die Werte des Imkervereins Brohltal)
- für `ops.sh`: `BACKUP_DEST` (ausgelagertes Offsite-Verzeichnis) und `BACKUP_PASSPHRASE_FILE` (separate Datei außerhalb Repo/Backup, Modus 0400/0600)

Die Vorlage enthält **keine** SMTP-, Zahlungs- oder Backup-Zugangsdaten. Die Schlüssel `DJANGO_SECRET_KEY` und `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` sind
getrennte Secrets: Der HMAC-Schlüsselring schützt Mitgliedsbericht-Snapshots und ist streng formatgebunden (`id:64-kleinhex`, komma-separiert; erster Eintrag
signiert, alle prüfen). Custody, verschlüsselte Sicherung und Wiederherstellung dieses Schlüsselrings sind laut [`OPERATIONS.md`](OPERATIONS.md) noch nicht
festgelegt/qualifiziert; Produktion/Restore mit #96-Nachweisen bleibt bis Owner-Freigabe gesperrt. Details: [`CONFIGURATION.md`](CONFIGURATION.md).

Nicht in `compose.production.yaml` durchgereichte, aber in `settings.py` unterstützte Variablen: `DJANGO_NOTIFICATION_ORIGIN` (ohne Wert schlagen
Mail-Link-Erzeugungen fehl), `DJANGO_SECRET_KEY_FALLBACKS`, `DJANGO_DB_CONN_MAX_AGE`. Vor einem freigegebenen Betrieb ist zu klären, ob und wie diese ergänzt
werden; dies ist offen.

### Schritt 5: Images und Digests

Produktions-Compose startet ausschließlich explizit referenzierte, digest-gepinnte GHCR-Images (`ghcr.io/derbunman/imkerverein@sha256:...`, `...-postgres@...`,
`...-caddy@...`). `preflight.sh` prüft dieses Format. Die erste technische GHCR-Publikation (Run 51185397579, `main` `fe510e2`) ist mit Tag `sha-fe510e2...` und
drei Multi-Arch-Manifest-Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22) dokumentiert; die Pakete sind privat
und nicht produktionsfreigegeben. Vor einem späteren Betrieb sind die Digests aus einem ausdrücklich freigegebenen Release zu übernehmen und zu dokumentieren;
niemals `latest` oder lokal gebaute Dev-Images verwenden. Weitere Release-/Produktions-Gates (#73, #96, G4/G5a, unabhängiger Review) bleiben offen.

### Schritt 6: Read-only-Preflight und Compose-Prüfung

Die vier Variablen `APP_IMAGE`, `POSTGRES_IMAGE`, `CADDY_IMAGE` und `IMKERVEREIN_INSTANCE_ID` müssen im Prozess exportiert sein (Werte aus der geschützten
Datei; nicht ausgeben). Beispiel mit Platzhaltern:

```sh
export APP_IMAGE='ghcr.io/derbunman/imkerverein@sha256:<64-hex>'
export POSTGRES_IMAGE='ghcr.io/derbunman/imkerverein-postgres@sha256:<64-hex>'
export CADDY_IMAGE='ghcr.io/derbunman/imkerverein-caddy@sha256:<64-hex>'
export IMKERVEREIN_INSTANCE_ID='<installations-id>'
sh deploy/production/preflight.sh
```

`preflight.sh` prüft nur die drei Image-Referenzen und die Labels der fünf Volumes; es prüft **nicht** DB-Identität, Marker, Plattenplatz, RAM, Backup oder
Migrationsstand. Zusätzlich die Compose-Interpolation validieren:

```sh
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml config --quiet
```

`.env.production` ist die geschützte Datei außerhalb Git.

### Schritt 7: Datenbank starten und Migrationen

Der #73-Operationsablauf ist in `deploy/production/ops.sh` implementiert und synthetisch validiert (Details:
[`../deploy/production/README.md`](../deploy/production/README.md)); die Produktionsfreigabe bleibt offen. `ops.sh deploy` übernimmt Preflight, exklusiven Lock,
Worker-/App-Stopp als Write-Pause, verschlüsseltes verifiziertes Offsite-Backup vor Migration, `migrate --noinput`, Start, Smoke-Checks und Release-Metadaten:

```sh
export PRODUCTION_ENV_FILE=/pfad/.env.production
export BACKUP_DEST=/pfad/offsite/backups
export BACKUP_PASSPHRASE_FILE=/pfad/backup-passphrase
export PRODUCTION_STATE_DIR=/var/lib/imkerverein-prod
sh deploy/production/ops.sh preflight
sh deploy/production/ops.sh deploy
sh deploy/production/ops.sh smoke
```

Die App startet über `state-guard.sh`; `run`/`exec` umgehen den Entrypoint-Start nicht (der Guard prüft die Medienmarker). `migrate --check` ist Pflicht, weil
`/readyz/` nur `SELECT 1` prüft und keinen Migrationsstand erkennt. Ein Backupfehler bricht vor Migration ab; Fehler bei Migration/Start/Smoke lassen die Writer
gestoppt.

### Schritt 8: Admin-Konto und Erstkonfiguration

- Der erste Recovery-Administrator kann nach ausdrücklicher Aktivierung von `IMKERVEREIN_OPERATIONS_ENABLED=1` und laufender App interaktiv über `sh
  deploy/production/ops.sh bootstrap-admin <EMAIL>` (`bootstrap_recovery_admin`) eingerichtet werden; Passwörter werden interaktiv abgefragt und nicht in
  Argumenten/Logs geführt.
- Die vorhandenen Management Commands `demo_invitation` und `demo_role_admin` sowie die Rollenverwaltung bleiben ausschließlich auf die isolierte lokale
  Entwicklung (`config.settings_dev`, `IMKERVEREIN_LOCAL_DEVELOPMENT=1`, DB `imkerverein_dev`, `@example.invalid`) beschränkt.
- Die native Django-Admin-Route `/admin/` ist absichtlich nicht eingebunden (404). Ein Django-Superuser hätte keine fachlichen Rechte und keine Admin-Oberfläche.
- Produktive Konto-/Mitgliedsbindung, Rollenaktivierung und Datenschutzprozesse bleiben offen und abnahmepflichtig (#39, #77-prep, #73; G5a).
- Passwortänderungen für bestehende Konten sind über das Django-Standardkommando `changepassword` möglich (lokal belegt in
  [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md)); produktiv ist dieses Vorgehen nicht qualifiziert.
- Kontaktformular, Mitgliedsanträge, Passwort-Reset-Versand und Live-SMTP sind in `config.settings` deaktiviert.

Die Vereinsidentität kann über `CLUB_NAME`, `CLUB_TAGLINE`, `CLUB_HOME_EYEBROW` (Umgebungsvariablen) und die vorhandenen CMS-/Identitätsseiten konfiguriert
werden; gespeicherte CMS-Identitätswerte bleiben davon getrennt. Details in [`CONFIGURATION.md`](CONFIGURATION.md).

### Schritt 9: HTTPS, Domain und Start

- `DOMAIN` setzen; DNS des Hosts darauf zeigen lassen; Firewall nur TCP 80/443 und UDP 443 (sowie eingeschränktes SSH) zulassen.
- `compose.production.yaml` startet Caddy mit dem read-only eingebundenen `deploy/caddy/Caddyfile`; Caddy verwaltet TLS und leitet an `app:8000` weiter.
- Nur Caddy veröffentlicht Ports; App, Worker und DB nicht. Die Guards verweigern Start bei fehlenden/falschen Markern bzw. Cluster-Identität.
- Praktische TLS-/ACME-/Domain-Validierung steht aus.

### Schritt 10: Backup einrichten

`ops.sh backup` erstellt ein verschlüsseltes Offsite-Backup (OpenSSL AES-256-CBC, PBKDF2/HMAC-SHA256, Manifest) aus PostgreSQL, Medien und Caddy-Zustand,
verifiziert es und stellt bei Fehler sicher, dass die Writer gestoppt bleiben. Restore/Rollback erfolgen über `ops.sh restore`/`ops.sh rollback` (explizite
Bestätigung; nur schema-kompatibler Image-Rollback). Die Skripte sind nur synthetisch validiert. Vor jedem Pilot-/Produktivbetrieb müssen Offsite-Ziel und
getrennte Zugangsdaten, Recovery-Schlüssel-Custody (#96), Retention, Integritätsprüfung, Monitoring und ein Restore-Test auf separater Zielumgebung festgelegt
und freigegeben werden. Volumes, Snapshots des Hosters oder ein lokaler Backup-Ordner ersetzen dies nicht. Konzept und Grenzen:
[`BACKUP_RESTORE.md`](BACKUP_RESTORE.md).

### Schritt 11: Funktions- und Sicherheitsprüfung

Vorbereitete Prüfungen (nur soweit freigegeben; keine echten Daten):

```sh
# Erreichbarkeit über die Domain bzw. intern; Inhalt: {"status":"ok"} oder 503
curl -fsS "https://$DOMAIN/healthz/"
curl -fsS "https://$DOMAIN/readyz/"

# Migrationsstand (nicht durch /readyz/ abgedeckt)
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml \
  run --rm --no-deps app python src/manage.py migrate --check

# Medienkonsistenz rein lesend; scheitert bei fehlenden/beschädigten Referenzen
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml \
  run --rm --no-deps app python src/manage.py audit_cms_media --check

# Bestehende Sperren/Outbox-Zustand (ohne Versand)
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml \
  run --rm --no-deps app python src/manage.py mail_outbox --restore-state

# Guards und lokale Sicherheits-/Image-Prüfung (Entwicklungsumgebung, nicht Produktion)
make check-security
make check-all
```

Weitere Prüfungen (Optionals im Arbeitsstand): finanzielle Read-only-Audits `audit_payment_ledger` und `audit_finance_integrity` (JSON, keine Reparatur), die
aber nur bei entsprechend übernommenen synthetischen Daten sinnvoll sind. Sicherheitsgrundlagen: [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md),
[`SECURITY_CONCEPT.md`](SECURITY_CONCEPT.md).

## 4. Bekannte Lücken und Abhängigkeiten der produktionsnahen Installation

- Keine produktionsfreigegebenen GHCR-Images und keine Git-Tags; die technische Release-Qualifikation und private GHCR-Publikation vom 22.12.2026 (Run
  51185397579) sind nachgewiesen, ersetzen aber weder unabhängigen Review noch G4/#141/#73/#96 oder G5a.
- #73-Skripte für Provisionierung, Lock/Write-Pause, verschlüsseltes Backup, Deploy, Restore, schema-kompatiblen Rollback und Smoke-Tests sind implementiert und
  nur synthetisch validiert; keinen Lauf auf Ziel-VPS/Produktion durchgeführt.
- Kein produktiver Offsite-Transport/Retention/Reconciliation-Automatik und keine Schlüssel-Custody (#96/#73).
- Erst-Admin-Bootstrap ist über `ops.sh bootstrap-admin` interaktiv vorbereitet; produktive Konto-/Mitgliedsbindung, Rollenfreigabe und Datenschutzprozesse bleiben offen (#39/#77-prep).
- Keine Host-Härtung, Firewall, systemd-/Docker-Autostart-, Logrotations-, Monitoring-/Alerting- oder Swap-Konfiguration im Repository.
- Keine praktische Last-/Restore-/Browser-Qualifikation auf der Zielumgebung (G4/EPIC-11).

Bei Abweichungen zwischen diesem Dokument und bestehenden Grundlagen gilt der tatsächliche Code-/Skriptstand; Widersprüche werden in
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) und [`index.md`](index.md) benannt.

## 5. Pilot-Deployment auf eigenem VPS (Owner-Freigabe 2026-12-23)

**Status: technischer Pilot, keine Produktionsfreigabe.** Der Owner hat am 23.12.2026 den Pilotbetrieb auf dem neu angemieteten VPS `iv-brohltal.bunnybase.de`
freigegeben und die dafür nötige Ausnahme für den Pilot-Build-/Deploy-Pfad dokumentiert (siehe [`agents/DECISIONS.md`](agents/DECISIONS.md) und
[`adr/0024-pilot-vps-deployment.md`](adr/0024-pilot-vps-deployment.md)). Der Pilot ist mit Mailpit ausschließlich als Testpostfach konfiguriert; es gibt keinen
Live-SMTP-Versand, keine echten Zahlungen, keine echten Mitgliederimporte und keine Offsite-Backup-Automatik. G1–G5a/G5b, #141, #182, #96 und der unabhängige
Review nach R28 bleiben offen. Die bestehenden Regeln für Produktion, Datenschutz und Release-Gates werden durch diesen Abschnitt nicht abgeschwächt.

**Zielumgebung:** `iv-brohltal.bunnybase.de`, 1 vCPU / 2 GB RAM / 20 GB SSD, Debian 13 (trixie), AMD64; DNS zeigt auf `153.56.248.221` (nur IPv4). Caddy
terminiert HTTPS automatisch per Let's Encrypt (ACME); öffentlich sind nur TCP 22 (SSH; in dieser Anleitung über `ufw` für alle Quellen offen,
Quellbeschränkung/Härtung offen), TCP 80/443 und UDP 443 (Caddy). Die Anwendung heißt im Compose-Projekt `app` (nicht `web`); Mailpit ist nicht öffentlich
gebunden und nur über `https://iv-brohltal.bunnybase.de/mail/` mit Basic Auth erreichbar. Der erste erfolgreiche Workflow-/ACME-/VPS-Lauf ist nach Merge/Deploy
nachzuweisen.

### 5.1 Grundinstallation auf dem Server (Debian 13)

Als root per SSH (nur für die Einrichtung; danach wird der getrennte Deploy-Benutzer verwendet):

```sh
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl gnupg ufw
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian %s stable\n' "$(dpkg --print-architecture)" "$VERSION_CODENAME" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable
# 1 GB Swap als Notreserve (nicht als normale Kapazität)
fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
```

Hinweis: `ufw allow OpenSSH` öffnet TCP 22 für alle Quellen; vor einem späteren Produktivbetrieb sollte SSH auf Administration-Quellen beschränkt und der
Root-Login gehärtet werden. Der Root-Key bleibt für die einmalige Einrichtung zunächst unverändert.

Git ist auf dem Server nicht erforderlich: der Deploy-Workflow synchronisiert `compose.pilot.yaml` und `deploy/pilot/Caddyfile` per SSH. Docker-Logs werden im
Compose-Projekt auf `json-file` mit `max-size: 10m` und `max-file: 3` begrenzt; zusätzlich sind Host-/Journald-Grenzen zu prüfen.

### 5.2 Deploy-Benutzer und separater Schlüssel

Der private Nutzer-Schlüssel (`~/.ssh/id_ed25519`, aktuell für root) wird **nicht** für das Deployment verwendet. Es wird ein eigener Deploy-Schlüssel
`~/.ssh/id_ed25519_imkerverein_deploy` und der Benutzer `deploy` verwendet:

```sh
useradd -m -s /bin/bash deploy
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
# Öffentlichen Deploy-Schlüssel (id_ed25519_imkerverein_deploy.pub) eintragen:
install -m 600 -o deploy -g deploy /tmp/imkerverein-deploy.pub /home/deploy/.ssh/authorized_keys
install -d -m 755 -o deploy -g deploy /opt/imkerverein /opt/imkerverein/deploy/pilot
```

Der private Deploy-Schlüssel wird ausschließlich als GitHub Secret `VPS_SSH_KEY` hinterlegt; niemals im Repository, in Logs oder in Tickets. Der Deploy-Benutzer
ist nicht root, hat aber Docker-Gruppenrechte (Docker-Zugriff ist root-äquivalent; Zugriff entsprechend schützen). Der Root-Schlüssel bleibt für die erstmalige
Einrichtung unverändert; nach Möglichkeit sollte später auch der Root-SSH-Zugang eingeschränkt werden.

GitHub Secrets (Repository → Settings → Secrets and variables → Actions): `VPS_HOST` (`iv-brohltal.bunnybase.de`), `VPS_USER` (`deploy`), `VPS_SSH_KEY`
(privater Deploy-Schlüssel, vollständiger PEM-Inhalt) und `VPS_KNOWN_HOSTS` (Ausgabe von `ssh-keyscan -H iv-brohltal.bunnybase.de`). Die GitHub Actions
verwenden für GHCR ausschließlich das kurzlebige Repository-`GITHUB_TOKEN` (`packages: read` für den Deploy-Job, `packages: write` nur im Publish-Job); es
werden keine dauerhaften Registry-Passwörter auf dem Server gespeichert.

### 5.3 Projektverzeichnis und `.env` auf dem Server

`/opt/imkerverein/.env` wird **einmalig** auf dem Server vorprovisioniert, gehört `deploy:deploy`, hat `chmod 600` und wird nicht aus Git oder durch den Workflow erzeugt/überschrieben. Pflichtwerte:

| Variable | Inhalt / Hinweis |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER` | `imkerverein_pilot` (für die Pilot-Datenbank) |
| `POSTGRES_PASSWORD` | zufälliges Secret, z. B. `openssl rand -hex 32` |
| `DJANGO_SECRET_KEY` | zufälliges Secret, z. B. `openssl rand -hex 32` |
| `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` | `pilot:<64-stelliger-kleinhex>`; getrennt sichern, nicht bei jedem Deploy rotieren |
| `DOMAIN` | `iv-brohltal.bunnybase.de` |
| `DEFAULT_FROM_EMAIL` | z. B. `pilot@iv-brohltal.bunnybase.de` (Versand bleibt Mailpit) |
| `CADDY_BIND_IP`, `CADDYFILE` | `0.0.0.0`, `deploy/pilot/Caddyfile` |
| `MAILPIT_USER`, `MAILPIT_PASSWORD_HASH` | Basic-Auth-Benutzer `imkerverein` und bcrypt-Hash; in `.env` jedes `$` als `$$` schreiben (Docker-Compose-Interpolation) |
| `MAILPIT_WEBROOT`, `MAILPIT_ALLOWED_HOSTS` | `/mail/`, `iv-brohltal.bunnybase.de` |
| `CLUB_NAME`, `CLUB_TAGLINE`, `CLUB_HOME_EYEBROW` | optional; Defaults entsprechen dem Verein |

Hash erzeugen (Klartext nicht in Shell-Historie oder Logs ausgeben). Das lokale Projekt-Caddy-Image kann auf dem eigenen Rechner genutzt werden; auf dem Server
ohne lokales Tag dient nach dem ersten Pull/Deploy der laufende Caddy-Container (`docker compose ... exec -T caddy caddy hash-password`, siehe
Änderungsanleitung unten) oder ein passendes Caddy-Image:

```sh
umask 077
read -r -s -p 'Mailpit-Passwort: ' MAILPIT_PW; echo
printf '%s\n' "$MAILPIT_PW" | docker run --rm -i --entrypoint caddy imkerverein-caddy:pilot hash-password \
  | sed 's/\$/$$/g' > /tmp/mailpit-hash
unset MAILPIT_PW
```

In `.env` muss der Hash mit `$$` geschrieben werden; im Caddy-Container kommt nach der Compose-Interpolation einfaches `$` an (`docker compose ... config` bzw. Container-Umgebung prüfen; die App erhält den Hash nicht). Die App-Secrets auf dem Server sind unabhängig von GitHub; die vorhandene `.env` ist vor jedem Deploy
zu sichern und darf niemals in Git gelangen. Image-Referenzen stehen nicht in `.env`: der Workflow übergibt sie digest-gepinnt (`APP_IMAGE`, `POSTGRES_IMAGE`,
`CADDY_IMAGE`) an den Deploy-Befehl.

#### Mailpit-Passwort später selbst ändern

Das Passwort wird nur in `/opt/imkerverein/.env` als bcrypt-Hash (`MAILPIT_PASSWORD_HASH`) geführt; der Deploy-Workflow überschreibt `.env` nicht. Auf dem Server als `deploy`:

```sh
cd /opt/imkerverein
set -eu
umask 077
read -r -s -p 'Neues Mailpit-Passwort: ' PW; echo
HASH="$(printf '%s\n' "$PW" | \
  docker compose --project-directory /opt/imkerverein \
    --env-file /opt/imkerverein/.env \
    -f compose.pilot.yaml exec -T caddy caddy hash-password)"
unset PW
ESCAPED="$(printf '%s' "$HASH" | sed 's/\$/$$/g')"
cp -p .env ".env.bak.$(date +%Y%m%d%H%M%S)"
awk -v h="$ESCAPED" '
  /^MAILPIT_PASSWORD_HASH=/ { print "MAILPIT_PASSWORD_HASH=" h; done=1; next }
  { print }
  END { if (!done) exit 1 }
' .env > .env.new
chmod 600 .env.new
mv .env.new .env
APP_IMAGE="$(docker inspect --format '{{.Config.Image}}' imkerverein-pilot-app-1)"
POSTGRES_IMAGE="$(docker inspect --format '{{.Config.Image}}' imkerverein-pilot-db-1)"
CADDY_IMAGE="$(docker inspect --format '{{.Config.Image}}' imkerverein-pilot-caddy-1)"
export APP_IMAGE POSTGRES_IMAGE CADDY_IMAGE
docker compose --project-directory /opt/imkerverein \
  --env-file /opt/imkerverein/.env \
  -f compose.pilot.yaml up -d --force-recreate --no-deps caddy
```

Die Image-Variablen müssen gesetzt sein, weil `.env` auf dem VPS keine Image-Referenzen enthält und Compose sonst lokale Build-Tags (`imkerverein-*:pilot`) mit
fehlendem Build-Kontext verwenden will. `--no-deps` verhindert, dass App/DB/Worker angefasst werden. Der Ablauf muss als `deploy` laufen; als `root` ausgeführt
entsteht sonst eine `root:root`-`.env`, die der nächste Deploy nicht lesen kann.

Prüfung: `https://iv-brohltal.bunnybase.de/mail/` muss ohne Zugangsdaten `401` liefern; Anmeldung mit Benutzer `imkerverein` und dem neuen Passwort. Bei
Problemen die `.env.bak.*`-Sicherung zurückkopieren und Caddy neu erzeugen. Die Root-Datei `/root/imkerverein-pilot-mailpit-password` enthält das ursprüngliche
Klartextpasswort und sollte nach Übernahme in einen Passwortmanager gelöscht (oder nach einer Änderung aktualisiert) werden; `.env`-Backups enthalten den alten
Hash und sind nach erfolgreicher Prüfung zu entfernen. `MAILPIT_USER` kann in `.env` ebenfalls geändert werden; die Mailpit-UI erhält dadurch keine eigene
Anmeldung (nur Caddy Basic Auth). Keine Passwörter in Git, Tickets, Logs oder Shell-Historien schreiben.

### 5.4 Caddy-Konfiguration

[`../deploy/pilot/Caddyfile`](../deploy/pilot/Caddyfile) enthält dieselbe Log-Redaktion wie die Produktions-Caddyfile und ergänzt:

- Site `{$DOMAIN}` mit automatischem HTTPS/ACME (Let's Encrypt); HTTP wird automatisch auf HTTPS umgeleitet.
- `/mail` → Weiterleitung auf `/mail/`; `/mail/*` → `reverse_proxy mailpit:8025` mit `basic_auth` aus `{env.MAILPIT_USER}` und `{env.MAILPIT_PASSWORD_HASH}`.
- Standardpfad → `reverse_proxy app:8000` (Service heißt im Repository `app`; die Bezeichnung `web` aus dem Handoff ist nicht der Compose-Service-Name).
- Mailpit erhält `MP_WEBROOT=/mail/` (damit UI/API unter dem Subpfad funktionieren) und `MP_ALLOWED_HOSTS=iv-brohltal.bunnybase.de`; Port 8025 wird nicht öffentlich veröffentlicht.

### 5.5 Ressourcenoptimierung für 2 GB RAM

- Gunicorn: **1 Sync-Worker** (1 vCPU; 2 Worker nur bei 2 vCPU und erhöhtem App-Limit; vgl. [`HOSTING_VPS_FEASIBILITY.md`](HOSTING_VPS_FEASIBILITY.md)).
- PostgreSQL: `shared_buffers=128MB`, `work_mem=4MB`, `max_connections=20`, `maintenance_work_mem=32MB`; `mem_limit` 320 MiB.
- App `mem_limit` 384 MiB, Worker/Caddy/Mailpit jeweils 128 MiB; Docker-Logrotation `max-size: 10m`, `max-file: 3`; 1 GiB Swap als Notreserve.
- Keine Dienste zusätzlich zu Caddy, App, Worker, PostgreSQL und Mailpit; keine Builds auf dem VPS (Images kommen aus GHCR).

### 5.6 Erster Start und manuelle Verifikation

Normalerweise übernimmt [`../.github/workflows/deploy-pilot.yml`](../.github/workflows/deploy-pilot.yml) den Start (siehe Abschnitt 5.7). Manuell auf dem Server (als `deploy`):

```sh
cd /opt/imkerverein
docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f compose.pilot.yaml config --quiet
docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f compose.pilot.yaml up -d --wait db
docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f compose.pilot.yaml run --rm --no-deps -T app python src/manage.py migrate --noinput
docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f compose.pilot.yaml up -d --remove-orphans --wait
```

Verifikation: `https://iv-brohltal.bunnybase.de/healthz/` und `/readyz/` antworten erfolgreich; `https://iv-brohltal.bunnybase.de/mail/` ohne Zugangsdaten
antwortet mit **401**; der `deploy`-Benutzer kann `docker compose ... ps` und Logs lesen. Der erste Recovery-Administrator wird **manuell und interaktiv** auf
dem Server angelegt (kein Passwort in Argumenten/Logs):

```sh
docker compose --project-directory /opt/imkerverein --env-file /opt/imkerverein/.env -f compose.pilot.yaml exec app python src/manage.py bootstrap_recovery_admin <kontaktadresse>
```

Danach im Browser anmelden und MFA einrichten; der Bootstrap ist einmalig.

Mitgliedsanträge sind im Pilot-Mailpit-Modus ausschließlich für synthetische `@example.invalid`-Adressen freigeschaltet; die Bestätigungsmail liegt
ausschließlich im geschützten Mailpit unter `/mail/`. Schritte und Berechtigungen stehen in [`PILOT_LOCAL.md`](PILOT_LOCAL.md#mitgliedsanträge-im-pilot-testen).

### 5.7 GitHub Actions: Build, GHCR und SSH-Deploy

[`../.github/workflows/deploy-pilot.yml`](../.github/workflows/deploy-pilot.yml) läuft bei `push` auf `main` und per `workflow_dispatch` (nur
`refs/heads/main`). Er ist eine ausdrückliche, eng begrenzte **Pilot-Ausnahme** zur bestehenden Regel „keine GHCR-Pushes bei normalen main-Commits“:

1. **Build/Scan:** ruft das bestehende `infrastructure.yml` mit `prepare_artifacts: false` auf und baut `app`, `postgres`, `caddy` nativ für AMD64/ARM64;
   SBOM/Trivy-Scans und Development-Gates laufen wie im CI-Standard (gültige CVE-Warnungen bleiben sichtbar; dies ist **keine** Release-Qualifikation).
2. **Publish:** veröffentlicht ausschließlich private GHCR-Images mit dem unveränderlichen Tag `sha-<commit>` (kein `latest`) als Multi-Arch-Manifest; der
   Deploy-Job verwendet die daraus ermittelten Digests (`ghcr.io/...@sha256:...`).
3. **Deploy:** verbindet sich per SSH als `deploy` mit `VPS_KNOWN_HOSTS`/`StrictHostKeyChecking=yes`, synchronisiert `compose.pilot.yaml` und
   `deploy/pilot/Caddyfile`, prüft `.env` (Existenz, kein Symlink, Rechte 600), meldet sich nur kurzlebig mit `GITHUB_TOKEN` an GHCR an, führt `compose pull`,
   stoppt vorhandene `worker`/`app`-Container für die Migration (kurze Schreibpause; PostgreSQL bleibt verfügbar), führt die Migration aus, startet den Stack
   mit `up -d --remove-orphans --wait` und prüft `/healthz/`, `/readyz/` sowie `/mail/` (401). Danach wird `docker logout ghcr.io` ausgeführt; Secrets werden
   nicht ausgegeben. Eine produktive Offsite-Sicherung vor der Migration ist im Pilot nicht implementiert (offener Punkt); Änderungen mit inkompatiblen
   Migrationen sind bis zur Backup-/Restore-Freigabe zu vermeiden.

Der Workflow hat keinen `latest`-Tag, keine PR-Ausführung, keine Root-SSH-Nutzung, keine Secrets in Logs und keine automatische Datenlöschung. Rollback ist
**nicht automatisch**: bei Bedarf den vorherigen Digest manuell mit denselben Compose-Befehlen einsetzen (nur schema-kompatibel) und die
Mail-/Reconcile-Hinweise beachten.

### 5.8 Serverwechsel

1. Neuen Server nach 5.1–5.5 vorbereiten (`deploy`-Benutzer, separater Deploy-Key, Docker/Compose, Firewall, Swap, `/opt/imkerverein`, `.env` sicher vom alten Server übertragen oder neu setzen).
2. DNS auf die neue IP umstellen; `VPS_HOST` und `VPS_KNOWN_HOSTS` (sowie ggf. `VPS_SSH_KEY`/`VPS_USER`) in GitHub Secrets aktualisieren.
3. Datenübernahme nur über ein freigegebenes, geprüftes Backup-/Restore-Verfahren (Portabilität von DB/Medien siehe [`PILOT_LOCAL.md`](PILOT_LOCAL.md) und
   [`../deploy/pilot/`](../deploy/pilot/)); der Pilot hat derzeit **keine** produktive Offsite-Backup-Automatik.
4. `deploy-pilot.yml` per `workflow_dispatch` auf `main` auslösen, Healthchecks und `/mail`-401 abwarten; alten Server erst nach erfolgreicher Verifikation abschalten.

**Offener Punkt Backup:** Der VPS-Pilot kann echte Daten enthalten; es gibt derzeit keine produktive Backup-/Offsite-Lösung (nur lokale/synthetische
Pilotbackups in `deploy/pilot/pilot.sh`). Vor der Eingabe echter Daten ist eine freigegebene Backup-/Restore-Lösung mit getrennten Schlüsseln und Retention zu
klären (#71/#73/#96).
