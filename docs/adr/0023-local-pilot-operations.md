# ADR-0023: Lokaler Pilotbetrieb mit echten Konten und Mailpit

Status: umgesetzt für die lokale Pilotumgebung am 2026-12-22; Produktionsfreigabe bleibt offen.

## Kontext

Die Anwendung war bislang auf isolierte lokale Entwicklung mit synthetischen Konten (`@example.invalid`) und local-only Guards beschränkt. Der Owner möchte kurzfristig eine lokale, produktionsnahe Pilotumgebung mit echten Daten aufbauen, die später auf einen anderen Server übertragen werden kann. Ein unabhängiger OpenAI-Review ist derzeit nicht verfügbar und wird nachgeholt.

## Entscheidung

- Ein expliziter, fail-closed Pilotmodus (`IMKERVEREIN_OPERATIONS_ENABLED=1`) aktiviert produktionsnahe Settings nur bei `config.settings`, `DEBUG=False`, nichtleerer realer Datenbank und nicht Dev-Datenbank `imkerverein_dev`. Der bisherige synthetische Dev-/Testmodus bleibt unverändert.
- Die bisherigen local-only Feature-Gates werden für den Pilotmodus über eine gemeinsame Operations-Prüfung geöffnet. Rollen-, Objekt- und MFA-Autorisierung, CSRF, Audit- und Privilegienschutz bleiben unverändert; echte Konten müssen aktiv und passwortfähig sein.
- Der erste Recovery-Administrator wird einmalig über `bootstrap_recovery_admin` angelegt: interaktive Passworteingabe, keine Passwörter in Argumenten/Logs, Verweigerung bei bereits initialisierter Instanz und für `@example.invalid`. MFA bleibt für Verwaltungsaktionen verpflichtend.
- `compose.pilot.yaml` betreibt eine getrennte lokale Pilotinstanz (`imkerverein-pilot`) mit persistenten Volumes, `DEBUG=0`, Caddy auf `127.0.0.1` und einem expliziten lokalen Mailpit-Container. `IMKERVEREIN_MAILPIT=1` aktiviert den `GuardedMailpitBackend`; echte Empfängeradressen werden nur in diesem Modus akzeptiert. Es gibt keinen externen SMTP-Versand. Der öffentliche Mitgliedsantrag ist im Pilot-Mailpit-Modus ausschließlich für synthetische `@example.invalid`-Adressen freigeschaltet (`MEMBER_APPLICATIONS_ENABLED=PILOT_MAILPIT_ENABLED`); Bestätigungen landen nur in Mailpit, es entsteht keine Mitgliedschaft und kein Konto, produktiv bleibt der Antrag deaktiviert.
- Backups sind portabel (`database.dump`, `media.tar`, `SHA256SUMS`); Secrets bleiben in `.env.pilot` und werden getrennt verwahrt. Restore aktiviert die bestehende Mail-Sperre und startet den Worker nicht automatisch.
- Produktions-/Release-Gates, #141, #182, die formale Datenschutz-/G5a-Freigabe und der unabhängige Review bleiben ausdrücklich offen. Die Pilotinstanz ist keine öffentliche Produktionsfreigabe.

## Konsequenzen

- Echte Daten können lokal in einer kontrollierten Instanz gepflegt und per Backup auf einen anderen Server übertragen werden.
- E-Mail-Einladungen, Erinnerungen und Passwort-Reset werden im Pilot gegen Mailpit getestet; eine Live-Zustellung benötigt später einen separaten SMTP-Transport und eine erneute Freigabe.
- Die Local-only-Sicherheitsgrenze bleibt für Dev/Test erhalten; unkonfigurierte Produktionssettings bleiben fail-closed.
