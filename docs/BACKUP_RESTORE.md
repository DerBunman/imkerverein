# Backup, Restore und Notfallwiederherstellung

Dieses Dokument beschreibt das Backup-/Restore-Konzept für den lokalen synthetischen Betrieb und die **vorbereiteten, noch gesperrten** produktiven Anforderungen. Grundlagen: [`OPERATIONS.md`](OPERATIONS.md), [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md), [`RELEASE_GATES.md`](RELEASE_GATES.md), [`adr/0021-calendar-history-and-mail-fence.md`](adr/0021-calendar-history-and-mail-fence.md).

> **Status:** Lokale Backup-/Restore-Werkzeuge sind für **ausschließlich synthetische Daten** implementiert. Für #73 existieren zusätzlich `deploy/production/ops.sh` (verschlüsseltes Backup/Verify/Deploy/Restore/Rollback/Smoke) und `deploy/production/backup_crypto.py` (OpenSSL AES-256-CBC, PBKDF2/HMAC-SHA256, Manifest); sie wurden nur isoliert/synthetisch mit lokalen Test-Images und temporären Volumes geprüft. Produktive Offsite-Transport-/Retention-/Reconciliation-Automatik, Schlüssel-Custody #96 und Zielhost-Restore sind **nicht praktisch validiert** und freigabepflichtig. Volumes oder Host-Snapshots sind **kein** Backup.

## 1. Welche Daten müssen gesichert werden?

| Datenbestand | Ort / Volume | Sichern? | Hinweise |
|---|---|---|---|
| PostgreSQL 17 | Volume `imkerverein-prod-postgres`, PGDATA `/var/lib/postgresql/data` | **ja** | Enthält Mitglieder, Rollen, Inhalte, Finanzen, Audit, Outbox-Metadaten, Sessions (sitzungsspezifisch), Quarantänezustand. Konsistenter logischer Dump pro Lauf. |
| Private Medien | Volume `imkerverein-prod-media-private`, `/app/media/private` | **ja** | Geschützte Dokumente, Profil-/CMS-Medien usw. |
| Öffentliche Medien | Volume `imkerverein-prod-media-public`, `/app/media/public` | **ja** | Öffentliche CMS-/Theme-Medien. |
| Caddy-Zustand/Konfiguration | Volumes `imkerverein-prod-caddy-data` (`/data`) und `imkerverein-prod-caddy-config` (`/config`) | **ja** (mindestens ACME-/Zertifikatszustand; Neuausstellung ist möglich, aber rate-limitiert) | `deploy/caddy/Caddyfile` ist codegesteuert im Repo (read-only) und kein Backup-Datenbestand. |
| Bereitstellungskonfiguration und Secrets | `.env.production` außerhalb Git, Host-/Deployment-Konfiguration, Compose-Dateien/Guards/Images-Referenzen | **ja, getrennt und sicher** | Verschlüsselt und getrennt von den Anwendungsdaten aufbewahren; enthält Secrets. Ohne passende Konfiguration ist ein Restore unvollständig. |
| HMAC-Schlüsselring (`DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS`) | eigenständiges Secret/Custody | **ja, separat verschlüsselt** | Unabhängig von `SECRET_KEY`, Sessions, MFA und Mailverschlüsselung. Ohne passenden Schlüssel sind #96-Nachweise/ alte Digests nicht prüfbar; kein Ersatzschlüssel, keine Neuberechnung. Custody/Recovery-Verfahren sind laut [`OPERATIONS.md`](OPERATIONS.md) **noch nicht qualifiziert**; Produktion/Restore mit #96-Nachweisen bis Owner-Freigabe gesperrt. |
| Installationsversion und Metadaten | Git-Commit/Tag, Anwendungsversion (`0.1.0`), Image-Digests, `IMKERVEREIN_INSTANCE_ID`, `POSTGRES_SYSTEM_IDENTIFIER`, PostgreSQL-Major 17 | **ja** | Ermöglicht Zuordnung von Backup zu Code/Schema/Instanz und korrekte Wiederherstellung. Keine Git-Tags/Produktionsfreigabe; technische GHCR-Digests siehe [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22). |
| Nicht sichern (wiederherstellbar/flüchtig) | statische Dateien (`/app/staticfiles`, im Image gebaut), Container-Dateien, Caches, temporäre Uploads/Temp-Verzeichnisse, `local-data/`-Testartefakte (nur lokal, kein Produktivbestand), lokale `backups/` als Produktionsquelle | nein | Images werden aus freigegebenen Digests neu bezogen; Caches/Logs sind keine Autoritätsdaten. |

