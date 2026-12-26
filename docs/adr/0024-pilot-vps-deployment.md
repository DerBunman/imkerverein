# ADR-0024: Technisches Pilot-Deployment auf eigenem VPS

Status: als technischer Pilot vorbereitet (Owner-Freigabe 2026-12-23, #76); Server vorbereitet, erster erfolgreicher Workflow-/ACME-/VPS-Lauf nach Merge/Deploy nachzuweisen; keine Produktionsfreigabe.

## Kontext

Der Verein betreibt den bisherigen Pilotmodus (`compose.pilot.yaml`, ADR-0023) lokal auf `localhost`. Der Owner hat am 23.12.2026 den neu angemieteten VPS `iv-brohltal.bunnybase.de` (1 vCPU / 2 GB RAM, Debian 13, AMD64) für einen technischen Pilotbetrieb mit HTTPS und Mailpit freigegeben. Die Secrets `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` und `VPS_KNOWN_HOSTS` sind als GitHub Secrets angelegt; die Server-Secrets liegen vorprovisioniert in `/opt/imkerverein/.env`. Ein unabhängiger Review nach R28 und die formalen Gates G1–G5a/G5b bleiben offen.

Die bestehende Regel erlaubt GHCR-Pushes nur über den separaten Release-Workflow (Tag `sha-<commit>`, kein `latest`, keine normalen main-Pushes). Der Pilot benötigt dennoch einen automatischen Build-/Deploy-Pfad für `main`, ohne Produktionsfreigabe oder Live-Dienste zu aktivieren.

## Entscheidung

- `compose.pilot.yaml` bleibt die gemeinsame Datei für die lokale Pilotinstanz und den VPS. Über Variablen werden Images (`APP_IMAGE`, `POSTGRES_IMAGE`, `CADDY_IMAGE`), Caddy-Bindung (`CADDY_BIND_IP`), Caddyfile (`CADDYFILE`), Mailpit-Webroot/Hosts und Mailpit-Basic-Auth gesteuert; der Service heißt weiterhin `app`. Lokale Defaults (Build, `127.0.0.1`, `.env.pilot`, `deploy/caddy/Caddyfile`) bleiben unverändert.
- `deploy/pilot/Caddyfile` terminiert HTTPS automatisch (ACME), leitet `/mail` auf `/mail/` weiter und schützt `/mail/*` per Caddy `basic_auth` (Benutzer `imkerverein`, Hash aus `{env.MAILPIT_PASSWORD_HASH}`) vor `reverse_proxy mailpit:8025`; Mailpit erhält `MP_WEBROOT=/mail/` und `MP_ALLOWED_HOSTS=iv-brohltal.bunnybase.de` und veröffentlicht keinen öffentlichen Port.
- `.github/workflows/deploy-pilot.yml` ist eine dokumentierte Owner-Ausnahme: `push` auf `main` und `workflow_dispatch` (nur `main`) bauen/scannen über das bestehende `infrastructure.yml` (Development-Scanmodus, keine Release-Qualifikation), veröffentlichen `app`/`postgres`/`caddy` multi-arch als private GHCR-Images mit Tag `sha-<commit>` (**kein `latest`**) und deployen die ermittelten Digests per SSH als `deploy` gegen `VPS_KNOWN_HOSTS` (`StrictHostKeyChecking=yes`). Der Deploy-Job nutzt ein kurzlebiges `GITHUB_TOKEN` (`packages: read`) und loggt sich danach aus; er synchronisiert nur `compose.pilot.yaml` und `deploy/pilot/Caddyfile`, lässt `.env` unverändert und prüft Existenz/Rechte (600), Migrationen, `/healthz/`, `/readyz/` und `/mail/` (401).
- Der Server wird einmalig über root-SSH eingerichtet (Docker/Compose, `ufw` nur 22/80/443, 1 GB Swap, `deploy`-Benutzer mit eigenem Schlüssel, `/opt/imkerverein`). Die Nutzer-Root-Key wird nicht für das Deployment verwendet. Die reproduzierbare Anleitung steht in [`INSTALLATION.md`](../INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23).
- Gunicorn bleibt bei 1 Sync-Worker; PostgreSQL `shared_buffers=128MB`, `work_mem=4MB`, `max_connections=20`; Limits: App 384 MiB, DB 320 MiB, Worker/Caddy/Mailpit 128 MiB; Docker-Logrotation 10m × 3.
- Der Pilot bleibt Mailpit-only: kein externer SMTP, keine echten Zahlungen, keine echten Mitgliederimporte, keine automatische Backup-/Offsite-Lösung. Der Mitgliedsantrag ist im Pilot-Mailpit-Modus ausschließlich für synthetische `@example.invalid`-Adressen freigeschaltet; Bestätigungen bleiben im Mailpit unter `/mail/`, produktiv bleibt der Antrag deaktiviert. Die bestehenden Strict-Release-Gates, `latest`-Verbot, PR-Schutz und Renovate-Automerge-Verbot bleiben für andere Pfade unverändert.

## Konsequenzen und offene Punkte

- Automatische Deployments auf `main` sind für den Pilot möglich; Rollback bleibt manuell (vorheriger digest-gepinnte Image-Satz), Datenbackup und Restore sind nicht automatisiert.
- Der Workflow und die Publish-Ausnahme benötigen laut [`CI_SECURITY.md`](../CI_SECURITY.md) einen unabhängigen Security-Review; dieser ist offen, ebenso R28, G1–G5a/G5b, #141, #182, #96 und die Datenschutz-/Betriebsfreigaben.
- Vor echten Vereinsdaten muss eine freigegebene Backup-/Offsite-/Restore-Lösung mit getrennten Schlüsseln und Retention eingerichtet werden (#71/#73/#96); der Pilot ist kein Produktionsbetrieb.
- Serverwechsel erfolgt über die dokumentierte Prozedur in [`INSTALLATION.md`](../INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23) und GitHub-Secrets; server-spezifische Werte liegen außerhalb des Repositories.
