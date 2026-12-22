.DEFAULT_GOAL := help
.PHONY: help init up update seed test test-smoke lint lint-fix check check-agent-rules check-security check-images check-all benchmark benchmark-runtime quality-report quality-check logs down backup backup-verify backup-list backup-prune restore reset payment-mock mail-run mail-status status
export CONFIRM BACKUP QUALITY_BASE KEEP
help:
	@printf '%s\n' 'make init / up / update / seed / test / test-smoke / lint / lint-fix / logs / down / status' 'make backup' 'make backup-verify [BACKUP=backups/<directory>]' 'make backup-list' 'make backup-prune KEEP=7 CONFIRM=local-dev' 'make restore BACKUP=backups/<directory> CONFIRM=local-dev' 'make reset CONFIRM=local-dev' 'make payment-mock' 'make mail-run / mail-status' 'make check (local preflight, incl. check-agent-rules) / check-agent-rules / check-security / check-images / check-all / benchmark / benchmark-runtime / quality-report / quality-check QUALITY_BASE=<SHA>'
init up update seed test test-smoke lint lint-fix check-security check-images benchmark benchmark-runtime quality-report quality-check logs down backup backup-verify backup-list backup-prune restore reset payment-mock mail-run mail-status status:
	@sh deploy/dev/dev.sh $@

check-agent-rules:
	python3 docs/tools/validate_agent_rules.py
	python3 docs/tools/validate_agent_models.py

check: check-agent-rules
	@sh deploy/dev/dev.sh check

check-all: check-agent-rules
	@sh deploy/dev/dev.sh check-all
