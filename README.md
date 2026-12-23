# Imkerverein Brohltal 2.0 – Digitales Vereinsportal

Dieses Projekt ist ein digitales Vereinsportal, das speziell für die organisatorischen und fachlichen Anforderungen des **Imkervereins Brohltal** entwickelt wird. Es verbindet eine öffentliche Vereinswebsite mit einem geschützten Mitgliederportal und Funktionen zur digitalen Vereinsverwaltung. Die Software wird unter der **AGPL-3.0-or-later** als Open Source veröffentlicht und steht damit auch anderen Imkervereinen zur eigenständigen Nutzung und Weiterentwicklung zur Verfügung. Die aktuelle Entwicklung richtet sich weiterhin vollständig nach den Anforderungen des Imkervereins Brohltal; die Open-Source-Nachnutzung ist eine zusätzliche Möglichkeit und keine Verpflichtung zur generischen Erweiterung. Es besteht keine Absicht, eine mandantenfähige SaaS-Plattform oder ein generisches Vereinsmanagementsystem zu bauen.

**Status:** Technische Entwicklung mit synthetischen Daten. Die Anwendung ist noch nicht für den produktiven Betrieb freigegeben; es gibt keine echten Mitgliedsdaten, Live-Zahlungen oder freigegebenen Produktionsdeployments. Verbindliche Reihenfolge und Abhängigkeiten stehen in der [Roadmap](docs/ROADMAP.md) und in [`docs/roadmap.json`](docs/roadmap.json).

## Funktionsumfang

### Lokal implementiert und synthetisch prüfbar

Die folgenden Bereiche sind im aktuellen Entwicklungsstand als Django-Module vorhanden und werden mit synthetischen Daten getestet; eine endgültige produktive Abnahme der einzelnen Fachmodule und Freigaben G1–G5 bleibt offen:

- Öffentliche Website mit redaktionell pflegbaren Seiten und Nachrichten, Medienverwaltung, konfigurierbarer Vereinsidentität und Erscheinungsbild, Kontaktformular und öffentlichem Mitgliedsantrag.
- Geschütztes Mitgliederportal mit persönlichen Konten, Anmeldung, Passwortzurücksetzung, Zwei-Faktor-Authentifizierung, Einladungen, E-Mail-Änderung, Mitgliedsprofilen und Benachrichtigungszentrale.
- Rollen- und Berechtigungsverwaltung mit wiederverwendbaren Rollen, Einzelrechten, Befristung, Delegation und Audit.
- Mitgliederverwaltung mit Mitgliedschaftstypen, Import/Export, Aufnahme, Lebenszyklus, Völkermeldungen und geschützten Dokumenten.
- Manuelle Finanzprozesse mit Beiträgen/Tarifen, Jahresabrechnungen, Zahlungen/Zuordnungen, Kassenbuch, Verbandsübersicht, Prüfzugriff und Export.
- Vereinsfunktionen: Geräteverwaltung mit Reservierungen/Ausleihen, Termine mit Serien/Anmeldungen, Sammelbestellungen und Abwicklung, Rundschreiben sowie Jahresablauf.
- Suche und In-App-Benachrichtigungen; lokale Mailwarteschlange mit Mailpit und ausdrücklich gesperrtem produktivem Versand.

Details zu den Modulen und offenen Abnahmen stehen in [`docs/MODULE_CONTRACTS.md`](docs/MODULE_CONTRACTS.md), [`docs/ROADMAP.md`](docs/ROADMAP.md) und in den jeweiligen Implementierungsdokumenten unter [`docs/`](docs/index.md).

### Teilweise umgesetzt oder abnahmebedürftig

- Produktivbetrieb, Hosting-Freigabe, echte Datenübernahme und Live-Mailversand sind gemäß [`docs/RELEASE_GATES.md`](docs/RELEASE_GATES.md) gesperrt.
- Zahlungen sind ausschließlich manuell über das gemeinsame Ledger beziehungsweise synthetisch per Offline-Mock abgebildet. Bankimport, PayPal und Provider-Abgleich sind bewusst nach dem Go-live eingeordnet.
- Einige fachliche Vorstandsentscheidungen (B01–B09) und die formalen Gates G1–G5 sind noch offen. Die vorhandenen Mengen-, Rollen- und Finanzgrundlagen bleiben bis zur Entscheidung synthetisch.
- Die vollständige Browser-, Last-, Restore- und Sicherheitsqualifikation auf der Zielumgebung vor G4/G5a bleibt offen.

