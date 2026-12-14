#!/bin/sh
# The instance marker is written only by explicit provisioning or approved recovery.
set -eu
: "${IMKERVEREIN_INSTANCE_ID:?Missing deployment identity}"
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do
    if [ ! -f "$1/.imkerverein-instance" ] || [ "$(cat "$1/.imkerverein-instance")" != "$IMKERVEREIN_INSTANCE_ID" ]; then
        echo "Refusing startup: missing or unexpected persistent state marker." >&2
        exit 1
    fi
    shift
done
if [ "$#" -lt 2 ] || [ "$1" != "--" ]; then
    echo "Missing startup command." >&2
    exit 1
fi
shift
exec "$@"
