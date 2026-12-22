#!/bin/sh
# Local-only tooling: never source .env or accept an alternate Compose project/file.
set -eu
umask 077
cd "$(dirname "$0")/../.."
ROOT="$(pwd -P)"
action="${1:-}"
die() { printf '%s\n' "$*" >&2; exit 1; }
random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
docker_local() {
    env -i HOME="$HOME" PATH="$PATH" PYTEST_XDIST_AUTO_NUM_WORKERS="${PYTEST_XDIST_AUTO_NUM_WORKERS:-}" \
        docker --context default "$@"
}
dc() { docker_local compose --project-directory "$ROOT" --env-file "$ROOT/.env" -p imkerverein-dev -f "$ROOT/compose.yaml" "$@"; }
tc() { docker_local compose --project-directory "$ROOT" --env-file "$ROOT/.env" -p imkerverein-dev-test -f "$ROOT/compose.test.yaml" "$@"; }
[ "$(docker_local context inspect default --format '{{.Endpoints.docker.Host}}')" = unix:///var/run/docker.sock ] ||
    die "Only the default local Unix Docker socket is supported."
[ ! -L .env ] || die "Refusing a symlink .env."
if [ "$action" = init ] && [ ! -e .env ]; then
    (set -C; printf '%s\n' "DJANGO_SECRET_KEY=$(random_hex)" "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=local:$(random_hex)" POSTGRES_DB=imkerverein_dev POSTGRES_USER=imkerverein_dev "POSTGRES_PASSWORD=$(random_hex)" "TEST_POSTGRES_PASSWORD=$(random_hex)" DEV_PORT=8000 MAILPIT_PORT=8025 > .env)
fi
[ -f .env ] || die "Run make init first."
case "$action" in
    init|up|update|down|seed|restore|backup|backup-prune|reset|mail-run)
        exec 9<.env
        flock -n 9 || die "Local maintenance already in progress."
        ;;
esac
if [ "$action" = init ] && ! grep -q '^DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=' .env; then
    printf '\nDJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=local:%s\n' "$(random_hex)" >> .env
fi
# Only the fixed local database identity, literal secrets and localhost port overrides.
# No interpolation, arbitrary environment assignment, shell expansion or production credentials.
awk -F= '
    /^[[:space:]]*#/ || /^[[:space:]]*$/ {next}
    NF != 2 || seen[$1]++ {bad=1; next}
    $1=="POSTGRES_DB" || $1=="POSTGRES_USER" {if ($2!="imkerverein_dev") bad=1; next}
    $1=="DJANGO_SECRET_KEY" || $1=="POSTGRES_PASSWORD" || $1=="TEST_POSTGRES_PASSWORD" {
        if (length($2)!=64 || $2 !~ /^[0-9a-f]+$/) bad=1; next
    }
    $1=="DJANGO_SECRET_KEY_FALLBACKS" {
        count=split($2, keys, ",")
        for (i=1; i<=count; i++) {
            if (length(keys[i])!=64 || keys[i] !~ /^[0-9a-f]+$/) bad=1
        }
        next
    }
    $1=="DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS" {next}
    $1=="DEV_ANNUAL_DATE" {
        if ($2!="" && $2 !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/) bad=1; next
    }
    $1=="CLUB_NAME" || $1=="CLUB_TAGLINE" || $1=="CLUB_HOME_EYEBROW" {
        if ($2 ~ /^[[:space:]]*$/) bad=1; next
    }
    $1=="CONTACT_RECIPIENT" {
        if ($2 !~ /^[A-Za-z0-9._%+-]+@example[.]invalid$/) bad=1; next
    }
    $1=="DEV_PORT" || $1=="MAILPIT_PORT" {
        if ($2 !~ /^[0-9]+$/ || $2<1024 || $2>65535) bad=1; next
    }
    {bad=1}
    END {
        if (!seen["DJANGO_SECRET_KEY"] || !seen["DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS"] ||
            !seen["POSTGRES_PASSWORD"] ||
            !seen["POSTGRES_DB"] || !seen["POSTGRES_USER"]) bad=1
        exit bad
    }
' .env || die "Invalid local .env. See docs/LOCAL_DEVELOPMENT.md; no values changed."
if ! awk -F= '$1=="DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS" {printf "%s", substr($0, index($0, "=") + 1)}' .env |
    python3 src/config/report_keyring.py; then
    die "Invalid local report integrity key ring; no values changed."
