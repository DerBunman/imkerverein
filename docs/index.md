# Dokumentation – Einstieg und Navigation

Dieses Portal ist das digitale Vereinsportal des **Imkervereins Brohltal**. Die Software wird unter **AGPL-3.0-or-later** veröffentlicht; andere Imkervereine können sie eigenständig nachnutzen. Primäre fachliche Ausrichtung bleibt der Imkerverein Brohltal. Es gibt keine generische Mandantenfähigkeit und keine Zusage, Anforderungen anderer Vereine umzusetzen. Details zur Abgrenzung stehen in [`../README.md`](../README.md), [`../ASSET-LICENSES.md`](../ASSET-LICENSES.md) und [`agents/PROJECT_ALIGNMENT.md`](agents/PROJECT_ALIGNMENT.md).

## Statusübersicht (Stand dieses Arbeitsstands)

| Bereich | Stand |
|---|---|
| Lokale Entwicklung und Tests | Vorhanden und mit **synthetischen Daten** prüfbar (`make init/up/test`, isolierte PostgreSQL-Testinstanz, Mailpit). Funktionale, Browser-, Last-, Restore- und Datenschutzabnahmen der Fachmodule bleiben offen. |
| Lokale Pilotumgebung | Produktionsnahe lokale Instanz mit echten Konten und Datenpflege (`compose.pilot.yaml`, `make pilot-init/up`, persistenten Volumes und aktivem lokalem Mailpit); ausdrücklich auf `localhost` beschränkt. Anleitung: [`PILOT_LOCAL.md`](PILOT_LOCAL.md). Keine öffentliche Produktion. |
| Technischer Pilot auf eigenem VPS | Owner-Freigabe 23.12.2026 (#76): `iv-brohltal.bunnybase.de` (1 vCPU/2 GB, HTTPS über Caddy/Let's Encrypt, Mailpit nur unter `/mail/` mit Basic Auth, getrennter `deploy`-Benutzer, GHCR-Digest-Deploy per `deploy-pilot.yml`). Kein Live-SMTP, keine Zahlungen/Importe, keine Offsite-Backup-Automatik; G1–G5a/G5b und unabhängiger Review offen. Anleitung: [`INSTALLATION.md`](INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23), [`ADMINISTRATION.md`](ADMINISTRATION.md#8-pilot-deployment-auf-eigenem-vps). |
| Lokale Backup-/Restore-Werkzeuge | Für **synthetische lokale Daten** vorhanden (`make backup`, `backup-verify`, `backup-list`, `backup-prune`, `restore`, `reset`). Schemagleich, fail-closed mit Mail-Sperre; kein Produktiveinsatz. |
| Produktionskonfiguration | Scaffold mit Guards (`compose.production.yaml`, `deploy/production/preflight.sh`, `postgres-guard.sh`, `state-guard.sh`) sowie den #73-Skripten `deploy/production/provision.sh`/`ops.sh` (nur isoliert/synthetisch validiert). **Produktionsbetrieb, Hosting, echte Daten und Live-Mail sind bis G5a/#73-Freigabe gesperrt.** |
| CI-Konfiguration | Native AMD64-/ARM64-Jobs, parallele Backend-/Frontend-/Security-/Build-/Scan-/Restore-Prüfungen und Multi-Architektur-OCI-Manifeste sind umgesetzt. Der Release-Lauf 51185397579 (22.12.2026, `main` `fe510e2`) hat die strenge Qualifikation (`release_ready=true`) und die private GHCR-Publikation technisch nachgewiesen; Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22). Unabhängiger Review, G4/#141, #73 und Produktionsfreigabe bleiben offen. |
| Produktive Funktionen | Im explizit aktivierten Pilotmodus stehen echte Konten, Rollen-/Objektberechtigungen und Verwaltungsfunktionen mit lokalem Mailpit zur Verfügung (`IMKERVEREIN_OPERATIONS_ENABLED=1`, `IMKERVEREIN_MAILPIT=1`). Ohne diesen Schalter bleiben die Funktionen fail-closed; Kontaktformular, echter externer Passwort-Reset-Versand und Live-SMTP bleiben deaktiviert. Im Pilot-Mailpit-Modus ist der Mitgliedsantrag ausschließlich für synthetische `@example.invalid`-Testanträge freigeschaltet; Bestätigungsmails bleiben in Mailpit. |
| Geplante Funktionen | Siehe [`ROADMAP.md`](ROADMAP.md); geplante Erweiterungen (z. B. Verzeichnis, PWA, Bankimport, SEPA, Verbandsschnittstellen) sind **nicht** verfügbar. |

