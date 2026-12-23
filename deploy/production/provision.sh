#!/bin/sh
# Explicit, fail-closed first-time provisioning of production volumes and PostgreSQL.
# Never deletes, resets or overwrites existing persistent resources.
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
export ROOT
. "$SCRIPT_DIR/lib.sh"

ensure_local_docker
require_cmd python3 stat awk
load_env_file
require_env IMKERVEREIN_INSTANCE_ID APP_IMAGE POSTGRES_IMAGE CADDY_IMAGE \
    DOMAIN POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD \
    DJANGO_SECRET_KEY DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS

case "$IMKERVEREIN_INSTANCE_ID" in
    *[!A-Za-z0-9._-]*|'') die "IMKERVEREIN_INSTANCE_ID contains unsupported characters." ;;
esac
confirm_required "provision-$IMKERVEREIN_INSTANCE_ID"
acquire_lock

system_id_was_missing=0
if [ -z "${POSTGRES_SYSTEM_IDENTIFIER:-}" ] || [ "$POSTGRES_SYSTEM_IDENTIFIER" = "provisioning-pending" ]; then
    export POSTGRES_SYSTEM_IDENTIFIER="provisioning-pending"
    system_id_was_missing=1
fi
verify_compose_config

PG_VOLUME=$(compose_volume_name pgdata)
PUBLIC_VOLUME=$(compose_volume_name media_public)
PRIVATE_VOLUME=$(compose_volume_name media_private)
CADDY_DATA_VOLUME=$(compose_volume_name caddy_data)
CADDY_CONFIG_VOLUME=$(compose_volume_name caddy_config)

ensure_volume() {
    volume_name="$1"
    if docker_local volume inspect "$volume_name" >/dev/null 2>&1; then
        actual_label=$(docker_local volume inspect --format '{{ index .Labels "imkerverein.instance" }}' "$volume_name")
        [ "$actual_label" = "$IMKERVEREIN_INSTANCE_ID" ] ||
            die "Refusing existing volume with unexpected identity: $volume_name"
        note "Volume retained: $volume_name"
    else
        docker_local volume create --label "imkerverein.instance=$IMKERVEREIN_INSTANCE_ID" "$volume_name" >/dev/null
        note "Volume created: $volume_name"
    fi
}

ensure_state_marker() {
    volume_name="$1"
    image_ref="$2"
    docker_local run --rm --user 0:0 \
        -e IMKERVEREIN_INSTANCE_ID="$IMKERVEREIN_INSTANCE_ID" \
        -v "$volume_name:/target" \
        --entrypoint sh "$image_ref" -c '
            set -eu
            marker=/target/.imkerverein-instance
            if [ -f "$marker" ]; then
                [ "$(cat "$marker")" = "$IMKERVEREIN_INSTANCE_ID" ] || {
                    echo "Refusing unexpected state marker in volume." >&2
                    exit 1
                }
                echo "state marker retained"
                exit 0
            fi
            for entry in /target/* /target/.[!.]* /target/..?*; do
                [ -e "$entry" ] || continue
                echo "Refusing existing state data without instance marker." >&2
                exit 1
            done
            printf "%s\n" "$IMKERVEREIN_INSTANCE_ID" > "$marker"
            chown 10001:10001 /target "$marker"
            echo "state marker created"
        '
}

ensure_pg_cluster() {
    pg_state=$(docker_local run --rm --user 0:0 \
        -v "$PG_VOLUME:/var/lib/postgresql/data:ro" \
        --entrypoint sh "$POSTGRES_IMAGE" -c '
            if [ -e /var/lib/postgresql/data/PG_VERSION ]; then
                printf "EXISTS %s\n" "$(cat /var/lib/postgresql/data/PG_VERSION)"
            else
                printf "MISSING\n"
            fi
        ')
    case "$pg_state" in
        "EXISTS 17") ;;
        "EXISTS "*) die "Refusing incompatible PostgreSQL major in production volume: $pg_state" ;;
        MISSING)
            if [ "$system_id_was_missing" -ne 1 ] && [ "$POSTGRES_SYSTEM_IDENTIFIER" != "provisioning-pending" ]; then
                die "Refusing to initialize a new cluster while POSTGRES_SYSTEM_IDENTIFIER is preset."
            fi
            docker_local run --rm --user 0:0 \
                -e POSTGRES_DB="$POSTGRES_DB" \
                -e POSTGRES_USER="$POSTGRES_USER" \
                -e POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
                -v "$PG_VOLUME:/var/lib/postgresql/data" \
                -v "$SCRIPT_DIR/init-pg.sh:/init-pg.sh:ro" \
                --entrypoint sh "$POSTGRES_IMAGE" /init-pg.sh >/dev/null
            note "PostgreSQL 17 cluster initialized with application role and database."
            ;;
        *) die "Unexpected PostgreSQL volume state: $pg_state" ;;
    esac
    system_identifier=$(docker_local run --rm --user 0:0 \
        -v "$PG_VOLUME:/var/lib/postgresql/data:ro" \
        --entrypoint pg_controldata "$POSTGRES_IMAGE" /var/lib/postgresql/data |
        awk -F ': *' '$1 == "Database system identifier" {print $2}')
    [ -n "$system_identifier" ] || die "Could not read PostgreSQL system identifier."
    if [ "$system_id_was_missing" -eq 1 ]; then
        note "POSTGRES_SYSTEM_IDENTIFIER=$system_identifier"
    else
        [ "$POSTGRES_SYSTEM_IDENTIFIER" = "$system_identifier" ] ||
            die "POSTGRES_SYSTEM_IDENTIFIER does not match existing PostgreSQL cluster."
    fi
}

ensure_volume "$PG_VOLUME"
ensure_volume "$PUBLIC_VOLUME"
ensure_volume "$PRIVATE_VOLUME"
ensure_volume "$CADDY_DATA_VOLUME"
ensure_volume "$CADDY_CONFIG_VOLUME"
ensure_state_marker "$PUBLIC_VOLUME" "$APP_IMAGE"
ensure_state_marker "$PRIVATE_VOLUME" "$APP_IMAGE"
ensure_state_marker "$CADDY_DATA_VOLUME" "$CADDY_IMAGE"
ensure_state_marker "$CADDY_CONFIG_VOLUME" "$CADDY_IMAGE"
ensure_pg_cluster
sh "$PREFLIGHT_SCRIPT" >/dev/null
note "Provisioning verification passed."
if [ "$system_id_was_missing" -eq 1 ]; then
    note "Set POSTGRES_SYSTEM_IDENTIFIER=$system_identifier in $ENV_FILE before deployment."
fi
