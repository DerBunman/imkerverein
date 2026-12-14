#!/bin/sh
# Routine production starts must never initialize a new PostgreSQL cluster.
set -eu
: "${PGDATA:?Missing PGDATA}"
: "${POSTGRES_SYSTEM_IDENTIFIER:?Missing expected cluster identity}"
if [ ! -s "$PGDATA/PG_VERSION" ] || [ "$(cat "$PGDATA/PG_VERSION")" != "17" ]; then
    echo "Refusing startup: missing or incompatible PostgreSQL 17 data directory." >&2
    exit 1
fi
metadata="$(LC_ALL=C pg_controldata "$PGDATA")"
actual="$(printf '%s\n' "$metadata" | awk -F ': *' '$1 == "Database system identifier" {print $2}')"
if [ -z "$actual" ] || [ "$actual" != "$POSTGRES_SYSTEM_IDENTIFIER" ]; then
    echo "Refusing startup: unexpected PostgreSQL cluster identity." >&2
    exit 1
fi
exec docker-entrypoint.sh "$@"