### Geplant, aber nicht Bestandteil des aktuellen Funktionsumfangs

Die Roadmap führt spätere Erweiterungen wie Verzeichnis-/Vermittlungsfunktionen, PWA, Galerien, öffentlichen Newsletter, nativen XLSX-Import, Sitzungen/Beschlüsse, Helferplanung, Wissensdatenbank/Verbrauchsmaterial, SEPA sowie Verbandsschnittstellen. Diese Funktionen sind nicht als bereits verfügbar zu verstehen. Für andere Vereine nicht passende oder zusätzliche Funktionen werden nicht ohne konkreten Bedarf und Freigabe umgesetzt.

## Technischer Überblick

- **Anwendung:** Django 5.2 (Python 3.13), PostgreSQL 17, Gunicorn, Caddy, WhiteNoise, Server-gerendertes HTML mit schrittweiser JavaScript-Unterstützung; kein Redis, Celery, Kubernetes oder separates SPA.
- **Betrieb:** Container mit Docker Compose; getrennte Entwicklungs-, Test- und Produktionskonfigurationen; nicht-root-Anwendungscontainer; lokale Demo mit Mailpit und Offline-Zahlungsmock. Die Produktionskonfiguration ist bis zur Freigabe ein geprüfter Scaffold.
- **Architekturen:** Linux **AMD64** und **ARM64** werden unterstützt. Die CI baut und testet nativ auf `ubuntu-24.04` und `ubuntu-24.04-arm`; veröffentlichte Multi-Architektur-Images erhalten OCI-Manifeste für beide Architekturen. Die vorgesehene produktive Serverumgebung des Imkervereins Brohltal basiert auf ARM64; AMD64 bleibt für Entwicklung und alternative Betreiber unterstützt.
- **Qualität und Sicherheit:** gesperrte Abhängigkeiten, SBOMs, Trivy-Scans je Architektur und Image, Bandit, pip-audit mit fail-closed Ausnahmen, Gitleaks, Ruff, Pytest mit PostgreSQL und `pytest-xdist`. Details: [`docs/CI_SECURITY.md`](docs/CI_SECURITY.md) und [`docs/TEST_CONCEPT.md`](docs/TEST_CONCEPT.md).
- **Konfiguration:** Die Vereinsidentität (Name, Untertitel, Startseiten-Eyebrow) und das Erscheinungsbild sind ohne Quellcodeänderung konfigurierbar; siehe [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) und die Konfigurationsreferenz.

## Schnellstart (lokale Entwicklung)

Voraussetzungen: Git, Make, Docker Engine mit Compose v2 und eine POSIX-Shell. Kein Python/uv auf dem Host erforderlich.

```sh
make init
make up
make test
```

Django ist danach unter http://127.0.0.1:8000/ erreichbar (`/healthz/` und `/readyz/`), Mailpit unter http://127.0.0.1:8025/. Die lokale Umgebung verwendet ausschließlich synthetische Daten und Demo-Konten; Details und Schutzmechanismen stehen in [`docs/LOCAL_DEVELOPMENT.md`](docs/LOCAL_DEVELOPMENT.md).

## Installation und Betrieb

