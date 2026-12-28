# Troubleshooting

Strukturierte Fehlerfälle für lokale Entwicklung/Test und die **vorbereitete, gesperrte** Produktionsumgebung. Befehle verwenden keine erfundenen Werkzeuge; wo Produktion genannt ist, gelten die Befehle nur nach Freigabe und mit geschützter Konfiguration (`--env-file .env.production`, Datei außerhalb Git). Destruktive Befehle (`make restore`, `make reset`, `make backup-prune`) sind **keine** Standarddiagnose oder -lösung.

Lokale Compose-Basis (wie in `deploy/dev/dev.sh`):

```sh
dc_local() { docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml "$@"; }
```

Für Produktion entsprechend `docker compose --project-directory "$PWD" --env-file .env.production -f compose.production.yaml ...` (vorbereitet, nicht praktisch validiert); im Text steht `dc_prod` stellvertretend für diesen Aufruf. Keine Secrets oder personenbezogenen Daten in Ausgaben, Tickets oder Screenshots übernehmen; Logs können redigiert sein, aber niemals rohe `.env`-Inhalte ausgeben.

## 1. App startet nicht / Container beendet sofort

- **Symptome:** `make up`/Compose startet `app` nicht, Container `Exited`, Healthcheck unhealthy.
- **Wahrscheinliche Ursachen:** ungültige/fehlende `.env` oder Konfiguration, ungültiger HMAC-Schlüsselring, DB nicht healthy, Migrationsabweichung, falsche Berechtigungen/Marker (Produktion), Port belegt (lokal).
- **Diagnose:**
  ```sh
  make status
  dc_local ps
  dc_local logs --tail=100 app db
  dc_local run --rm --no-deps -T app python src/manage.py check
  ```
- **Sichere Lösung:** Fehlermeldung lesen (z. B. `ImproperlyConfigured` bei Schlüsselring/`CLUB_*`), Konfiguration korrigieren (nie Werte in Tickets), `make init` nur bei neuer lokaler Umgebung ausführen (bestehende `.env` nicht überschreiben), bei DB-Problem Abschnitt 3, bei Migration Abschnitt 4. Keine direkten `docker compose up`-Starts, keine manuellen Container-Reparaturen.
- **Prüfung:** `make status`, `dc_local ps`, `/healthz/` und `/readyz/`.

## 2. Restart-Schleife

- **Symptome:** Container startet wiederholt neu; `RestartCount` steigt; `Restarting`/`unhealthy`.
- **Wahrscheinliche Ursachen:** Absturz durch fehlende Konfiguration/Secrets, DB nicht erreichbar, OOM, fehlende/falsche Produktionsmarker (State-Guard), falscher PostgreSQL-Cluster/PG-Version (Postgres-Guard), Caddy wartet auf gesunde App.
- **Diagnose:**
  ```sh
  dc_local ps
  dc_local logs --tail=200 app worker db
  docker inspect --format '{{.Name}} restarts={{.RestartCount}} oom={{.State.OOMKilled}} exit={{.State.ExitCode}}' $(dc_local ps -q)
  ```
- **Sichere Lösung:** Ursache aus Logs beheben; bei OOM Ressourcen/Logs prüfen (Abschnitt 14); in Produktion Marker/Cluster-ID prüfen (Abschnitt 8) und **nicht** Volumes löschen oder neu initialisieren. Bei fehlendem/falschem Guard: `sh deploy/production/preflight.sh` und Marker-/Cluster-Prüfung gemäß [`INSTALLATION.md`](INSTALLATION.md).
- **Prüfung:** `docker inspect ...` ohne neue Restarts, `ps` healthy, Logs ohne wiederkehrende Fehler.

## 3. Datenbankverbindung schlägt fehl

- **Symptome:** `/readyz/` liefert HTTP 503 `{"status":"unavailable"}`, App-Logs `connection refused`/Authentifizierung/Timeout, `db` unhealthy.
- **Wahrscheinliche Ursachen:** DB-Container nicht healthy, falsche `POSTGRES_*`-Werte, Passwort abweichend zum bestehenden Volume, Netzwerk/Guard, in Produktion falsche Rolle/Cluster.
- **Diagnose lokal:**
  ```sh
  dc_local ps
  dc_local logs --tail=100 db app
  curl -i http://127.0.0.1:8000/healthz/
  curl -i http://127.0.0.1:8000/readyz/
  ```
  Produktion zusätzlich: `sh deploy/production/preflight.sh`, `dc_prod logs --tail=100 db app`, Guard-Logs (`PG_VERSION`, System-Identifier) prüfen.
