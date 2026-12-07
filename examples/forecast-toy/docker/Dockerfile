# syntax=docker/dockerfile:1.7
# Image du backend : environnement uv figé (uv.lock), code du projet et configuration.
# Aucun point d'entrée : les pods Argo appellent `python -m forecast_toy` explicitement.
FROM ghcr.io/astral-sh/uv:0.11 AS uv

FROM python:3.13-slim AS builder
# git : dépendances git (statflows, dt-ducklake-manager) ; libpq-dev et build-essential :
# compilation de psycopg2
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /bin/uv
ARG UV_EXTRAS=""
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dépendances d'abord : couche réutilisée tant que uv.lock ne change pas
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project ${UV_EXTRAS}
COPY forecast_toy ./forecast_toy
COPY config ./config
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev ${UV_EXTRAS}
# Extensions DuckDB préinstallées : aucun téléchargement au démarrage des pods
ENV HOME=/app
RUN /app/.venv/bin/python -c "import duckdb; c = duckdb.connect(); [c.install_extension(e) for e in ('ducklake', 'postgres', 'httpfs')]"

FROM python:3.13-slim
# postgresql-client : sauvegarde logique (pg_dump) de la maintenance hebdomadaire
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --create-home --home-dir /app app
COPY --from=builder --chown=app:app /app /app
ARG GIT_SHA=unknown
ENV PATH="/app/.venv/bin:$PATH" HOME=/app PYTHONUNBUFFERED=1 GIT_SHA=${GIT_SHA}
WORKDIR /app
USER 1000
ENTRYPOINT []
CMD ["python", "-c", "import forecast_toy; print('ok')"]
