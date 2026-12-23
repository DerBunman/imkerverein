# Installation

Diese Anleitung beschreibt die lokale Installation (praktisch nutzbar mit synthetischen Daten) und die **vorbereitete** produktionsnahe Installation. Der Produktivbetrieb ist bis zu den Freigaben G1–G5b, insbesondere G4/G5a/G5b, gesperrt; siehe [`RELEASE_GATES.md`](RELEASE_GATES.md). Zusätzliche Planung und Kostenfreigaben stehen in [`OPERATIONS.md`](OPERATIONS.md). Es gibt derzeit keinen freigegebenen Produktions-Release-Stand und keine Git-Tags; technisch qualifizierte, private GHCR-Images vom 22.12.2026 sind mit Tag und Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22) dokumentiert, aber nicht produktionsfreigegeben.

> **Warnung Produktion:** Der aktuelle Stand ist ein technisches Gerüst mit Guards. Es gibt kein Produktions-`init`-, `deploy`-, `backup`-, `restore`- oder `rollback`-Skript. Vor jedem produktionsnahen Schritt sind G5a, #73 (Release-/Recovery-Runbook), #141 (CI-Qualifikation), #96 (Schlüssel-Custody/Wiederherstellung) und die übrigen Gates erforderlich. Keine echten Mitglieds-, Zahlungs- oder Produktionsdaten verwenden.

## 1. Systemvoraussetzungen

### Unterstützte Plattformen

- **Linux AMD64 und ARM64.** Die Anwendung ist für beide Architekturen vorgesehen; die produktive Zielumgebung des Imkervereins Brohltal ist ARM64 (siehe [`../README.md`](../README.md)).
- **Docker Engine mit Compose v2.** Eine belastbare Mindestversion ist im Repository nicht dokumentiert und wird hier nicht erfunden. Die CI-Workflows verwenden GitHub-gehostete `ubuntu-24.04`- bzw. `ubuntu-24.04-arm`-Runner mit vorinstalliertem Docker/Compose; ein konkreter Versionsnachweis für beliebige Hosts liegt nicht vor. „Getestet“ ist daher nur der Einsatz in diesen CI-/Entwicklungsumgebungen, nicht eine bestimmte Mindestversion.
- **Lokale Werkzeuge:** Git, Make, POSIX-Shell und übliche Linux-Werkzeuge (`od`, `awk`, `sha256sum`, `cmp`, `mktemp`, `flock`). Für `make status` werden zusätzlich `df` und – sofern installiert – `curl` genutzt.
- **Python 3 auf dem Host:** Für lokale Hilfs- und Prüfskripte wird Python 3 auf dem Host benötigt (`deploy/dev/dev.sh` ruft `python3 src/config/report_keyring.py` auf; `make check`/`make check-agent-rules` nutzen `python3` für Roadmap- und CI-Policy-Tests). Eine Anwendungsruntime oder `uv` auf dem Host ist nicht nötig (Python 3.13 läuft im Container). Siehe [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md).
- **Docker-Socket:** Lokal wird ausschließlich der Standard-Socket `unix:///var/run/docker.sock` verwendet; Remote-Docker-Kontexte werden von `dev.sh` abgelehnt.

### Ressourcen (Planungsannahmen, keine Messung)

