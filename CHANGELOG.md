# Changelog

## Unreleased

- Open-Source-Projektausrichtung und AGPL-3.0-or-later-Lizenzabgrenzung dokumentiert (`README.md`, `ASSET-LICENSES.md`, `CONTRIBUTING.md`, `SECURITY.md`).
- Vereinsname, Untertitel und Startseiten-Eyebrow sind über Umgebungsvariablen konfigurierbar; bestehende Standardwerte des Imkervereins Brohltal bleiben erhalten.
- CI auf native AMD64- und ARM64-Runner mit parallelen Backend-, Frontend-, Security-, Build-, Scan- und Restore-Prüfungen umgestellt; einheitlicher Multi-Architektur-Release-Pfad mit OCI-Manifesten.
- Lizenz- und Quellcodeverweise in OCI-Images ergänzt.
- Betriebs-, Installations-, Backup-/Restore-, Update-, Troubleshooting- und Übergabedokumentation sowie administrative Werkzeuge ergänzt.
- Lokale produktionsnahe Pilotinstanz (`compose.pilot.yaml`) mit echten Konten, einmaligem Recovery-Admin-Bootstrap, aktivem lokalem Mailpit, persistenten Volumes sowie portablem Backup-/Restore-Verfahren ergänzt.
- Optionale Mitteilungskategorien (`Termine`, `News`) sind standardmäßig aktiv; ausdrückliche Abbestellungen bleiben erhalten.
- Rückwirkende Gültigkeitsdaten für Mitgliedschaftstypregeln in freien historischen Zeiträumen ergänzt; Überschneidungen mit bestehenden freigegebenen Regeln werden abgelehnt.
- Machbarkeitsbericht für AMD64-Low-Budget-VPS (~2 EUR/Monat) mit gemessenen Ressourcenwerten, Profil-Empfehlung, Bottlenecks und Hosting-Hinweisen ergänzt (`docs/HOSTING_VPS_FEASIBILITY.md`).
- Mitgliedsanträge sind im explizit aktivierten Pilot-Mailpit-Modus für synthetische `@example.invalid`-Testanträge freigeschaltet; Formularhinweis und Validierung nennen den Testbetrieb statt „lokal“, Produktion bleibt deaktiviert.

## 0.1.0

- Initial project specifications, architecture and agent workflow.
