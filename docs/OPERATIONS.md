# Operations

## Hosting baseline and budget
Target: netcup VPS pico, German data center, Debian 13 minimal, 1 vCPU / 1 GiB RAM / 30 GB SSD. The planned production environment of Imkerverein Brohltal is ARM64-based; AMD64 remains supported for development and alternative operators. Planning estimate: VPS EUR 2.21/month (26.52/year) plus .de domain EUR 5.04/year = EUR 31.56/year gross; target maximum EUR 35/year for VPS and domain. Prices, IP availability, renewal, minimum term, DPA/AVV and actual resources must be verified before purchase. Offsite backup storage, SMTP, PayPal transaction fees and labor are separate; obtain approval for additional recurring costs. No paid staging server or production purchase before G5a; local staging with synthetic data is sufficient until pilot. Portable Compose configuration enables migration to another VPS without redesign. Aktuelle Administrator-, Installations-, Backup-/Restore- und Troubleshooting-Anleitungen stehen unter [`docs/index.md`](index.md).

Gemessene lokale Machbarkeitsprüfung (2026-12-23, synthetisch, Produktionsprofil, AMD64, `cpuset` 1/2 vCPU): ca. 340 MiB Container-Speicherspitze bei 1 vCPU/1 Sync-Worker, ca. 397 MiB bei 2 vCPU/2 Workern, keine OOMs, 25–30 GB SSD mit Logrotation ausreichend. Für ~2-EUR-Angebote wird 1 vCPU/1,5–2 GiB (1 Worker) bzw. 2 vCPU/2 GiB (2 Worker, App-Limit 512 MiB) empfohlen; das bestehende 1-GiB-Ziel bleibt technisch möglich, aber eng. Details, Messwerte und Grenzen: [`HOSTING_VPS_FEASIBILITY.md`](HOSTING_VPS_FEASIBILITY.md).

## Local development
Clean clone/pull with Git, Docker Compose and Make (document equivalent Compose commands). `make init` creates local environment, migrates DB and seeds synthetic fixtures idempotently; `make up` starts app, PostgreSQL and dev-only Mailpit, with hot reload. `make update` updates/builds/migrates local environment; document down/test/lint/logs/backup/restore/reset. Reset requires confirmation and refuses production. The local environment includes an offline payment fixture; the application payment adapter and optional PayPal Sandbox follow EPIC-09. Live forbidden locally. See LOCAL_DEVELOPMENT.md for command-level scope, local restore limitations and guards. No production secrets/data or paid cloud dependency. Separate dev/prod profiles and volumes; never expose database or Mailpit publicly.

## Production deployment
Compose: Caddy HTTPS, Django/Gunicorn, PostgreSQL, persistent private media and lightweight Compose worker (same application image, locking and bounded batches). Non-root application containers, dedicated DB user, protected runtime secrets outside Git, restricted inbound ports (80/443 and restricted SSH), no public database. No Redis/Celery or full monitoring stack by default. Start with one Gunicorn worker; increase to two only if measured. Tune PostgreSQL memory/connections and bound uploads, logs, jobs and disk use. Configure 1–2 GiB swap as emergency reserve, not normal capacity. Target <= 750 MiB total normal RAM use; test representative 100 members/20 concurrent sessions on 1 vCPU/1 GiB including proxy/database, no OOM or sustained swapping; assess latency and record results before go-live.

