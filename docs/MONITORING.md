# Monitoring und Überwachung

Dieses Dokument beschreibt, wie der Betrieb mit **einfachen, ressourcenschonenden Mitteln** überwacht werden kann. Ein vollständiger Monitoring-Stack, bezahlte Dienste oder neue Infrastruktur sind nicht Bestandteil des Projekts und ohne Freigabe nicht zulässig (siehe [`OPERATIONS.md`](OPERATIONS.md), [`agents/OPERATIONS_AND_HOSTING.md`](agents/OPERATIONS_AND_HOSTING.md)). Im Repository ist **kein** zentrales Monitoring/Alerting implementiert; alle Empfehlungen sind manuelle oder extern zu organisierende Betriebsaufgaben.

## 1. Health- und Readiness-Endpunkte

| Endpunkt | Methode | Inhalt | Prüft | Prüft **nicht** |
|---|---|---|---|---|
| `/healthz/` | GET/HEAD | `{"status":"ok"}` (HTTP 200) | Nur Liveness des App-Prozesses; kein DB-/Konfigurationszugriff | DB, Migrationen, Medien, Mail, Disk, Worker |
| `/readyz/` | GET/HEAD | `{"status":"ok"}` (200) oder `{"status":"unavailable"}` (503) | `SELECT 1` gegen PostgreSQL; bei DB-Fehler HTTP 503 ohne Details | **Migrationsstand/Schema**, Medienverfügbarkeit, Disk, Worker/Outbox, Mailtransport, Zertifikate |

- Beide Endpunkte liefern keine sensiblen Details und sind sicher für einfache Prüfungen. `/readyz/` ist **kein** Ersatz für `manage.py migrate --check`; Deployment/Update muss den Migrationsstand separat prüfen.
- Lokale Prüfung:
  ```sh
  curl -fsS http://127.0.0.1:8000/healthz/
  curl -fsS http://127.0.0.1:8000/readyz/
  make status
  ```
- Produktion (vorbereitet, gesperrt): `curl -fsS "https://$DOMAIN/healthz/"` und `/readyz/`; alternativ Prüfung im internen Netz bzw. per Compose-Healthcheck (`docker compose ... ps`). Caddy hängt an `app` healthy; `app`- und `db`-Healthchecks sind in `compose.production.yaml` definiert (App alle 10 s, DB `pg_isready`); Worker/Caddy haben keinen eigenen Compose-Healthcheck.

## 2. Container, Datenbank, Worker und Outbox

| Bereich | Prüfung | Befehle/Hinweise |
|---|---|---|
| Container | Status/Health/Restarts | `make status` (lokal); `docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml ps`; `docker inspect --format '{{.Name}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' <container-id>` |
| Datenbank | Health, Logs, Verbindung | `ps`/`logs db`; `/readyz/`; DB-Volume/Platte. Kein eigener DB-Monitoring-Dienst. |
| App | Logs, 5xx, Health | `make logs` bzw. Compose `logs --tail=100 app`; `/healthz/`, `/readyz/`; Gunicorn-Access-Log (Methode/Status/Latenz). |
| Worker | Läuft/Fehler | `docker compose ... logs --tail=80 worker`; Worker gibt Start-/Fehlermeldungen auf stderr/stdout. Kein eigener Healthcheck; `restart: unless-stopped`, `stop_grace_period: 70s`. |
| Worker-Funktion | Achtung Wortlaut | Doku/Kommentare nennen den Produktions-Worker ohne Transport „inaktiv“; tatsächlich laufen `lifecycle.process_due()` und `equipment_reminders.schedule_due()` auch ohne Mailtransport. Nur Versand und übrige Planer sind transportabhängig. Ob das abgenommen ist, ist offen. |
| Outbox/Mail | Zustände, Quarantäne | Lokal `make mail-status` (benötigt freien Transport). Produktion: `mail_outbox --restore-state` (ohne Transport nutzbar; `blocked`/`open`); `mail_outbox --status` kann ohne freigegebenen Transport abbrechen. Zustände: `pending`, `sending`, `sent`, `dead`, `uncertain`, `cancelled`, `expired`. `dead`/`uncertain`-Aufträge (bis 20 mit Fehlercode) und älteste fällige Aufträge beobachten; `uncertain` nie automatisch wiederholen. Kein Produktions-SMTP aktiv. |
| CMS-Medien | Konsistenz | `audit_cms_media --check` (rein lesend, scheitert bei missing/damaged/invalid references); Abweichungen nicht automatisch löschen. |
| Finanzen (optional, synthetisch) | Integrität | `audit_payment_ledger`, `audit_finance_integrity` (read-only JSON, keine Reparatur, keine PII); Fehler → CommandError. Nur bei entsprechend vorhandenen Daten sinnvoll. |

