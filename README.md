# Imkerverein Brohltal 2.0

Digitale Vereinsplattform: öffentliche Website, Mitgliederportal und Vereinsverwaltung mit Sammelbestellungen, nachvollziehbaren Zahlungen, konfigurierbaren Vereinsrollen und Geräteverleih.

Status: **Technische Entwicklung (EPIC-01)**. Kein produktiver Betrieb, keine echten Mitgliederdaten oder Zahlungen. Das Repository bleibt privat; eine spätere Open-Source-Lizenz bedarf einer Entscheidung.

## Projektgrundlagen
- [Lastenheft](docs/LASTENHEFT.md)
- [Pflichtenheft](docs/PFLICHTENHEFT.md)
- [Roadmap](docs/ROADMAP.md)
- [Architektur](docs/ARCHITECTURE.md)
- [Datenmodell](docs/DATA_MODEL.md)
- [Zahlungsprozess](docs/PAYMENT_FLOW.md)
- [Jahresbeiträge und Verbandsabgaben](docs/MEMBERSHIP_FEES.md)
- [Sicherheit](docs/SECURITY_CONCEPT.md)
- [Datenschutz](docs/PRIVACY_CONCEPT.md)
- [Betrieb](docs/OPERATIONS.md)
- [Tests](docs/TEST_CONCEPT.md)
- [Agentenregeln](AGENTS.md)

## Entwicklung
Arbeitspakete werden in GitHub Issues geführt. Jeweils einen Feature-Branch und Pull Request erstellen. Die erste Implementierung erfolgt in EPIC-01 nach Prüfung der grundlegenden Entscheidungen. Keine produktiven Deployments vor menschlicher Freigabe; spätere automatische, kompatible Update-Releases nur nach separater Abnahme der Automatisierung. Live-Zahlungen bleiben separat freigabepflichtig. Ziel: vollständige lokale Entwicklung mit Docker Compose, Makefile, synthetischen Daten, Mailpit und simulierten Zahlungen. Geplant (noch nicht implementiert): `make init`, `make up`, `make test`. Produktionsziel netcup VPS pico (1 vCPU/1 GiB RAM), Server und Domain zusammen maximal 35 EUR/Jahr als Planungsbudget; zusätzliche Kosten separat genehmigen. Keine Serverbestellung vor Produktivfreigabe.

Bestehende Website: https://sites.google.com/site/kreisimkerverbandahrweiler/imkerverein-brohltal

Fachsprache Deutsch; Code, technische Bezeichner und Commit-Messages Englisch.

## Lokaler Quickstart (EPIC-01 in Arbeit)
Python 3.13 und uv erforderlich. PostgreSQL 17 auf Debian Trixie ist die technische Baseline für Entwicklung und CI; kein Produktionsbetrieb. Vor dem ersten Start das eingecheckte Lockfile prüfen (`uv lock --check`), anschließend `uv sync --locked`.

```bash
export DJANGO_DEBUG=1
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run --locked python src/manage.py check
uv run --locked python src/manage.py runserver 127.0.0.1:8000
```

Liveness: http://127.0.0.1:8000/healthz/ (keine DB-Bereitschaftsaussage). Eine lokale PostgreSQL-Instanz mit synthetischen Daten und das Anwenden der ersten Migration sind vor vollständiger Nutzung erforderlich. Keine realen Konten oder Admin-URLs in diesem Schritt. Docker Compose und Make folgen in #22/#24.

### PostgreSQL und Tests
Lokale PostgreSQL-Instanz mit separater Entwicklungsdatenbank und Benutzer vorbereiten (Compose siehe unten). Zugangsdaten ausschließlich als Umgebungsvariablen setzen: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`. Keine produktiven Daten verwenden.

```bash
uv run --locked python src/manage.py migrate --noinput
uv run --locked python src/manage.py migrate --check
uv run --locked python src/manage.py makemigrations --check --dry-run
```

Für Tests einen separaten lokalen PostgreSQL-Benutzer mit CREATEDB und eine eigene Test-Basisdatenbank (Name endet auf `_test` oder `_ci`) einrichten. `TEST_POSTGRES_DB`, `TEST_POSTGRES_USER`, `TEST_POSTGRES_PASSWORD`, `TEST_POSTGRES_HOST`, `TEST_POSTGRES_PORT` und optional `TEST_POSTGRES_DATABASE_NAME` (beginnt mit `test_`, nicht gleich Basisdatenbank) setzen. Testsettings lesen keine normalen POSTGRES-Zugangsdaten. `uv run --locked pytest` erstellt und entfernt die separate Testdatenbank. GitHub Actions stellt hierfür einen kurzlebigen PostgreSQL-Service bereit. Keine SQLite-Ausweichlösung. Tests gegen ein echtes Vorgängerrelease ergänzen, sobald es existiert; aktuell wird Wiederholung des Migrationsziels mit befüllter Test-DB geprüft.

### Lokaler Docker-Start
Docker Engine und Compose v2 genügen. Nur synthetische Daten. `cp .env.example .env`, anschließend unabhängige lokale Werte für `DJANGO_SECRET_KEY` und `POSTGRES_PASSWORD` in .env setzen (z. B. jeweils mit `openssl rand -hex 32` erzeugen). Keine echten Zugangsdaten.

```bash
docker compose build app db
docker compose up -d --wait db
docker compose run --rm app python src/manage.py migrate --noinput
docker compose up -d --wait app
curl -fsS http://localhost:8000/healthz/
curl -fsS http://localhost:8000/readyz/
docker compose down
```

Django mit Source-Mount und Hot Reload auf localhost, Datenbank ohne veröffentlichten Port, getrennte lokale DB-/Medienvolumes. Normales `down` erhält die Daten. Mailpit, Test-Compose und Make-Kommandos folgen in #24. Produktionsentwurf und Schutzmechanismen: [deploy/production/README.md](deploy/production/README.md); keine Produktivfreigabe.

## CI und Security
Siehe [docs/CI_SECURITY.md](docs/CI_SECURITY.md). GitHub Actions prüft Pull Requests und baut/scant Images vor der Veröffentlichung in GHCR. Automatische Produktivupdates sind ein späteres Ziel für vorab freigegebene Updateklassen; aktuell deaktiviert. Die ersten produktionsnahen Ressourcentests laufen mit synthetischen Daten; reale Lastmessung bleibt vor Go-live erforderlich.