Datenschutz: Backups können personenbezogene Daten enthalten. Aufbewahrung, Löschung und Zugriff müssen der Datenschutz-/Löschmatrix entsprechen (siehe [`PRIVACY_CONCEPT.md`](PRIVACY_CONCEPT.md) und [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md)). Keine echten Daten in lokale Testbackups.

## 2. Konsistenz DB/Medien

- Vor jedem Backup und jeder Migration/Restore: **Worker stoppen** und **Schreibpause** für die App sicherstellen (App stoppen bzw. Maintenance). Ein Backup mit laufenden Schreibzugriffen kann inkonsistent sein.
- Lokal erledigt `make backup` das automatisch (stoppt `worker` und `app`, prüft die CMS-Medienkonsistenz, erstellt Dump und Medienarchiv). DB und Medien sind dennoch **nicht gemeinsam atomar**: Änderungen zwischen den Schritten sind nicht ausgeschlossen; die lokalen Abläufe validieren Archive und Medienkonsistenz, ersetzen aber kein transaktionsübergreifendes Backup.
- Produktiv ist ein konsistenter, verifizierter Ablauf mit Schreibpause und Worker-Stopp Teil von #73. Ein frisches verschlüsseltes Offsite-Backup muss vor Migrationen erstellt und verifiziert werden; bei Fehler Abbruch.

## 3. 3-2-1-Orientierung und produktive Anforderungen (vorbereitet)

Empfohlene Ausrichtung, noch nicht implementiert/abgenommen:

- **3 Kopien** (Original + 2 Backups), **2 unterschiedliche Medien/Systeme**, **1 Offsite** außerhalb des Servers und nicht nur bei GitHub/auf demselben VPS.
- **Verschlüsselung:** Verschlüsselung der Backups at rest mit getrennt verwahrten Schlüsseln; getrennte Zugangsdaten für Backup-Ziel und Server; Recovery-Schlüssel nicht auf demselben Server wie das Backup. Kein Schlüssel im Repository.
- **RPO/RTO (Empfehlung):** bestehendes Ziel aus [`OPERATIONS.md`](OPERATIONS.md) ist **RPO 24 h / RTO 4 h** als Vorschlag, nicht als Garantie. Vor Produktivstart messen und mit Vorstand/Verantwortlichen festlegen.
- **Retention/Rotation:** Aufbewahrungsdauer, Anzahl und Löschung vor Launch festlegen; rechtliche Aufbewahrungspflichten und Datenschutzlöschung (auch in Backups) berücksichtigen. Lokal `backup-prune` ist nur eine synthetische Komfortfunktion (Default 7), keine Produktions-Retention.
- **Integritätsprüfung:** Prüfsummen, Restore-Tests vor Launch und quartalsweise, Stichproben; ein fehlgeschlagenes Backup blockiert Releases/Migrationen. Lokal: `make backup-verify` prüft Prüfsummen, `pg_restore --list` und Medienarchiv, ist aber **kein Test-Restore**.
- **Logging und Fehlerbenachrichtigung:** Backup-Start/-Ende, Ergebnis, Größe, Alter und Fehler protokollieren und einer Person/einem Kanal zuweisen. Im Repository gibt es **keine** Backup-Automatik, kein Alter-/Fehlerdashboard und keine Benachrichtigung; vor Produktivstart manuell/extern organisieren.
- **Schutz vor Überschreiben:** Versionierte/immutable oder append-only Ablage bzw. getrennte Credentials ohne Löschrechte; versehentliches Löschen/Überschreiben verhindern. Keine Produktions-Backups im selben Volume wie die Datenbank/Medien.
- **Datenschutzgerechte Löschung:** Löschfristen für Backups, kontrollierte Rotation und dokumentierter Prozess; gelöschte/berichtigte Datensätze können in älteren Backups fortbestehen, bis die Retention greift. Nach einem Restore müssen zwischenzeitliche Löschungen/Widerrufe erneut angewandt werden (Reconciliation).
- **Kosten:** Offsite-Speicher, Traffic und ggf. Verschlüsselung sind zusätzliche wiederkehrende Kosten und benötigen Freigabe.

