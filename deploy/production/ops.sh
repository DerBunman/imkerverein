#!/bin/sh
# Manual production operations: preflight, backup, deploy, restore, rollback, smoke.
# Runs against the production Compose stack with an exclusive host lock and
# stop-based write pause; no application data is ever deleted by this script.
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
export ROOT
. "$SCRIPT_DIR/lib.sh"

WORK_DIR=""
TMP_BACKUP_DIR=""
LAST_BACKUP_DIR=""
cleanup() {
    if [ -n "$TMP_BACKUP_DIR" ] && [ -e "$TMP_BACKUP_DIR" ]; then
        rm -rf "$TMP_BACKUP_DIR"
    fi
    if [ -n "$WORK_DIR" ] && [ -e "$WORK_DIR" ]; then
        rm -rf "$WORK_DIR"
    fi
}
trap cleanup EXIT INT TERM HUP

usage() {
    cat <<'EOF'
Usage: deploy/production/ops.sh <command> [arguments]
Commands:
  preflight                    Validate environment, images and external volumes (read-only)
  status                       Show production container status
  smoke                        Check migrations, media audit and app health/readiness
  backup                       Stop writers, create/verify encrypted offsite backup, restart if running
  backup-verify [BACKUP_DIR]   Verify an encrypted backup (default: newest)
  deploy                       Backup, migrate, start current images and smoke-test
  restore BACKUP_DIR           Explicitly restore a verified backup (CONFIRM=restore-<instance>)
  rollback                     Roll back images to previous release if schema-compatible
                               (CONFIRM=rollback-<instance>)
  bootstrap-admin EMAIL        Interactive one-time recovery administrator bootstrap
EOF
}

prepare_common() {
    ensure_local_docker
    require_cmd python3 stat awk od date tar gzip sha256sum openssl flock
    load_env_file
    require_env IMKERVEREIN_INSTANCE_ID APP_IMAGE POSTGRES_IMAGE CADDY_IMAGE \
        DOMAIN POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD \
        DJANGO_SECRET_KEY DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS POSTGRES_SYSTEM_IDENTIFIER
}

new_workdir() {
    state_init
    WORK_DIR=$(mktemp -d "$STATE_DIR/work.XXXXXX")
}

preflight_check() {
    verify_compose_config
    sh "$PREFLIGHT_SCRIPT"
}

