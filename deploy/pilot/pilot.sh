#!/bin/sh
# Local, production-like pilot instance with real accounts and local Mailpit sink.
set -eu
umask 077
cd "$(dirname "$0")/../.."
ROOT="$(pwd -P)"
action="${1:-}"
ENV_FILE="$ROOT/.env.pilot"
PROJECT="imkerverein-pilot"
COMPOSE_FILE="$ROOT/compose.pilot.yaml"
die() { printf '%s\n' "$*" >&2; exit 1; }
random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
docker_local() {
    env -i HOME="$HOME" PATH="$PATH" docker --context default "$@"
}
pc() {
    docker_local compose --project-directory "$ROOT" --env-file "$ENV_FILE" \
        -p "$PROJECT" -f "$COMPOSE_FILE" "$@"
}
[ "$(docker_local context inspect default --format '{{.Endpoints.docker.Host}}')" = unix:///var/run/docker.sock ] ||
    die "Only the default local Unix Docker socket is supported."
[ ! -L "$ENV_FILE" ] || die "Refusing a symlink .env.pilot."
if [ "$action" = init ] && [ ! -e "$ENV_FILE" ]; then
    (set -C; cat > "$ENV_FILE" <<EOF
DJANGO_SECRET_KEY=$(random_hex)
DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=pilot:$(random_hex)
POSTGRES_DB=imkerverein_pilot
POSTGRES_USER=imkerverein_pilot
POSTGRES_PASSWORD=$(random_hex)
DOMAIN=localhost
MAILPIT_UI_PORT=8026
DEFAULT_FROM_EMAIL=pilot@example.invalid
CLUB_NAME=Imkerverein Brohltal
CLUB_TAGLINE=Bienen · Natur · Gemeinschaft
CLUB_HOME_EYEBROW=Imkern im Brohltal
EOF
    )
fi
[ -f "$ENV_FILE" ] || die "Run make pilot-init first."
chmod 600 "$ENV_FILE"
awk -F= '
    /^[[:space:]]*#/ || /^[[:space:]]*$/ {next}
    NF != 2 || seen[$1]++ {bad=1; next}
    $1=="POSTGRES_DB" || $1=="POSTGRES_USER" {if ($2!="imkerverein_pilot") bad=1; next}
    $1=="DJANGO_SECRET_KEY" || $1=="POSTGRES_PASSWORD" {
        if (length($2)!=64 || $2 !~ /^[0-9a-f]+$/) bad=1; next
    }
    $1=="DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS" {
        if ($2 !~ /^[A-Za-z0-9_-]+:[0-9a-f]{64}(,[A-Za-z0-9_-]+:[0-9a-f]{64})*$/) bad=1; next
    }
    $1=="DOMAIN" {
        if ($2 != "localhost") bad=1; next
    }
    $1=="DEFAULT_FROM_EMAIL" {
        if ($2 !~ /^[^[:space:]]+@[^[:space:]]+$/) bad=1; next
    }
    $1=="MAILPIT_UI_PORT" {
        if ($2 !~ /^[0-9]+$/ || $2<1024 || $2>65535) bad=1; next
    }
    $1=="CLUB_NAME" || $1=="CLUB_TAGLINE" || $1=="CLUB_HOME_EYEBROW" {next}
    {bad=1}
    END {
        if (!seen["DJANGO_SECRET_KEY"] || !seen["DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS"] ||
            !seen["POSTGRES_PASSWORD"] || !seen["POSTGRES_DB"] || !seen["POSTGRES_USER"] ||
            !seen["DOMAIN"] || !seen["MAILPIT_UI_PORT"]) bad=1
        exit bad
    }
' "$ENV_FILE" || die "Invalid .env.pilot; expected fixed pilot identities and generated secrets."
keyring="$(awk -F= '$1=="DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS" {print substr($0, index($0, "=") + 1)}' "$ENV_FILE")"
DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS="$keyring" python3 -c '
import os, sys
sys.path.insert(0, "src")
from config.report_keyring import parse_report_hmac_keys
parse_report_hmac_keys(os.environ["DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS"], required=True)
' >/dev/null 2>&1 || die "Invalid pilot report integrity key ring."
pc config --quiet
confirm() { [ "${CONFIRM:-}" = pilot-local ] || die "Destructive pilot operation requires CONFIRM=pilot-local."; }
mailpit_url() {
    port="$(awk -F= '$1=="MAILPIT_UI_PORT" {print $2}' "$ENV_FILE")"
    printf 'http://127.0.0.1:%s' "$port"
}
print_urls() {
    printf '%s\n' "Portal: https://localhost (lokales Caddy-Zertifikat; Browserwarnung ggf. akzeptieren)"
    printf 'Mailpit: %s\n' "$(mailpit_url)"
}
init_stack() {
    pc build app db caddy
    pc run --rm --no-deps --user 0:0 --cap-add CHOWN --entrypoint sh app \
        -c 'chown -R 10001:10001 /app/media/public /app/media/private'
    pc run --rm --no-deps --user 0:0 --cap-add CHOWN --entrypoint sh caddy \
        -c 'chown -R 10001:10001 /data /config'
    pc up -d --wait db mailpit
    pc run --rm --no-deps -T app python src/manage.py migrate --noinput
    pc up -d --wait
    print_urls
    printf '%s\n' "Nächster Schritt: make pilot-bootstrap-admin"
}
up_stack() {
    pc up -d --wait
    print_urls
}
status_stack() {
    pc ps
    printf 'Mailpit: %s\n' "$(mailpit_url)"
    if command -v curl >/dev/null 2>&1; then
        printf 'Portal /readyz/: '
        curl -ksS https://localhost/readyz/ || true
        printf '\n'
    fi
    docker_local volume ls --filter "label=com.docker.compose.project=$PROJECT"
    df -h . 2>/dev/null || true
}
bootstrap_admin() {
    pc ps --status running --services | grep -qx app || die "Run make pilot-up first."
    printf 'E-Mail des ersten Recovery-Administrators: '
    read -r email
    [ -n "$email" ] || die "Keine E-Mail-Adresse angegeben."
    pc exec app python src/manage.py bootstrap_recovery_admin "$email"
    printf '%s\n' "Danach unter https://localhost anmelden und MFA unter /konto/mfa/einrichten/ einrichten."
}
backup_dir() {
    if [ -n "${BACKUP:-}" ]; then
        printf '%s\n' "$BACKUP"
    else
        ls -d "$ROOT"/backups/pilot-* 2>/dev/null | sort | tail -1
    fi
}
verify_backup() {
    [ -n "$dir" ] && [ -d "$dir" ] || die "Backup-Verzeichnis nicht gefunden."
    case "$(cd "$dir" && pwd -P)" in
        "$ROOT"/backups/pilot-*) ;;
        *) die "Backup muss unter backups/pilot-* liegen." ;;
    esac
    [ ! -L "$dir" ] || die "Refusing a symlink backup directory."
    (cd "$dir" && sha256sum -c SHA256SUMS >/dev/null)
    test -s "$dir/database.dump" && test -s "$dir/media.tar"
    pc up -d --wait db >/dev/null
    pc exec -T db pg_restore --list < "$dir/database.dump" >/dev/null
}
backup_stack() {
    pc up -d --wait db >/dev/null
    pc stop worker app
    mkdir -p backups
    [ ! -L backups ] || die "Refusing a symlink backup directory."
    dir="$(mktemp -d "$ROOT/backups/pilot-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
    pc exec -T db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$dir/database.dump"
    pc run --rm --no-deps -T app tar -C /app/media -cf - public private > "$dir/media.tar"
    (cd "$dir" && sha256sum database.dump media.tar > SHA256SUMS)
    cat > "$dir/README.txt" <<EOF
Portable local pilot backup
Created (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)
Git commit: $(git rev-parse HEAD)
Files: database.dump (pg_dump custom format), media.tar (public + private media), SHA256SUMS
Secrets are NOT included. Keep .env.pilot separately in a secure location.
Restore on this or another server with the same pilot script and: make pilot-restore BACKUP=<path> CONFIRM=pilot-local
EOF
    pc up -d --wait app worker caddy >/dev/null
    printf 'Backup erstellt: %s\n' "$dir"
    printf '%s\n' "Konfiguration/Secrets separat sicher aufbewahren: .env.pilot"
}
backup_verify() {
    dir="$(backup_dir)"
    verify_backup
    printf 'Backup gültig: %s\n' "$dir"
}
restore_stack() {
    confirm
    [ -n "${BACKUP:-}" ] || die "Set BACKUP=backups/pilot-..."
    dir="$(backup_dir)"
    verify_backup
    pc stop worker app
    pc exec -T db sh -ec 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --single-transaction --exit-on-error --no-owner --no-privileges' < "$dir/database.dump"
    pc run --rm --no-deps -T app sh -ec 'find /app/media/public /app/media/private -mindepth 1 -exec rm -rf {} + && tar -C /app/media -xf -' < "$dir/media.tar"
    pc run --rm --no-deps -T app python src/manage.py migrate --check
    pc run --rm --no-deps -T app python src/manage.py mail_outbox --quarantine-restored
    pc up -d --wait app caddy mailpit >/dev/null
    state="$(pc run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state)"
    printf 'Restore abgeschlossen. Portal: https://localhost · Mailstatus: %s\n' "$state"
    printf '%s\n' "Worker bleibt nach Restore absichtlich gestoppt, bis die Mail-Sperre geprüft und freigegeben wurde."
    printf '%s\n' "Status prüfen: docker compose --env-file .env.pilot -p $PROJECT -f compose.pilot.yaml run --rm --no-deps -T app python src/manage.py mail_outbox --status"
}
update_stack() {
    pc build app
    pc stop worker app
    pc up -d --wait db mailpit
    pc run --rm --no-deps -T app python src/manage.py migrate --noinput
    pc up -d --wait app worker caddy
    print_urls
}
case "$action" in
    init) init_stack ;;
    up) up_stack ;;
    down) pc down --remove-orphans ;;
    status) status_stack ;;
    logs) pc logs --tail=100 -f app worker caddy mailpit db ;;
    bootstrap-admin) bootstrap_admin ;;
    backup) backup_stack ;;
    backup-verify) backup_verify ;;
    restore) restore_stack ;;
    update) update_stack ;;
    mail-status) pc run --rm --no-deps -T app python src/manage.py mail_outbox --status ;;
    *) die "Unknown pilot action: $action" ;;
esac
