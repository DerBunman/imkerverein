#!/bin/sh
# Local-only tooling: never source .env or accept an alternate Compose project/file.
set -eu
umask 077
cd "$(dirname "$0")/../.."
ROOT="$(pwd -P)"
action="${1:-}"
die() { printf '%s\n' "$*" >&2; exit 1; }
random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
docker_local() { env -i HOME="$HOME" PATH="$PATH" docker --context default "$@"; }
dc() { docker_local compose --project-directory "$ROOT" --env-file "$ROOT/.env" -p imkerverein-dev -f "$ROOT/compose.yaml" "$@"; }
tc() { docker_local compose --project-directory "$ROOT" --env-file "$ROOT/.env" -p imkerverein-dev-test -f "$ROOT/compose.test.yaml" "$@"; }
[ "$(docker_local context inspect default --format '{{.Endpoints.docker.Host}}')" = unix:///var/run/docker.sock ] ||
    die "Only the default local Unix Docker socket is supported."
[ ! -L .env ] || die "Refusing a symlink .env."
if [ "$action" = init ] && [ ! -e .env ]; then
    (set -C; printf '%s\n' "DJANGO_SECRET_KEY=$(random_hex)" POSTGRES_DB=imkerverein_dev POSTGRES_USER=imkerverein_dev "POSTGRES_PASSWORD=$(random_hex)" "TEST_POSTGRES_PASSWORD=$(random_hex)" DEV_PORT=8000 MAILPIT_PORT=8025 > .env)
fi
[ -f .env ] || die "Run make init first."
# Only the fixed local database identity, literal secrets and localhost port overrides.
# No interpolation, arbitrary environment assignment, shell expansion or production credentials.
awk -F= '
    /^[[:space:]]*#/ || /^[[:space:]]*$/ {next}
    NF != 2 || seen[$1]++ {bad=1; next}
    $1=="POSTGRES_DB" || $1=="POSTGRES_USER" {if ($2!="imkerverein_dev") bad=1; next}
    $1=="DJANGO_SECRET_KEY" || $1=="POSTGRES_PASSWORD" || $1=="TEST_POSTGRES_PASSWORD" {
        if (length($2)!=64 || $2 !~ /^[0-9a-f]+$/) bad=1; next
    }
    $1=="DEV_PORT" || $1=="MAILPIT_PORT" {
        if ($2 !~ /^[0-9]+$/ || $2<1024 || $2>65535) bad=1; next
    }
    {bad=1}
    END {
        if (!seen["DJANGO_SECRET_KEY"] || !seen["POSTGRES_PASSWORD"] ||
            !seen["POSTGRES_DB"] || !seen["POSTGRES_USER"]) bad=1
        exit bad
    }
' .env || die "Invalid local .env. See docs/LOCAL_DEVELOPMENT.md; no values changed."
if ! grep -q '^TEST_POSTGRES_PASSWORD=' .env; then
    [ "$action" = init ] || die "Run make init to add an isolated test secret."
    printf '\nTEST_POSTGRES_PASSWORD=%s\n' "$(random_hex)" >> .env
fi
chmod 600 .env
dc config --quiet
tc config --quiet
confirm() { [ "${CONFIRM:-}" = local-dev ] || die "Destructive local operation requires CONFIRM=local-dev."; }
verify_volumes() {
    for name in pgdata media_public media_private; do
        volume="imkerverein-dev_$name"
        if docker_local volume inspect "$volume" >/dev/null 2>&1; then
            [ "$(docker_local volume inspect --format '{{index .Labels "com.docker.compose.project"}}' "$volume")" = imkerverein-dev ] &&
            [ "$(docker_local volume inspect --format '{{index .Labels "com.docker.compose.volume"}}' "$volume")" = "$name" ] ||
                die "Volume $volume does not belong to the local project."
        fi
    done
}
seed() { dc run --rm --no-deps -T app python devtools/seed.py; }
migrate() { dc up -d --wait db; dc run --rm --no-deps -T app python src/manage.py migrate --noinput; }
backup() {
    verify_volumes
    dc up -d --wait db
    dc stop worker app
    if [ "${1:-}" = recovery ]; then
        # Preserve even an inconsistent current state before an explicit restore.
        dc run --rm --no-deps -T app python src/manage.py audit_cms_media
    else
        dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check
    fi
    mkdir -p backups
    [ ! -L backups ] || die "Refusing a symlink backup directory."
    target="$(mktemp -d "$ROOT/backups/local-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
    dc exec -T db pg_dump -U imkerverein_dev -d imkerverein_dev -Fc > "$target/database.dump"
    dc run --rm --no-deps -T app tar -C /app/media -cf - public private > "$target/media.tar"
    dc exec -T db pg_restore --list < "$target/database.dump" >/dev/null
    dc run --rm --no-deps -T app python devtools/media_archive.py validate < "$target/media.tar"
    (cd "$target"; sha256sum database.dump media.tar > SHA256SUMS)
    printf 'Local backup: %s\n' "$target"
    # Recovery backup must not restart any writer before the restore.
    if [ "${1:-}" != recovery ]; then
        dc up -d --wait app worker
    fi
}
verify_volumes
case "$action" in
    init) dc build app db; dc stop worker app; migrate; seed ;;
    up) dc up -d --wait ;;
    update) dc build --pull app db; dc stop worker app; migrate; seed; dc up -d --wait ;;
    seed) dc up -d --wait db; seed ;;
    test)
        dc build app db
        trap 'tc down --volumes --remove-orphans' EXIT
        tc up -d --wait test-db
        tc run --rm -T test
        ;;
    lint) dc run --rm --no-deps -T app ruff check src tests devtools ;;
    logs) dc logs --tail=100 -f ;;
    down) dc down --remove-orphans ;;
    backup) backup ;;
    restore)
        confirm
        [ -d "${BACKUP:-}" ] && [ ! -L "$BACKUP" ] || die "Specify a local backup directory."
        source="$(cd "$BACKUP" && pwd -P)"
        case "$source" in "$ROOT"/backups/local-*) ;; *) die "Restore only local backups." ;; esac
        for file in database.dump media.tar SHA256SUMS; do
            [ -f "$source/$file" ] && [ ! -L "$source/$file" ] || die "Missing or invalid backup file."
        done
        (cd "$source"; sha256sum database.dump media.tar | cmp - SHA256SUMS) || die "Backup checksum mismatch."
        dc up -d --wait db
        dc exec -T db pg_restore --list < "$source/database.dump" >/dev/null
        dc run --rm --no-deps -T app python devtools/media_archive.py validate < "$source/media.tar"
        backup recovery
        dc stop worker app
        # Replace objects from the dump, transactionally. Local-only; schema must match.
        dc exec -T db pg_restore -U imkerverein_dev -d imkerverein_dev --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges < "$source/database.dump"
        dc run --rm --no-deps -T app python devtools/media_archive.py restore < "$source/media.tar"
        dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check
        # A restored job may already have reached SMTP after the backup.
        dc run --rm --no-deps -T app python src/manage.py mail_outbox --quarantine-restored
        dc up -d --wait app worker
        ;;
    reset)
        confirm
        dc down --remove-orphans
        for name in pgdata media_public media_private; do
            volume="imkerverein-dev_$name"
            if docker_local volume inspect "$volume" >/dev/null 2>&1; then
                docker_local volume rm "$volume"
            fi
        done
        ;;
    mail-run) dc exec -T app python src/manage.py mail_outbox ;;
    mail-status) dc exec -T app python src/manage.py mail_outbox --status ;;
    payment-mock) dc run --rm --no-deps -T app python devtools/payment_mock.py --reference demo-order --amount-cents 1200 ;;
    *) die "Unknown local command." ;;
esac
