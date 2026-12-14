FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home --no-log-init app \
    && mkdir -p /app/media/public /app/media/private /app/staticfiles \
    && chown -R app:app /app
WORKDIR /app
COPY pyproject.toml uv.lock ./

FROM base AS development
RUN uv sync --locked --no-install-project
COPY --chown=10001:10001 src/ src/
COPY --chown=10001:10001 tests/ tests/
USER 10001:10001
CMD ["python", "src/manage.py", "runserver", "0.0.0.0:8000"]

FROM base AS production
RUN uv sync --locked --no-dev --no-install-project
COPY --chown=10001:10001 src/ src/
USER 10001:10001
RUN DJANGO_SECRET_KEY=build-only-not-for-runtime python src/manage.py collectstatic --noinput
CMD ["gunicorn", "--chdir", "src", "--bind", "0.0.0.0:8000", "--workers", "1", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-", "config.wsgi:application"]