- **Sichere Lösung:** DB zuerst gesund werden lassen (`dc_local up -d --wait db`); lokale Zugangsdaten nicht rotieren, wenn bestehendes Volume/DB erhalten bleiben soll; in Produktion keine Rolle/Volumes „neu aufsetzen“, sondern Abweichung über freigegebenes #73-Verfahren klären. `/readyz/` prüft nur `SELECT 1`, keinen Migrationsstand.
- **Prüfung:** `dc_local ps` healthy, `/readyz/` = 200, `migrate --check` (Abschnitt 4).

## 4. Migration / Schemaabweichung

- **Symptome:** `migrate --check` schlägt fehl, `make up` bricht ab, Start verweigert, unerwartete Spalten-/Tabellenfehler.
- **Wahrscheinliche Ursachen:** Code neuer/älter als DB-Schema, fehlgeschlagene/abgebrochene Migration, falsche DB/Volume, parallele Writer unterschiedlicher Schemaversionen, ungeprüfte Rückmigration.
- **Diagnose:**
  ```sh
  dc_local run --rm --no-deps -T app python src/manage.py migrate --check
  dc_local run --rm --no-deps -T app python src/manage.py showmigrations
  dc_local run --rm --no-deps -T app python src/manage.py makemigrations --check --dry-run
  ```
- **Sichere Lösung:** Zuerst Backup (siehe [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md)); fehlende Migrationen mit passender Codeversion ausführen (`migrate --noinput`), niemals Schema per Hand ändern oder Migrationsverlauf editieren. Bei Rückrollbedarf ADR-0021/Backup-Verfahren prüfen; keine automatische Rückmigration annehmen. Kein Worker parallel.
- **Prüfung:** `migrate --check` erfolgreich, `manage.py check`, Health/Readiness, relevante Tests.

## 5. HTTP-Fehler (4xx/5xx, CSRF, 413, 404)

- **Symptome:** 400 CSRF, 403, 404, 413 Request Entity Too Large, 500, 502 über Proxy.
- **Wahrscheinliche Ursachen:** fehlendes/abgelaufenes CSRF-Cookie bzw. Logo/Origin abweichend (z. B. falsche Domain/Proxy-Header), abgelaufene MFA-/Sitzung, fehlende Berechtigung, zu große Uploads/Request (> 5 MB Caddy / Medienlimits), `/admin/` existiert absichtlich nicht (404), App nicht healthy (502).
- **Diagnose:**
  ```sh
  curl -fsS http://127.0.0.1:8000/healthz/
  curl -fsS http://127.0.0.1:8000/readyz/
  dc_local logs --tail=100 app
  dc_local exec -T app python src/manage.py check
  ```
  Bei Proxy/HTTPS: Abschnitt 6; Logs enthalten keine Tokens im Klartext (redigiert), trotzdem keine rohen Logs mit personenbezogenen Daten weitergeben.
- **Sichere Lösung:** Richtige Domain/`DOMAIN`/`ALLOWED_HOSTS`/`DJANGO_TRUST_PROXY` (nur hinter Caddy), erneute Anmeldung bei abgelaufener Sitzung/MFA, fehlende Rechte über vorhandene Rollenverwaltung (lokal) klären, Upload verkleinern (Browser-/Serverlimits beachten), `/admin/` nicht erwarten. Keine CSRF-/Proxy-Schutzmechanismen deaktivieren.
- **Prüfung:** Erwarteter Status, Formular funktioniert mit korrekter Sitzung/CSRF, keine 5xx in Logs.

## 6. Proxy, TLS oder Domain

- **Symptome:** Caddy startet nicht/„certificate error“, Aufruf über Domain schlägt fehl, falsche Redirects/`ALLOWED_HOSTS`-Fehler, 502.
- **Wahrscheinliche Ursachen:** DNS zeigt nicht auf Host, Ports 80/443 TCP/UDP blockiert, `DOMAIN` leer/falsch, Caddy-Volumes/Marker/Rechte (Produktion), ACME-Rate-Limit, App nicht healthy.
- **Diagnose:**
  ```sh
  dc_local ps
  dc_prod config --quiet
  dc_prod ps
  dc_prod logs --tail=100 caddy app
  sh deploy/production/preflight.sh
  curl -fsS "https://$DOMAIN/healthz/"
  ```
  (Produktionsbefehle nur in freigegebener Umgebung; `dc_prod` steht für die Produktions-Compose-Invocation.)
