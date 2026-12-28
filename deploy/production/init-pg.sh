#!/bin/sh
# Explicit first-time initialization of an empty PostgreSQL 17 production volume.
# Runs inside the pinned PostgreSQL image; routine startup guards never call this.
set -eu
: "${PGDATA:?PGDATA missing}"
: "${POSTGRES_DB:?POSTGRES_DB missing}"
: "${POSTGRES_USER:?POSTGRES_USER missing}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD missing}"
if [ -e "$PGDATA/PG_VERSION" ]; then
    echo "Refusing to initialize: PostgreSQL data directory already initialized." >&2
    exit 1
fi
for entry in "$PGDATA"/* "$PGDATA"/.[!.]* "$PGDATA"/..?*; do
    [ -e "$entry" ] || continue
    echo "Refusing to initialize: PostgreSQL data directory is not empty." >&2
    exit 1
done
chown -R postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"
gosu postgres initdb -D "$PGDATA" --encoding=UTF8 --locale=C.UTF-8 --auth-local=trust --auth-host=scram-sha-256
# The database has no published host port and runs on the internal Compose network
# `backend` (internal: true). PostgreSQL accepts SCRAM-authenticated TCP connections
# from any reachable address here; the private Compose network boundary is the
# access control. Do not publish a DB port or attach `db` to a non-internal network.
printf '%s\n' 'host all all 0.0.0.0/0 scram-sha-256' 'host all all ::/0 scram-sha-256' >> "$PGDATA/pg_hba.conf"
gosu postgres pg_ctl -D "$PGDATA" -o "-c listen_addresses=" -w start
psql -v ON_ERROR_STOP=1 --username postgres --dbname postgres <<'SQL'
\getenv app_user POSTGRES_USER
\getenv app_pass POSTGRES_PASSWORD
\getenv app_db POSTGRES_DB
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_pass')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'app_db', :'app_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'app_db') \gexec
SQL
gosu postgres psql -v ON_ERROR_STOP=1 --username postgres --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_user POSTGRES_USER
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO :"app_user";
SQL
gosu postgres pg_ctl -D "$PGDATA" -m fast -w stop
