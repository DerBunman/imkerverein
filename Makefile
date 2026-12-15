.DEFAULT_GOAL := help
.PHONY: help init up update seed test lint logs down backup restore reset payment-mock mail-run mail-status
export CONFIRM BACKUP
help:
	@printf '%s\n' 'make init / up / update / seed / test / lint / logs / down' 'make backup' 'make restore BACKUP=backups/<directory> CONFIRM=local-dev' 'make reset CONFIRM=local-dev' 'make payment-mock' 'make mail-run / mail-status'
init up update seed test lint logs down backup restore reset payment-mock mail-run mail-status:
	@sh deploy/dev/dev.sh $@