- **Sichere Lösung:** DNS/Firewall prüfen, `DOMAIN` korrekt setzen (Neuerstellung App/Caddy), Caddy-Zustand/Marker/UID 10001 gemäß [`INSTALLATION.md`](INSTALLATION.md) sicherstellen, App-Health prüfen. Caddy-Konfiguration ist read-only aus dem Repo; `admin off` und Redaktion nicht abschwächen. Keine Zertifikats-/Volume-Löschung als Standardlösung.
- **Prüfung:** Caddy healthy/aktiv, gültiges TLS im Browser, `/healthz/` 200, App-Logs ohne 502-Ursache.

## 7. Mailversand, Outbox und Quarantäne

- **Symptome:** Keine Mails in Mailpit, `make mail-status` zeigt `dead`/`uncertain`/Sperre, `Mailtransport nicht freigegeben`, Worker gestoppt, Einladung/Antrag ohne Zustellung.
- **Wahrscheinliche Ursachen:** lokale Restore-Quarantäne aktiv (`blocked`), Mailtransport nicht freigegeben (in Produktion absichtlich aus; nur lokaler GuardedMailpitBackend zulässig), ungültige Absender-`@example.invalid`-Konfiguration, Worker/Mailpit nicht gestartet, temporärer Verbindungsfehler, `uncertain` (unklarer Versand) oder `dead/connect`.
- **Diagnose lokal:**
  ```sh
  make mail-status
  dc_local run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state
  dc_local logs --tail=100 worker app mailpit
  curl -fsS http://127.0.0.1:8025/api/v1/messages
  ```
  Produktion: `mail_outbox --restore-state` funktioniert ohne Transport; `mail_outbox --status` kann ohne freigegebenen Transport abbrechen (Code prüft zuerst `transport_ready()`).
- **Sichere Lösung:** Bei Quarantäne zuerst Vorgänge extern abgleichen, erst dann lokal mit `--clear-restore-quarantine --confirm-reviewed '<Zeitstempel>'` aufheben und `make up` (siehe [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade)). `uncertain` niemals automatisch oder blind wiederholen; `dead/connect` nur mit bewusstem `--retry <UUID>` für noch nicht abgelaufene Aufträge. In Produktion kein SMTP aktivieren, keine Quarantäne von Hand löschen; Reconciliation/#73 bleibt Pflicht.
- **Prüfung:** `make mail-status` ohne blockierende Zustände, Testmail nur an `@example.invalid` in Mailpit, Worker-Logs ohne Fehler.

## 8. Dateiberechtigungen, Marker und State-Guard

- **Symptome:** Produktion startet nicht mit „missing or unexpected persistent state marker“ oder „unexpected volume identity“; Schreibfehler auf Medien/Caddy; lokale Volume-Fehler.
- **Wahrscheinliche Ursachen:** fehlendes/falsches `.imkerverein-instance` in Medien-/Caddy-Volumes, falsche `IMKERVEREIN_INSTANCE_ID`, Volume-Label fehlt/falsch, Eigentümer nicht `10001:10001`, lokale Volumes gehören anderem Compose-Projekt.
- **Diagnose:**
  ```sh
  docker volume inspect imkerverein-prod-media-public imkerverein-prod-media-private imkerverein-prod-caddy-data imkerverein-prod-caddy-config imkerverein-prod-postgres
  # Marker lesen, ohne Secrets auszugeben; Inhalt muss exakt der Instanz-ID entsprechen
  docker run --rm --user 0:0 -v imkerverein-prod-media-public:/target --entrypoint sh "$APP_IMAGE" -c 'ls -la /target && cat /target/.imkerverein-instance'
  sh deploy/production/preflight.sh
  ```
  Lokal: `docker volume inspect imkerverein-dev_pgdata` (Labels `com.docker.compose.project=imkerverein-dev`).