## 4. Lokale Backup-/Restore-Befehle und Grenzen

Alle Befehle laufen über `make`/`deploy/dev/dev.sh`, verwenden ausschließlich `imkerverein-dev`-Volumes/Projekt und **nur synthetische Daten**. Direkte Compose-Befehle umgehen die Guards; nicht verwenden. Backups liegen unter `backups/local-<UTC>-<random>/` (gitignored) mit `database.dump`, `media.tar`, `SHA256SUMS`.

| Befehl | Wirkung | Einschränkungen / Sicherungen |
|---|---|---|
| `make backup` | Prüft lokale Volume-Labels, startet DB, stoppt `worker` und `app`, prüft `audit_cms_media --check`, erstellt `pg_dump -Fc`, Medienarchiv (`public`, `private`), validiert Dump/Archiv, schreibt `SHA256SUMS`, startet danach über `start_stack` (nur bei freiem Mail-Gate). | Nur lokal/synthetisch; keine Verschlüsselung, keine Offsite-Kopie, keine Retention, kein Test-Restore; DB/Medien nicht atomar; bricht bei inkonsistenten Medien ab. |
| `make backup-verify [BACKUP=backups/local-...]` | Prüft Prüfsummen (`cmp`), `pg_restore --list` und Medienarchiv-Validierung. Ohne `BACKUP` neuestes `local-*`-Verzeichnis. | **Kein** vollständiger Restore-Test; prüft keine Datenbankinhalte/Anwendungsfunktion; nur Pfade unter `backups/local-*`, keine Symlinks. |
| `make backup-list` | Listet lokale `local-*`-Backups nach Zeit absteigend mit Größe und Pfad. | Nur lokale Verzeichnisse; keine Alterswarnung/Statusüberwachung. |
| `make backup-prune KEEP=7 CONFIRM=local-dev` | **Destruktiv:** löscht ältere `backups/local-*`-Verzeichnisse bis auf die neuesten `KEEP` (Default 7, positive Ganzzahl ≥ 1); Schutz gegen Nicht-Lokal-Pfade/Symlinks. | Verlangt `CONFIRM=local-dev`; unwiderruflich; **niemals** in Produktion; vorher `make backup-list`. |
| `make restore BACKUP=backups/local-... CONFIRM=local-dev` | **Destruktiv:** prüft Bestätigung, Pfad (kein Symlink, unter `backups/local-*`), Dateien, SHA256, Dump-Liste und Medienarchiv; erstellt vorher eine Recovery-Sicherung des aktuellen Zustands (startet dabei keine Dienste), stoppt `worker`, `app`, `mailpit`; verlangt im Archiv genau eine Tabelle `notifications_restorequarantine` und Trigger `notifications_mail_fence`; führt `pg_restore --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges` aus; prüft `migrate --check`; stellt Medien wieder her; prüft `audit_cms_media --check`; aktiviert Restore-Quarantäne (`mail_outbox --quarantine-restored`) und verlangt Zustand `blocked`; startet danach **nur** `app`. | Nur **schemagleiche** synthetische Archive; `pg_restore --clean` ersetzt nur im Dump enthaltene Objekte, nicht beliebige zusätzliche Tabellen; DB/Medien nicht atomar; kein automatischer Mail-Wiederanlauf; Worker/Mailpit bleiben gestoppt. |
| `make reset CONFIRM=local-dev` | **Destruktiv:** stoppt/entfernt lokalen Compose-Stack und löscht ausschließlich die geprüften lokalen Volumes `imkerverein-dev_pgdata`, `...media_public`, `...media_private`. `.env`-Prüfung verhindert fremde DB-Identität. | Verlangt `CONFIRM=local-dev`; nur lokal; keine Produktionsvolumes; keine Docker-Prune-Befehle; danach `make init`/`make up` nötig. |

### Mail-Sperre nach Restore/Upgrade

