# Contributing

Beiträge sind willkommen, sofern sie zur primären fachlichen Ausrichtung des Projekts – dem digitalen Vereinsportal des Imkervereins Brohltal – passen. Das Projekt ist kein generischer Baukasten für beliebige Vereinsstrukturen; Erweiterungen sollen einen konkreten Bedarf des Imkervereins Brohltal oder eine klar begründete, mit der Architektur verträgliche Verbesserung adressieren. Externe Feature-Anfragen begründen keine automatische Umsetzungspflicht. KISS und YAGNI sind verbindliche Leitlinien.

## Entwicklung ohne KI-Zwang

Für Beiträge ist keine bestimmte IDE, kein KI-Agent und kein KI-Provider erforderlich. Die lokale Entwicklungsumgebung nutzt Git, Make, Docker Engine mit Compose v2 und eine POSIX-Shell. Die vollständige Anleitung steht in [`docs/LOCAL_DEVELOPMENT.md`](docs/LOCAL_DEVELOPMENT.md); die verbindlichen Projektregeln und fachlichen Quellen stehen in [`AGENTS.md`](AGENTS.md) und [`docs/agents/README.md`](docs/agents/README.md).

```sh
make init
make up
make test
```

Weitere lokale Prüfungen:

```sh
make check
make check-security
make check-images
make quality-check QUALITY_BASE=<genehmigter-Vorfahren-SHA>
```

Die vollständige lokale Suite und die einschlägigen Prüfungen müssen vor einem Pull Request bestanden sein. PR-CI im öffentlichen Repository läuft auf kostenlosen Standard-Runnern (AMD64 und ARM64); lokale Prüfungen bleiben die erste Wahl, CI dient der unabhängigen Validierung. Keine kostenpflichtigen Runner oder Dienste ohne Freigabe verwenden.

## Arbeitsweise

- Ein Issue pro Feature-Branch `feature/<issue>-<slug>`; Branch von `main` anlegen (Ausnahmen nur gemäß Projektregeln).
- **Conventional Commits** für Commit-Messages; Code, Bezeichner und Commands auf Englisch, UI und fachliche Dokumentation auf Deutsch.
- Kleine, fokussierte Änderungen; keine sachfremden Formatierungs- oder Großrefactorings.
- Tests für Verhalten, Grenzfälle, Fehler und negative Autorisierungsfälle ergänzen; keine Tests abschwächen oder überspringen, um einen Lauf grün zu machen.
- Neue Abhängigkeiten begründen und pinnen; Lockfiles aktualisieren.
- Datenbankmigrationen nur mit Bestandserhalt, Reverse-/Rollback-Bewertung und dokumentierten Migrationshinweisen.
- Dokumentation, Konfigurationsreferenz und Betriebsanleitung bei betroffenen Änderungen mitpflegen.
- Keine echten Mitglieds-, Zahlungs- oder Produktionsdaten, keine Zugangsdaten oder Secrets in Code, Issues, Fixtures, Logs, Screenshots oder Artefakten. Ausschließlich synthetische Testdaten.
- Änderungen an CI-Sicherheitsgrenzen, Berechtigungen, Authentifizierung, MFA, Zahlungen, Migrationen oder Deployment-Verfahren müssen in der PR-Beschreibung ausdrücklich gekennzeichnet und menschlich geprüft werden.

## Pull Requests

Der Pull Request sollte enthalten:

- Verknüpftes Issue und kurze Beschreibung von Zweck, Umfang und Nicht-Zielen,
- Architektur-/Datenmodell-/Migrationsauswirkungen,
- tatsächlich ausgeführte Prüfungen mit Befehlen und Ergebnissen (nicht ausgeführte Schritte ausdrücklich nennen),
- Sicherheits-, Datenschutz- und Audit-Auswirkungen,
- Restrisiken und gegebenenfalls erforderliche menschliche Freigaben.

Der PR-Trigger startet die normale CI. Vor dem Merge müssen die erforderlichen aktuellen Prüfungen erfolgreich abgeschlossen und offene Punkte geklärt sein. Push auf `main`, Merge, Deployments und Produktionsfreigaben unterliegen den Regeln in [`docs/RELEASE_GATES.md`](docs/RELEASE_GATES.md).

## Lizenz und Beiträge

Der Softwarecode steht unter **AGPL-3.0-or-later** (siehe [`LICENSE`](LICENSE)). Mit einem Beitrag wird vorausgesetzt, dass du berechtigt bist, den Beitrag unter dieser Lizenz beizusteuern. Eine gesonderte DCO-/CLA-Regelung ist noch nicht abschließend festgelegt; bitte kennzeichne bei Bedarf im PR, dass du zur Lizenzierung unter AGPL-3.0-or-later berechtigt bist. Vereinsbezogene Kennzeichen, Medien und Inhalte Dritter sind in [`ASSET-LICENSES.md`](ASSET-LICENSES.md) abgegrenzt und dürfen nicht ohne Berechtigung übernommen werden. Die bestehende AGPL-Lizenz und die Rechte Dritter dürfen nicht eigenmächtig geändert werden.

## Sicherheitsmeldungen und Fehlerberichte

Sicherheitsprobleme bitte vertraulich gemäß [`SECURITY.md`](SECURITY.md) melden, nicht öffentlich als Issue. Für normale Fehlerberichte die GitHub-Issue-Vorlagen verwenden und ausschließlich synthetische Reproduktionsdaten anhängen. Erwartetes und tatsächliches Verhalten, Umgebung und Akzeptanzkriterien möglichst konkret beschreiben.