| Ressource | Zielwert | Einordnung |
|---|---|---|
| CPU | 1 vCPU | Hosting-Ziel netcup VPS pico; keine belastbare Lastmessung auf der Zielumgebung. |
| RAM | 1 GiB Host, normale Nutzung ≤ 750 MiB gesamt | Planungsziel aus [`OPERATIONS.md`](OPERATIONS.md). Die Summe der `mem_limit`-Werte in `compose.production.yaml` beträgt 320 + 256 + 128 + 128 = **832 MiB** und liegt damit über dem 750-MiB-Ziel; es sind Startwerte, keine Messung. Zusätzlich sind 1–2 GiB Swap nur als Notreserve vorgesehen. |
| Datenträger | 30 GB SSD | Planungsaufteilung in [`OPERATIONS.md`](OPERATIONS.md#resource-acceptance-and-cost-worksheet-7273); Disk-Warnung 75 %, kritisch 85 % als Planwerte, nicht automatisiert. |
| Architektur | ARM64 Zielumgebung, AMD64 ebenfalls unterstützt | Cross-Architektur-Restore ist im CI-Workflow-Code vorgesehen, aber nicht praktisch nachgewiesen. |

### Ports und Dienste

| Umgebung | Veröffentlichte Ports | Hinweise |
|---|---|---|
| Produktion (vorgesehen) | Caddy: TCP 80, TCP 443, UDP 443 | App, Worker und PostgreSQL veröffentlichen **keinen** Port. PostgreSQL liegt im internen Netz `backend`. SSH ist Host-/Firewall-Sache („restricted SSH“ in [`OPERATIONS.md`](OPERATIONS.md)), nicht im Repository konfiguriert. |
| Lokale Entwicklung | App `127.0.0.1:${DEV_PORT:-8000}`, Mailpit `127.0.0.1:${MAILPIT_PORT:-8025}` | PostgreSQL ohne Host-Port; Test-Stack vollständig intern. |
| Test | keine Host-Ports | Eigene Compose-Datei `compose.test.yaml` mit tmpfs-PostgreSQL und internem Netz. |

**E-Mail:** Es sind **keine** SMTP-Variablen, kein SMTP-Port und kein produktiver Mailversand implementiert oder freigegeben. Lokal wird ausschließlich Mailpit (`mailpit:1025` intern, Weboberfläche `127.0.0.1:8025`) verwendet. In Produktion sind `CONTACT_FORM_ENABLED`, `MEMBER_APPLICATIONS_ENABLED`, `AUTH_RESET_EMAIL_ENABLED` deaktiviert; Live-SMTP ist gesperrt. Weitere Dienste (Redis, Celery, Monitoring-Stack, Zahlungs-Provider) sind nicht Teil des Stacks.

**Domain/DNS/TLS:** In Produktion terminiert Caddy HTTPS für `DOMAIN` (Caddyfile `deploy/caddy/Caddyfile`, automatische Zertifikatsverwaltung durch Caddy, ACME-Zustand in den Caddy-Volumes). DNS-Einträge, Firewall und Zertifikatsbezug sind Host-/Betriebsaufgaben und im Repository nicht praktisch validiert.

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
- Weitere lokale Befehle, Demo-Konten, `.env`-Schutz und Tests: [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md). Konfiguration: [`CONFIGURATION.md`](CONFIGURATION.md). Betrieb: [`ADMINISTRATION.md`](ADMINISTRATION.md).

Die lokale Umgebung verwendet ausschließlich synthetische Daten und `@example.invalid`-Adressen. Keine echten Zugangsdaten oder personenbezogenen Daten eintragen.

### Was praktisch validiert ist und was offen bleibt

| Umfang | Stand |
|---|---|
| Lokaler Compose-Stack (`make init/up/test`, Demo-Daten, Mailpit, Offline-Zahlungsmock) | Implementiert; praktische Installation, Backup/Restore und lokale Admin-Befehle wurden in einer isolierten synthetischen Testumgebung validiert (Ergebnisse siehe [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md#64-praktische-lokale-validierung-isoliert-synthetisch) und Abschlussbericht). Zusätzliche Nachweise in [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md) und [`ROADMAP.md`](ROADMAP.md). |
| Backend-/PostgreSQL-Tests, Migrationen, Django-Check, Ruff, Security-Scans | Lokal über `make check`/`check-all` und als CI-Jobs vorgesehen. |
| Produktions-Container-Guards (Volumes, Marker, PostgreSQL-System-Identifier) und Compose-Konfiguration | Als Skripte und CI-Assertions vorhanden; CI prüft Fehlerpfade mit temporären synthetischen Volumes. |
| Native AMD64-/ARM64-Builds, parallele CI-Jobs, Multi-Arch-OCI-Manifeste, Cross-Arch-Restore | Workflow-Code vorhanden (`.github/workflows/checks.yml`, `infrastructure.yml`, `release.yml`), in [`CI_SECURITY.md`](CI_SECURITY.md) beschrieben. Der Release-Lauf 51185397579 (22.12.2026) hat den vollständigen Multi-Arch-Lauf, die strenge Qualifikation (`release_ready=true`) und die private GHCR-Publikation technisch nachgewiesen; unabhängiger Review, G4/#141 und Produktionsfreigabe bleiben offen. |
| Produktive Installation auf Ziel-VPS, ACME/TLS, Host-Härtung, Offsite-Backup, Monitoring, Lasttest auf pico | **Offen / gesperrt** (G5a, #73, EPIC-11/12). Es existiert kein Produktivcluster und keine Freigabe. |

## 3. Produktionsnahe Installation (vorbereitet, derzeit gesperrt)

Die folgenden Schritte beschreiben den **vorhandenen** Stand und die erforderlichen manuellen Vorbereitungen. Sie sind **nicht im Repository automatisiert und nicht praktisch validiert**. Sie dürfen erst nach G5a und im Rahmen des #73-Runbooks mit freigegebenen Images ausgeführt werden. Technisch qualifizierte private GHCR-Images mit nachgewiesenem Digest existieren seit dem 22.12.2026 (siehe [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22)); sie sind ausdrücklich nicht produktionsfreigegeben.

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

Jedes Volume muss das Label `imkerverein.instance` mit der von `IMKERVEREIN_INSTANCE_ID` erwarteten Installationsidentität tragen. `preflight.sh` prüft die Labels. Beispielsweise (Platzhalter; nur im freigegebenen Wartungsfenster):

```sh
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-postgres
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-media-public
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-media-private
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-caddy-data
docker volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" imkerverein-prod-caddy-config
```

### Schritt 2: Marker und Berechtigungen (UID/GID 10001)

`state-guard.sh` verlangt in den beiden Medien-Volumes sowie in den Caddy-Volumes jeweils eine Datei `.imkerverein-instance` im Wurzelverzeichnis mit exakt der Instanz-ID. Medien und Caddy-Zustand müssen dem Benutzer/der Gruppe `10001:10001` gehören (App/Worker/Caddy laufen als `10001:10001`).

Diese manuellen Hilfsschritte sind **nicht** als Skript im Repository vorhanden; Befehle beispielhaft mit den freigegebenen Images (vor Nutzung prüfen):

```sh
# Medien öffentlich und privat (App-Image, das /app/media/... bereits als 10001 besitzt)
docker run --rm --user 0:0 -e IMKERVEREIN_INSTANCE_ID \
  -v imkerverein-prod-media-public:/target --entrypoint sh "$APP_IMAGE" \
  -c 'printf "%s\n" "$IMKERVEREIN_INSTANCE_ID" > /target/.imkerverein-instance && chown -R 10001:10001 /target'

docker run --rm --user 0:0 -e IMKERVEREIN_INSTANCE_ID \
  -v imkerverein-prod-media-private:/target --entrypoint sh "$APP_IMAGE" \
  -c 'printf "%s\n" "$IMKERVEREIN_INSTANCE_ID" > /target/.imkerverein-instance && chown -R 10001:10001 /target'

# Caddy-Daten und -Konfiguration
docker run --rm --user 0:0 -e IMKERVEREIN_INSTANCE_ID \
  -v imkerverein-prod-caddy-data:/target --entrypoint sh "$CADDY_IMAGE" \
  -c 'printf "%s\n" "$IMKERVEREIN_INSTANCE_ID" > /target/.imkerverein-instance && chown -R 10001:10001 /target'

docker run --rm --user 0:0 -e IMKERVEREIN_INSTANCE_ID \
  -v imkerverein-prod-caddy-config:/target --entrypoint sh "$CADDY_IMAGE" \
  -c 'printf "%s\n" "$IMKERVEREIN_INSTANCE_ID" > /target/.imkerverein-instance && chown -R 10001:10001 /target'
```

`$APP_IMAGE` und `$CADDY_IMAGE` müssen die freigegebenen, digest-gepinnten Referenzen sein. Die Marker werden nur bei ausdrücklicher Provisionierung oder freigegebener Wiederherstellung gesetzt; sie ersetzen keine Backups.

### Schritt 3: PostgreSQL-17-Cluster initialisieren und App-Rolle anlegen

`postgres-guard.sh` verweigert den Start, wenn `PGDATA/PG_VERSION` fehlt oder nicht exakt `17` ist oder wenn der `Database system identifier` nicht exakt zu `POSTGRES_SYSTEM_IDENTIFIER` passt. Der Guard initialisiert daher nie selbst. Ein Provisioning-Skript gibt es nicht; erforderlich sind manuelle Schritte mit den PostgreSQL-17-Werkzeugen des Images:

1. Cluster im Volume `imkerverein-prod-postgres` (PGDATA `/var/lib/postgresql/data`) mit Major 17 initialisieren (Beispiel mit `initdb`; Kollation/Encoding vorher betrieblich festlegen und dokumentieren, siehe [`../deploy/production/README.md`](../deploy/production/README.md)):

   ```sh
   docker run --rm --user 0:0 -v imkerverein-prod-postgres:/var/lib/postgresql/data \
     --entrypoint sh "$POSTGRES_IMAGE" -c \
     'chown -R postgres:postgres /var/lib/postgresql/data && gosu postgres initdb -D /var/lib/postgresql/data'
   ```

   Hinweis: Dies ist ein ungetestetes Beispiel; Kollation/Encoding und Berechtigungen vor einer freigegebenen Nutzung auf dem Zielhost prüfen.

2. System-Identifier auslesen und als `POSTGRES_SYSTEM_IDENTIFIER` in die Produktionskonfiguration übernehmen:

   ```sh
   docker run --rm -v imkerverein-prod-postgres:/var/lib/postgresql/data:ro \
     --entrypoint pg_controldata "$POSTGRES_IMAGE" /var/lib/postgresql/data
   ```

   Das Feld `Database system identifier` exakt übernehmen.

3. Datenbank `POSTGRES_DB` und eine **dedizierte Nicht-Superuser-Rolle** `POSTGRES_USER` mit Passwort anlegen und Rechte auf Datenbank/Schema vergeben. Dazu den Cluster kurz mit dem offiziellen PostgreSQL-Startpfad (ohne Compose-Guard) starten und `psql` als `postgres` ausführen; danach den temporären Container beenden und entfernen. Das folgende SQL ist ein unverbindliches Beispiel und kein getestetes Provisioning-Werkzeug:

   ```sql
   CREATE ROLE imkerverein_app LOGIN PASSWORD '<Passwort außerhalb Git>' NOSUPERUSER NOCREATEDB NOCREATEROLE;
   CREATE DATABASE imkerverein OWNER imkerverein_app;
   \connect imkerverein
   REVOKE ALL ON SCHEMA public FROM PUBLIC;
   GRANT ALL ON SCHEMA public TO imkerverein_app;
   ```

   Die Rolle darf nicht als Superuser oder Datenbank-Eigentümer-Ersatz für administrative Aufgaben dienen. Administrative/Recovery-Zugänge sind getrennt zu sichern.

### Schritt 4: Geschützte Produktionskonfiguration außerhalb Git

Eine Datei (z. B. `.env.production`) **außerhalb des Repositories und außerhalb von Git** aus [`../.env.production.example`](../.env.production.example) ableiten, Rechte `0600` setzen und nicht ausgeben oder kopieren. Erforderliche Werte:

- `DOMAIN`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS`
- `IMKERVEREIN_INSTANCE_ID`, `POSTGRES_SYSTEM_IDENTIFIER`
- `APP_IMAGE`, `POSTGRES_IMAGE`, `CADDY_IMAGE` (jeweils digest-gepinnt)
- optional `CLUB_NAME`, `CLUB_TAGLINE`, `CLUB_HOME_EYEBROW` (Defaults sind die Werte des Imkervereins Brohltal)

Die Vorlage enthält **keine** SMTP-, Zahlungs- oder Backup-Zugangsdaten. Die Schlüssel `DJANGO_SECRET_KEY` und `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` sind getrennte Secrets: Der HMAC-Schlüsselring schützt Mitgliedsbericht-Snapshots und ist streng formatgebunden (`id:64-kleinhex`, komma-separiert; erster Eintrag signiert, alle prüfen). Custody, verschlüsselte Sicherung und Wiederherstellung dieses Schlüsselrings sind laut [`OPERATIONS.md`](OPERATIONS.md) noch nicht festgelegt/qualifiziert; Produktion/Restore mit #96-Nachweisen bleibt bis Owner-Freigabe gesperrt. Details: [`CONFIGURATION.md`](CONFIGURATION.md).

Nicht in `compose.production.yaml` durchgereichte, aber in `settings.py` unterstützte Variablen: `DJANGO_NOTIFICATION_ORIGIN` (ohne Wert schlagen Mail-Link-Erzeugungen fehl), `DJANGO_SECRET_KEY_FALLBACKS`, `DJANGO_DB_CONN_MAX_AGE`. Vor einem freigegebenen Betrieb ist zu klären, ob und wie diese ergänzt werden; dies ist offen.

### Schritt 5: Images und Digests

Produktions-Compose startet ausschließlich explizit referenzierte, digest-gepinnte GHCR-Images (`ghcr.io/derbunman/imkerverein@sha256:...`, `...-postgres@...`, `...-caddy@...`). `preflight.sh` prüft dieses Format. Die erste technische GHCR-Publikation (Run 51185397579, `main` `fe510e2`) ist mit Tag `sha-fe510e2...` und drei Multi-Arch-Manifest-Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22) dokumentiert; die Pakete sind privat und nicht produktionsfreigegeben. Vor einem späteren Betrieb sind die Digests aus einem ausdrücklich freigegebenen Release zu übernehmen und zu dokumentieren; niemals `latest` oder lokal gebaute Dev-Images verwenden. Weitere Release-/Produktions-Gates (#73, #96, G4/G5a, unabhängiger Review) bleiben offen.

### Schritt 6: Read-only-Preflight und Compose-Prüfung

Die vier Variablen `APP_IMAGE`, `POSTGRES_IMAGE`, `CADDY_IMAGE` und `IMKERVEREIN_INSTANCE_ID` müssen im Prozess exportiert sein (Werte aus der geschützten Datei; nicht ausgeben). Beispiel mit Platzhaltern:

```sh
export APP_IMAGE='ghcr.io/derbunman/imkerverein@sha256:<64-hex>'
export POSTGRES_IMAGE='ghcr.io/derbunman/imkerverein-postgres@sha256:<64-hex>'
export CADDY_IMAGE='ghcr.io/derbunman/imkerverein-caddy@sha256:<64-hex>'
export IMKERVEREIN_INSTANCE_ID='<installations-id>'
sh deploy/production/preflight.sh
```

`preflight.sh` prüft nur die drei Image-Referenzen und die Labels der fünf Volumes; es prüft **nicht** DB-Identität, Marker, Plattenplatz, RAM, Backup oder Migrationsstand. Zusätzlich die Compose-Interpolation validieren:

```sh
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml config --quiet
```

`.env.production` ist die geschützte Datei außerhalb Git.

### Schritt 7: Datenbank starten und Migrationen

Vor schreibenden Schritten: Worker stoppen, Schreibpause sicherstellen, konsistentes Backup samt Verifikation erstellen (siehe [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md) und [`ADMINISTRATION.md`](ADMINISTRATION.md)). Ein Produktions-Upgrade-/Migrationswrapper mit Lock und Schreibpause existiert nicht und gehört zu #73. Vorbereitete manuelle Schritte (nicht validiert):

```sh
# Datenbank mit Guard starten (erwartet initialisierten Cluster + passende System-ID)
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml up -d --wait db

# Schema prüfen und anschließend geprüfte Migrationen ausführen
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml \
  run --rm --no-deps app python src/manage.py migrate --check
docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml \
  run --rm --no-deps app python src/manage.py migrate --noinput
```

Die App startet über `state-guard.sh`; `run`/`exec` umgehen den Entrypoint-Start nicht (der Guard prüft die Medienmarker). `migrate --check` ist Pflicht, weil `/readyz/` nur `SELECT 1` prüft und keinen Migrationsstand erkennt.

### Schritt 8: Admin-Konto und Erstkonfiguration

Es gibt **kein** produktives Provisioning-/Admin-Werkzeug:

- Die vorhandenen Management Commands `demo_invitation` und `demo_role_admin` sowie die Rollenverwaltung sind ausschließlich auf die isolierte lokale Entwicklung (`config.settings_dev`, `IMKERVEREIN_LOCAL_DEVELOPMENT=1`, DB `imkerverein_dev`, `@example.invalid`) beschränkt und verweigern den Produktivbetrieb.
- Die native Django-Admin-Route `/admin/` ist absichtlich nicht eingebunden (404). Ein Django-Superuser hätte keine fachlichen Rechte und keine Admin-Oberfläche.
- Die produktive Konto-/Mitgliedsbindung, Rollenaktivierung und ein abgesicherter Erst-Admin-/Recovery-Weg sind offen und abnahmepflichtig (#39, #77-prep, #73).
- Passwortänderungen für bestehende Konten sind über das Django-Standardkommando `changepassword` möglich (lokal belegt in [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md)); produktiv ist dieses Vorgehen nicht qualifiziert.
- Kontaktformular, Mitgliedsanträge, Passwort-Reset-Versand und Live-SMTP sind in `config.settings` deaktiviert.

Die Vereinsidentität kann über `CLUB_NAME`, `CLUB_TAGLINE`, `CLUB_HOME_EYEBROW` (Umgebungsvariablen) und die vorhandenen CMS-/Identitätsseiten konfiguriert werden; gespeicherte CMS-Identitätswerte bleiben davon getrennt. Details in [`CONFIGURATION.md`](CONFIGURATION.md).

### Schritt 9: HTTPS, Domain und Start

- `DOMAIN` setzen; DNS des Hosts darauf zeigen lassen; Firewall nur TCP 80/443 und UDP 443 (sowie eingeschränktes SSH) zulassen.
- `compose.production.yaml` startet Caddy mit dem read-only eingebundenen `deploy/caddy/Caddyfile`; Caddy verwaltet TLS und leitet an `app:8000` weiter.
- Nur Caddy veröffentlicht Ports; App, Worker und DB nicht. Die Guards verweigern Start bei fehlenden/falschen Markern bzw. Cluster-Identität.
- Praktische TLS-/ACME-/Domain-Validierung steht aus.

### Schritt 10: Backup einrichten

Ein produktives Backup-/Restore-/Verify-Skript ist **nicht vorhanden**. Vor jedem Pilot-/Produktivbetrieb müssen verschlüsselte Offsite-Backups von PostgreSQL und Medien, separate Zugangsdaten, Recovery-Schlüssel-Custody, Retention, Integritätsprüfung und getestete Wiederherstellung nach #73 festgelegt und praktisch geprüft werden. Volumes, Snapshots des Hosters oder ein lokaler Backup-Ordner ersetzen dies nicht. Konzept und Grenzen: [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md).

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

Weitere Prüfungen (Optionals im Arbeitsstand): finanzielle Read-only-Audits `audit_payment_ledger` und `audit_finance_integrity` (JSON, keine Reparatur), die aber nur bei entsprechend übernommenen synthetischen Daten sinnvoll sind. Sicherheitsgrundlagen: [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md), [`SECURITY_CONCEPT.md`](SECURITY_CONCEPT.md).

## 4. Bekannte Lücken und Abhängigkeiten der produktionsnahen Installation

- Keine produktionsfreigegebenen GHCR-Images und keine Git-Tags; die technische Release-Qualifikation und private GHCR-Publikation vom 22.12.2026 (Run 51185397579) sind nachgewiesen, ersetzen aber weder unabhängigen Review noch G4/#141/#73/#96 oder G5a.
- Kein Produktions-Init/Provisioning, kein Lock-/Schreibpausen-/Upgrade-/Rollback-Runbook (#73).
- Kein produktives Backup-/Restore-/Verify-/Reconciliation-Verfahren und keine Schlüssel-Custody (#96/#73).
- Kein Erst-Admin-/Recovery-Provisioning und keine produktive Rollen-/Kontobindung.
- Keine Host-Härtung, Firewall, systemd-/Docker-Autostart-, Logrotations-, Monitoring-/Alerting- oder Swap-Konfiguration im Repository.
- Keine praktische Last-/Restore-/Browser-Qualifikation auf der Zielumgebung (G4/EPIC-11).

Bei Abweichungen zwischen diesem Dokument und bestehenden Grundlagen gilt der tatsächliche Code-/Skriptstand; Widersprüche werden in [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) und [`index.md`](index.md) benannt.
