# ADR: Low-cost local-first hosting

Status: selected by project requester on 2026-12-14; formal board and G0 review pending.

## Context
Approximately 60–100 members, EUR 12 annual local membership fee, honorary exemptions. Prior VPS planning budget EUR 94–308/year is disproportionate. Public website and protected portal require dynamic Django and durable data.

## Decision
Develop locally with Compose, PostgreSQL, Make, synthetic fixtures, Mailpit and mocked payments; optional PayPal Sandbox. Target netcup VPS pico in Germany (1 vCPU, 1 GiB RAM, 30 GB SSD), Debian 13, Caddy, Gunicorn, PostgreSQL; portable single-host Compose. Build in GitHub Actions, publish versioned OCI images to GHCR, deploy only after approval. Use DB-backed jobs and lightweight scheduling, not Redis/Celery or a separate monitoring stack by default. Retain all security and privacy controls and encrypted offsite backups.

Budget: EUR 31.56/year gross estimated for VPS and .de domain, target <= EUR 35/year. Verify current offer/renewal, AVV and backup/SMTP/payment costs before purchase; no paid infrastructure during development.

## Alternatives
GitHub Pages cannot host dynamic Django. Free hosting may have persistence/resource limitations; larger VPS offers more reserve but higher costs. No paid staging or Kubernetes required.

## Consequences and validation
Start with one Gunicorn worker; tune PostgreSQL, bound jobs/logs/uploads, add 1–2 GiB emergency swap. Test whole stack against 1 vCPU/1 GiB; target normal total RAM <= 750 MiB, existing 100-member/20-session latency criterion, no OOM or sustained swapping. If target fails, optimize and retest, or obtain approval for a larger VPS; no security compromises. External encrypted backup destination and restore test are mandatory. No server ordered or implementation completed by this ADR.

Owner-Präzisierung 15.12.2026 (#47): separater Compose-Worker mit demselben App-Image, automatisch gestartet, kein systemd/Cron auf dem Host oder im Container. Initiales Produktionslimit 128 MiB; gesamter Ressourcen-/Laufzeittest vor Freigabe. Worker vor Backup/Migration/Restore stoppen; lokale Restore-Quarantäne, produktive Reconciliation separat.
