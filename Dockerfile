FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS base
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends qpdf util-linux fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home --no-log-init app \
    && mkdir -p /app/media/public /app/media/private /app/staticfiles \
    && chown -R app:app /app
WORKDIR /app

FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS editor-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-fund --no-audit \
    && npm audit --audit-level=high
COPY frontend/editor.js frontend/collect-licenses.mjs ./
COPY frontend/editor/ ./editor/
COPY src/website/static/website/image-processing.js /src/website/static/website/image-processing.js
RUN node --test editor/*.test.mjs \
    && npm run build \
    && node collect-licenses.mjs \
    && cp package-lock.json dist/package-lock.json \
    && test -s dist/editor.js \
    && test -s dist/LICENSES.txt

FROM base AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./

FROM dependencies AS development
COPY --from=editor-build /build/dist /opt/editor-assets
RUN uv sync --locked --no-install-project --group security
# The non-root dev user has no home directory; keep tool caches container-local.
ENV UV_CACHE_DIR=/tmp/uv-cache \
    XDG_CACHE_HOME=/tmp/app-cache
COPY --chown=10001:10001 src/ src/
COPY --chown=10001:10001 tests/ tests/
COPY --chown=10001:10001 devtools/ devtools/
COPY --chown=10001:10001 deploy/ deploy/
COPY --chown=10001:10001 AGENTS.md AGENTS.md
COPY --chown=10001:10001 ASSET-LICENSES.md ASSET-LICENSES.md
COPY --chown=10001:10001 LICENSE LICENSE
COPY --chown=10001:10001 docs/ docs/
USER 10001:10001
CMD ["python", "src/manage.py", "runserver", "0.0.0.0:8000"]

FROM dependencies AS production-deps
RUN uv sync --locked --no-default-groups --no-install-project

FROM base AS production
LABEL org.opencontainers.image.source="https://github.com/DerBunman/imkerverein" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"
# The application only needs its locked virtualenv. No uv, pip or ensurepip in runtime.
RUN python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip
COPY --from=production-deps /opt/venv /opt/venv
COPY --from=editor-build /build/dist /opt/editor-assets
COPY --chown=10001:10001 LICENSE LICENSE
COPY --chown=10001:10001 ASSET-LICENSES.md ASSET-LICENSES.md
COPY --chown=10001:10001 src/ src/
# CVE-2026-91094: the vulnerable Debian source unpacker must not be in runtime.
RUN ! command -v dpkg-source \
    && test ! -e /usr/bin/dpkg-source \
    && test "$(dpkg-query -W -f='${db:Status-Status}' dpkg-dev 2>/dev/null || true)" != installed
# CVE-2026-119586 affects the SQLite CLI recovery path, not libsqlite3.
RUN ! command -v sqlite3 \
    && test ! -e /usr/bin/sqlite3 \
    && test ! -e /usr/local/bin/sqlite3 \
    && test "$(dpkg-query -W -f='${db:Status-Status}' sqlite3 2>/dev/null || true)" != installed
USER 10001:10001
RUN DJANGO_SECRET_KEY=build-only-not-for-runtime \
    DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=build-only:0000000000000000000000000000000000000000000000000000000000000000 \
    python src/manage.py collectstatic --noinput
CMD ["gunicorn", "--chdir", "src", "--bind", "0.0.0.0:8000", "--workers", "1", "--timeout", "30", "--access-logfile", "-", "--access-logformat", "%(m)s %(s)s %(L)s", "--error-logfile", "-", "config.wsgi:application"]