Freigaben und Abhängigkeiten: [`RELEASE_GATES.md`](RELEASE_GATES.md), [`ROADMAP.md`](ROADMAP.md). Der aktuelle Stand ist außerdem in [`../README.md`](../README.md), [`../CHANGELOG.md`](../CHANGELOG.md) und den offenen Issues beschrieben.

## Betrieb und Administration

| Dokument | Inhalt |
|---|---|
| [`INSTALLATION.md`](INSTALLATION.md) | Systemvoraussetzungen, lokale Schnellinstallation, praktisch validierter Umfang und vorbereitete (gesperrte) produktionsnahe Installation mit Guards, Volumes, PostgreSQL-Cluster und offenen Lücken. |
| [`HOSTING_VPS_FEASIBILITY.md`](HOSTING_VPS_FEASIBILITY.md) | Gemessene Machbarkeitsprüfung für AMD64-Low-Budget-VPS (~2 EUR/Monat): RAM/CPU/Disk, Lastprofile, Bottleneck der Admin-Abfrage, empfohlene Gunicorn-/PostgreSQL-Konfiguration und Profil-Empfehlung. |
| [`PILOT_LOCAL.md`](PILOT_LOCAL.md) | Lokale produktionsnahe Pilotinstanz mit echten Konten und Datenpflege, aktivem Mailpit, erstem Recovery-Administrator, Backup/Restore und Umzug auf einen anderen Server. |
| [`CONFIGURATION.md`](CONFIGURATION.md) | Vollständige Konfigurationsreferenz: Anwendungs-, Dev-/Test-, Compose-/Deploy- und `CLUB_*`-Variablen mit Defaults, Validierung, Secrets, Wirkung und Neustartbedarf. |
| [`ADMINISTRATION.md`](ADMINISTRATION.md) | Laufender Betrieb, wiederkehrende Wartung, Benutzer-/Adminverwaltung, Updates/Versionierung, Rollback-Grenzen, Wartungsfenster und Betriebsübergabe-Checkliste. |
| [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md) | Backup-/Restore-Konzept, lokale Befehle und Grenzen, produktive Anforderungen (gesperrt), Wiederherstellung und Disaster-Recovery-Szenarien inklusive Architekturwechsel. |
| [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) | Strukturierte Fehlerfälle mit Symptomen, Diagnosebefehlen, sicheren Lösungsschritten und Prüfung. |
| [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md) | Sichere Serverkonfiguration, Ports/Firewall, HTTPS, Secrets, MFA, minimale Rechte, Datenschutzpflichten, Log-Redaktion und Sicherheitsmeldungen. |
| [`MONITORING.md`](MONITORING.md) | Health-/Readiness-Endpunkte, Container-/DB-/Worker-/Outbox-Prüfung, Ressourcen, Disk, Backup- und TLS-Überwachung mit Healthcheck-Grenzen. |

## Bestehende Grundlagen

