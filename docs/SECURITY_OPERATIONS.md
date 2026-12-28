# Sicherer Betrieb und Datenschutz

Dieses Dokument beschreibt **technische** Sicherheitsmaßnahmen und **betriebliche/organisatorische** Pflichten. Es enthält **keine pauschale DSGVO-Konformitätsbehauptung**. Die Anwendung ist noch nicht für den Produktivbetrieb freigegeben; rechtliche, organisatorische und vertragliche Pflichten (z. B. Verantwortliche Stelle, Verzeichnis der Verarbeitungstätigkeiten, Datenschutzinformationen, AVV, Lösch-/Aufbewahrungsmatrix) sind vor jedem Produktivbetrieb gesondert zu klären und freizugeben; die ungeprüften Entwürfe stehen unter [`rechtstexte/README.md`](rechtstexte/README.md). Grundlagen: [`SECURITY_CONCEPT.md`](SECURITY_CONCEPT.md), [`PRIVACY_CONCEPT.md`](PRIVACY_CONCEPT.md), [`../SECURITY.md`](../SECURITY.md), [`RELEASE_GATES.md`](RELEASE_GATES.md), [`OPERATIONS.md`](OPERATIONS.md).

**Technischer Pilot auf eigenem VPS (Owner-Freigabe 23.12.2026, #76):** Der Pilotstack enthält Mailpit, veröffentlicht es aber nicht öffentlich; die UI ist ausschließlich über `https://iv-brohltal.bunnybase.de/mail/` mit Caddy Basic Auth (Benutzer `imkerverein`) erreichbar, Mailpit erhält `MP_WEBROOT=/mail/` und `MP_ALLOWED_HOSTS=iv-brohltal.bunnybase.de`, der Host-Port bleibt an `127.0.0.1` gebunden. Der Deploy-Workflow nutzt den getrennten `deploy`-Benutzer (Docker-Gruppe), `VPS_KNOWN_HOSTS`/`StrictHostKeyChecking=yes`, kein Root-SSH, kurzlebiges GHCR-`GITHUB_TOKEN` und keine Secrets in Logs; Details in [`INSTALLATION.md`](INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23) und [`ADMINISTRATION.md`](ADMINISTRATION.md#8-pilot-deployment-auf-eigenem-vps). Es bleibt ein technischer Pilot ohne Produktionsfreigabe, Live-SMTP, Zahlungen oder Offsite-Backup; G1–G5a/G5b und unabhängiger Review bleiben offen.

## 1. Sichere Serverkonfiguration

Zielumgebung (Planung, nicht praktisch validiert): Linux (Debian 13 minimal), 1 vCPU, 1 GiB RAM, 30 GB SSD, netcup VPS pico, deutscher Standort. 1–2 GiB Swap dienen nur als Notreserve, nicht als normale Kapazität.

- **Minimale Angriffsfläche:** Nur Caddy, App/Gunicorn, Worker und PostgreSQL (Compose) laufen. Kein Redis, Celery, Kubernetes, separates SPA oder vollständiger Monitoring-Stack. Keine Entwicklungsdienste (Mailpit, Demo-Seeds, Payment-Mock) in Produktion.
- **Host-Härtung:** Betriebssystem- und Container-Updates zeitnah einspielen; unnötige Dienste/Ports entfernen; SSH auf Schlüssel-Authentifizierung, eingeschränkte Quellen und minimale Rechte beschränken („restricted SSH“ laut [`OPERATIONS.md`](OPERATIONS.md)). Die konkrete Host-Härtung, Firewall, systemd-/Docker-Autostart-Konfiguration ist **nicht** im Repository umgesetzt und vor Produktivbetrieb zu dokumentieren/prüfen.
- **Least Privilege:** Anwendungscontainer laufen als UID/GID `10001`, mit `no-new-privileges` und `cap_drop: [ALL]`; nur Caddy erhält `NET_BIND_SERVICE` und bindet unprivilegierte Ports. PostgreSQL nutzt den offiziellen Entrypoint mit Guard; App-Rolle ist eine dedizierte Nicht-Superuser-Rolle.
- **Docker-Socket:** Zugriff auf den Docker-Socket ist root-äquivalent. Nur berechtigte Betreiber; lokal verweigert `dev.sh` Remote-Kontexte und nutzt nur `unix:///var/run/docker.sock`. Keine Images auf dem VPS bauen; Builds erfolgen in CI.
- **Trennung der Umgebungen:** Getrennte Compose-Projekte/Volumes für Dev, Test und Produktion; lokale Daten/Seeds/`.env` nie in Produktion übernehmen. Produktionsvolumes sind extern bereitgestellt; fehlende/falsche Identitäten verweigern den Start.

## 2. HTTPS, Ports und Firewall

- **Ports:** Nur Caddy veröffentlicht TCP 80, TCP 443 und UDP 443. App, Worker und PostgreSQL veröffentlichen **keinen** Port; die DB liegt im internen Netz `backend`, App/Worker sind nicht direkt erreichbar. SSH nur eingeschränkt (Host-/Firewall-Sache, nicht im Repo).
- **TLS:** Caddy terminiert HTTPS für `DOMAIN` und verwaltet Zertifikate automatisch (Caddyfile `deploy/caddy/Caddyfile`, `admin off`, Request-Limit 5 MB, Reverse Proxy auf `app:8000`). Zertifikatszustand liegt im Volume `imkerverein-prod-caddy-data`; vor Verlust schützen (Backup/Neuausstellung). HSTS ist laut [`SECURITY_CONCEPT.md`](SECURITY_CONCEPT.md) erst nach Validierung zu aktivieren; die praktische TLS-/Domain-/ACME-Prüfung steht aus.
- **Proxy-Vertrauen:** `DJANGO_TRUST_PROXY=1` und `SECURE_PROXY_SSL_HEADER` nur hinter dem kontrollierten Caddy setzen; niemals bei direkt exponierter App. Cookies sind in Produktion (`DEBUG=0`) `Secure`/`HttpOnly` mit `SameSite=Lax`; die HTML-Richtlinie wird als `Content-Security-Policy` erzwungen (PDF-Antworten behalten ihre strengere Sandbox-CSP). Die CSP-Browserqualifikation wurde am 2026-12-28 lokal auf synthetischem Stack für öffentliche Seiten, Anmeldung/MFA, Dashboard, CMS-Editor (Text/Bild/Entwurf) sowie Theme-/Identitätsseiten auf Desktop und 360 px ohne CSP-Verstoß oder Layoutüberlauf durchgeführt; die übergreifende Editor-E2E-/Screenreader-Qualifikation bleibt als Abnahmepunkt dokumentiert; keine pauschalen Ausnahmen für Inline-Skripte.
- **Firewall:** Eingehend nur TCP 80/443, UDP 443 und eingeschränktes SSH; ausgehend nur benötigte Ziele (Updates/Registry/ACME; kein Mailversand aktiv). Firewallregeln gehören in das freigegebene Host-Konzept und sind nicht im Repo.

## 3. Passwörter, Secrets und Schlüssel

- **Keine Secrets im Repo:** Keine `.env`, keine Passwörter, Tokens, privaten Schlüssel, echten Mitglieds-/Zahlungsdaten in Code, Git, Issues, Logs, Fixtures, Screenshots, Docker-Artefakten oder Agentenaufträgen. Gitleaks und Secret-Regeln prüfen lokal/CI; Verstöße vertraulich melden.
- **Geschützte Laufzeitkonfiguration:** Produktive Variablen (`.env.production`) außerhalb Git mit Rechten `0600`; Werte nicht ausgeben. `.env.production.example` ist nur eine leere Planungsvorlage. Ein externer Secretstore/Key-Management ist nicht implementiert; vor späterem Betrieb klären.
- **Schlüsseltrennung:** `DJANGO_SECRET_KEY` (Sessions/Signierung/verschlüsselte Outbox) und `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` (Berichtsnachweise) sind unabhängig. Der HMAC-Schlüsselring ist streng formatiert (`id:64-kleinhex`, komma-separiert; erster Eintrag signiert, alle prüfen); Rotation ergänzt einen neuen aktiven Eintrag an Position 1 und behält alte IDs zum Prüfen. Kein Schlüssel in DB, Audit oder Logs. Custody, verschlüsselte Sicherung und Wiederherstellung des Schlüsselrings sind laut [`OPERATIONS.md`](OPERATIONS.md) **noch nicht qualifiziert**; Produktion/Restore mit #96-Nachweisen bis Owner-Freigabe gesperrt. Lokale Entwicklung erzeugt eigene synthetische Schlüssel.
- **Passwörter:** Argon2id (Django-Defaults, transparente Upgrade-Pfade für Alt-Hashes); keine Standard-/Demo-Passwörter in Produktion. Passwort-Reset-Links 30 Minuten gültig, einmalig; keine automatische Anmeldung nach Reset; alte passwortgebundene Sitzungen werden ungültig. Produktiver Reset-Versand ist deaktiviert.
- **Rotation/Notfall:** Bei Verdacht auf Kompromittierung Sitzungen/Zugänge widerrufen, betroffene Secrets/Schlüssel rotieren (mit Fallback-/Prüfpfaden alt erhaltener Daten), Backup-/Recovery-Schlüssel getrennt prüfen, Vorgang dokumentieren. Keine echten Zugangsdaten in Tickets weitergeben.

## 4. Authentifizierung, MFA und Autorisierung

- **Deny by default:** Serverseitige Rollen- und Objekt-Autorisierung für alle Views/APIs/Exporte/Medien/Feeds; zentrale Policy, keine clientseitige Rechteentscheidung, kein nativer Django-Admin-Bypass. `/admin/` ist absichtlich nicht eingebunden (404).
- **MFA:** TOTP + einmalige Wiederherstellungscodes; verschlüsselte Seeds, Replay-Schutz je 30-s-Intervall, Re-Authentifizierung mit Passwort/frischem Faktor für Ersetzen/Abmelden anderer Sitzungen; Verwaltungsdelegation und sicherheitskritische Aktionen verlangen kürzlich bestätigte MFA (2 Stunden; globales Frischefenster gemäß Owner-Entscheidung 2026-12-28). Kein MFA-Reset nur per E-Mail. QR-Codes, Seeds und Wiederherstellungscodes niemals teilen oder abbilden.
- **Rollen/Delegation:** Feste serverseitige Rechtecodes; editierbare Rollen, Einzelrechte, Befristung, Delegation, Audit; Schutz der letzten Recovery-Autorität und gegen Selbst-Eskalation. Recovery-Administratoren/-Konten getrennt behandeln. Der erste Recovery-Administrator kann nach ausdrücklicher Aktivierung von `IMKERVEREIN_OPERATIONS_ENABLED=1` interaktiv über `ops.sh bootstrap-admin` (`bootstrap_recovery_admin`) eingerichtet werden; die vollständige produktive Konto-/Mitgliedsbindung, Rollenfreigabe und Datenschutzprozesse sind offen (#39/#73/#77-prep); lokal ist die Rollenverwaltung auf `config.settings_dev` + `@example.invalid` begrenzt.
- **Sitzungen/Rate-Limits:** 8 Stunden Inaktivität (gleitende Sitzung, `SESSION_SAVE_EVERY_REQUEST=True`), Ende beim Schließen des Browsers; abgelaufene Sitzungen auf geschützten Seiten unter `/konto/` und `/verwaltung/` werden mit Hinweis auf die Anmeldung umgeleitet, unberechtigte Aufrufe ohne Sitzung bleiben 403; persistente PostgreSQL-Zähler für Login/Reset/Bestätigung; Rate-Limits und Kontenstatus wirken vor privilegierten Aktionen. In Produktion ist die tatsächliche Abuse-/Proxy-Konfiguration vor Go-live zu prüfen.

## 5. Datenbank nicht öffentlich

- PostgreSQL 17 hat in Produktion keinen veröffentlichten Port und liegt im internen Compose-Netz `backend`; App/Worker erreichen sie intern.
- `postgres-guard.sh` verweigert Start bei fehlendem/falschem `PG_VERSION` (nur `17`) oder unerwarteter Cluster-ID (`POSTGRES_SYSTEM_IDENTIFIER`). Der Guard verhindert versehentliche Neuinitialisierung; Provisionierung ist ein separater, freigegebener Vorgang.
- Dedizierte Nicht-Superuser-App-Rolle mit minimalen Rechten; getrennte administrative/Recovery-Zugänge außerhalb der App; keine echten DB-Zugangsdaten in Repo/Logs. Keine manuellen Schemaänderungen am Migrationsverlauf.
- PostgreSQL-Major 17 wird beibehalten; ein Major-Wechsel ist separat zu planen/prüfen (Kollation/Backup/Restore, alte Daten behalten).

## 6. Admin-/Betreiberzugänge und minimale Rechte

- Getrennte Konten je Person, keine geteilten Zugänge, minimale Rollen/Rechte, MFA für alle privilegierten Konten, zeitnaher Entzug bei Amtsende/Austritt.
- Betreiber-/Serverzugänge (SSH, Hosting, Docker, DNS, GHCR, Backup) nur für erforderliche Personen, mit MFA/SSH-Schlüsseln wo möglich und getrennt von Anwendungskonten. Anzahl und Berechtigungen regelmäßig prüfen.
- **Lücken:** Produktive Admin-/Recovery-Konten und ein freigegebener Erst-/Recovery-Prozess fehlen; die native Admin-Oberfläche ist deaktiviert. Keine Ad-hoc-Superuser- oder Demo-Rollenvergabe in Produktion. Übergabe siehe [`ADMINISTRATION.md`](ADMINISTRATION.md).

## 7. Backups und Aufbewahrung

- Produktive Backups müssen verschlüsselt, offsite, mit getrennten Zugangsdaten/Schlüsseln, getesteter Wiederherstellung und definierter Retention erfolgen; Backup-Alter/-Fehler sind zu überwachen. Details und Grenzen: [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md), [`MONITORING.md`](MONITORING.md).
- Lokale Backups (`backups/`) enthalten nur synthetische Daten, sind gitignored und nicht für Produktion. `make backup-prune`/`restore`/`reset` sind destruktiv und nur lokal mit `CONFIRM=local-dev`.
- Backups enthalten personenbezogene Daten, solange sie aufbewahrt werden; Löschfristen und Rotation müssen die Datenschutz-/Löschmatrix abbilden. Gelöschte Daten in älteren Backups sind bei Restore zu berücksichtigen (erneute Löschung/Widerruf).

## 8. Updates und Abhängigkeiten

- Abhängigkeiten sind gepinnt (uv.lock, Digest-/SHA-Pins), SBOMs/Scans in CI; Renovate nur gehostet für dieses Repository, kein Renovate-/Build-Runner auf dem VPS. Sicherheitsupdates bevorzugen; Automerge ist deaktiviert, bis ein fail-closed Merge-Gate belegt ist ([`adr/0007-low-maintenance-updates.md`](adr/0007-low-maintenance-updates.md)).
- Release/Produktion bleiben freigabepflichtig: Der vollständige Multi-Arch-Lauf, die strenge Qualifikation (`release_ready=true`) und die private GHCR-Publikation der drei Images sind für `main` `fe510e2` am 22.12.2026 technisch nachgewiesen (Run 51185397579, Digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22)); unabhängiger Review, G4/#141/#96, #73, G5a/G5b und Produktionsfreigabe stehen weiterhin aus. Owner entscheidet allein über dokumentierte CVE-Restrisiken mit Frist; keine autonome Risikoakzeptanz ([`SECURITY_FINDINGS_REVIEW.md`](SECURITY_FINDINGS_REVIEW.md)).
- Updates nur nach Backup, Migrationsprüfung, Review und Gates; keine ungeprüften Major-/Runtime-/DB-Major-Sprünge; keine kostenpflichtigen Dienste/Quoten ohne Freigabe.

## 9. Umgang mit Sicherheitsmeldungen und Vorfällen

- **Meldung:** Sicherheitsprobleme vertraulich gemäß [`../SECURITY.md`](../SECURITY.md) melden (privater Kanal/GitHub Vulnerability Reporting, falls verfügbar); **nicht** öffentlich als Issue/PR/Diskussion. Nur notwendige Angaben mit synthetischen Reproduktionsdaten; keine echten Zugangsdaten, Secrets oder personenbezogenen Daten in Meldungen/Screenshots.
- **Reaktion (Vorschlag, kein automatisiertes Runbook):** Meldung vertraulich aufnehmen und bestätigen; Schwere/Reichweite bewerten; betroffene Systeme sichern/isolieren (z. B. Worker/SMTP stoppen, Zugriff begrenzen); redigierte Logs/Zeitstempel sichern; betroffene Sitzungen, Passwörter, Secrets und HMAC-Schlüssel bewerten/rotieren; Integrität prüfen und ggf. verifizierten Backup-Stand wiederherstellen; Fix testen und freigeben; Vorfall dokumentieren.
- **Meldepflichten:** Datenschutzrechtliche/vertragliche Meldepflichten (z. B. Aufsicht/Betroffene) werden **nicht** von der Anwendung geprüft und müssen vom Betreiber/Verantwortlichen anhand der konkreten Umstände beurteilt werden (keine Rechtsberatung). Keine öffentlichen Details vor abgestimmter Behebung.
- Dieses Projekt ist ein Vereinsprojekt ohne zugesicherte SLA (siehe [`../SECURITY.md`](../SECURITY.md)).

## 10. Personenbezogene Mitgliederdaten

- **Testdaten:** Im Repository und in lokalen/Test-Umgebungen ausschließlich synthetische Daten (`@example.invalid`, Demo-Daten); keine echten Mitglieder-, Zahlungs- oder Produktionsdaten. Entdeckte echte Daten nicht weiterverbreiten, nicht in Tickets kopieren, gemäß [`../SECURITY.md`](../SECURITY.md) melden.
- **Produktive Verarbeitung:** Erst nach G2/G5a, bestätigtem Datenumfang, Datenschutzprüfung, Berechtigungen und AVV. Zweckbindung, Datenminimierung, Rechtsgrundlagen pro Zweck und Aufbewahrung sind im [`PRIVACY_CONCEPT.md`](PRIVACY_CONCEPT.md) als Entwurf beschrieben. Keine Standortdaten von Bienenständen ohne gesonderten Zweck.
- **Öffentliche Profile/Fotos:** Globale Freigabe standardmäßig aus, nur ausdrücklich freigegebene Felder, gemeinsame Projektion, Widerruf und Audit; externe Suchmaschinen-Caches können nicht sofort garantiert gelöscht werden. Keine privaten Adressen, Mitgliedsnummern, Beitrags-/Bankdaten öffentlich.
- **Datenexport/-löschung (nur soweit vorhanden):** Lokal existieren fachliche Export-/Importfunktionen (z. B. Mitglieder-CSV/-PDF, Finanzexporte) und Berichts-/Auditfunktionen; diese sind nicht für Produktion freigegeben. Ein vollständiger, freigegebener Auskunfts-/Löschprozess einschließlich Dateien/Backups/Rotation ist **nicht** implementiert und laut [`PRIVACY_CONCEPT.md`](PRIVACY_CONCEPT.md) vor Go-live festzulegen. `audit_cms_media` meldet nur, es löscht nichts; es gibt keine Produktions-Löschautomatik. Löschungen/Widerrufe nach einem Restore erneut anwenden.

## 11. Logs, Redaktion und Diagnosedaten

- **Gunicorn (Produktion):** Access-Logformat `"%(m)s %(s)s %(L)s"` (Methode, Status, Latenz) ohne Pfad, Query, Header – vermeidet Reset-Token im Log.
- **Django:** Handler/Filter redigieren Reset-/Einladungs-/E-Mail-Wechsel-/Bewerbungs-Tokenpfade, Termin-/Portal-Suchqueries und Kalender-Feed-Tokens; Logger `django.server`, `django.request`, `website.media` konfiguriert.
- **Caddy:** JSON-Logformat mit Filter für `request>uri` und `request>headers>Referer`; Query-Strings und Token-Pfade werden redigiert; `admin off`.
- **Worker/Container:** Logs auf stdout/stderr. Im Produktions-/Dev-Compose ist keine automatische Logrotation im Repository konfiguriert; die Pilot-Compose begrenzt `json-file` auf `max-size: 10m`/`max-file: 3`. Host-/Betriebsrotation und Aufbewahrung sind zu konfigurieren. Keine Ausweitung der Protokollierung von Tokens/Passwörtern/Inhaltsdaten; bei Diagnose nur minimierte/redigierte Ausschnitte teilen.
- Keine Gewähr, dass Logs keinerlei personenbezogene Daten enthalten (z. B. Zugriffszeiten/Metadaten); Zugriff beschränken und Aufbewahrung definieren.

## 12. Verantwortlichkeiten und technische vs. organisatorische Maßnahmen

Der **Betreiber** (Verein/Vorstand und beauftragte Personen) ist für den sicheren Betrieb verantwortlich. Die Software liefert technische Bausteine, ersetzt aber keine organisatorischen, rechtlichen oder vertraglichen Maßnahmen.

| Thema | Technische Funktion/Stand | Organisatorische/rechtliche Pflicht des Betreibers |
|---|---|---|
| Zugriff | Rollen-/Objekt-Policy, MFA, Sitzungsschutz, Rate-Limits (lokal/Sandbox; produktive Adapter offen) | Verantwortliche Stelle benennen, Berechtigungskonzept, Zugriffsprüfung, MFA-Pflicht durchsetzen, Konten zeitnah entziehen |
| Datenschutz | Minimierte Felder, Opt-in-Profilprojektion, Audit, Redaktionsfilter | Datenschutzinformation, Verarbeitungsverzeichnis, Rechtsgrundlagen, Lösch-/Aufbewahrungsmatrix, Betroffenenrechte/Auskunft/Löschung, AVV mit Hosting/Backup |
| Hosting | Härtungsbausteine in Containern, interne Netze, Guards (Host-Härtung nicht im Repo) | Serverauswahl/-vertrag, Firewall/SSH, Patchprozess, Standort/AVV, Zugriffskontrolle |
| TLS/Domain | Caddy-Konfiguration und ACME-Zustand | DNS-/Domainverwaltung, Erneuerung überwachen, Zertifikatsverlust-Backup |
| Backups | Lokale synthetische Werkzeuge; produktiv keine Automatik | Verschlüsseltes Offsite-Backup, getrennte Credentials/Schlüssel-Custody, Retention, Restore-Drills, Kostenfreigabe |
| Schlüssel/Secrets | Getrennte HMAC-Schlüssel, Fallbacks, Build-only-Wert | Secret-Aufbewahrung/Übergabe, Rotation, Custody und Wiederherstellung (#96) |
| Updates | Pins, SBOMs, Scans, Renovate-Konfiguration | Freigaben/Gates, Update-Fenster, CVE-Risikoentscheidung durch Owner, kein ungeprüftes Deployment |
| Vorfälle | Logs/Redaktion, fail-closed Guards | Erkennung, Bewertung, Meldepflichten, Kommunikation, Wiederherstellung, Nachbereitung |
| E-Mail/Zahlungen | Live-SMTP/Provider derzeit nicht implementiert/gesperrt; lokal Mailpit/Mock | Spätere Freigabe, Verträge/AVV, Missbrauchs-/Zahlungsregeln, Kommunikationskanäle |

Zusätzliche Hinweise für Übergabe und laufenden Betrieb: [`ADMINISTRATION.md`](ADMINISTRATION.md), [`MONITORING.md`](MONITORING.md), [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).
