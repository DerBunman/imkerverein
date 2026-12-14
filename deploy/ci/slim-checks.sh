#!/usr/bin/env bash
# Native source-check services for ephemeral ubuntu-slim runners (#157).
set -euo pipefail

pgbin=/usr/lib/postgresql/17/bin
pgroot="$RUNNER_TEMP/imkerverein-ci-postgres"
# renovate: datasource=github-releases depName=gitleaks/gitleaks
GITLEAKS_VERSION=8.30.1
# Update the archive checksum together with the version after upstream verification.
GITLEAKS_SHA256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb

case "${1:-}" in
  postgres)
    source /etc/os-release
    test "$ID" = ubuntu
    test "$VERSION_CODENAME" = noble
    test "$(id -u)" -ne 0
    key="$RUNNER_TEMP/pgdg-156.asc"
    curl --fail --silent --show-error --location \
      https://www.postgresql.org/media/keys/ACCC4CF8.asc --output "$key"
    fingerprint="$(gpg --batch --show-keys --with-colons "$key" | awk -F: '$1=="pub" {primary=1; next} $1=="fpr" && primary {print $10; primary=0}')"
    test "$fingerprint" = B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8
    sudo install -m 0644 "$key" /usr/share/keyrings/pgdg-156.asc
    echo "deb [signed-by=/usr/share/keyrings/pgdg-156.asc] https://apt.postgresql.org/pub/repos/apt noble-pgdg main" |
      sudo tee /etc/apt/sources.list.d/pgdg-156.list >/dev/null
    sudo apt-get update -qq
    sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-common
    # Do not let the package create or start a system-wide default database.
    sudo sed -i '/^[[:space:]#]*create_main_cluster[[:space:]]*=/d' /etc/postgresql-common/createcluster.conf
    echo 'create_main_cluster = false' | sudo tee -a /etc/postgresql-common/createcluster.conf >/dev/null
    sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-17
    dpkg-query -W postgresql-17 postgresql-client-17
    "$pgbin/postgres" --version
    mkdir -m 700 "$pgroot"
    mkdir -m 700 "$pgroot/socket"
    pwfile="$pgroot/password"
    (umask 077; printf '%s\n' "$TEST_POSTGRES_PASSWORD" > "$pwfile")
    "$pgbin/initdb" -D "$pgroot/data" --username="$TEST_POSTGRES_USER" \
      --pwfile="$pwfile" --auth=scram-sha-256 --locale=C.UTF-8
    rm -f "$pwfile"
    "$pgbin/pg_ctl" -D "$pgroot/data" -l "$pgroot/server.log" \
      -o "-h 127.0.0.1 -p $TEST_POSTGRES_PORT -k $pgroot/socket" -w -t 45 start
    export PGPASSWORD="$TEST_POSTGRES_PASSWORD"
    "$pgbin/createdb" -h "$TEST_POSTGRES_HOST" -p "$TEST_POSTGRES_PORT" \
      -U "$TEST_POSTGRES_USER" "$TEST_POSTGRES_DB"
    "$pgbin/psql" -X -v ON_ERROR_STOP=1 -h "$TEST_POSTGRES_HOST" -p "$TEST_POSTGRES_PORT" \
      -U "$TEST_POSTGRES_USER" -d "$TEST_POSTGRES_DB" -c 'SELECT version();'
    ;;
  gitleaks)
    report_dir="$(mktemp -d)"
    trap 'rm -rf "$report_dir"' EXIT
    archive="$report_dir/gitleaks.tar.gz"
    curl --fail --silent --show-error --location \
      "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
      --output "$archive"
    # SHA256 from the upstream GitHub release asset digest.
    echo "$GITLEAKS_SHA256  $archive" | sha256sum --check
    tar -xzf "$archive" -C "$report_dir" gitleaks
    test "$("$report_dir/gitleaks" version)" = "$GITLEAKS_VERSION"
    status=0
    "$report_dir/gitleaks" git "$PWD" --gitleaks-ignore-path "$PWD/.gitleaksignore" \
      --redact=100 --no-banner --report-format json --report-path "$report_dir/gitleaks.json" || status=$?
    if [ -s "$report_dir/gitleaks.json" ]; then
      jq -e 'type == "array"' "$report_dir/gitleaks.json" >/dev/null
      jq -c '.[] | {RuleID,File,StartLine,EndLine,Commit,Fingerprint}' "$report_dir/gitleaks.json"
    elif [ "$status" -ne 0 ]; then
      echo "::error::Gitleaks failed without a diagnostic report"
    fi
    exit "$status"
    ;;
  cleanup)
    if [ -f "$pgroot/data/postmaster.pid" ]; then
      "$pgbin/pg_ctl" -D "$pgroot/data" -m fast -w -t 30 stop
    fi
    if [ -d "$pgroot" ]; then rm -rf "$pgroot"; fi
    for stat in cpu.max cpu.stat memory.max memory.peak memory.events; do
      if [ -r "/sys/fs/cgroup/$stat" ]; then
        printf '%s\n' "$stat"
        cat "/sys/fs/cgroup/$stat"
      fi
    done
    ;;
  *) exit 2 ;;
esac