| Thema | Dokument |
|---|---|
| Betriebs-, Hosting- und Backup-Grundsatzentscheidungen | [`OPERATIONS.md`](OPERATIONS.md), [`adr/ADR-hosting-pico.md`](adr/ADR-hosting-pico.md), [`agents/OPERATIONS_AND_HOSTING.md`](agents/OPERATIONS_AND_HOSTING.md) |
| Produktions-Scaffold und Guards | [`../deploy/production/README.md`](../deploy/production/README.md), [`OPERATIONS.md`](OPERATIONS.md#persistent-volumes-and-deployment-safeguards) |
| Architektur und Datenmodell | [`ARCHITECTURE.md`](ARCHITECTURE.md), [`DATA_MODEL.md`](DATA_MODEL.md), [`MODULE_CONTRACTS.md`](MODULE_CONTRACTS.md), [`LASTENHEFT.md`](LASTENHEFT.md), [`PFLICHTENHEFT.md`](PFLICHTENHEFT.md) |
| Lokale Entwicklung, Make-Ziele und Schutzmechanismen | [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md) |
| Historische Nachweise aus Kerndokumenten | Historienanhang in [`../CHANGELOG.md`](../CHANGELOG.md#historische-nachweise) (verlagerte Status-, Mess-, Implementierungs- und CI-Nachweise; aktuelle Regeln bleiben in den Kerndokumenten) |
| Freigaben und Produktivsperren | [`RELEASE_GATES.md`](RELEASE_GATES.md) |
| CI-, Security- und Testkonzept | [`CI_SECURITY.md`](CI_SECURITY.md), [`TEST_CONCEPT.md`](TEST_CONCEPT.md), [`SECURITY_FINDINGS_REVIEW.md`](SECURITY_FINDINGS_REVIEW.md), [`CODE_QUALITY.md`](CODE_QUALITY.md), [`PERFORMANCE_GUIDELINES.md`](PERFORMANCE_GUIDELINES.md) |
| Sicherheits- und Datenschutzkonzept | [`SECURITY_CONCEPT.md`](SECURITY_CONCEPT.md), [`PRIVACY_CONCEPT.md`](PRIVACY_CONCEPT.md), [`../SECURITY.md`](../SECURITY.md) |
| Rechtstexte und Datenschutzdokumente (ungeprüfte Entwürfe; B08 fachlich geklärt 26.12.2026, G1/G2 und Rechtsprüfung offen) | [`rechtstexte/README.md`](rechtstexte/README.md), [`rechtstexte/IMPRESSUM.md`](rechtstexte/IMPRESSUM.md), [`rechtstexte/DATENSCHUTZ.md`](rechtstexte/DATENSCHUTZ.md), [`rechtstexte/VERARBEITUNGSVERZEICHNIS.md`](rechtstexte/VERARBEITUNGSVERZEICHNIS.md), [`rechtstexte/LOESCHMATRIX.md`](rechtstexte/LOESCHMATRIX.md), [`rechtstexte/AVV.md`](rechtstexte/AVV.md) |
| Berechtigungen und Autorisierung | [`PERMISSION_MODEL.md`](PERMISSION_MODEL.md), [`AUTHORIZATION_TEST_MATRIX.md`](AUTHORIZATION_TEST_MATRIX.md) |
| Fachmodule (Beispiele) | [`MEMBER_ADMINISTRATION.md`](MEMBER_ADMINISTRATION.md), [`MEMBERSHIP_FEES.md`](MEMBERSHIP_FEES.md), [`PAYMENT_FLOW.md`](PAYMENT_FLOW.md), [`BUSINESS_RULES.md`](BUSINESS_RULES.md), [`SEARCH_AND_NOTIFICATIONS_IMPLEMENTATION.md`](SEARCH_AND_NOTIFICATIONS_IMPLEMENTATION.md) |
| Architekturentscheidungen | [`adr/`](adr/) (insbesondere [`0007-low-maintenance-updates.md`](adr/0007-low-maintenance-updates.md), [`0021-calendar-history-and-mail-fence.md`](adr/0021-calendar-history-and-mail-fence.md), [`0024-pilot-vps-deployment.md`](adr/0024-pilot-vps-deployment.md)) |
| Agentenregeln und Governance | [`../AGENTS.md`](../AGENTS.md), [`agents/README.md`](agents/README.md), [`agents/DECISIONS.md`](agents/DECISIONS.md), [`agents/PROJECT_ALIGNMENT.md`](agents/PROJECT_ALIGNMENT.md) |
| Beiträge und Sicherheitsmeldungen | [`../CONTRIBUTING.md`](../CONTRIBUTING.md), [`../SECURITY.md`](../SECURITY.md) |
| Lizenz und Rechteabgrenzung | [`../LICENSE`](../LICENSE), [`../ASSET-LICENSES.md`](../ASSET-LICENSES.md) |
| Benutzeranleitung | [`anleitung/README-AGENTEN.md`](anleitung/README-AGENTEN.md), [`anleitung/main.pdf`](anleitung/main.pdf) |

## Dokumentationssprache und Grenzen

- Dokumentation und UI sind Deutsch; Code, Bezeichner, Befehle und Commit-Messages sind Englisch.
- Befehle unterscheiden zwischen **lokaler Entwicklung**, **Test** und **vorbereiteter Produktion**. Produktionsnahe Schritte sind bis zur Freigabe ausdrücklich **nicht praktisch validiert**.
- Destruktive Befehle (`make reset`, `make restore`, `make backup-prune`) verlangen `CONFIRM=local-dev` und arbeiten ausschließlich auf lokalen, synthetischen Daten.
- Wo bestehende Dokumente und Code voneinander abweichen (z. B. Worker „inaktiv“ gegenüber tatsächlich weiterlaufenden Planeraufgaben, Summe der Container-Limits 832 MiB gegenüber 750-MiB-Ziel, nicht durchgereichte optionale Settings wie `DJANGO_NOTIFICATION_ORIGIN`), wird der tatsächliche Stand in den jeweiligen Dokumenten transparent benannt und nicht stillschweigend vereinheitlicht.
- Historische Status-, Mess-, Implementierungs- und CI-Blöcke aus den Kerndokumenten sind im Historienanhang von [`../CHANGELOG.md`](../CHANGELOG.md#historische-nachweise) gesammelt und dort als historisch gekennzeichnet; die Kerndokumente enthalten die aktuell gültigen Regeln und verweisen auf den Anhang.