## 3. Ressourcen: CPU, RAM, Disk

- Zielbudget: 1 vCPU, 1 GiB RAM, 30 GB SSD; **normale Nutzung ≤ 750 MiB gesamt**, 1 GiB Cap; Container-Summenlimit in `compose.production.yaml` ist 832 MiB (320 DB + 256 App + 128 Worker + 128 Caddy) und damit über dem Ziel – Startwerte, keine Messung. 1–2 GiB Swap nur Notreserve.
- Lokale/Produktions-Prüfung:
  ```sh
  docker stats --no-stream $(docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml ps -q)
  docker inspect --format '{{.Name}} oom={{.State.OOMKilled}} running={{.State.Running}}' <container-id>
  df -h
  make status
  ```
  Produktion mit entsprechendem Compose-Aufruf; `make status` ist lokal.
- **Disk-Schwellen (Planwerte, nicht automatisiert):** Warnung bei 75 %, kritisch bei 85 %; Updates sollen fail-closed abbrechen, wenn erforderlicher Staging-/Backup-/Reserveplatz fehlt. Keine automatische Löschung aufbewahrungspflichtiger Daten/Medien. `docker system df -v` zeigt Image-/Container-/Volume-Nutzung; keine pauschalen Prune-Befehle.
- Keine gemessenen Produktionswerte auf der Zielumgebung (EPIC-11 offen); keine Behauptung, dass das 750-MiB-Ziel erreicht ist. Bei OOM/Langsamkeit siehe [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) Abschnitt 14.

## 4. Datenbank- und Medienwachstum

- Werkzeuge im Repository: nur allgemeine Docker-/Host-Sicht sowie lokale `make backup-list` (Größe der Medien-/DB-Backups) und `audit_cms_media` (Konsistenz, nicht Größenstatistik). Es gibt **keinen** Wachstumsbericht und kein festes Medienkontingent-Dashboard.
- Manuelle Prüfung: `docker system df -v` für Volumes; `df -h`; lokale Backup-Größen über `make backup-list`; Datenbank-/Mediengröße mit PostgreSQL-/Host-Werkzeugen im Wartungsfenster. Wachstum mit Disk-Budget (Planaufteilung 30 GB: OS/Logs, Images/Rollback, PostgreSQL, Medien, temporäre Backups, Reserve) abgleichen.
- Geplante/offene Punkte: per-Datei-/Bild-/Medienquote, historische Revisionen, Logrotation und Exportlimits vor Pilot festlegen; rechtliche Aufbewahrung nicht eigenmächtig verkürzen.

## 5. Backups: Alter, Erfolg und Fehlschlag

- Lokal vorhanden: `make backup` (erstellt Backup und validiert), `make backup-verify [BACKUP=backups/local-...]` (Prüfsummen/Dump-Liste/Medien), `make backup-list` (zeigt lokale Backups absteigend mit Größe). Verzeichnisnamen enthalten einen UTC-Zeitstempel (`backups/local-YYYYMMDDTHHMMSSZ-...`), aus dem das Alter ablesbar ist. Es gibt **keine** automatische Alterswarnung, keinen geplanten Lauf und keine Fehlerbenachrichtigung.
- Produktion: **kein** Backup-/Statuswerkzeug vorhanden (siehe [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md)). Backup-Alter/-Erfolg, Verifikation und Restore-Proben müssen vor Launch organisatorisch/extern festgelegt und überwacht werden (z. B. dokumentierte tägliche Prüfung mit Kalender-/Erinnerungsfunktion, getrennte Ablage). Ein fehlgeschlagenes Backup blockiert Updates/Migrationen; Restore vor Launch und quartalsweise testen. Keine Backup-Altersanzeige/Alerting im Code.
- Lokale Backups enthalten nur synthetische Daten und sind kein Produktionsnachweis.

## 6. TLS-/Zertifikatslaufzeit

- Caddy verwaltet TLS automatisch für `DOMAIN`; ACME-Zustand liegt im Caddy-Volume `imkerverein-prod-caddy-data`. Es gibt kein Zertifikats-Ablaufskript im Repository.
- Manuelle Prüfung: Zertifikat im Browser oder mit Standardwerkzeugen (z. B. `openssl s_client -connect "$DOMAIN":443 -servername "$DOMAIN" </dev/null`) prüfen; Caddy-Logs auf ACME-/Erneuerungsfehler sichten. DNS, Ports 80/443 und Caddy-Zustand müssen für Erneuerungen verfügbar sein.
- Hinweis: `/healthz/` und `/readyz/` prüfen keine Zertifikatslaufzeit. Ein TLS-Ausfall bleibt bis zur externen Prüfung unentdeckt; einfache externe HTTPS-Prüfung (ohne neue bezahlte Dienste) ist vor Produktivstart zu organisieren.