- **Dokumentationsübersicht:** [`docs/index.md`](docs/index.md)
- **Installation (lokale und isolierte produktionsnahe Installation):** [`docs/INSTALLATION.md`](docs/INSTALLATION.md)
- **Konfigurationsreferenz:** [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
- **Administration, Wartung, Updates und Rollback:** [`docs/ADMINISTRATION.md`](docs/ADMINISTRATION.md)
- **Backup, Restore und Notfallwiederherstellung:** [`docs/BACKUP_RESTORE.md`](docs/BACKUP_RESTORE.md)
- **Troubleshooting:** [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md)
- **Sicherer Betrieb, Datenschutz und Betriebsübergabe:** [`docs/SECURITY_OPERATIONS.md`](docs/SECURITY_OPERATIONS.md)
- **Bestehende Betriebs- und Architekturgrundlagen:** [`docs/OPERATIONS.md`](docs/OPERATIONS.md), [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`deploy/production/README.md`](deploy/production/README.md)

Andere Imkervereine können die Anwendung eigenständig installieren und die vorhandenen Konfigurationsmöglichkeiten nutzen. Die fachlichen Prozesse und Vereinsstrukturen wurden für den Imkerverein Brohltal entwickelt; weitergehende Anpassungen sind nicht automatisch Bestandteil des Projekts. Nicht vorhandene Anpassungsmöglichkeiten sind in der Dokumentation transparent beschrieben.

## Entwicklung und Mitwirkung

Beiträge sind willkommen, sofern sie zur fachlichen Ausrichtung, Architektur und Qualität des Projekts passen. Externe Mitwirkende benötigen weder OpenCode noch einen bestimmten KI-Provider. Bitte lies [`CONTRIBUTING.md`](CONTRIBUTING.md), [`AGENTS.md`](AGENTS.md) und die projektspezifischen Regeln unter [`docs/agents/README.md`](docs/agents/README.md). Arbeitspakete werden in GitHub Issues geführt; jeweils einen Feature-Branch von `main` verwenden, lokale Prüfungen ausführen und die normale PR-CI nutzen. Keine echten personenbezogenen Daten oder Secrets verwenden.

Die frühere Website des Vereins ist unter https://sites.google.com/site/kreisimkerverbandahrweiler/imkerverein-brohltal erreichbar. Fachsprache ist Deutsch; Code, technische Bezeichner und Commit-Messages (Conventional Commits) sind Englisch.

## Sicherheit

Sicherheitsprobleme bitte vertraulich gemäß [`SECURITY.md`](SECURITY.md) melden und nicht öffentlich als Issue veröffentlichen. Keine Zugangsdaten oder personenbezogenen Daten in Meldungen, Logs oder Screenshots aufnehmen. Weitere Grundlagen: [`docs/SECURITY_CONCEPT.md`](docs/SECURITY_CONCEPT.md) und [`docs/PRIVACY_CONCEPT.md`](docs/PRIVACY_CONCEPT.md).

## Lizenz

Copyright (C) 2026 Imkerverein Brohltal und Lorenz Werner.

Der Quellcode dieses Projekts steht unter der [GNU Affero General Public License, Version 3 oder später](LICENSE) (**AGPL-3.0-or-later**). Der Quellcode ist öffentlich verfügbar unter https://github.com/DerBunman/imkerverein; die Lizenz- und Quellcodehinweise bleiben über die Lizenzseite der Anwendung erreichbar.

**Vereinsbezogene Inhalte und Kennzeichen:** Das Logo, die geschützten Kennzeichen sowie die ausdrücklich als vereinseigen gekennzeichneten Grafiken, Fotografien, Texte und sonstigen Inhalte des Imkervereins Brohltal sind nicht Bestandteil der AGPL-Lizenzierung des Softwarecodes, soweit diese Inhalte separat geschützt sind und nicht bereits wirksam unter einer entsprechenden freien Lizenz veröffentlicht wurden. Soweit die entsprechenden Rechte beim Imkerverein Brohltal liegen, bleiben diese Rechte vorbehalten. Eine darüber hinausgehende Nutzung, Vervielfältigung oder Weitergabe dieser Inhalte bedarf einer entsprechenden Berechtigung, sofern sie nicht bereits gesetzlich gestattet ist. Die Lizenzierung des Softwarecodes beinhaltet keine Erlaubnis zur Verwendung geschützter Vereinskennzeichen oder zur Darstellung einer nicht bestehenden organisatorischen Verbindung zum Imkerverein Brohltal. Inhalte Dritter unterliegen den jeweils angegebenen Lizenz- und Nutzungsbedingungen.

Die vollständige Zuordnung von Vereinsinhalten, Drittmaterial und ungeklärten Rechteverhältnissen steht in [`ASSET-LICENSES.md`](ASSET-LICENSES.md). Fremdabhängigkeiten und gekennzeichnete Inhalte (z. B. Logo oder Biene-Foto) unterliegen ihren jeweiligen Lizenzen und Rechten; siehe `frontend/package-lock.json`, die Editor-Lizenzseite und die jeweiligen Quellen.
