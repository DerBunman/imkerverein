#!/bin/sh
# Shared fail-closed helpers for production provisioning and operations.
# Requires ROOT to point at the repository checkout before sourcing.
set -eu
umask 077

: "${ROOT:?ROOT must be set before sourcing production/lib.sh}"
DEPLOY_DIR="${DEPLOY_DIR:-$ROOT/deploy/production}"
ENV_FILE="${PRODUCTION_ENV_FILE:-$ROOT/.env.production}"
COMPOSE_FILE="${PRODUCTION_COMPOSE_FILE:-$ROOT/compose.production.yaml}"
COMPOSE_OVERRIDE="${PRODUCTION_COMPOSE_OVERRIDE:-}"
PROJECT="${PRODUCTION_PROJECT:-imkerverein-prod}"
STATE_DIR="${PRODUCTION_STATE_DIR:-/var/lib/imkerverein-prod}"
PREFLIGHT_SCRIPT="${PRODUCTION_PREFLIGHT_SCRIPT:-$DEPLOY_DIR/preflight.sh}"

die() { printf '%s\n' "$*" >&2; exit 1; }
warn() { printf '%s\n' "WARN: $*" >&2; }
note() { printf '%s\n' "$*"; }

require_cmd() {
    for command_name in "$@"; do
        command -v "$command_name" >/dev/null 2>&1 || die "Required command missing: $command_name"
    done
}

ensure_local_docker() {
    require_cmd docker
    docker_host="$(docker --context default context inspect default --format '{{.Endpoints.docker.Host}}' 2>/dev/null)" ||
        die "Cannot inspect local Docker context."
    [ "$docker_host" = "unix:///var/run/docker.sock" ] ||
        die "Only the default local Unix Docker socket is supported."
}

docker_local() {
    docker --context default "$@"
}

load_env_file() {
    [ -f "$ENV_FILE" ] || die "Production environment file missing: $ENV_FILE"
    [ ! -L "$ENV_FILE" ] || die "Refusing symlink production environment file."
    env_mode="$(stat -c %a "$ENV_FILE" 2>/dev/null)" || die "Cannot inspect production environment file."
    case "$env_mode" in
        400|600) ;;
        *) die "Production environment file must have mode 400 or 600 (found $env_mode)." ;;
    esac
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            ''|'#'*) continue ;;
        esac
        key="${line%%=*}"
        value="${line#*=}"
        [ "$key" != "$line" ] || die "Malformed line in production environment file (missing '=')."
        case "$key" in
            ''|*[!A-Za-z0-9_]*) die "Invalid variable name in production environment file: $key" ;;
        esac
        export "$key=$value"
    done < "$ENV_FILE"
}

require_env() {
    for required_name in "$@"; do
        eval "required_value=\${$required_name:-}"
        [ -n "$required_value" ] || die "Required production environment variable missing: $required_name"
    done
}

confirm_required() {
    expected="$1"
    [ "${CONFIRM:-}" = "$expected" ] ||
        die "Destructive or privileged operation requires CONFIRM=$expected."
}

state_init() {
    [ ! -L "$STATE_DIR" ] || die "Refusing symlink production state directory."
    mkdir -p "$STATE_DIR"
    chmod 700 "$STATE_DIR"
}

acquire_lock() {
    state_init
    exec 9>"$STATE_DIR/operation.lock"
    flock -n 9 || die "Another production operation holds the exclusive lock."
}

dc() {
    if [ -n "$COMPOSE_OVERRIDE" ]; then
        docker --context default compose \
            --project-directory "$ROOT" \
            --env-file "$ENV_FILE" \
            -p "$PROJECT" \
            -f "$COMPOSE_FILE" \
            -f "$COMPOSE_OVERRIDE" \
            "$@"
    else
        docker --context default compose \
            --project-directory "$ROOT" \
            --env-file "$ENV_FILE" \
            -p "$PROJECT" \
            -f "$COMPOSE_FILE" \
            "$@"
    fi
}

compose_volume_name() {
    volume_key="$1"
    dc config --format json | python3 -c '
import json, sys
data = json.load(sys.stdin)
volumes = data.get("volumes") or {}
entry = volumes.get(sys.argv[1])
if not isinstance(entry, dict) or not entry.get("name"):
    raise SystemExit(f"Compose volume missing or unnamed: {sys.argv[1]}")
print(entry["name"])
' "$volume_key"
}

verify_compose_config() {
    dc config --quiet
}

require_backup_configuration() {
    [ -n "${BACKUP_DEST:-}" ] || die "BACKUP_DEST is required for encrypted backups."
    [ -d "$BACKUP_DEST" ] || die "Backup destination directory missing: $BACKUP_DEST"
    [ ! -L "$BACKUP_DEST" ] || die "Refusing symlink backup destination."
    [ -n "${BACKUP_PASSPHRASE_FILE:-}" ] || die "BACKUP_PASSPHRASE_FILE is required."
    [ -f "$BACKUP_PASSPHRASE_FILE" ] || die "Backup passphrase file missing."
    [ ! -L "$BACKUP_PASSPHRASE_FILE" ] || die "Refusing symlink backup passphrase file."
    pass_mode="$(stat -c %a "$BACKUP_PASSPHRASE_FILE" 2>/dev/null)" || die "Cannot inspect backup passphrase file."
    case "$pass_mode" in
        400|600) ;;
        *) die "Backup passphrase file must have mode 400 or 600 (found $pass_mode)." ;;
    esac
}

run_backup_crypto() {
    python3 "$DEPLOY_DIR/backup_crypto.py" "$@"
}
