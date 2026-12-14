# Operations
Proposed: EU VPS, 2–4 vCPU, 4–8 GB RAM, Compose with Caddy, Django and PostgreSQL. Separate local/staging/production configuration. Staging synthetic data only. Production secrets outside Git; dedicated DB user; non-root containers, restrict inbound ports.

CI builds versioned OCI images and SBOM; manual approved deployment with backup and migration review. Rollback to prior image only when schema compatible; otherwise documented forward fix/restore. Health/readiness endpoints without sensitive data; uptime, error rate, disk, backup age, mail failures, webhook backlog and reconciliation alerts.

Daily encrypted offsite DB+media backups; proposed RPO 24h, RTO 4h; test restore before launch and quarterly. Document command-level runbooks during EPIC-12. Patch dependencies via Renovate, security fixes prioritized. Budget estimate EUR 94–308/year excluding payment fees and labor, validate quotes. No production purchase or deployment without approval.
