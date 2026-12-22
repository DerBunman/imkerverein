# Security policy

## Meldung von Sicherheitsproblemen

Bitte melde Sicherheitslücken **nicht öffentlich** über GitHub Issues, Pull Requests oder Diskussionen. Nutze stattdessen einen privaten Kontaktkanal zum Repository-Verantwortlichen (GitHub-Profil des Maintainers beziehungsweise die im Repository hinterlegte Vereins-Kontaktmöglichkeit) oder, sofern verfügbar, GitHubs privates Vulnerability Reporting. Gib nur die für die Reproduktion und Bewertung notwendigen Informationen weiter; keine echten Zugangsdaten, Secrets oder personenbezogenen Mitgliedsdaten in Meldungen oder Screenshots.

Bitte beschreibe:

- betroffene Version beziehungsweise Commit-SHA,
- betroffene Komponente und Umgebung,
- Auswirkungen und Reproduktionsschritte mit synthetischen Daten,
- mögliche Gegenmaßnahmen, soweit bekannt.

Der verantwortliche Betreiber bestätigt den Eingang nach Möglichkeit zeitnah und koordiniert die weitere Behandlung. Öffentliche Details sollten erst nach einer abgestimmten Behebung oder ausdrücklichen Freigabe veröffentlicht werden. Dieses Projekt ist ein Vereinsprojekt ohne zugesicherte Reaktions- oder Support-SLA; vor einem produktiven Einsatz sind die Betriebs- und Freigabevorgaben der Dokumentation zu beachten.

## Unterstützte Versionen

Sicherheitskorrekturen werden für den aktuellen Entwicklungsstand auf dem `main`-Branch vorbereitet. Ein produktiver Betrieb ist bis zur ausdrücklichen Freigabe gemäß [`docs/RELEASE_GATES.md`](docs/RELEASE_GATES.md) nicht freigegeben. Container-Images werden ausschließlich aus geprüften, digest-gebundenen Releases veröffentlicht; Entwicklungs- und Teststände sind keine Produktionsfreigabe.

## Sicherheitsrelevante Hinweise

- Keine Secrets, Zugangsdaten, echten Mitglieds-, Zahlungs- oder Produktionsdaten in Quellcode, Issues, Logs, Fixtures, Screenshots oder öffentlichen Artefakten.
- Verwende ausschließlich synthetische Testdaten (`@example.invalid`).
- Das öffentliche Repository verarbeitet Beiträge aus Forks ohne Zugriff auf privilegierte Secrets; `pull_request_target` wird nicht verwendet.
- Zahlungs-, Authentifizierungs-, Berechtigungs- und Migrationsänderungen benötigen eine menschliche Prüfung gemäß den Projektregeln.
- Die technische und organisatorische Sicherheit des jeweiligen Betriebs liegt beim Betreiber; siehe [`docs/SECURITY_CONCEPT.md`](docs/SECURITY_CONCEPT.md), [`docs/PRIVACY_CONCEPT.md`](docs/PRIVACY_CONCEPT.md) und die Betriebsdokumentation unter [`docs/index.md`](docs/index.md).

Weitere Hinweise zu Sicherheitsanforderungen und Reviews stehen in [`docs/SECURITY_CONCEPT.md`](docs/SECURITY_CONCEPT.md), [`docs/CI_SECURITY.md`](docs/CI_SECURITY.md) und [`AGENTS.md`](AGENTS.md).
