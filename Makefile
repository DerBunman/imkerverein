.DEFAULT_GOAL := help
.PHONY: help init up update seed test test-smoke lint lint-fix check check-security check-images check-all benchmark benchmark-runtime quality-report quality-check logs down backup restore reset payment-mock mail-run mail-status
export CONFIRM BACKUP QUALITY_BASE
help:
	@printf '%s\n' 'make init / up / update / seed / test / test-smoke / lint / lint-fix / logs / down' 'make backup' 'make restore BACKUP=backups/<directory> CONFIRM=local-dev' 'make reset CONFIRM=local-dev' 'make payment-mock' 'make mail-run / mail-status' 'make check (local preflight) / check-security / check-images / check-all / benchmark / benchmark-runtime / quality-report / quality-check QUALITY_BASE=<SHA>'
init up update seed test test-smoke lint lint-fix check check-security check-images check-all benchmark benchmark-runtime quality-report quality-check logs down backup restore reset payment-mock mail-run mail-status:
	@sh deploy/dev/dev.sh $@