GitHub Actions builds versioned OCI images and SBOM, publishes to GHCR; use free quotas, no builds on VPS. Least-privilege registry credentials for private images. Technically qualified private multi-arch images were first published on 2026-12-22 from `main` `fe510e2` (Release run 51185397579; tag and manifest digests in [`CI_SECURITY.md`](CI_SECURITY.md#first-successful-technical-publication-2026-12-22)); this is not a production/pilot approval. Initially manually approved deployment: verify image/version, backup, migration review, deploy and healthcheck. After a separate human activation gate, only approved compatible dependency/security update classes can use the automated release routine; other releases remain manual. Rollback to prior image only when schema compatible; otherwise documented forward fix/restore. Health/readiness endpoints without sensitive data; lightweight external uptime or simple healthchecks and alerts for memory, disk, backup age, mail failures, webhook backlog, reconciliation and errors. Rotate logs. No dedicated paid monitoring service required.

## Backup and maintenance
Daily encrypted offsite DB+media backups using separate credentials, not GitHub or the same VPS alone. Define retention, recovery key custody, backup destination and costs before launch. Proposed RPO 24h / RTO 4h; test restore before launch and quarterly. Document command-level runbooks during EPIC-12. Patch dependencies via Renovate; prioritize OS/container security updates. Board approval required for extra recurring costs, real data and production deployment; see RELEASE_GATES.md (G5a limited pilot, G5b public go-live). Ein lokaler synthetischer Backup-/Restore-Drill ist in [LOCAL_DEVELOPMENT.md](LOCAL_DEVELOPMENT.md#lokaler-backup-restore-drill-72) dokumentiert; produktive Offsite-Sicherung, Schlüssel-Custody und der produktionsnahe Restore-/Upgrade-Nachweis bleiben #72/#73.

## Persistent volumes and deployment safeguards
Provision stable, explicitly named external production volumes for PostgreSQL (correct data directory for pinned major), public/private media and Caddy state; production Compose references them with external: true. Dev/test use isolated volumes. Routine update refuses missing or mismatched volumes, unexpected database identity, or an uninitialized DB; never silently creates a fresh production database. Explicit initial provisioning/recovery is separate and authorized. External Compose volumes survive normal down/recreate and down -v, but manual deletion/prune/host loss can still destroy data; prohibit destructive commands in production automation, restrict operator access and back up independently. Do not mount production source or seed demo data; idempotent default creation must preserve all existing administrator choices and histories.

## Controlled release and database upgrades
`deploy/production/provision.sh` provides explicit, fail-closed initial provisioning (missing external volumes with labels, markers/UID 10001, PG-17 cluster and dedicated non-superuser application role/database; never deletes or overwrites existing resources). `deploy/production/ops.sh` provides the repeatable manual release routine with an exclusive `flock`, stop-based write pause (`worker`/`app`), verified encrypted OpenSSL offsite backup before migration, `migrate --noinput`, guided health/readiness/audit smoke checks, release metadata with image digests and applied migrations, restore with mail-fence enforcement and schema-compatible rollback only. The tools were validated only in an isolated synthetic local Docker environment, not on a real VPS or production data; production approval remains gated by G5a/#73/#96/#141. Details and commands: [`../deploy/production/README.md`](../deploy/production/README.md) and [`INSTALLATION.md`](INSTALLATION.md).

A separate approval of the automation gate may pre-authorize compatible dependency/security release classes; it does not waive any individual backup, migration compatibility, security or health checks. Pin version and digest for deployable images; no latest. Check release metadata, disk space, expected DB/volumes and migration compatibility. Enter maintenance/write pause and drain conflicting jobs for consistent DB/media backup; verify fresh encrypted offsite backup completion and integrity before migration, abort on failure. Pull immutable images, run reviewed migrations once, start services, check health/readiness and core smoke tests; resume writes only after success. Record old/new release and schema, backup identifier, outcomes and operator. Brief planned downtime is acceptable. On failure keep service safe; prior image only if schema compatible, otherwise approved forward fix or recovery from verified backup. Before any restore consider data written after backup, external payments/webhooks and reconciliation; never silently discard them. Monitor free disk and backup age, alert on failures, test restores quarterly. Back up required deployment configuration and recovery key material securely outside Git, separately from application data as appropriate. Define backup retention and destination before launch.
Patch/minor updates within a compatible PostgreSQL major follow standard release validation. Major upgrades require separate issue, explicit human approval, tested pg_upgrade or logical dump/restore into a new volume, compatibility checks, downtime and retained old data until verified; never point a new major at an old incompatible data directory. Reconcile DB and media and preserve member/payment/audit histories. Document rollback constraints and avoid unattended major upgrades.

## Renovate and CI maintenance
Use the already installed hosted Mend Renovate Community (Free), Interactive mode, only DerBunman/imkerverein. Onboarding PR #98 must be reviewed and configured; no self-hosted runner or paid plan. Maintain validated renovate.json and Dependency Dashboard. Group ordinary updates weekly, expedite security updates separately when supported; independently monitor CI/security alerts and act on urgent findings. Track Python/uv.lock, npm if present, Docker/Compose digests and GitHub Actions pinned full SHAs. Major/breaking updates separate; PostgreSQL major separate migration plan. Keep automerge disabled until the merge gate is proven fail-closed, then enable verified compatible security PRs first; routine patch/digest updates may follow in a separate approved step. No platform-native automerge without enforced checks; unverified update classes, major/line changes and changes to deployment/security controls remain manual. GitHub Actions builds/scans images and SBOM; publish approved versioned multi-architecture images to GHCR, deploy manually with the safeguards above until automation has been explicitly qualified and enabled. Use a single lock for manual and automated releases; stop automation and alert on failure. See ADR-0007. Monitor GitHub artifact/cache/package storage and avoid unexpected spend; no new paid runner or paid service without approval.

CI execution in the public repository: standard GitHub-hosted runners are free and unlimited on public repositories; current official GitHub documentation lists 4 vCPU / 16 GB RAM runners for `ubuntu-24.04` and native `ubuntu-24.04-arm` with 4 vCPU / 16 GB RAM. The CI uses native AMD64 and ARM64 runners in parallel without QEMU: application tests, image builds, SBOM/vulnerability scans, runtime/restore checks, and run-scoped image transfer between jobs. After scope classification, application checks and infrastructure/image validation run concurrently (subject to the fail-closed aggregate gate) instead of serialising infrastructure behind all application tests. Ordinary PR/main source changes run quick tests and source security checks; infrastructure, dependency, settings, CI and unknown changes run the full build/scan suite. The separate Release workflow forces the complete suite, requires strict release qualification across both architectures, and publishes exact validated multi-arch OCI manifests from main or a version tag from main history. No GHCR pushes for ordinary commits. Manual CI dispatch runs full validation without publishing. CI runs, reruns, dispatch and failure analysis on these free standard runners do not require additional user approval; pushes, PR creation, merges, deployments and paid services remain approval-gated. Concurrency cancels superseded PR runs; avoid duplicate executions and uncontrolled retries. #141 must be completed before G4; no paid overages or production deployments. See ADR-0008 and docs/CI_SECURITY.md.

### Temporary development exception (#152)

Until automerge/G4 qualification, routine grouped Renovate updates are allowed daily from 00:00 to 04:00 Europe/Berlin; lock maintenance only Mondays in that window. Existing routine branches are not updated outside the window, automatic rebasing is restricted to conflicts, and routine PR creation is limited to two concurrent PRs and one new PR per hour. This overrides the weekly routine cadence above for development only. Security alerts retain priority where supported. The hosted app itself may run more often. Update stale PR branches manually before merge and verify all required CI on the current candidate. Reassess with #138/#141; no change to release or security gates.

## Resource acceptance and cost worksheet (#72/#73)
Planning limits, not measurements: 30 GB disk; proposed allocation OS/logs 6 GB, OCI images/rollback 6 GB, PostgreSQL 4 GB, media/revisions 6 GB, temporary backup/migration 4 GB, free reserve 4 GB. Gemessene Upgradeprobe 2026-12-23 (siehe `HOSTING_VPS_FEASIBILITY.md`): frische Migration auf leerer DB 1 Kern 36,9 s, `pg_dump` 0,28 s/810 KiB bei 100 Mitgliedern/60 Nachrichten, Produktions-Images ca. 825 MB, Medien-/Dokumentquoten max. 640 MiB, Restart 20,7 s. Docker-Logs müssen rotiert werden (Standard `json-file` ist unbegrenzt); 1–2 GiB Swap bleiben Notreserve. Measure real units and adjust before G4; alert at 75% disk, critical at 85%, fail closed for updates if measured required staging/backup space plus reserve unavailable. Never silently delete retained media/history, DB or rollback artifacts. Define per-file/decoded image limits, per-document and instance media quota, historical revision/retention policy, log rotation, bounded jobs and report/export limits before pilot; do not shorten legal retention without approval. Validate whole-host 750 MiB normal / 1 GiB cap, backup/restore, concurrent upload, login Argon2, email/worker and payment load; 20 sessions p95 <1s ordinary views remains target. Budget sheet before G5a: VPS/domain ≤35 EUR gross/year, backup storage/traffic, SMTP volume and fees, PayPal transaction fees, GHCR/Actions quotas, domain renewal/IP and operator time; owner records actual prices, approvals and fallback. RPO 24h/RTO 4h proposed; test replay/reconciliation and reapply approved deletion/withdrawal records after old restore before reopening. No paid overages.

## Mailworker #47 (Compose, Owner-Freigabe)
`worker` nutzt dasselbe App-Image und läuft automatisch mit Compose, ohne Host-Timer. Ein Shell-Scheduler startet jeweils einen begrenzten `mail_outbox --scheduled`-Durchlauf (55s Timeout, spätestens nach weiteren 5s Kill), danach 60s Pause. SIGTERM stoppt weitere Durchläufe und wartet auf den begrenzten laufenden Child; Compose gewährt 70s. Datenbank-Leases und SKIP LOCKED bleiben die Autoritätsgrenze; abgebrochene Sendungen werden nicht blind wiederholt. Keine zusätzlichen Ports, Volumes oder Images. Produktions-Worker ist auf dem internen Netz und bleibt ohne freigegebenen Transport inaktiv. 128 MiB Worker-Limit ist ein Startwert, keine Messung; Ressourcenabnahme muss ihn im 1-GiB-Gesamtstack berücksichtigen.
Bei Update/Migration, Backup/Restore und Wartung zuerst Worker stoppen und anschließend Anwendungsschreibpause sicherstellen. Lokale Make-Guards stoppen beide Dienste; ein Recovery-Backup startet sie nicht vor dem Restore. Beim expliziten lokalen Restore werden alte wartende, laufende und sicher wiederholbare Mailaufträge als unklar markiert und Nutzdaten entfernt, um Replay zu verhindern. Produktiv ist vor Wiederanlauf externe Reconciliation nach #73 zwingend. Keine automatische produktive Migration oder Freigabe. Status dead/uncertain und älteste fällige Aufträge überwachen; Retention, Schlüsselrotation, Egress und Produktions-SMTP separat qualifizieren.

Ab `notifications.0004` gilt die [lokale Wiederanlaufanleitung](LOCAL_DEVELOPMENT.md#mail-nach-restore-oder-upgrade). Worker und Mailpit bleiben beim Restore gestoppt. Bei fehlender Freigabe laufen auch die anderen Aufgaben des gemeinsamen Workers nicht. Keine parallelen Altprozesse, keine direkten Compose-Starts und kein Rollback auf Anwendungen oder Datenbankschemata ohne gleichwertige Sperre. Der Trigger schützt alte Outbox-Schreiber erst ab seiner Installation. Bereits an SMTP übergebene Nachrichten, ein laufender Altprozess nach seiner letzten Prüfung oder direkter SMTP-Zugriff außerhalb der Anwendung sind durch die Datenbank nicht rückholbar bzw. sperrbar. Ohne unabhängige Transportsperre, Prozessstillstand und externen Abgleich bleibt der produktive Wiederanlauf gesperrt. Siehe [ADR-0021](adr/0021-calendar-history-and-mail-fence.md).

### Dedizierter Schlüsselring und Wiederherstellung von #96-Nachweisen

Ein berechtigter Nutzer kann einen einzelnen bekannten Legacy-Bericht nur nach
vollständigem manuellen Vergleich mit dem tatsächlichen externen Original
attestieren. Das ist keine DB-/SQL-Reparatur und keine unabhängige Prüfung durch
die Anwendung. Mismatch, fehlende Originale, ungültige Zeilen oder unklare
Abdeckung bleiben fail-closed; niemals manuell Snapshot-Felder stempeln oder
Berichtszeilen zur Reparatur verändern. Die separate Audit-Evidenz und der
Snapshot-Nachweis werden gemeinsam geschrieben. Diese Möglichkeit hebt weder
Schlüssel-Custody- noch Backup-/Restore-Freigaben auf.

`fees.0024` und `fees.0025` ergänzen Snapshot-Integritätsmetadaten und deren
Konsistenz-Constraint additiv. Bei einem befüllten Upgrade werden vorhandene
Zeilen weder umgeschrieben noch als geprüft markiert; Berichte ohne belegbaren
Nachweis bleiben `legacy` und sind nicht vergleichbar. Die neue Erfassung ist
eine transaktionale Zwischenanlage als `unknown`/`legacy`, gefolgt von einem
atomaren Statuswechsel auf bekannte Meldeart plus vollständigen Nachweis und
Audit. Keine Migration und kein Lesezugriff rekonstruiert alte Meldedaten.
Grenzen pro Empfänger/Jahr: 250 Berichte und 5.000 Snapshotzeilen, pro Bericht
250 Zeilen. Der resultierende Bestand muss vor dem Commit darunter bleiben.

Digestversion 2 speichert nur Versionsnummer und Schlüssel-ID, niemals
Schlüsselmaterial. Die HMAC-Schlüssel sind unabhängig von Django-`SECRET_KEY`,
Sessions, MFA und Mailverschlüsselung. `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS`
ist eine geordnete Liste `id:64-stellige-kleinschreibung-Hexbytes`; der erste
Eintrag signiert, alle Einträge prüfen. Rotation ergänzt den neuen aktiven
Eintrag an Position eins und behält bisherige Schlüssel-IDs zum Prüfen alter
Berichte. Kein Schlüssel gelangt in DB, Audit oder Logs. IDs sind strikt
kanonisch (`[a-z0-9][a-z0-9_-]{0,15}`): keine Unicode-IDs, Großschreibung,
Leerzeichen oder stillen Normalisierungen. App und Worker starten fail-closed
bei fehlendem, leerem oder fehlerhaftem Schlüsselring. Der imageinterne
`build-only`-Wert wird nur beim `collectstatic`-Build verwendet und ersetzt
nicht die verpflichtende Produktionsvariable.

Der Produktions-Compose verlangt die Variable explizit. Ein genehmigter
externer Secretstore, Recovery-Custody, Verschlüsselung des Schlüsselbackups
und Wiederherstellungsverfahren sind noch nicht festgelegt/qualifiziert;
deshalb ist Produktion bzw. Restore mit #96-Nachweisen bis zur Owner-Freigabe
und erfolgreichen Wiederherstellungsprobe gesperrt. Keine neue Infrastruktur
oder automatische Schlüsselgenerierung dafür einführen. Lokale Entwicklung
erzeugt bei `make init` einen eigenen synthetischen Schlüssel in der privaten
`.env`.

Bei DB-/Medienrestore muss der passende unabhängige Schlüsselring aus einer
separat verschlüsselten und gesicherten Laufzeitkonfiguration wiederhergestellt
werden. Danach alte synthetische Kette, neue Erfassung, Detailansicht eines
`legacy`-Berichts und Fehlerschlüssel-Sperre prüfen. Fehlender Schlüssel oder
beschädigter Digest bedeutet fail-closed; keinen Ersatzschlüssel, kein
Neuberechnen und keine SQL-Attestierung verwenden. Schlüssel erst entfernen,
wenn nachweislich keine aufzubewahrenden Digest-IDs mehr davon abhängen. Ohne
Schlüsselring ist eine erfolgreiche DB-Wiederherstellung allein keine #96-
Nachweis-Wiederherstellung. Für bekannte Legacy-Berichte gibt es einen
einzelberichtbezogenen, berechtigungsgeschützten manuellen Attestierungsweg:
vollständigen Abgleich des zuerst angezeigten Datenstands mit dem tatsächlichen
externen Original, danach atomarer Snapshot-Nachweis samt separatem Audit.
Das Portal prüft das externe Original nicht selbst. Mismatch, fehlende oder
unmögliche Daten und unklare Ketten bleiben unverändert blockiert. Dieser Weg
ersetzt weder den unabhängigen HMAC-Schlüssel noch die offenen Custody-,
Backup-/Restore- und Produktionsfreigaben. Details und Grenzen siehe
`MEMBERSHIP_FEES.md`.