fi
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
start_stack() {
    dc stop worker mailpit
    dc up -d --wait db
    dc run --rm --no-deps -T app python src/manage.py migrate --check
    state="$(dc run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state)"
    case "$state" in
        open) dc up -d --wait app mailpit worker ;;
        blocked)
            dc up -d --wait app
            printf '%s\n' 'Mailversand gesperrt: Worker und Mailpit bleiben gestoppt. Siehe make mail-status.'
            ;;
        *) die "Cannot verify mail gate." ;;
    esac
}
restore_database() (
    # Never restore an archived "open" flag. The table is recreated EMPTY in
    # the restore transaction: the application and DB trigger both deny mail
    # from commit until quarantine_restored has retired the restored leases.
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
    dc exec -T db pg_restore --list < "$source/database.dump" > "$work/archive"
    awk '
        / TABLE DATA public notifications_restorequarantine / {gate++; next}
        / TRIGGER public notifications_outboxmessage notifications_mail_fence / {fence++}
        {print}
        END {if (gate != 1 || fence != 1) exit 1}
    ' "$work/archive" > "$work/restore" || die "Backup lacks the expected mail fence; restore refused."
    list="$(dc exec -T db mktemp)"
    trap 'rm -rf "$work"; dc exec -T db rm -f -- "$list"' EXIT
    dc exec -T db sh -ec 'cat > "$1"' sh "$list" < "$work/restore"
    dc exec -T db pg_restore -U imkerverein_dev -d imkerverein_dev --clean --if-exists \
        --use-list="$list" --single-transaction --exit-on-error --no-owner --no-privileges < "$source/database.dump"
)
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
        start_stack
    fi
}
backup_verify() {
    verify_volumes
    target="${BACKUP:-}"
    if [ -z "$target" ]; then
        target="$(find backups -maxdepth 1 -mindepth 1 -type d -name 'local-*' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2-)"
    fi
    [ -n "$target" ] && [ -d "$target" ] && [ ! -L "$target" ] || die "Specify a local backup directory."
    source="$(cd "$target" && pwd -P)"
    case "$source" in "$ROOT"/backups/local-*) ;; *) die "Verify only local backups." ;; esac
    for file in database.dump media.tar SHA256SUMS; do
        [ -f "$source/$file" ] && [ ! -L "$source/$file" ] || die "Missing or invalid backup file."
    done
    (cd "$source"; sha256sum database.dump media.tar | cmp - SHA256SUMS) || die "Backup checksum mismatch."
    docker_local run --rm -i --entrypoint pg_restore imkerverein-postgres:dev --list < "$source/database.dump" >/dev/null
    dc run --rm --no-deps -T app python devtools/media_archive.py validate < "$source/media.tar"
    printf 'Local backup verified: %s\n' "$source"
}
backup_list() {
    if [ ! -d backups ] || [ -L backups ]; then
        printf 'No local backups found.\n'
        return 0
    fi
    found=0
    for path in $(find backups -maxdepth 1 -mindepth 1 -type d -name 'local-*' -printf '%T@ %p\n' 2>/dev/null | sort -nr | cut -d' ' -f2-); do
        found=1
        printf '%s\t%s\n' "$(du -sh "$path" | cut -f1)" "$path"
    done
    [ "$found" -eq 1 ] || printf 'No local backups found.\n'
}
backup_prune() {
    confirm
    keep="${KEEP:-7}"
    case "$keep" in ''|*[!0-9]*) die "KEEP must be a positive integer." ;; esac
    [ "$keep" -ge 1 ] || die "KEEP must be at least 1."
    [ -d backups ] && [ ! -L backups ] || { printf 'No local backups found.\n'; return 0; }
    count=0
    find "$ROOT/backups" -maxdepth 1 -mindepth 1 -type d -name 'local-*' -printf '%T@ %p\n' 2>/dev/null | sort -nr | while read -r _ path; do
        count=$((count + 1))
        if [ "$count" -gt "$keep" ]; then
            [ -d "$path" ] && [ ! -L "$path" ] || die "Invalid backup path."
            case "$path" in "$ROOT"/backups/local-*) ;; *) die "Refusing non-local backup path." ;; esac
            rm -rf -- "$path"
            printf 'Removed old local backup: %s\n' "$path"
        fi
    done
}
status() {
    dc ps
    port="$(awk -F= '$1=="DEV_PORT" {print $2}' .env)"
    port="${port:-8000}"
    if command -v curl >/dev/null 2>&1; then
        if curl -fsS "http://127.0.0.1:$port/healthz/" >/dev/null 2>&1; then health=ok; else health=unavailable; fi
        if curl -fsS "http://127.0.0.1:$port/readyz/" >/dev/null 2>&1; then ready=ok; else ready=unavailable; fi
        printf 'Health: healthz=%s readyz=%s\n' "$health" "$ready"
    else
        printf 'Health: curl not installed; check http://127.0.0.1:%s/healthz/ and /readyz/ manually.\n' "$port"
    fi
    docker_local volume ls --filter label=com.docker.compose.project=imkerverein-dev --format 'volume {{.Name}}'
    printf 'Disk: '
    df -h . | awk 'NR==2 {print $4 " free on " $6}'
}
# Match CI diagnostics: only finding metadata, never secret or matched source text.
local_gitleaks() (
    report_dir="$(mktemp -d)"
    trap 'rm -rf "$report_dir"' EXIT
    status=0
    docker_local run --rm --user "$(id -u):$(id -g)" -v "$ROOT:/repo:ro" -v "$report_dir:/out" \
        -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo \
        ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f \
        git /repo --gitleaks-ignore-path /repo/.gitleaksignore --redact=100 --no-banner \
        --report-format json --report-path /out/gitleaks.json || status=$?
    if [ -s "$report_dir/gitleaks.json" ]; then
        python3 - "$report_dir/gitleaks.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as report:
    findings = json.load(report)
if not isinstance(findings, list):
    raise SystemExit("Invalid Gitleaks report")
fields = ("RuleID", "File", "StartLine", "EndLine", "Commit", "Fingerprint")
for finding in findings:
    if not isinstance(finding, dict):
        raise SystemExit("Invalid Gitleaks finding")
    print(json.dumps({field: finding.get(field) for field in fields}))
PY
    elif [ "$status" -ne 0 ]; then
        printf '%s\n' "Gitleaks failed without a diagnostic report" >&2
    fi
    exit "$status"
)
# Networked dependency scans run in disposable containers without application env/volumes.
local_security() {
    docker_local run --rm \
        -v "$ROOT/deploy/ci/pip_audit_gate.py:/tmp/pip_audit_gate.py:ro" \
        -v "$ROOT/deploy/ci/pip_audit_exceptions.json:/tmp/pip_audit_exceptions.json:ro" \
        --entrypoint sh imkerverein-app:dev -ec '
        bandit -r src
        uv export --locked --all-groups --no-emit-project --format requirements-txt --output-file /tmp/requirements-audit.txt
        audit_dir="$(mktemp -d /tmp/pip-audit.XXXXXX)"
        trap '\''rm -rf "$audit_dir"'\'' EXIT
        status=0
        { code=0; pip-audit --requirement /tmp/requirements-audit.txt --no-deps --disable-pip --format json --output "$audit_dir/pip-audit.json" 2>&1 || code=$?; printf "%s\n" "$code" >"$audit_dir/pip-audit.status"; } | { head -c 1048576; cat >/dev/null; } >"$audit_dir/pip-audit.log"
        status="$(cat "$audit_dir/pip-audit.status")"
        python /tmp/pip_audit_gate.py --report "$audit_dir/pip-audit.json" --exceptions /tmp/pip_audit_exceptions.json --scanner-log "$audit_dir/pip-audit.log" --audit-exit "$status"
    '
    local_gitleaks
    docker_local run --rm --user "$(id -u):$(id -g)" -e npm_config_cache=/tmp/npm-cache \
        -v "$ROOT/frontend:/build:ro" -w /build \
        node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e \
        npm audit --package-lock-only --audit-level=high
}
local_images() (
    # Never deploy or touch production volumes. Use dedicated local image tags.
    docker_local build --target production -t imkerverein-local-check:app .
    docker_local build -f deploy/images/postgres.Dockerfile -t imkerverein-local-check:postgres .
    docker_local build --no-cache-filter caddy-runtime \
        -f deploy/images/caddy.Dockerfile -t imkerverein-local-check:caddy deploy/images
    # Image archives and the unpacked vulnerability DB can exceed a tmpfs /tmp.
    scan_root="${TMPDIR:-${XDG_CACHE_HOME:-$HOME/.cache}/imkerverein-scans}"
    mkdir -p "$scan_root"
    scan_root="$(cd "$scan_root" && pwd -P)"
    report_dir="$(mktemp -d "$scan_root/imkerverein-scan-XXXXXX")"
    trap 'rm -rf "$report_dir/cache" "$report_dir/scan"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    mkdir "$report_dir/cache" "$report_dir/scan" "$report_dir/reports"
    printf 'Local scan reports: %s/reports\n' "$report_dir"
    status=0
    for name in app postgres caddy; do
        docker_local save "imkerverein-local-check:$name" -o "$report_dir/scan/$name.tar"
        json_ok=0
        for format in cyclonedx json; do
            if [ "$format" = cyclonedx ]; then output="$name.cdx.json"; else output="$name.vulnerabilities.json"; fi
            if docker_local run --rm --user "$(id -u):$(id -g)" \
                -e HOME=/tmp -v "$report_dir/cache:/cache" -v "$report_dir/scan:/scan:ro" \
                -v "$report_dir/reports:/reports" \
                aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 \
                --cache-dir /cache image --input "/scan/$name.tar" --scanners vuln --format "$format" --output "/reports/$output" &&
                [ -s "$report_dir/reports/$output" ]; then
                if [ "$format" = json ]; then
                    json_ok=1
                elif ! python3 deploy/ci/validate_runtime_sbom.py "$name" "$report_dir/reports/$output"; then
                    printf 'Invalid CycloneDX report: %s\n' "$name" >&2
                    status=1
                fi
            else
                printf 'Local Trivy scan failed: %s (%s); see %s/reports\n' "$name" "$format" "$report_dir" >&2
                status=1
            fi
        done
        if [ "$json_ok" -eq 1 ]; then
            python3 deploy/ci/runtime_gate.py development "$name" "$report_dir/reports/$name.vulnerabilities.json" "$report_dir/reports/$name.context.json" || status=1
        else
            printf 'Vulnerability gate not run for %s: no successful Trivy JSON report\n' "$name" >&2
        fi
        rm -f "$report_dir/scan/$name.tar"
    done
    exit "$status"
)
runtime_compose() {
    env -i HOME="$HOME" PATH="$PATH" RESOURCE_APP_IMAGE=imkerverein-local-check:app \
        RESOURCE_POSTGRES_IMAGE=imkerverein-local-check:postgres \
        RESOURCE_CADDY_IMAGE=imkerverein-local-check:caddy RESOURCE_PORT=18080 \
        RESOURCE_WORKER_CLASS="$worker_class" RESOURCE_THREADS="$threads" RESOURCE_DB_AGE="$db_age" \
        docker --context default compose -p imkerverein-local-perf --env-file /dev/null \
        -f "$ROOT/deploy/ci/compose.resource.yaml" "$@"
}
benchmark_runtime() {
    # Never use the development DB or production volumes. Reject an occupied project.
    [ -z "$(docker_local ps -aq --filter label=com.docker.compose.project=imkerverein-local-perf)" ] ||
        die "Remove the previous isolated performance project first."
    [ -z "$(docker_local volume ls -q --filter label=com.docker.compose.project=imkerverein-local-perf)" ] ||
        die "Remove the previous isolated performance volume first."
    docker_local build --target production -t imkerverein-local-check:app .
    docker_local build -f deploy/images/postgres.Dockerfile -t imkerverein-local-check:postgres .
    docker_local build --no-cache-filter caddy-runtime \
        -f deploy/images/caddy.Dockerfile -t imkerverein-local-check:caddy deploy/images
    for mode in sync gthread gthread-persistent; do
        worker_class=sync; threads=1; db_age=0
        if [ "$mode" != sync ]; then worker_class=gthread; threads=4; fi
        if [ "$mode" = gthread-persistent ]; then db_age=60; fi
        trap 'runtime_compose down --volumes --remove-orphans' EXIT
        runtime_compose up -d --wait db
        runtime_compose run --rm --no-deps -T app python src/manage.py migrate --noinput
        runtime_compose up -d --wait
        printf '\nRuntime smoke: %s\n' "$mode"
        python3 devtools/benchmark_runtime.py
        docker_local stats --no-stream $(runtime_compose ps -q)
        runtime_compose down --volumes --remove-orphans
        trap - EXIT
    done
}
verify_volumes
case "$action" in
    init) dc stop worker app mailpit; dc build app db; migrate; seed ;;
    up) start_stack ;;
    update) dc stop worker app mailpit; dc build --pull app db; migrate; seed; dc run --rm --no-deps -T app python src/manage.py backfill_news_validation; start_stack ;;
    seed) dc up -d --wait db; seed ;;
    check|check-all)
        python3 docs/tools/validate_roadmap.py --self-test
        python3 -m unittest discover -s deploy/ci -p 'test_*.py'
        sh -n deploy/dev/dev.sh
        dc build app db
        docker_local run --rm -v "$ROOT:/repo:ro" -w /repo imkerverein-app:dev ruff check --no-cache .
        trap 'tc down --volumes --remove-orphans' EXIT
        tc up -d --wait test-db
        tc run --rm -T test sh -ec '
            uv lock --check --offline
            python src/manage.py makemigrations --check --dry-run
            python src/manage.py migrate --noinput
            python src/manage.py migrate --check
            python src/manage.py check
            pytest -n auto --dist load -p no:cacheprovider
        '
        tc down --volumes --remove-orphans
        trap - EXIT
        if [ "$action" = check-all ]; then
            local_security
            local_images
        fi
        ;;
    quality-report)
        dc build app
        docker_local run --rm -v "$ROOT:/repo:ro" -w /repo imkerverein-app:dev \
            ruff check --no-cache --select C90,PLR,SIM,B,PERF,DJ,PIE .
        ;;
    quality-check)
        [ -n "${QUALITY_BASE:-}" ] || die "Set QUALITY_BASE to the approved full ancestor SHA."
        dc build app
        python3 deploy/ci/quality_delta.py "$QUALITY_BASE"
        ;;
    check-security) dc build app; local_security ;;
    check-images) local_images ;;
    benchmark-runtime) benchmark_runtime ;;
    benchmark)
        dc build app db
        trap 'tc down --volumes --remove-orphans' EXIT
        tc up -d --wait test-db
        tc run --rm -T -e IMKERVEREIN_BENCHMARK=1 test pytest -p no:cacheprovider -s tests/integration/website_cms/test_performance_baseline.py
        tc run --rm -T -e IMKERVEREIN_BENCHMARK=1 test pytest -p no:cacheprovider -s tests/integration/website_cms/test_finance_integrity_benchmark.py
        ;;
    test|test-smoke)
        dc build app db
        trap 'tc down --volumes --remove-orphans' EXIT
        tc up -d --wait test-db
        if [ "$action" = test-smoke ]; then
            # Verify built-image-specific PostgreSQL, HTTP, qpdf and font behavior.
            # The full suite remains the default "test" target.
            tc run --rm -T test pytest -p no:cacheprovider \
                tests/integration/test_postgresql.py tests/test_health.py \
                tests/unit/test_member_export_pdf.py
        else
            tc run --rm -T test
        fi
        ;;
    lint) dc run --rm --no-deps -T app ruff check src tests devtools ;;
    lint-fix)
        # Keep the application mounts read-only; only this explicit tool can write source files.
        docker_local run --rm --pull never --network none \
            --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
            -v "$ROOT/src:/repo/src" -v "$ROOT/tests:/repo/tests" \
            -v "$ROOT/devtools:/repo/devtools" -v "$ROOT/pyproject.toml:/repo/pyproject.toml:ro" \
            -w /repo imkerverein-app:dev \
            ruff check --no-cache --fix --no-unsafe-fixes src tests devtools
        ;;
    logs) dc logs --tail=100 -f ;;
    down) dc down --remove-orphans ;;
    backup) backup ;;
    backup-verify) backup_verify ;;
    backup-list) backup_list ;;
    backup-prune) backup_prune ;;
    status) status ;;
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
        dc stop worker app mailpit
        # Replace objects from the dump, transactionally. Local-only; schema must match.
        restore_database
        dc run --rm --no-deps -T app python src/manage.py migrate --check
        dc run --rm --no-deps -T app python devtools/media_archive.py restore < "$source/media.tar"
        dc run --rm --no-deps -T app python src/manage.py audit_cms_media --check
        # A restored job may already have reached SMTP after the backup.
        dc run --rm --no-deps -T app python src/manage.py mail_outbox --quarantine-restored
        state="$(dc run --rm --no-deps -T app python src/manage.py mail_outbox --restore-state)"
        [ "$state" = blocked ] || die "Restore mail quarantine not confirmed; refusing restart."
        dc up -d --wait app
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
