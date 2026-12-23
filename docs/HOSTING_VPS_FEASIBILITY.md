# Machbarkeitsprüfung: Low-Budget-VPS (AMD64, Debian 13, Docker Compose)

Stand: 2026-12-23. Auftragskontext: Vereinsportal des Imkervereins Brohltal mit 60–100 Mitgliedern, öffentliche Webseite und geschütztes Portal, Caddy/Gunicorn/PostgreSQL/Worker, kein eigener Mailserver, externer SMTP, Zielpreis ca. 2 EUR/Monat. Keine Produktionsfreigabe; alle Messdaten stammen aus einer lokalen synthetischen Testumgebung, nicht aus einem realen VPS und nicht mit echten Vereinsdaten. Bestehende Release-Gates bleiben unverändert.

## Testumgebung und Einschränkungen

- **Host:** lokaler Linux-Rechner, 16 vCPU, 14 GiB RAM, Docker Compose. **Zielsystem:** angenommen AMD64, Debian 13 minimal, 1 vCPU/1,5–2 GB RAM bzw. 2 vCPU/2 GB RAM, 25–30 GB SSD.
- **Gemessener Stack:** Produktionsprofil (`DJANGO_DEBUG=0`, `IMKERVEREIN_OPERATIONS_ENABLED=1`), bestehende Produktions-Images `imkerverein-app:pilot` (222 MB), `imkerverein-postgres:pilot` (473 MB), `imkerverein-caddy:pilot` (130 MB), Worker, zusätzlich Mailpit als Pilot-Simulationsdienst (also eher konservativ). Containerlimits wie in `compose.production.yaml`/Pilot: db 320 MiB, app 256 MiB, worker 128 MiB, caddy 128 MiB; PostgreSQL `shared_buffers=64MB`, `max_connections=20`, `work_mem=2MB`, `maintenance_work_mem=32MB`.
- **CPU-Simulation:** Alle Container des Stacks wurden per `cpuset` auf **eine** Host-CPU (Profil 1 vCPU) bzw. **zwei** Host-CPUs (Profil 2 vCPU) gepinnt. Damit teilten sich App, Datenbank, Caddy, Worker und Mailpit genau diese Kerne; es wurden keine GitHub-Runner-Ressourcen mit einem 2-GB-VPS gleichgesetzt. Die Gastgeber-CPU wurde mit anderen Hostprozessen geteilt; absolute Werte sind Orientierung.
- **Synthetische Daten:** 100 Mitglieder (85 ordentlich, 10 passiv, 3 Ehrenmitglied, 2 Ehrenmitglied ohne Bienen), 60 Nachrichten (öffentlich/intern/Vorstand), 9 Seiten, ein synthetischer Administrator mit allen 43 Direktberechtigungen und verifizierter MFA-Sitzung. Keine realen Personen-, Zahlungs- oder Produktionsdaten.
- **Messungen:** 7 sequentielle Samples pro Route, gemischte Last mit 5/10/25 parallelen Anfragen (öffentliche und authentifizierte Routen), öffentliche Last separat, echte HTTP/TLS-Anfragen über Caddy, neue TCP/TLS-Verbindung je Anfrage. Cgroup-Speicher/CPU/`oom_kill` ausgelesen; keine mehrstündigen Soak-Tests. **Geschätzt (nicht gemessen):** Betriebssystem-, Docker-Engine- und Page-Cache-Overhead des Ziel-VPS (ca. 300–500 MiB RAM, 2–3 GB Disk) sowie reale Anbieter-Performance/IOPS.

## Gemessene Werte

### Leerlauf und Neustart

| Zustand | Gemessen |
|---|---|
| Leerlauf, 5 Container inkl. Mailpit | Summe ca. **161 MiB** aktuell (App 86, Caddy 16, DB 18, Mailpit 9, Worker 32 MiB) |
| Leerlauf-Peaks seit Neustart | Summe ca. **236 MiB** |
| Vollständiger Stack-Neustart (`down`/`up` mit Volumes, Healthchecks) | **20,65 s**; Daten erhalten |
| OOM / Neustarts | **0** |

### Last, 1 vCPU, 1 Gunicorn-Sync-Worker