Nach erfolgreichem lokalem Restore ist der Versand gesperrt (`make mail-status` zeigt Sperrzeitpunkt). Alte `pending`/`sending`/`dead/connect`-Aufträge werden als unklar markiert und Nutzdaten entfernt, um Replay zu verhindern. Vor Wiederanlauf müssen die verantwortlichen lokalen Betreiber Vorgänge/Annahmen/Kalenderstapel/Völker-/Beitragsmeldungen und Erinnerungen außerhalb des Portals abgleichen. Erst danach:

```sh
docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml \
  exec -T app python src/manage.py mail_outbox --clear-restore-quarantine --confirm-reviewed '<Zeitstempel aus make mail-status>'
make up
```

Die Bestätigung gilt nur für die aktuelle Sperre; keine Zeile von Hand erzeugen. Details: [`LOCAL_DEVELOPMENT.md`](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade) und [`adr/0021-calendar-history-and-mail-fence.md`](adr/0021-calendar-history-and-mail-fence.md). Produktiv ist zusätzlich eine externe Reconciliation nach #73 zwingend; bereits an SMTP übergebene Nachrichten sind nicht rückholbar.

## 5. Produktive Sicherung (Skripte vorhanden, nur synthetisch validiert, gesperrt)

`deploy/production/ops.sh` implementiert mit exklusivem `flock`, Worker-/App-Stopp als Write-Pause, PostgreSQL-Dump, Medien-/Caddy-Archiv, Manifest und OpenSSL-Verschlüsselung (AES-256-CBC/PBKDF2/HMAC-SHA256) ein verschlüsseltes Backup samt sofortiger HMAC-/Plaintext-Verifikation; `BACKUP_DEST` ist ein separat eingehängtes Offsite-Ziel, `BACKUP_PASSPHRASE_FILE` liegt außerhalb Repo/Backup mit Modus 0400/0600. `ops.sh restore` verifiziert und stellt DB/Medien/Caddy wieder her, prüft Schema/Medien, aktiviert die Mail-Restore-Sperre und startet nur App/Caddy (Worker bleibt gestoppt). `ops.sh rollback` erlaubt nur schema-kompatible Image-Rückkehr; sonst Abbruch. Details und synthetischer Nachweis: [`../deploy/production/README.md`](../deploy/production/README.md).