## 7. Fehlerquoten und Logs

- Gunicorn-Access-Log in Produktion: Methode, Status, Latenz (ohne Pfad/Query/Header). Django-/Caddy-Logs redigieren Tokens/Queries gemäß [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md); Logs werden nicht zentral gesammelt und nicht automatisch rotiert (Host-Aufgabe).
- Manuelle Auswertung: Logs regelmäßig auf 5xx, wiederkehrende Fehler, Worker-Fehlermeldungen, Restart-/OOM-Hinweise, DB-/Guard-Fehler und Mailfehler sichten. Keine rohen Logs mit personenbezogenen Daten oder Tokens öffentlich teilen.
- Es gibt keine Metriken-/Fehlerquoten-Dashboards und keine automatischen Schwellenwertalarme im Repository. Für einen kleinen Verein genügt in der Regel die regelmäßige Sichtprüfung plus eine leichte externe Erreichbarkeitsprüfung (ohne personenbezogene Daten, ohne Login).

## 8. Ressourcenschonende Empfehlungen für einen kleinen Verein

- **Kein Enterprise-Stack:** Kein Prometheus/Grafana/ELK/APM, kein Redis, keine zusätzlichen Dienste; die bestehende 1-vCPU-/1-GiB-Umgebung und das Kostenbudget (VPS + Domain ≤ 35 EUR/Jahr brutto) nicht belasten. Keine kostenpflichtigen Dienste/Quoten ohne ausdrückliche Owner-Freigabe.
- **Basisroutine:** tägliche kurze Sichtprüfung (Erreichbarkeit, Disk, Logs, Worker/Outbox, Backup-Erfolg), wöchentliche Prüfung von Updates/CI-Alarmen und Disk-Wachstum, monatliche Prüfung von Retention/TLS/Zugriffen, quartalsweise Restore-Probe.
- **Leichte externe Prüfung:** Falls verfügbar, ein kostenfreier Uptime-/HTTPS-Check auf `/healthz/` (oder `/readyz/`, ohne sensible Daten, ohne öffentliche Zusatzendpunkte) mit Benachrichtigung an eine verantwortliche Person; kein Login-/Admin-Pfad, keine personenbezogenen Daten in URL/Query. Anbieter-/Kostenfreigabe beachten.
- **Alarme bewusst setzen:** nur auf die wenigen kritischen Signale: Website/Portal nicht erreichbar, `/readyz/` 503 (DB), Disk ≥ 75 %/85 %, Container-OOM/Restarts, fehlendes/frisches Backup, Worker-/Mailfehler, TLS-Erneuerung fehlgeschlagen, ungewöhnlich viele 5xx. Immer mit benannter Zuständigkeit und dokumentiertem Reaktionsweg.
- **Grenzen kennen:** Healthchecks sagen nichts über Migrationsstand, Medienintegrität, Datenkorrektheit oder Backup-Wiederherstellbarkeit. Diese Punkte bleiben separate Prüfungen/Restore-Drills.

## 9. Kompakte Prüfmatrix

| Signal | Wie prüfen | Automatisierung im Repo? |
|---|---|---|
| App-Prozess lebt | `/healthz/` | Nein (Compose-Healthcheck nutzt `/readyz/`) |
| DB erreichbar | `/readyz/` (503 bei Fehler) | Nur Container-Healthcheck |
| Migrationen aktuell | `manage.py migrate --check` | Nein (separater Deployment-Schritt) |
| Container-Restarts/OOM | Compose `ps`, `docker inspect` | Nein |
| Worker-Fehler | Worker-Logs | Nein |
| Outbox/Quarantäne | `mail-status` (lokal), `mail_outbox --restore-state`/`--status` (produktiv eingeschränkt) | Nein |
| Medienkonsistenz | `manage.py audit_cms_media --check` | Nein |
| CPU/RAM/OOM | `docker stats`, `docker inspect` | Nein |
| Disk | `df -h`, `docker system df -v` | Nein (Planwerte 75/85 %) |
| Backup-Alter/-Erfolg | lokal `make backup-list`/`backup-verify`; produktiv manuell/extern | Nein (produktiv kein Werkzeug) |
| TLS-Laufzeit | extern/Browser/Standardwerkzeuge, Caddy-Logs | Nein |
| Logs/Fehler | Compose-Logs, Host-Logrotation | Nein |