Sequentielle p50/p95 (ms, HTTP über Caddy):

| Route | p50 | p95 |
|---|---:|---:|
| Öffentliche Startseite | 36,3 | 39,3 |
| Öffentliche Nachrichtenliste | 33,5 | 57,1 |
| Öffentliche Nachrichtendetail | 23,3 | 24,0 |
| Anmeldeseite | 16,9 | 76,4 |
| Statisches CSS | 3,9 | 7,7 |
| Dashboard (Admin, alle Rechte) | 616,4 | 905,1 |
| Mitgliederliste | 680,0 | 836,0 |
| Mitgliederdetail | 694,2 | 918,9 |
| Mitgliederimport-Seite | 637,9 | 821,9 |
| Nachrichtenredaktion | 1169,0 | 1513,5 |

Gemischte Last (öffentliche + authentifizierte Routen, 0 Fehler):

| Parallelität | Anfragen | p50 | p95 | Durchsatz |
|---:|---:|---:|---:|---:|
| 5 | 100 | 1471,7 ms | 2970,4 ms | 3,1 req/s |
| 10 | 100 | 3125,6 ms | 5472,2 ms | 2,9 req/s |
| 25 | 125 | 7639,9 ms | 8902,7 ms | 3,2 req/s |

Öffentliche Routen separat: Parallelität 1 → 40,3 req/s, p95 48,3 ms; Parallelität 10 → 44,0 req/s, p95 263,1 ms; Parallelität 25 → 22,2 req/s, p95 1,48 s.

Speicher/CPU während der gemischten Last (1 vCPU): App max. 109,6 MiB, DB 63,0 MiB, Caddy 22,1 MiB, Worker 68,4 MiB, Mailpit 16,8 MiB (Summe ca. 280 MiB); Peak seit Start summiert ca. **340 MiB**; OOM 0. CPU-Anteil an einem Kern: App 25,8 %, DB 70,0 %, Worker 3,5 %, Caddy 0,5 %, Mailpit 0,2 % → ca. **1 Kern vollständig ausgelastet**.

### Last, 2 vCPU, 2 Gunicorn-Sync-Worker

- Sequentielle Admin-Seiten ca. 558–602 ms p50 (Startseite 33 ms, Nachrichtenliste 30 ms); die einzelne schwere SQL-Abfrage bleibt der Hauptanteil.
- Gemischt: Parallelität 5 → p95 1762,7 ms, 6,0 req/s; Parallelität 10 → p95 2418,3 ms, 5,6 req/s; Parallelität 25 → p95 4981,0 ms, 6,1 req/s; 0 Fehler.
- Speicher max. während Last: App 177,0 MiB, DB 94,3 MiB, Caddy 25,9 MiB, Worker 68,5 MiB, Mailpit 15,3 MiB (Summe ca. 381 MiB); Peak seit Start ca. **397 MiB**; OOM 0. CPU: App 44,1 %, DB 121,3 % (über einen Kern), Worker 2,9 %, Caddy 1,0 % → ca. 1,7 Kerne.
- **Argon2-Login:** `memory_cost=102400 KiB` (ca. 100 MiB) pro Hash. Eine einzelne Anmeldung auf dem 2-Worker-Stack hob den App-Cgroup-Peak auf das **256-MiB-Limit** (kein OOM); zwei gleichzeitige Anmeldungen waren mit 0,39 s/0,48 s erfolgreich, lagen aber ebenfalls am Limit. → Mit 2 Workern oder Threads ist das aktuelle 256-MiB-App-Limit zu knapp; 512 MiB App-Limit einplanen.
- **Bildupload:** 3,1 MiB großes synthetisches PNG wurde in 0,15 s zu 848 KiB Original + 266 KiB Varianten verarbeitet; 5 parallele Uploads: HTTP 201 in 0,14–0,61 s, kein Speicheranstieg über 161 MiB, OOM 0.

### Backup, Deployment und Speicherplatz