- **Sichere Lösung:** Marker/Eigentümer gemäß [`INSTALLATION.md`](INSTALLATION.md) Schritt 1–2 setzen (nur bei ausdrücklicher Provisionierung/Wiederherstellung); keine Guards umgehen, keine fremden Volumes löschen. Lokal keine Volumes mit `docker volume rm` außer über `make reset CONFIRM=local-dev`.
- **Prüfung:** `preflight.sh` erfolgreich, Container starten ohne Guard-Fehler, Schreib-/Lesetest auf Medien mit App-Benutzer.

## 9. Uploads funktionieren nicht

- **Symptome:** HTTP 413, „zu groß“, Validierungsfehler für Bilder/PDF, Datei wird abgelehnt.
- **Wahrscheinliche Ursachen:** Überschreitung der Request-/Bild-/PDF-Grenzen (Caddy 5 MB Request, Browseroptimierung, serverseitige Bild-/Mediengrenzen), nicht erlaubter Dateityp (nur zulässige JPEG/PNG/WebP bzw. geprüfte PDFs), fehlender PDF-Validator `qpdf`/`prlimit` im Image, fehlende Berechtigung/MFA, Rechte auf Medienvolume.
- **Diagnose:**
  ```sh
  dc_local logs --tail=100 app
  dc_local exec -T app python src/manage.py audit_cms_media --check
  dc_local run --rm --no-deps -T app sh -c 'command -v qpdf; command -v prlimit'
  df -h
  ```
- **Sichere Lösung:** Datei verkleinern bzw. in unterstütztem Format (JPEG/PNG/WebP) hochladen, Grenzen nicht aufweichen, Berechtigungen/MFA prüfen; Medienrechte (Abschnitt 8) sicherstellen. Keine Validatoren entfernen oder Sicherheitsgrenzen abschalten.
- **Prüfung:** Upload erfolgreich, Datei erscheint im erwarteten Medienbereich, `audit_cms_media --check` ohne neue Fehler.

## 10. Fehlende Medien / `audit_cms_media`

- **Symptome:** Bilder/Dokumente fehlen, `audit_cms_media --check` meldet `missing`, Größenabweichung, ungültige Referenzen oder verwaiste Dateien; Backup/Restore bricht ab.
- **Wahrscheinliche Ursachen:** Medienvolume nicht korrekt gemountet/berechtigt, Restore unvollständig/inkonsistent, manuelle Dateiänderung, fehlerhafte Referenz, DB-/Medienstand unterschiedlich.
- **Diagnose:**
  ```sh
  dc_local run --rm --no-deps -T app python src/manage.py audit_cms_media
  dc_local run --rm --no-deps -T app python src/manage.py audit_cms_media --check
  dc_local run --rm --no-deps -T app sh -c 'ls -la /app/media/public /app/media/private'
  ```
  (Das Kommando ist rein lesend; löscht/ändert nichts.)
- **Sichere Lösung:** Ursache klären (Mount/Rechte/Backup). Bei Restore-Problem zuerst Ursache und gesicherte Ausgangslage prüfen; Backup/Restore-Verfahren gemäß [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md), nicht Dateien wahllos löschen. Verwaiste Dateien werden nur gemeldet, nicht automatisch gelöscht. Keine manuellen Datenbank-/Medienreparaturen ohne Freigabe.
- **Prüfung:** `audit_cms_media --check` erfolgreich; betroffene Medien im Browser/Download prüfbar.

## 11. Anmeldung und Passwort-Reset

- **Symptome:** Anmeldung schlägt fehl, Konto unbekannt/inaktiv, keine Reset-Mail, Reset-Link ungültig/abgelaufen.
- **Wahrscheinliche Ursachen:** falsches Passwort, Konto ohne verwendbares Passwort/inaktiv (Demo-Konten), abgelaufener/konsumierter Link, Rate-Limit, Produktion: Reset-Mail absichtlich deaktiviert, SMTP nicht implementiert, Mitgliedskonto nicht gebunden.
- **Diagnose lokal:**
  ```sh
  dc_local logs --tail=100 app worker mailpit
  make mail-status
  dc_local exec app python src/manage.py changepassword demo.anna@example.invalid
  ```
  Nur in isolierter lokaler Entwicklung und mit synthetischen Konten. Produktion: keine Reset-Mails; Ursache in Konfiguration/Freigabe, nicht per SMTP-Trick.
