# Imkerverein Brohltal 2.0

Digitale Vereinsplattform: öffentliche Website, Mitgliederportal und Vereinsverwaltung mit Sammelbestellungen, nachvollziehbaren Zahlungen, konfigurierbaren Vereinsrollen und Geräteverleih.

Status: **Planungsphase**. Kein produktiver Betrieb, keine echten Mitgliederdaten oder Zahlungen. Das Repository bleibt privat; eine spätere Open-Source-Lizenz bedarf einer Entscheidung.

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
Arbeitspakete werden in GitHub Issues geführt. Jeweils einen Feature-Branch und Pull Request erstellen. Die erste Implementierung erfolgt in EPIC-01 nach Prüfung der grundlegenden Entscheidungen. Keine produktiven Deployments oder Live-Zahlungen ohne menschliche Freigabe. Ziel: vollständige lokale Entwicklung mit Docker Compose, Makefile, synthetischen Daten, Mailpit und simulierten Zahlungen. Geplant (noch nicht implementiert): `make init`, `make up`, `make test`. Produktionsziel netcup VPS pico (1 vCPU/1 GiB RAM), Server und Domain zusammen maximal 35 EUR/Jahr als Planungsbudget; zusätzliche Kosten separat genehmigen. Keine Serverbestellung vor Produktivfreigabe.

Bestehende Website: https://sites.google.com/site/kreisimkerverbandahrweiler/imkerverein-brohltal

Fachsprache Deutsch; Code, technische Bezeichner und Commit-Messages Englisch.

## Lokaler Quickstart (EPIC-01 in Arbeit)
Python 3.13 und uv erforderlich. PostgreSQL-Anbindung wird in #21 vervollständigt; kein Produktionsbetrieb. Vor dem ersten Start das eingecheckte Lockfile prüfen (`uv lock --check`), anschließend `uv sync --locked`.

```bash
export DJANGO_DEBUG=1
export DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uv run --locked python src/manage.py check
uv run --locked pytest
uv run --locked python src/manage.py runserver 127.0.0.1:8000
```

Liveness: http://127.0.0.1:8000/healthz/ (keine DB-Bereitschaftsaussage). Eine lokale PostgreSQL-Instanz mit synthetischen Daten und das Anwenden der ersten Migration sind vor vollständiger Nutzung erforderlich. Keine realen Konten oder Admin-URLs in diesem Schritt. Docker Compose und Make folgen in #22/#24.