| Messung | Ergebnis |
|---|---|
| Datenbankgröße (100 Mitglieder, 60 Nachrichten) | 20,2 MiB |
| `pg_dump -Fc` | 810 KiB in 0,28 s |
| Medien-Tar (5 synthetische Uploads) | 6,4 MiB in 0,14 s |
| `pgdata`-Volume | 75,2 MiB |
| Frische Migration auf leerer DB, 1 Kern | **36,9 s** (inkl. Containerstart; `migrate --check` sofort) |
| Produktions-Images auf Disk | App 222 MB + PostgreSQL 473 MB + Caddy 130 MB = **ca. 825 MB** (unkomprimiert); App-Update teilt 214 MB Basislayer, ein Rollback-Image kostet zusätzlich ca. 8–50 MB App-Diff bzw. 0,5–1 GB bei komplett getauschten Images |
| Medien-/Dokumentquoten | Website-Medien max. 512 MiB, geschützte Dokumente max. 128 MiB (Anwendungskonstanten) |
| Logs | Docker `json-file` ist standardmäßig **unbegrenzt**; Rotation ist für den Dauerbetrieb zwingend zu konfigurieren |
| Swap | 1–2 GiB empfohlen (Notreserve, ca. 1–2 GB Disk) |

**Grobe Disk-Bilanz (Schätzung mit gemessenen Posten):** OS + Docker ca. 2–3 GB, Images inkl. Rollback ca. 1–1,5 GB, PostgreSQL 1–2 GB (WAL/Wachstum), Medien max. ca. 0,64 GB, Logs/Temp/Backup-Staging ca. 1–3 GB, Swap 1–2 GB → **ca. 8–12 GB**; **25–30 GB SSD sind ausreichend**, sofern Docker-Logs rotiert und Backups außerhalb des Servers gehalten werden. 25 GB ist ohne lokale Backup-Archive und mit Logrotation ebenfalls tragbar.

## Engpässe und Bewertung

1. **Teure Navigations-/Dashboard-Abfrage (Hauptengpass):** Auf Admin-Seiten dominiert eine einzelne SQL-Abfrage zur Summe fehlender Völkermeldungen (`missing_count` mit korrelierten Subqueries) mit ca. **335 ms** bei 100 Mitgliedern auf dem 1-Kern-Stack; Admin-Seiten kommen auf 106–122 Queries (dokumentierte Budgets gelten für kleinere Rechte-Sets). Das ist ein Anwendungs-/Datenbankthema, kein Speicherproblem. Die Seite bleibt funktionsfähig, aber die 1-s-p95-Zielmarke wird bei mehreren gleichzeitigen Admin-Anfragen nicht erreicht.
2. **Ein Sync-Worker serialisiert Anfragen:** Auf 1 vCPU sättigen App + DB zusammen genau einen Kern; 5–10 parallele Anfragen erzeugen Wartezeiten (p95 3–5,5 s). 2 vCPU mit 2 Workern verdoppeln den Durchsatz auf ca. 6 req/s und halbieren die Wartezeit, bleiben aber bei schweren Admin-Seiten über 1 s.
3. **Argon2-Speicherbedarf:** ca. 100 MiB pro gleichzeitigem Login-Hash; 256 MiB App-Limit ist mit 2 Workern oder gthread riskant. Sync mit 1 Worker serialisiert Logins; bei 2 Workern App-Limit auf 512 MiB erhöhen.
4. **Logrotation:** Ohne Rotation können Docker-Logs die 25–30 GB SSD langfristig füllen; einfache Daemon-/Compose-Log-Optionen genügen.
5. **Öffentliche Seiten:** Sehr leichtgewichtig (13/7 Queries, p95 24–57 ms sequentiell, ca. 40 req/s); für einen Verein mit gelegentlichen Zugriffen unkritisch.

## Empfohlene Konfiguration

