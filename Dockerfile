FROM node:22-bookworm-slim AS frontend-build

ENV CI=true

WORKDIR /app/frontend

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN corepack enable \
    && corepack install --global pnpm@10.33.0 \
    && pnpm install --frozen-lockfile --ignore-scripts

COPY shared /app/shared
COPY backend/query/adapters /app/backend/query/adapters
COPY deploy/etchbi-report/SKILL.md /app/deploy/etchbi-report/SKILL.md
COPY frontend/ ./
RUN pnpm build

FROM ghcr.io/astral-sh/uv:0.11.8 AS uv

# Only the combined driver pins enter the dependency layer.
FROM python:3.12-slim AS adapter-locks
COPY backend/query/adapters /adapters
RUN python /adapters/packages.py > /driver-requirements.txt

# Only the build needs compilers and the lockfile exporter. App source edits
# leave the locked dependency layer intact.
FROM python:3.12-slim AS backend-build

WORKDIR /app/backend

RUN apt-get update \
    && apt-get install --yes --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv
COPY --from=adapter-locks /driver-requirements.txt /tmp/
COPY backend/pyproject.toml backend/uv.lock ./
# The lock includes development tools as project dependencies.
RUN uv export --locked --no-dev --no-emit-project \
        --no-emit-package mypy --no-emit-package pytest \
        --no-emit-package pytest-asyncio --no-emit-package ruff \
        -o /tmp/requirements.txt \
    && python -m pip install --no-cache-dir --prefix=/python \
        --require-hashes --no-deps -r /tmp/requirements.txt -r /tmp/driver-requirements.txt

FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ETCHBI_MIGRATE_ON_START=1 \
    ETCHBI_MODEL_CHECK_SETUP_ON_START=1

WORKDIR /app

RUN apt-get update \
    && apt-get install --yes --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=backend-build /python/ /usr/local/
COPY shared /app/shared
COPY backend /app/backend

COPY infra/docker/entrypoint.sh /usr/local/bin/etchbi
RUN chmod 0755 /usr/local/bin/etchbi

COPY --from=frontend-build /app/frontend/dist /app/frontend-dist
COPY LICENSE ./
COPY deploy/claude-code-report.md deploy/
COPY deploy/etchbi-report/README.md deploy/etchbi-report/SKILL.md deploy/etchbi-report/build_report.py deploy/etchbi-report/
COPY deploy/etchbi-report/semantic/README.md deploy/etchbi-report/semantic/TEMPLATE.md deploy/etchbi-report/semantic/example.semantic.json deploy/etchbi-report/semantic/
COPY infra/scripts/build_report_kit.py infra/scripts/
RUN python infra/scripts/build_report_kit.py --dist /app/frontend-dist

# A checkout with umask 077 otherwise gives the runtime user unreadable
# root-owned sources. Keep application files read-only to the runtime and
# give only the secrets directory to the fixed non-root account.
RUN chmod -R u=rwX,go=rX /app \
    && groupadd --system --gid 10001 etchbi \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin etchbi \
    && install -d -o 10001 -g 10001 -m 0700 /var/lib/etchbi

# Generated secrets (KMS_MASTER_KEY, ETCHBI_SESSION_SECRET) live here unless
# the environment supplies them. Compose mounts a named volume over it.
VOLUME /var/lib/etchbi

USER 10001:10001

RUN test -r backend/alembic.ini \
    && test -z "$(find /app ! -readable -print -quit)" \
    && python -m pip check \
    && python -c 'from backend.query.adapters.registry import check_installation; check_installation()' \
    && test -r frontend-dist/index.html && test -r frontend-dist/etchbi-offline.zip

EXPOSE 8000

ENTRYPOINT ["etchbi"]
