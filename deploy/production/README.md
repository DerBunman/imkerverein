# Production Compose scaffold (not approved for live deployment)

Use only after release gates and approved deployment/recovery runbook (#73). Production Compose is separate from local Compose; it builds nothing and requires three approved GHCR images with digests (APP_IMAGE, POSTGRES_IMAGE, CADDY_IMAGE). All must be reviewed and supplied explicitly. Technically qualified private multi-arch images were first published on 2026-12-22 (Release run 51185397579, `main` `fe510e2`; tag and digests in [`docs/CI_SECURITY.md`](../../docs/CI_SECURITY.md#first-successful-technical-publication-2026-12-22)), but they are not production-approved. Use a protected environment file outside version control based on .env.production.example. Do not run these services with real data before approval. Vollständige Administrator-, Installations-, Backup-/Restore-, Troubleshooting- und Übergabeanleitungen stehen unter [`docs/index.md`](../../docs/index.md); die primäre Ausrichtung auf den Imkerverein Brohltal und die AGPL-3.0-or-later-Lizenzabgrenzung sind in [`AGENTS.md`](../../AGENTS.md), [`README.md`](../../README.md) und [`ASSET-LICENSES.md`](../../ASSET-LICENSES.md) dokumentiert. Die vorgesehene Produktionsumgebung ist ARM64; CI und Images unterstützen AMD64 und ARM64 nativ.

## #73-Werkzeuge und Runbook (synthetisch validiert, Produktion weiterhin gesperrt)

Die Skripte unter `deploy/production/` setzen die Vorbereitungen aus #73 um. Sie ersetzen **keine** Freigabe nach G5a/G4/#141/#96/#73 und wurden nur in einer isolierten synthetischen Docker-Umgebung mit lokalen Test-Images, temporären Volumes und synthetischen Daten praktisch geprüft. Kein Lauf gegen einen echten Server, echte Mitgliedsdaten oder einen externen Backup-Dienst.

Voraussetzungen auf dem Host: POSIX-Shell, Docker Engine/Compose v2 mit lokalem Unix-Socket, Python 3 (Standardbibliothek), `openssl`, `flock`, `tar`, `gzip`, `sha256sum`, `od`, `awk`, `stat`. Geschützte Datei `.env.production` außerhalb Git mit Modus `0600`; separate Backup-Passphrase-Datei außerhalb von Repo und Backup-Ziel mit Modus `0600`/`0400` (z. B. `openssl rand -hex 32 > /pfad/backup-passphrase`). `BACKUP_DEST` ist ein bereits eingehängtes/ausgelagertes Offsite-Verzeichnis; Verschlüsselung erfolgt mit AES-256-CBC, PBKDF2-HMAC-SHA256 und HMAC-SHA256 (Manifest + Passphrase getrennt aufbewahren).

```sh
export PRODUCTION_ENV_FILE=/pfad/.env.production
export BACKUP_DEST=/pfad/offsite/backups
export BACKUP_PASSPHRASE_FILE=/pfad/backup-passphrase
export PRODUCTION_STATE_DIR=/var/lib/imkerverein-prod

# Einmalige, explizite Erstprovisionierung (nie destruktiv, nie überschreibend)
CONFIRM=provision-<IMKERVEREIN_INSTANCE_ID> sh deploy/production/provision.sh
# Ausgegebene System-ID als POSTGRES_SYSTEM_IDENTIFIER in .env.production eintragen.

sh deploy/production/ops.sh preflight
sh deploy/production/ops.sh deploy
sh deploy/production/ops.sh status
sh deploy/production/ops.sh smoke
sh deploy/production/ops.sh backup
sh deploy/production/ops.sh backup-verify [BACKUP_DIR]
CONFIRM=restore-<IMKERVEREIN_INSTANCE_ID> sh deploy/production/ops.sh restore <BACKUP_DIR>
CONFIRM=rollback-<IMKERVEREIN_INSTANCE_ID> sh deploy/production/ops.sh rollback
sh deploy/production/ops.sh bootstrap-admin <EMAIL>
```

- `provision.sh` legt ausschließlich fehlende externe Volumes mit `imkerverein.instance`-Label an, setzt State-Marker/UID 10001 und initialisiert bei leerem Volume einen PostgreSQL-17-Cluster inklusive dedizierter Nicht-Superuser-App-Rolle/Datenbank; bestehende Volumes, Marker, Cluster oder fremde Identitäten führen zur Verweigerung. Keine Lösch-/Reset-/Prune-Befehle.
- `ops.sh` nutzt einen exklusiven `flock`-Lock in `PRODUCTION_STATE_DIR`, stoppt `worker` und `app` als Write-Pause, erstellt vor Migrationen ein verschlüsseltes Offsite-Backup und verifiziert HMAC/Plaintext-Hash. Fehler beim Backup, bei der Migration oder beim Smoke-Test lassen die Writer gestoppt. Release-Records mit Image-Digests und DB-Migrationsstand werden atomar in `PRODUCTION_STATE_DIR` gespeichert.
- `restore` verifiziert Backup/Instanz, stoppt App/Worker/Caddy, stellt DB/Medien/Caddy-Zustand wieder her, prüft Schema/Medien, aktiviert die Mail-Restore-Sperre (`blocked`) und startet **nur** App/Caddy; der Worker bleibt bis zur externen Reconciliation gestoppt.
- `rollback` erlaubt ausschließlich schema-kompatible Image-Rückkehr: angewendete DB-Migrationen müssen dem vorherigen Release entsprechen und `migrate --check` mit dem alten Image gelingen; andernfalls Abbruch ohne Rückmigration/destruktiven Restore.
- `bootstrap-admin` ist interaktiv über `bootstrap_recovery_admin` möglich, sobald `IMKERVEREIN_OPERATIONS_ENABLED=1` ausdrücklich in der geschützten Produktionsumgebung gesetzt ist; `compose.production.yaml` reicht den Schalter nur aus der Umgebung durch (Default aus/fail-closed).
- Nicht abgedeckt/weiterhin offen: tatsächliche VPS-/DNS-/ACME-/Firewall-Einrichtung, externe Offsite-Transport-Credentials und Kostenfreigabe, Schlüssel-Custody #96, SMTP/Recht/AVV, Produktionslast/Recovery auf Zielhost, und alle G4/G5a/G5b-Freigaben.

### Synthetischer Nachweis (23.12.2026)

In einer isolierten lokalen Testumgebung mit lokalen Produktions-Images, eigenen Test-Volumes, eigenem Compose-Projekt und synthetischen Daten wurden erfolgreich geprüft: Provisionierung (neue Volumes/Marker/PG-17-Cluster/App-Rolle, idempotenter Zweitlauf, falsche Bestätigung abgewiesen), Preflight, erster Deploy (Backup vor Migration, 166 Migrationen, Start/Health/Smoke), Backup mit OpenSSL-Verschlüsselung und HMAC-Verifikation, Standalone-Backup mit Writer-Stopp/Neustart, Restore (Daten/Medien zurückgesetzt, Worker gestoppt, Mail-Fence `blocked`), schema-inkompatibler Rollback abgewiesen und schema-kompatibler Rollback erfolgreich. Keine echten Daten, kein externer Server, keine Produktionsfreigabe.

The app runs as UID/GID 10001, Gunicorn with one worker. Caddy runs as UID/GID 10001; only Caddy publishes ports 80/443. PostgreSQL 17 has no published port and is on an internal network. The official PostgreSQL entrypoint starts as root and drops to its postgres user. Caddy/DB/app memory caps are initial limits, not measured capacity. No media or admin URLs are exposed yet; those are implemented in later epics.

Five pre-existing, explicitly provisioned external volumes: imkerverein-prod-postgres, imkerverein-prod-media-public, imkerverein-prod-media-private, imkerverein-prod-caddy-data, imkerverein-prod-caddy-config. They must be labeled imkerverein.instance with the agreed installation identity. Media and Caddy state require a matching .imkerverein-instance marker and UID/GID 10001 ownership. The PostgreSQL cluster must already be initialized with major 17, its system identifier recorded and verified; provision a dedicated non-superuser application role. The production database entrypoint refuses a missing or incompatible PG_VERSION and unexpected system identifier BEFORE the standard entrypoint can initialize anything. App and Caddy refuse missing/wrong state markers. Missing external volumes are errors. Never auto-create them during routine updates.

Run the read-only preflight with the approved APP_IMAGE, POSTGRES_IMAGE, CADDY_IMAGE and IMKERVEREIN_INSTANCE_ID exported before any future approved release. It verifies all three digest references and matching volume labels. The actual release command with write pause, encrypted offsite backup verification, exclusive lock, migration, smoke test and recovery belongs to #73. No production init/reset helper is provided here. Initial provisioning and restore are separate approved operations. Data volume guards are not backups and do not replace restore drills. Readiness reports DB connectivity, not migration compatibility; release procedure must run migrate --check.

CI uses only synthetic temporary local volumes to validate startup, persistence, guards, cross-architecture restore and native AMD64/ARM64 image builds/scans. Production config is parsed, not deployed to a real host; no production backup/restore/provisioning script is approved or practically validated yet.

PostgreSQL stays on major 17, with a Trixie base. An OS/libc change can affect database collation and requires a reviewed migration/reindex and backup plan for any existing data before an actual production transition. No production cluster exists yet; never initialize or reset an existing volume to solve a collation warning.

Authentication scaffold: only neutral account routes; no business or admin privileges. Production reset mail disabled until approved SMTP/outbox integration and canonical HTTPS origin validation. Gunicorn access log format excludes paths, query strings, and headers to avoid logging reset tokens. Review proxy/error logging and abuse limits before live deployment.

Der Compose-Dienst worker verwendet ebenfalls APP_IMAGE, ohne zusätzliches Image oder veröffentlichte Ports. Er prüft dieselben Instanzmarker über schreibgeschützte Medienmounts, läuft als UID 10001, initial 128 MiB Limit, und bleibt ohne freigegebenen SMTP-Transport inaktiv. Keine Host-Timer-Installation. #73 muss Worker vor Schreibpause/Backup/Migration stoppen und nach Restore die Versandzustände abgleichen, bevor Worker wieder freigegeben wird. Ressourcenprofil mit Worker erneut messen.