- **Gunicorn:** 1 Sync-Worker auf 1 vCPU (Produktionsstandard); 2 Sync-Worker nur auf 2 vCPU. Kein Wechsel auf gthread ohne erneuten Last-/Speichertest (Argon2-Speicher). Timeout 30 s beibehalten.
- **PostgreSQL:** bestehende Parameter (`shared_buffers=64MB`, `max_connections=20`, `work_mem=2MB`, `maintenance_work_mem=32MB`) sind für 60–100 Mitglieder ausreichend; DB-Limit 320 MiB beibehalten. Keine größere Tuning-Runde nötig.
- **Containerlimits:** db 320 MiB, caddy 128 MiB, worker 128 MiB, app **384 MiB (1 Worker)** bzw. **512 MiB (2 Worker)**. Summe der Limits bleibt in 2 GB; gemessene Ist-Spitzen liegen deutlich darunter.
- **Swap:** 1–2 GiB Swap-Datei als Notreserve (auch bei 2 GB), nicht als Betriebsreserve.
- **Betrieb:** Docker-Logrotation (`max-size`/`max-file` oder Daemon-Konfiguration), OS-/Journald-Limits; Bilder nur aus GHCR ziehen, nicht auf dem VPS bauen; Backups extern/offsite, nur kurzes lokales Staging; keine zusätzlichen Dienste.
- **Optionale Optimierung (separate Freigabe nötig):** Die `missing_count`-Abfrage set-basiert umbauen oder das Laden des Aufgaben-Zählers auf Admin-Seiten entkoppeln. Erwarteter Nutzen: deutlich niedrigere Admin-Latenz und weniger DB-CPU (größter Hebel für p95 < 1 s); Aufwand mittel; Sicherheits-/Fachlogik und Query-Budgets müssen getestet werden. Keine Änderung in dieser Machbarkeitsprüfung.

## Eignung der Profile und Empfehlung

| Profil | Eignung (gemessen/geschätzt) |
|---|---|
| A: 1 vCPU / 1,5 GB / 25 GB | **Geeignet mit 1 Sync-Worker**, 1 GB Swap und Logrotation. Gemessene Container-Peaks ca. 340 MiB (Last) bzw. 256 MiB App-Limit bei Login/2 Workern; mit OS-Overhead bleibt genug Reserve. Bei 1,5 GB kein 2-Worker-Betrieb nötig. |
| B: 1 vCPU / 2 GB / 30 GB | **Empfohlene Standardkonfiguration** für ~2 EUR/Monat; gleiche CPU-Grenze wie A, aber komfortabler RAM-Puffer für OS, Argon2-Spitzen, Page-Cache und Updates. 30 GB SSD reichlich. |
| C: 2 vCPU / 2 GB / 25 GB | **Beste Wahl bei ähnlichem Preis:** ca. doppelter Durchsatz und halbierte Wartezeit bei parallelen Admin-Zugriffen mit 2 Workern; RAM ausreichend, 25 GB mit Logrotation ausreichend. App-Limit dann 512 MiB. |
| D: 2 vCPU / 4 GB / 50 GB | Funktionell überdimensioniert für 60–100 Mitglieder; nur bei weiterem Wachstum/zusätzlichen Diensten sinnvoll. |
| Bestehendes Ziel 1 vCPU / 1 GiB / 30 GB | Technisch mit den gemessenen Containerwerten (~340 MiB Last-Peak + OS) und 1 Worker/Swap möglich, aber **eng**; 2 Worker oder gleichzeitige Logins sind riskant. Für ein ~2-EUR-Angebot mit 1,5–2 GB RAM ist die größere Variante die belastbarere Wahl. Die bestehende Zielvorgabe in `OPERATIONS_AND_HOSTING.md`/ADR bleibt bis zu einer Owner-Entscheidung unverändert. |

**Fazit:** Ja – ein VPS für ungefähr 2 EUR monatlich (AMD64, Debian 13, Docker Compose, 60–100 Mitglieder, externer SMTP, kein eigener Mailserver) ist ausreichend. Empfohlen wird **mindestens 1 vCPU / 1,5 GB RAM / 25 GB SSD mit 1 Sync-Worker, Swap und Logrotation**, besser **1 vCPU / 2 GB / 30 GB (Profil B)** oder bei verfügbarem Angebot **2 vCPU / 2 GB / 25 GB (Profil C)** mit 2 Sync-Workern und 512 MiB App-Limit. Die verbleibenden Risiken sind weniger RAM/Disk als die bekannte schwere Admin-Abfrage und die CPU-Serialisierung bei gleichzeitigen Verwaltungszugriffen; beides ist mit Profil C oder der genannten optionalen Abfrage-Optimierung entspannter. Keine Produktionsfreigabe, keine Bestellung und keine Änderung an Anwendungscode oder Release-Gates.
