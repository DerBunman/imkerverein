#!/bin/sh
# Compose-owned lightweight scheduler; no host cron or systemd.
# A bounded child handles each batch; finish it on shutdown, never start another.
set -eu
stopping=0
trap 'stopping=1' TERM INT
# Use Django's management entry point so its config.settings default applies
# consistently with app startup when DJANGO_SETTINGS_MODULE is absent.
python src/manage.py check
printf '%s\n' 'Mailworker gestartet (Intervall 60s).'
while [ "$stopping" -eq 0 ]; do
    timeout -k 5s 55s python src/manage.py mail_outbox --scheduled &
    child=$!
    result=0
    wait "$child" || result=$?
    if [ "$stopping" -ne 0 ]; then
        # wait may have been interrupted by the trap rather than child exit.
        wait "$child" 2>/dev/null || true
        break
    fi
    if [ "$result" -ne 0 ]; then
        printf '%s\n' 'Mailworker: Durchlauf fehlgeschlagen oder Zeitlimit erreicht.' >&2
    fi
    sleep 60 &
    child=$!
    wait "$child" || true
    if [ "$stopping" -ne 0 ]; then
        kill "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
done
printf '%s\n' 'Mailworker beendet.'
