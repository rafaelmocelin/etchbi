SHELL := /bin/bash

.PHONY: dev test e2e-ux e2e-ux-api e2e-ux-api-evidence e2e-ux-visual lint fmt migrate db-reset wait-for-postgres wait-for-local-postgres wait-for-sample-postgres seed-sample-db e2e-smoke opper-zdr-preflight metadata-export metadata-restore-verify canvas-manual canvas-manual-reset

dev:
	@set -euo pipefail; \
	pnpm --dir frontend install; \
	trap 'docker compose down' EXIT INT TERM; \
	docker compose up --build postgres sample-postgres api worker & \
	COMPOSE_PID=$$!; \
	pnpm --dir frontend dev --host 0.0.0.0; \
	wait $$COMPOSE_PID

.PHONY: offline-report
offline-report:
	pnpm --dir frontend build:portable
	python3 infra/scripts/build_report_kit.py

# pytest must run from backend/ so backend/pyproject.toml's ini options apply
# (live_opper/live_bedrock/browser markers registered + excluded from the
# hermetic suite). Hermetic tests ignore repository .env and cannot open
# non-loopback sockets.
# Provision etchbi_test (or ETCHBI_TEST_DATABASE_URL) once before this target.
# This only migrates that guarded disposable DB; it never creates/drops one.
.PHONY: test-db-prepare
test-db-prepare:
	uv run --project backend python -m backend.shared.hermetic

.PHONY: adapter-deps
adapter-deps:
	@set -euo pipefail; \
	temp="$$(mktemp -d)"; trap 'rm -f "$$temp/drivers" "$$temp/base"; rmdir "$$temp"' EXIT; \
	python3 backend/query/adapters/packages.py > "$$temp/drivers"; \
	if [[ -s "$$temp/drivers" ]]; then \
		uv export --locked --project backend --no-emit-project --no-hashes -o "$$temp/base" >/dev/null; \
		uv pip install --python backend/.venv/bin/python --no-deps --require-hashes \
		  --constraint "$$temp/base" -r "$$temp/drivers"; \
		uv pip check --python backend/.venv/bin/python; \
	fi

test: test-db-prepare
	cd backend && ETCHBI_LIVE_SUITE=0 uv run pytest
	pnpm --dir frontend test

# Own a fresh project on every run. An occupied port must stop the test
# before it connects, and cleanup must never target the existing service.
.PHONY: test-starrocks
test-starrocks:
	@set -euo pipefail; \
	fixture=(docker compose --env-file /dev/null -f infra/docker/starrocks-test.yml -p "etchbi-driver-$$$$-$$RANDOM"); \
	trap '"$${fixture[@]}" down --volumes' EXIT; \
	"$${fixture[@]}" up -d --wait --wait-timeout 180; \
	(cd backend && ETCHBI_LIVE_SUITE=0 ETCHBI_STARROCKS_DRIVER_TEST=1 uv run --locked pytest -q query/tests/test_starrocks*.py)

# Additional targets for configured acceptance environments.
-include infra/acceptance.mk

# Fast, hermetic UX-remediation behavior harness. API calls are intercepted;
# this portable target excludes platform-specific pixel comparisons.
e2e-ux:
	pnpm --dir frontend e2e:ux

# Desktop Chromium journey against the real local FastAPI app and a disposable
# UX fixture. This is the server-authorization browser/API acceptance layer.
e2e-ux-api:
	pnpm --dir frontend e2e:ux:api

# Explicitly promote a reviewed UX-002 run into committed evidence. Normal test
# execution writes only to ignored Playwright artifacts.
e2e-ux-api-evidence:
	pnpm --dir frontend e2e:ux:api:evidence

# Canonical desktop pixel baseline at 1440 x 900. Historical Wave 0
# multi-viewport snapshots remain checked in but are no longer run or gated.
e2e-ux-visual:
	pnpm --dir frontend e2e:ux:visual

lint:
	uv run --project backend ruff check backend
	uv run --project backend mypy backend
	pnpm --dir frontend lint
	pnpm --dir frontend brand:check
	pnpm --dir frontend build

fmt:
	uv run --project backend ruff format backend
	pnpm --dir frontend exec prettier --write .

migrate:
	docker compose up -d postgres
	$(MAKE) wait-for-postgres
	uv run --project backend alembic -c backend/alembic.ini upgrade head

db-reset:
	docker compose down -v
	docker compose up -d postgres
	$(MAKE) wait-for-postgres
	uv run --project backend alembic -c backend/alembic.ini upgrade head

wait-for-postgres:
	@until docker compose exec -T postgres pg_isready -U postgres -d etchbi >/dev/null 2>&1; do \
		sleep 1; \
	done

# Probe the already-running local Postgres used by this worktree. Do not
# start a second Compose stack — ports 5432/5433 are often held by
# etchbi-postgres-1 / etchbi-sample-postgres-1.
wait-for-local-postgres:
	@uv run --project backend python -c "import socket; socket.create_connection(('127.0.0.1', 5432), timeout=5).close()"

wait-for-sample-postgres:
	@uv run --project backend python -c "import socket; socket.create_connection(('127.0.0.1', 5433), timeout=5).close()"

seed-sample-db:
	uv run --project backend python infra/scripts/seed_sample_db.py

e2e-smoke:
	uv run --project backend python infra/scripts/e2e_smoke.py

opper-zdr-preflight:
	uv run --project backend python -m backend.cli opper-zdr-preflight

metadata-export:
	uv run --project backend python -m backend.cli metadata-export \
	  $(if $(METADATA_BACKUP),--output $(METADATA_BACKUP))

metadata-restore-verify:
	uv run --project backend python -m backend.cli metadata-restore-verify \
	  --archive $(METADATA_BACKUP)

# One-command local manual kit. Uses the already-running local Postgres; never
# runs `docker compose up` or `make db-reset`. Does not print .env contents.
# Manual mutations are confined to an explicit disposable acceptance database.
canvas-manual:
	@DATABASE_URL="$${ETCHBI_ACCEPTANCE_DATABASE_URL:?Set ETCHBI_ACCEPTANCE_DATABASE_URL}" \
	  uv run --project backend python -m backend.cli canvas-manual --prepare

canvas-manual-reset:
	@DATABASE_URL="$${ETCHBI_ACCEPTANCE_DATABASE_URL:?Set ETCHBI_ACCEPTANCE_DATABASE_URL}" \
	  uv run --project backend python -m backend.cli canvas-manual --reset

.PHONY: runtime-preflight acceptance-preflight

# Read-only local inventory. Unknown startup metadata is a failure, never a match.
runtime-preflight:
	@uv run --project backend python -m backend.cli runtime-preflight

# Launch API and worker with this same isolated target before running the gate.
acceptance-preflight:
	@DATABASE_URL="$${ETCHBI_ACCEPTANCE_DATABASE_URL:?Set ETCHBI_ACCEPTANCE_DATABASE_URL}" \
	  ETCHBI_RUNTIME_STACK=acceptance \
	  ETCHBI_DEV_API_TARGET="http://127.0.0.1:$${ETCHBI_ACCEPTANCE_API_PORT:-8001}" \
	  uv run --project backend python -m backend.cli runtime-preflight --acceptance

.PHONY: canvas-acceptance
# Requires a prepared isolated DB; no migration, reset or repository .env edits.
canvas-acceptance:
	@uv run --project backend python -m backend.shared.acceptance_runtime
