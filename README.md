# Imkerverein Brohltal 2.0

Digitale Vereinsplattform: öffentliche Website, Mitgliederportal und Vereinsverwaltung mit Sammelbestellungen, nachvollziehbaren Zahlungen, konfigurierbaren Vereinsrollen und Geräteverleih.

Status: **Technische Entwicklung**. Die öffentliche Website, das Mitgliederportal und die wesentlichen Vereinsmodule (Mitglieder, Anträge, Rollen/Rechte, Geräte, Sammelbestellungen, Termine, Beiträge/Finanzen, Rundschreiben, Dokumente, Jahresablauf sowie Suche/Benachrichtigungen) sind lokal mit synthetischen Daten umgesetzt. Kein produktiver Betrieb, keine echten Mitgliederdaten oder Zahlungen. Das Repository ist öffentlich; der eigene Code steht unter **AGPL-3.0-or-later** (siehe [Lizenz](#lizenz)).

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
- [Benutzeranleitung und Demo-Instanz](docs/anleitung/README-AGENTEN.md)
- [Agentenregeln](AGENTS.md) · [Performance](docs/PERFORMANCE_GUIDELINES.md) · [Codequalität](docs/CODE_QUALITY.md) · [Lokale Entwicklung](docs/LOCAL_DEVELOPMENT.md)
- [Fachregeln](docs/BUSINESS_RULES.md) · [Berechtigungen](docs/PERMISSION_MODEL.md) · [UI](docs/UI_GUIDELINES.md)
- [Modulverträge](docs/MODULE_CONTRACTS.md) · [Freigaben](docs/RELEASE_GATES.md) · [Anforderungsnachweis](docs/REQUIREMENTS_TRACEABILITY.md)

## Entwicklung
Arbeitspakete werden in GitHub Issues geführt. Jeweils einen Feature-Branch verwenden (genehmigte Integrationspakete ausgenommen). Erst die passenden lokalen Checks am exakten Kandidaten bestehen lassen; danach den vom Owner angeforderten PR erstellen. Dieser startet die normale CI. Keine zusätzliche manuelle CI vor dem PR, sofern der Owner sie nicht ausdrücklich anfordert. Ein Main-Push darf PR-CI nur bei exaktem, fail-closed Gleichheitsnachweis wiederverwenden; siehe ADR-0019. Die Grundlagen (EPIC-01/02) sind im lokalen Entwicklungsumfang abgeschlossen; aktuelle Reihenfolge und Teilmeilensteine siehe Roadmap. Keine produktiven Deployments vor menschlicher Freigabe; spätere automatische, kompatible Update-Releases nur nach separater Abnahme der Automatisierung. Live-Zahlungen bleiben separat freigabepflichtig. Lokale Entwicklung mit Docker Compose, Makefile, synthetischen Konten, Mailpit und Offline-Payment-Mock: `make init`, `make up`, `make test`. Produktionsziel netcup VPS pico (1 vCPU/1 GiB RAM), Server und Domain zusammen maximal 35 EUR/Jahr als Planungsbudget; zusätzliche Kosten separat genehmigen. Keine Serverbestellung vor expliziter Pilot-/Hostingfreigabe G5a.

Bestehende Website: https://sites.google.com/site/kreisimkerverbandahrweiler/imkerverein-brohltal

Fachsprache Deutsch; Code, technische Bezeichner und Commit-Messages Englisch.

## Lokaler Quickstart

Git, Docker Engine/Compose v2 und Make (Linux, lokaler Docker-Socket) genügen.

```bash
make init
make up
make test
```

Django: http://127.0.0.1:8000/healthz/ und /readyz/. Mailpit: http://127.0.0.1:8025/. Hot Reload, private DB, separate flüchtige PostgreSQL-Testinstanz, lokale Demo-Konten. Login: http://127.0.0.1:8000/konto/anmelden/. Testpasswort interaktiv setzen (siehe lokale Entwicklung). Keine echten Mitgliedsdaten oder Live-Zahlungen; privilegierte lokale Verwaltungsfunktionen bleiben synthetisch und geschützt. `make help` listet die Befehle; Details und Schutzmechanismen: [Lokale Entwicklung](docs/LOCAL_DEVELOPMENT.md). Produktionsentwurf separat: [deploy/production/README.md](deploy/production/README.md).

## CI und Security
Siehe [docs/CI_SECURITY.md](docs/CI_SECURITY.md). GitHub Actions prüft Pull Requests und main mit einer schlanken Entwicklungs-CI; Infrastrukturänderungen lösen die vollständigen Builds/Scans aus. Nur der separate Release-Workflow (manuell auf main oder Versionstag aus main) veröffentlicht vollständig geprüfte Images in GHCR. Manuelle CI-Ausführung prüft vollständig ohne Veröffentlichung. #141 qualifiziert die verschärfte CI vor G4. Automatische Produktivupdates sind ein späteres Ziel für vorab freigegebene Updateklassen; aktuell deaktiviert. Die ersten produktionsnahen Ressourcentests laufen mit synthetischen Daten; reale Lastmessung bleibt vor Go-live erforderlich.

## Lizenz

Copyright (C) 2026 Lorenz Werner.

Der eigene Quellcode dieses Projekts steht unter der [GNU Affero General Public License, Version 3 oder später](LICENSE) (**AGPL-3.0-or-later**). Der Quellcode ist öffentlich verfügbar unter https://github.com/DerBunman/imkerverein; die Weboberfläche verlinkt für Nutzer auf Quellcode und Lizenz.

Fremdabhängigkeiten und gekennzeichnete Inhalte (z. B. Logo oder Biene-Foto) unterliegen ihren jeweiligen Lizenzen und Rechten; siehe `frontend/package-lock.json`, die Editor-Lizenzseite und die jeweiligen Quellen.