- **Sichere Lösung:** Lokal neues Testpasswort interaktiv setzen (kein festes Passwort, keine Shell-Historie), Einladungs-/Reset-Link in Mailpit prüfen (30 min Reset, Einladung 48 h lokal), Rate-Limit abwarten. Produktiv keine Reset-/Admin-Umgehung, offene Provisionierung/#73/#39 beachten.
- **Prüfung:** Anmeldung mit Testkonto erfolgreich; Link einmalig nutzbar; keine Tokens in Logs/Ausgaben.

## 12. MFA und Recovery

- **Symptome:** TOTP wird abgelehnt, Wiederherstellungscode ungültig, MFA-Einrichtung/Ersatz fehlerhaft, Sitzung abgelaufen.
- **Wahrscheinliche Ursachen:** Zeitabweichung/bereits genutzter Code (Replay-Schutz innerhalb 30 s), falsches Geheimnis/QR-Code nicht gescannt, Code verbraucht, Sitzung braucht erneute MFA-Bestätigung (z. B. Verwaltungsdelegation innerhalb von 2 Stunden), Recovery-Codes bereits verwendet.
- **Diagnose:** Keine Ausgabe von Seeds/Codes/QR! Lokal Logs prüfen (`dc_local logs --tail=100 app`), Konto-/MFA-Status über die vorhandene Kontooberfläche; Verwaltungsfunktionen nur mit lokalem synthetischem Konto.
- **Sichere Lösung:** Uhrzeit/Gerät prüfen, unbenutzten Wiederherstellungscode verwenden, neu anmelden und frische MFA-Bestätigung durchführen; kein Zurücksetzen per E-Mail und keine manuelle DB-Manipulation. Keine Screenshots/Weitergabe von QR-/Wiederherstellungscodes. Bei produktivem Verlust: Recovery-Prozess ist offen/#73.
- **Prüfung:** Anmeldung mit frischem TOTP/Recovery-Code, abgelaufene Sitzung erneut bestätigt.

## 13. Voller Datenträger

- **Symptome:** Schreibfehler, DB startet nicht/„no space left on device“, Upload-/Backup-Fehler, Container unhealthy.
- **Wahrscheinliche Ursachen:** Logs/Container-Layer/Images, Backups, Medien, PostgreSQL-WAL/DB, temporäre Testartefakte; Planwerte 75 % Warnung / 85 % kritisch.
- **Diagnose:**
  ```sh
  df -h
  make status
  docker system df -v
  make backup-list
  ```
- **Sichere Lösung:** Zuerst Ursache und belegte Volumes identifizieren; keine pauschalen `docker system prune`/`volume prune`- oder Löschbefehle (besonders nicht in Produktion). Große alte lokale Backups nur bewusst mit `make backup-prune KEEP=<n> CONFIRM=local-dev` reduzieren; Logs/Images gemäß Betriebsplan bereinigen (Host-Aufgabe); DB-/Medienwachstum klären. In Produktion Update/Backup fail-closed: erst Platz/Reserve sicherstellen; keine automatische Löschung rechtlich aufzubewahrender Daten.
- **Prüfung:** `df -h` wieder mit Reserve, Dienste healthy, Backups/Medien unversehrt.

## 14. Hohe Ressourcen / OOM

- **Symptome:** Langsamkeit, 502/Timeouts, Container-Restart mit `OOMKilled=true`, hoher RAM/Swap, CPU-Sättigung.
- **Wahrscheinliche Ursachen:** 1 vCPU/1 GiB-Zielgrenze, Summe der Produktionslimits 832 MiB, Lastspitzen/Uploads/begrenzte Batches, DB-Verbindungen, kein gemessener Produktionsnachweis; `Gunicorn`-Workerzahl/Threads.
- **Diagnose:**
  ```sh
  docker stats --no-stream $(dc_local ps -q)
  docker inspect --format '{{.Name}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' $(dc_local ps -q)
  free -h
  dc_local logs --tail=100 app worker db
  ```
  Produktion analog mit Produktions-Compose; `make benchmark-runtime` nur lokal mit isoliertem Projekt.
- **Sichere Lösung:** Keine ungemessene Lastoptimierung/Ressourcenreduktion; Logs/Jobs/Uploads begrenzen, verursachende Anfrage/Planer prüfen, Worker stoppen wenn nötig (Schreibpause beachten). Kapazität auf Zielumgebung messen (EPIC-11); keine Behauptung, dass 750 MiB erreicht sind. Bei OOM keine Limits blind erhöhen, sondern Ursache und Budget/VM-Freigabe durch Owner.
- **Prüfung:** Keine neuen OOMs/Restarts, Latenz/Erreichbarkeit stabil, Werte dokumentiert.