Vor einer Freigabe bleiben dennoch mindestens folgende Punkte offen (Teil von #73/#96):

1. Externe Offsite-/Transport-Credentials, Verschlüsselungs-/Recovery-Schlüssel-Custody, Retention/Löschkonzept und getrennte Zugänge festlegen und kostenmäßig freigeben.
2. Frisches verifiziertes Backup vor jeder Migration erzwingen (`ops.sh deploy` bricht bei Backup-/Verify-Fehler ab); bei sehr großen Beständen/PITR-Anforderung separaten Plan freigeben.
3. Deployment-Konfiguration/Secrets (`.env.production`, HMAC-Schlüsselring) getrennt und verschlüsselt außerhalb des Servers sichern.
4. Regelmäßige Restore-Proben (vor Launch und quartalsweise) auf separater Zielumgebung mit demselben Major/Schema und dokumentiertem Ergebnis; zwischenzeitliche Löschungen/Widerrufe und externe Seiteneffekte abgleichen.
5. Backup-Alter/-Fehler überwachen; kein Monitoring/Alerting im Repository.

Grenzen: Keine produktive Offsite-Transport-/Retention-Automatik, keine Schlüssel-Custody, kein Monitoring für Backup-Alter/-Fehler, kein praktisch validierter Lauf auf Ziel-VPS/Produktion. Diese Punkte bleiben offen und blockieren den Produktionsbetrieb.

## 6. Wiederherstellung

### 6.1 Bestehender lokaler Stack (synthetisch)

1. Backup auswählen und prüfen: `make backup-list`, danach `make backup-verify BACKUP=backups/local-<...>`.
2. Bei Bedarf laufenden Zustand separat sichern; `make restore` erzeugt automatisch ein Recovery-Backup und startet keine Writer.
3. Restore ausführen:
   ```sh
   make restore BACKUP=backups/local-<...> CONFIRM=local-dev
   ```
4. Ergebnis prüfen: `make status`, `make mail-status`, anschließend Abgleich der Vorgänge; erst danach ggf. Mail-Quarantäne mit Bestätigung aufheben und `make up`.
5. Bei Fehler bleibt der App-Container gestoppt; Ursache und Sicherung prüfen. Keine manuellen Datenbankreparaturen oder erzwungenen Starts; ggf. sauberen `make restore` wiederholen.

### 6.2 Neuer lokaler Server

1. Repo im gleichen bzw. kompatiblen Schema-Stand auschecken, `make init` ausführen (frische lokale `.env`/Volumes/DB).
2. Backup-Verzeichnis von außen an den vorgesehenen Ort `backups/local-...` kopieren (keine Symlinks, synthetische Daten).
3. `make restore BACKUP=backups/local-... CONFIRM=local-dev`; Schritte wie oben. Schema muss zur Codeversion passen; Mail-Quarantäne und Abgleich beachten.

### 6.3 Produktionsnahe Wiederherstellung (bestehender oder neuer Server; gesperrt, nicht validiert)

Nur nach #73-Freigabe und mit freigegebenen Images/Schlüsseln:

1. **Vorbereitung:** Vorfall/Umfang feststellen; Schreibpause; Worker und App stoppen; ggf. alten Zustand separat sichern (nicht überschreiben). Kein Restore über laufende Writer.
2. **Zielserver (neu):** Host und Volumes gemäß [`INSTALLATION.md`](INSTALLATION.md) provisionieren; für bestehenden Server Identität (`IMKERVEREIN_INSTANCE_ID`), Volume-Labels, Marker und PostgreSQL-Cluster-Identität (`POSTGRES_SYSTEM_IDENTIFIER`, Major 17, `PG_CONTROLDATA`) prüfen. Bei neuem Cluster entsteht eine neue System-ID; diese muss bewusst in die Konfiguration übernommen werden. Falsche/fremde Volumes führen zur Verweigerung.
3. **PostgreSQL wiederherstellen:** Nur den Datenbank-Dump in den passenden PG-17-Cluster zurückspielen (bei neuem Cluster kontrolliert anlegen), Schema-/Migrationsstand mit der Codeversion abgleichen (`migrate --check`; bei Bedarf dokumentierte Vorwärtsmigration, keine ungetestete Rückmigration), Rechte/Besitzer der App-Rolle prüfen.
4. **Medien wiederherstellen:** öffentliche und private Medien in die jeweiligen Volumes zurückspielen; Eigentümer/Rechte `10001:10001` und Marker `.imkerverein-instance` in allen vier State-Volumes sicherstellen; anschließend `audit_cms_media --check`.
5. **Konfiguration/Schlüssel:** `.env.production` und Caddy-Zustand aus sicherer, getrennter Ablage wiederherstellen; HMAC-Schlüsselring aus separater Custody einspielen. Ohne passenden Schlüssel keine #96-Nachweise; keine Ersatzschlüssel/Neuberechnung.
6. **Start und Prüfung:** `preflight.sh`, `docker compose ... config --quiet`, `migrate --check`, Dienste starten, `/healthz/`, `/readyz/`, `audit_cms_media --check`, ggf. Finanz-Audits, Logs/Rechte prüfen. Danach **Mail-Fence und Reconciliation**: Versand bleibt gesperrt, bis Zustände/offene Vorgänge/bereits versandte oder sonst externe Effekte geprüft und durch verantwortliche Betreiber extern abgeglichen wurden (#73). Kein automatischer Worker-/Mail-Wiederanlauf. Datenkonsistenz inkl. zwischenzeitlicher Löschungen/Widerrufe und Daten nach Backup-Zeitpunkt bewerten; nie stillschweigend verwerfen.

## 7. Disaster-Recovery-Szenarien

| Szenario | Vorgehen (lokal / produktiv) | Offene Punkte / Grenzen |
|---|---|---|
| **Serverausfall/-verlust** | Neuen Server aufsetzen, Volumes/Cluster/Konfiguration mit `provision.sh` provisionieren, Backups (DB/Medien/Caddy/Config/Schlüssel) einspielen (`ops.sh restore`), Migrationen prüfen, starten, verifizieren. | #73-Skripte nur synthetisch validiert; produktiver Offsite-Transport, Schlüssel-Custody und Zielhost-Restore offen; RTO 4 h nur Vorschlag, nicht getestet. |
| **Datenbankverlust/-korruption** | Schreibpause, Worker stoppen, aktuellen Zustand nicht überschreiben; letzten verifizierten DB-Dump in passenden Major-Cluster einspielen; Medienstand/Schema abgleichen; Reconciliation nach Backup-Zeitpunkt. | Datenverlust seit letztem Backup; DB/Medien nicht atomar; `uncertain`/`sending`-Mailaufträge nicht automatisch wiederholen. |
| **Versehentlich gelöschte Daten** | Sofort Schreibzugriffe stoppen, damit keine überschriebenen Seiten/Dateien entstehen; Backup sichern; betroffenen Bestand gezielt wiederherstellen; zwischenzeitliche Änderungen/Löschungen abgleichen und erneut anwenden. | Kein selektives Undo-Werkzeug im Repo; ältere Backups können gelöschte Daten wiederbringen (Datenschutz prüfen); Audit-/Historie erhalten. |
| **Fehlgeschlagenes Update/Migration** | Dienste sicher halten; vorrangig Forward-Fix. Image-Rollback nur bei kompatibler Konfiguration/Schema; sonst restaurieren nur mit verifiziertem Backup, Schreibpause, Mail-Fence und Reconciliation. | Keine generelle Rückmigrationsgarantie; ADR-0021 sperrt bestimmte Rückmigrationen; keine ungetestete Rollback-Behauptung. |
| **Beschädigte/fehlende Medien** | `audit_cms_media --check` lokalisiert fehlende/beschädigte Referenzen; Medien aus Backup inkl. korrekter Rechte/Marker wiederherstellen; erneut prüfen. | Dateisystem und DB werden nicht atomar gesichert; nicht referenzierte/verwaiste Dateien werden vom Audit nur gemeldet, nicht gelöscht. Keine automatische Reparatur. |
| **Verlust des Admin-Zugangs** | Lokal: synthetische Recovery-Rolle über bestehende Konten/Wiederherstellungscodes prüfen; Rollenverwaltung local-only. Produktiv: kein fertiger Recovery-/Erst-Admin-Prozess. | Produktiv offen (#39/#73/#77-prep); keine Hintertür, kein Zurücksetzen nur per E-Mail, kein Superuser-Adminzugang; Zugangsdaten/Nachweise außerhalb des Servers aufbewahren. |
| **Sicherheitsvorfall** | Siehe [`SECURITY_OPERATIONS.md`](SECURITY_OPERATIONS.md): Zugriff begrenzen, Worker/SMTP stoppen, Logs (redigiert) sichern, Sitzungen/Schlüssel/Passwörter rotieren, Integrität prüfen, ggf. verifizierten Stand wiederherstellen, Meldepflichten prüfen. | Kein automatisiertes Incident-Runbook; bereits versandte Mails/externe Effekte nicht rückholbar; Forensik ohne personenbezogene Daten in Tickets. |
| **Hosting-Wechsel** | Portables Compose; neuen Server vorbereiten, gleiche Major-Version (PostgreSQL 17, passende Architektur), DB logisch dumpen/restaurieren, Medien/Konfiguration/Secrets übertragen, DNS umstellen, alt weiterlaufen lassen bis verifiziert. | Nicht praktisch getestet; Produktionskonfiguration nicht freigegeben; Daten nach letztem Backup/Umstellung müssen nachgeführt werden; Verträge/AVV/Standort prüfen. |
| **Architekturwechsel AMD64 ↔ ARM64** | Anwendung und Images sind für beide Architekturen vorgesehen. DB logisch dumpen (`pg_dump -Fc`) und auf Zielarchitektur mit passenden App-/PostgreSQL-/Caddy-Images für diese Architektur wiederherstellen; **kein** Kopieren des PostgreSQL-Datenverzeichnisses zwischen Architekturen. | CI-Workflow-Code enthält einen `cross-arch-restore`-Job (synthetischer Cross-Arch-Restore); dieser ist im Arbeitsstand **nicht praktisch gelaufen/nachgewiesen**. Keine Cross-Arch-Produktionsgarantie. |

### 6.4 Praktische lokale Validierung (isoliert, synthetisch)

Durchgeführt am 22.12.2026 in einer separaten Arbeitskopie mit eigenem Compose-Projekt (`imkerverein-val`), eigenen Volumes und eigenen Loopback-Ports; die bestehende lokale Entwicklungsinstanz blieb unberührt. Ablauf und Ergebnisse:

- `make init`, `make up`, `/healthz/` und `/readyz/` erfolgreich; ein synthetisches Konto (`persist@example.invalid`) und eine synthetische private Mediendatei wurden angelegt.
- `make backup` erzeugte ein lokales Backup (812 KiB); `make backup-verify` prüfte Prüfsummen, PostgreSQL-Archivliste und Medienarchiv erfolgreich; `make backup-list` listete es auf.
- Nach Löschen des Kontos und Ändern der Mediendatei wurde ein Restore ohne `CONFIRM=local-dev` abgelehnt. Mit `CONFIRM=local-dev` wurde das Backup wiederhergestellt; Konto und Medieninhalt waren wieder vorhanden, `mail_outbox --restore-state` meldete `blocked` (Mailversand gesperrt), `make status` zeigte gesunde Container/Health-Endpunkte.
- Gemessene lokale Wiederherstellungsdauer für das kleine synthetische Backup inklusive Recovery-Sicherung und Containerstart: **27 Sekunden** (keine Produktions-/Größen- oder RTO-Garantie).
- `make backup-prune KEEP=1 CONFIRM=local-dev` behielt das neueste Backup und entfernte zwei ältere; `make reset CONFIRM=local-dev` entfernte ausschließlich die temporären Projekt-Container/Netzwerke/Volumes.

Nicht Teil dieser Validierung und weiterhin offen: produktionsnahe Installation auf dem Ziel-VPS, verschlüsselte Offsite-Backups, Schlüssel-Custody, Restore auf einem zweiten Host, Cross-Architektur-Restore (nur im CI-Workflow-Code vorgesehen) sowie repräsentative Datenmengen/Last. Die vollständige Python-/PostgreSQL-Suite wurde separat lokal ausgeführt; Ergebnis und verbleibende Fehlerbehebung sind im Abschlussbericht dokumentiert.

## 8. Informationen, die außerhalb des Servers verfügbar sein müssen

Damit ein Ausfall nicht zum Totalverlust führt, müssen getrennt und sicher (nicht nur auf dem VPS, nicht in Git) vorliegen:

- Aktuelle verschlüsselte Backups von PostgreSQL, öffentlichen/privaten Medien und Caddy-Zustand sowie die zugehörigen Zugangsdaten/Endpunkte und Verifikationsnachweise.
- Verschlüsselungs-/Recovery-Schlüssel und Passphrasen (getrennte Custody), `DJANGO_SECRET_KEY`, ggf. Fallback-Keys und der **HMAC-Schlüsselring** inklusive Historie alter Schlüssel-IDs.
- Geschützte Produktionskonfiguration (`.env.production`) und Deployment-Parameter: `DOMAIN`, `IMKERVEREIN_INSTANCE_ID`, `POSTGRES_SYSTEM_IDENTIFIER`, Datenbankname/-rolle, freigegebene Image-Digests, `CLUB_*`-Werte.
- Installations-/Release-Metadaten: Commit-SHA/Version, Schema-/Migrationsstand, Datum und Umfang der Freigaben, durchgeführte Restore-Proben.
- Zugänge zu Hosting, DNS/Domain, Backup-Ziel, ggf. GitHub/GHCR (nur erforderliche Rechte) und Kontaktdaten der Verantwortlichen; Wiederherstellungs-/Übergabeprotokoll.
- Bei späterer SMTP-/Zahlungsfreigabe: separate Zugangsdaten und Zuständigkeiten (derzeit nicht aktiv).

Siehe auch Übergabe-Checkliste in [`ADMINISTRATION.md`](ADMINISTRATION.md). Keine dieser Informationen gehört in das öffentliche Repository, in Tickets oder in unverschlüsselte Chats.