db_has_migrations_table() {
    result=$(dc exec -T -u postgres db sh -ec \
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "SELECT to_regclass(\$\$public.django_migrations\$\$) IS NOT NULL"' 2>/dev/null) || return 1
    [ "$result" = "t" ]
}

db_migrations_to() {
    target="$1"
    if db_has_migrations_table; then
        dc exec -T -u postgres db sh -ec \
            'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "SELECT concat(app, chr(46), name) FROM django_migrations ORDER BY app, name"' > "$target"
    else
        : > "$target"
    fi
}

ensure_image_present() {
    image_ref="$1"
    if ! docker_local image inspect "$image_ref" >/dev/null 2>&1; then
        note "Pulling image: $image_ref"
        docker_local pull "$image_ref" >/dev/null
    fi
}

stop_writers() {
    dc stop worker app >/dev/null 2>&1 || true
}

stop_stack_for_restore() {
    dc stop worker app caddy >/dev/null 2>&1 || true
}

smoke_check() {
    dc run --rm --no-deps -T app python src/manage.py migrate --check
    dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check
    dc exec -T app python -c '
import urllib.request
for path in ("/healthz/", "/readyz/"):
    urllib.request.urlopen("http://localhost:8000" + path, timeout=5).close()
print("health/ready OK")
'
}

create_backup() {
    require_backup_configuration
    backup_id="$(date -u +%Y%m%dT%H%M%SZ)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
    TMP_BACKUP_DIR="$BACKUP_DEST/.incomplete-$backup_id"
    mkdir -p "$TMP_BACKUP_DIR"
    chmod 700 "$TMP_BACKUP_DIR"
    stage="$WORK_DIR/backup-stage"
    rm -rf "$stage"
    mkdir -p "$stage"
    db_migrations_to "$stage/migrations.txt"
    if [ -s "$stage/migrations.txt" ]; then
        dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check >/dev/null
    fi
    dc exec -T -u postgres db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$stage/database.dump"
    test -s "$stage/database.dump" || die "Database dump is empty."
    dc exec -T -u postgres db pg_restore --list < "$stage/database.dump" >/dev/null
    dc run --rm --no-deps -T app tar -C /app/media -cf - public private > "$stage/media.tar"
    test -s "$stage/media.tar" || die "Media archive is empty."
    dc run --rm --no-deps -T caddy tar -C / -cf - data config > "$stage/caddy.tar"
    test -s "$stage/caddy.tar" || die "Caddy state archive is empty."
    created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    python3 "$DEPLOY_DIR/state_tool.py" write-backup-metadata \
        --output "$stage/metadata.json" \
        --instance-id "$IMKERVEREIN_INSTANCE_ID" \
        --app "$APP_IMAGE" --postgres "$POSTGRES_IMAGE" --caddy "$CADDY_IMAGE" \
        --migrations-file "$stage/migrations.txt" \
        --created-at "$created_at"
    tar -C "$stage" -czf "$WORK_DIR/backup.tar.gz" .
    run_backup_crypto encrypt \
        --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
        --input "$WORK_DIR/backup.tar.gz" \
        --output "$TMP_BACKUP_DIR/backup.tar.gz.enc" \
        --manifest "$TMP_BACKUP_DIR/manifest.json"
    run_backup_crypto verify \
        --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
        --input "$TMP_BACKUP_DIR/backup.tar.gz.enc" \
        --manifest "$TMP_BACKUP_DIR/manifest.json"
    printf '%s\n' "$created_at" > "$TMP_BACKUP_DIR/created_at.txt"
    backup_dir="$BACKUP_DEST/$backup_id"
    mv "$TMP_BACKUP_DIR" "$backup_dir"
    TMP_BACKUP_DIR=""
    LAST_BACKUP_DIR="$backup_dir"
    note "Backup created and verified: $backup_dir"
}

resolve_backup_dir() {
    backup_arg="${1:-${BACKUP:-}}"
    if [ -z "$backup_arg" ]; then
        backup_arg="$(ls -1dt "$BACKUP_DEST"/*/ 2>/dev/null | head -n 1 | sed 's:/$::')"
    fi
    [ -n "$backup_arg" ] && [ -d "$backup_arg" ] || die "Backup directory missing: $backup_arg"
    [ ! -L "$backup_arg" ] || die "Refusing symlink backup directory."
    print_backup_dir=$(CDPATH= cd -- "$backup_arg" && pwd)
    for required_file in backup.tar.gz.enc manifest.json; do
        [ -f "$print_backup_dir/$required_file" ] || die "Backup file missing: $required_file"
    done
    printf '%s\n' "$print_backup_dir"
}

verify_backup_dir() {
    backup_dir="$1"
    require_backup_configuration
    run_backup_crypto verify \
        --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
        --input "$backup_dir/backup.tar.gz.enc" \
        --manifest "$backup_dir/manifest.json"
}

extract_verified_backup() {
    backup_dir="$1"
    verify_backup_dir "$backup_dir"
    run_backup_crypto decrypt \
        --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
        --input "$backup_dir/backup.tar.gz.enc" \
        --manifest "$backup_dir/manifest.json" \
        --output "$WORK_DIR/restore.tar.gz"
    restore_dir="$WORK_DIR/restore"
    rm -rf "$restore_dir"
    mkdir -p "$restore_dir"
    tar -C "$restore_dir" -xzf "$WORK_DIR/restore.tar.gz"
    for required_file in database.dump media.tar caddy.tar metadata.json migrations.txt; do
        test -f "$restore_dir/$required_file" || die "Restore archive incomplete: $required_file"
    done
    backup_instance=$(python3 "$DEPLOY_DIR/state_tool.py" read-field \
        --file "$restore_dir/metadata.json" --field instance_id)
    [ "$backup_instance" = "$IMKERVEREIN_INSTANCE_ID" ] ||
        die "Backup instance identity does not match this deployment."
}

restore_media_from() {
    media_tar="$1"
    dc run --rm --no-deps -T app sh -ec '
        find /app/media/public /app/media/private -mindepth 1 -exec rm -rf {} +
        tar -C /app/media -xf -
    ' < "$media_tar"
}

restore_caddy_from() {
    caddy_tar="$1"
    dc run --rm --no-deps -T caddy sh -ec 'tar -C / -xf -' < "$caddy_tar"
}

save_release_from_current_env() {
    output="$1"
    migrations_file="$2"
    backup_dir="${3:-}"
    if [ -n "$backup_dir" ]; then
        python3 "$DEPLOY_DIR/state_tool.py" write-release \
            --output "$output" \
            --instance-id "$IMKERVEREIN_INSTANCE_ID" \
            --app "$APP_IMAGE" --postgres "$POSTGRES_IMAGE" --caddy "$CADDY_IMAGE" \
            --migrations-file "$migrations_file" \
            --backup-dir "$backup_dir"
    else
        python3 "$DEPLOY_DIR/state_tool.py" write-release \
            --output "$output" \
            --instance-id "$IMKERVEREIN_INSTANCE_ID" \
            --app "$APP_IMAGE" --postgres "$POSTGRES_IMAGE" --caddy "$CADDY_IMAGE" \
            --migrations-file "$migrations_file"
    fi
}

archive_previous_release() {
    if [ -f "$STATE_DIR/release.current.json" ]; then
        cp "$STATE_DIR/release.current.json" "$STATE_DIR/release.previous.tmp"
        mv "$STATE_DIR/release.previous.tmp" "$STATE_DIR/release.previous.json"
    fi
}

cmd_preflight() {
    prepare_common
    preflight_check
    note "Preflight passed."
}

cmd_status() {
    prepare_common
    dc ps
}

cmd_smoke() {
    prepare_common
    smoke_check
    note "Smoke tests passed."
}

cmd_backup() {
    prepare_common
    require_backup_configuration
    acquire_lock
    new_workdir
    was_running=0
    if dc ps --status running --services 2>/dev/null | grep -qx 'app'; then
        was_running=1
    fi
    dc up -d --wait db >/dev/null 2>&1 || die "Database is not available."
    stop_writers
    if ! create_backup; then
        die "Backup failed; writer services remain stopped."
    fi
    if [ "$was_running" -eq 1 ]; then
        dc up -d --wait app worker caddy >/dev/null
    fi
}

cmd_backup_verify() {
    prepare_common
    require_backup_configuration
    backup_dir=$(resolve_backup_dir "${1:-}")
    verify_backup_dir "$backup_dir"
    note "Backup verified: $backup_dir"
}

cmd_deploy() {
    prepare_common
    require_backup_configuration
    acquire_lock
    preflight_check
    new_workdir
    ensure_image_present "$APP_IMAGE"
    ensure_image_present "$POSTGRES_IMAGE"
    ensure_image_present "$CADDY_IMAGE"
    dc up -d --wait db >/dev/null 2>&1 || die "Database is not available."
    stop_writers
    if ! create_backup; then
        die "Pre-migration backup failed; no migration was run and writers remain stopped."
    fi
    if ! dc run --rm --no-deps -T app python src/manage.py migrate --noinput; then
        die "Migration failed; writers remain stopped. Backup: $LAST_BACKUP_DIR"
    fi
    if ! dc up -d --wait; then
        stop_writers
        die "Deployment start failed; writers stopped. Backup: $LAST_BACKUP_DIR"
    fi
    if ! smoke_check; then
        stop_writers
        die "Post-deploy smoke test failed; writers stopped. Backup: $LAST_BACKUP_DIR"
    fi
    migrations_file="$WORK_DIR/current-migrations.txt"
    db_migrations_to "$migrations_file"
    archive_previous_release
    save_release_from_current_env "$STATE_DIR/release.current.json" "$migrations_file" "$LAST_BACKUP_DIR"
    note "Deployment completed. Backup: $LAST_BACKUP_DIR"
}

cmd_restore() {
    prepare_common
    require_backup_configuration
    confirm_required "restore-$IMKERVEREIN_INSTANCE_ID"
    [ -n "${1:-${BACKUP:-}}" ] || die "BACKUP directory required."
    acquire_lock
    preflight_check
    new_workdir
    backup_dir=$(resolve_backup_dir "${1:-${BACKUP:-}}")
    extract_verified_backup "$backup_dir"
    dc up -d --wait db >/dev/null 2>&1 || die "Database is not available."
    stop_stack_for_restore
    if ! dc exec -T -u postgres db sh -ec \
        'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges' \
        < "$WORK_DIR/restore/database.dump"; then
        die "Database restore failed; services remain stopped."
    fi
    if ! restore_media_from "$WORK_DIR/restore/media.tar"; then
        die "Media restore failed; services remain stopped."
    fi
    if ! restore_caddy_from "$WORK_DIR/restore/caddy.tar"; then
        die "Caddy state restore failed; services remain stopped."
    fi
    if ! dc run --rm --no-deps -T app python src/manage.py migrate --check; then
        die "Restored database schema does not match the current application; services remain stopped."
    fi
    if ! dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check; then
        die "Restored media audit failed; services remain stopped."
    fi
    dc run --rm --no-deps -T -e IMKERVEREIN_OPERATIONS_ENABLED=1 app \
        python src/manage.py mail_outbox --quarantine-restored >/dev/null
    restore_state=$(dc run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state)
    [ "$restore_state" = "blocked" ] ||
        die "Restore mail fence state is not blocked; services remain stopped."
    if ! dc up -d --wait app caddy; then
        die "Restored stack failed to start; worker remains stopped."
    fi
    if ! smoke_check; then
        stop_writers
        die "Post-restore smoke test failed; worker remains stopped."
    fi
    note "Restore completed from $backup_dir. Worker remains stopped until reconciliation and mail-fence review."
}

cmd_rollback() {
    prepare_common
    confirm_required "rollback-$IMKERVEREIN_INSTANCE_ID"
    acquire_lock
    new_workdir
    previous="$STATE_DIR/release.previous.json"
    [ -f "$previous" ] || die "No previous release record available."
    old_app=$(python3 "$DEPLOY_DIR/state_tool.py" read-field --file "$previous" --field images.app)
    old_postgres=$(python3 "$DEPLOY_DIR/state_tool.py" read-field --file "$previous" --field images.postgres)
    old_caddy=$(python3 "$DEPLOY_DIR/state_tool.py" read-field --file "$previous" --field images.caddy)
    APP_IMAGE="$old_app"
    POSTGRES_IMAGE="$old_postgres"
    CADDY_IMAGE="$old_caddy"
    export APP_IMAGE POSTGRES_IMAGE CADDY_IMAGE
    preflight_check
    ensure_image_present "$APP_IMAGE"
    ensure_image_present "$POSTGRES_IMAGE"
    ensure_image_present "$CADDY_IMAGE"
    dc up -d --wait db >/dev/null 2>&1 || die "Database is not available."
    current_migrations="$WORK_DIR/current-migrations.txt"
    db_migrations_to "$current_migrations"
    if ! python3 "$DEPLOY_DIR/state_tool.py" migrations-match \
        --release-file "$previous" --migrations-file "$current_migrations"; then
        die "Rollback refused: applied database migrations differ from the previous release (forward fix or authorized restore required)."
    fi
    if ! dc run --rm --no-deps -T app python src/manage.py migrate --check; then
        die "Rollback refused: old application reports incompatible database schema."
    fi
    stop_writers
    if ! dc up -d --wait; then
        stop_writers
        die "Rollback start failed; writers remain stopped."
    fi
    if ! smoke_check; then
        stop_writers
        die "Rollback smoke test failed; writers remain stopped."
    fi
    python3 "$DEPLOY_DIR/state_tool.py" update-env-images \
        --env-file "$ENV_FILE" --app "$old_app" --postgres "$old_postgres" --caddy "$old_caddy"
    cp "$previous" "$STATE_DIR/release.current.tmp"
    mv "$STATE_DIR/release.current.tmp" "$STATE_DIR/release.current.json"
    rm -f "$previous"
    note "Rollback completed to previous schema-compatible release."
}

cmd_bootstrap_admin() {
    prepare_common
    [ "${IMKERVEREIN_OPERATIONS_ENABLED:-}" = "1" ] ||
        die "Set IMKERVEREIN_OPERATIONS_ENABLED=1 in the protected production environment first."
    [ -n "${1:-}" ] || die "Usage: ops.sh bootstrap-admin EMAIL"
    dc exec app python src/manage.py bootstrap_recovery_admin "$1"
}

main() {
    [ "$#" -ge 1 ] || { usage >&2; exit 2; }
    command_name="$1"
    shift
    case "$command_name" in
        preflight) cmd_preflight ;;
        status) cmd_status ;;
        smoke) cmd_smoke ;;
        backup) cmd_backup ;;
        backup-verify) cmd_backup_verify "$@" ;;
        deploy) cmd_deploy ;;
        restore) cmd_restore "$@" ;;
        rollback) cmd_rollback ;;
        bootstrap-admin) cmd_bootstrap_admin "$@" ;;
        *) usage >&2; exit 2 ;;
    esac
}

main "$@"