## 15. Backup-/Restore-Fehler

- **Symptome:** `make backup` bricht ab, `backup-verify` meldet Checksum/Missing, `restore` verweigert oder bricht ab, App bleibt gestoppt.
- **Wahrscheinliche Ursachen:** Medieninkonsistenz (`audit_cms_media --check`), fehlende/falsche lokale Volume-Labels, Symlink/ungültiger Pfad, fehlende Dateien, Prüfsummenabweichung, Backup ohne Mail-Fence-Tabelle/Trigger, Schemaabweichung, abgebrochener Restore ohne Sperrzeile, volle Platte.
- **Diagnose:**
  ```sh
  make backup-list
  make backup-verify BACKUP=backups/local-<...>
  dc_local run --rm --no-deps -T app python src/manage.py audit_cms_media --check
  dc_local run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state
  dc_local ps
  dc_local logs --tail=100 app db
  ```
- **Sichere Lösung:** Ursache beheben; bei inkonsistentem Ausgangsbestand zuerst Sicherung/Diagnose, dann kontrollierter Restore gemäß [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md). Keinen Symlink/ungültigen Pfad verwenden, keine Prüfsummen umgehen, keine Sperrzeile von Hand anlegen, keinen Worker/Mailpit vor Klärung starten. Bei Fehler bleibt App gestoppt; Wiederholung nur nach Ursachenklärung. `make reset`/`make restore` sind destruktiv und nur mit `CONFIRM=local-dev` und geprüftem Backup.
- **Prüfung:** `backup-verify` erfolgreich, `restore` erfolgreich, `migrate --check`/`audit_cms_media --check` ok, `mail-status` zeigt Sperre bis zur Freigabe, nur App gestartet.

## 16. Architektur-Build- oder Laufzeitfehler (AMD64/ARM64)

- **Symptome:** `exec format error`, Image-Architektur passt nicht zum Host, CI-Build auf falschem Runner, Cross-Arch-Restore-/Manifest-Fehler, „wrong architecture“ in Trivy/Release.
- **Wahrscheinliche Ursachen:** AMD64-Image auf ARM64-Host (oder umgekehrt), lokaler Image-Build/Import mit falscher Plattform, fehlender Multi-Arch-Manifest-Pull, Workflow-Code nicht praktisch gelaufen; CI prüft `uname -m` (`x86_64`/`aarch64`).
- **Diagnose:**
  ```sh
  uname -m
  docker image inspect <image> --format '{{.Architecture}}'
  docker buildx imagetools inspect <registry>/<image>:<tag>
  docker version
  ```
  (Die Release-/Multi-Arch-Images sind seit dem 22.12.2026 als private technische GHCR-Artefakte veröffentlicht, aber nicht produktionsfreigegeben; Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22). Lokal: `make check-images`/`make benchmark-runtime` bauen ausschließlich lokale Tags.)
- **Sichere Lösung:** Passende Images für die Host-Architektur verwenden (Produktion ARM64-Ziel, AMD64 alternativ); keine Architektur-Prüfungen oder CI-Gates umgehen; Cross-Arch-Restore erfolgt über logischen Dump/Restore, **nicht** durch Kopieren des PostgreSQL-Datenverzeichnisses. Workflow-/Runner-Änderungen nicht ohne Freigabe.
- **Prüfung:** `uname -m` und Image-Architektur passen, Container startet healthy, Restore-Smoke mit synthetischen Daten erfolgreich (Cross-Arch-Restore ist im CI-Code vorgesehen, aber bisher nicht praktisch nachgewiesen).

## Diagnose-Hinweise

- `make status` und `make logs` sind die ersten lokalen Anlaufstellen; `make check`/`make check-all` für Vorprüfungen.
- Niemals `.env`-Inhalte, Tokens, QR-/MFA-Codes, Wiederherstellungscodes oder echte Daten in Ausgaben kopieren. Logs sind token-redigiert, können aber personenbezogene/metadatenhaltige Inhalte enthalten.
- Keine `docker compose up`-Aufrufe an den Guards vorbei; keine manuellen DB-/Volume-Eingriffe als „Standardlösung“.
- Offene produktive Diagnose-/Runbook-Werkzeuge sind Teil von #73; bis dahin Produktion gesperrt.
