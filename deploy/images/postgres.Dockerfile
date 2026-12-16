# Use the official PostgreSQL startup binary; only distribution maintenance below.
FROM postgres:17-trixie@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9
LABEL org.opencontainers.image.source="https://github.com/DerBunman/imkerverein"
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get purge -y dirmngr gnupg gnupg-l10n gpg gpg-agent gpgconf gpgsm \
    && rm -rf /var/lib/apt/lists/*
RUN gosu --version \
    && test "$(command -v gosu)" = /usr/local/bin/gosu \
    && test ! -u /usr/local/bin/gosu && test ! -g /usr/local/bin/gosu \
    && test "$(gosu postgres id -un)" = postgres \
    && test "$(dpkg-query -W -f='${db:Status-Status}' python3-libxml2 2>/dev/null || true)" != installed
# CVE-2026-91094: the vulnerable Debian source unpacker must not be in runtime.
RUN ! command -v dpkg-source \
    && test ! -e /usr/bin/dpkg-source \
    && test "$(dpkg-query -W -f='${db:Status-Status}' dpkg-dev 2>/dev/null || true)" != installed
# CVE-2026-119586 affects the SQLite CLI recovery path, not libsqlite3.
RUN ! command -v sqlite3 \
    && test ! -e /usr/bin/sqlite3 \
    && test ! -e /usr/local/bin/sqlite3 \
    && test "$(dpkg-query -W -f='${db:Status-Status}' sqlite3 2>/dev/null || true)" != installed
# CVE-2026-137717 affects the Kerberos KDC, not the PostgreSQL GSSAPI client libraries.
# Retain a fail-closed assertion that the vulnerable service is absent from runtime.
RUN ! command -v krb5kdc \
    && test ! -e /usr/sbin/krb5kdc \
    && test ! -e /usr/local/sbin/krb5kdc \
    && test "$(dpkg-query -W -f='${db:Status-Status}' krb5-kdc 2>/dev/null || true)" != installed \
    && test "$(dpkg-query -W -f='${db:Status-Status}' krb5-kdc-ldap 2>/dev/null || true)" != installed
