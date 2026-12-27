PYTHON ?= python3
VENV ?= .venv
PY := $(VENV)/bin/python
RUFF ?= $(shell command -v ruff 2>/dev/null || echo $(VENV)/bin/ruff)

.PHONY: help setup dev frontend test lint migrate seed user db-up db-down db-logs install up down logs upgrade backup restore

help:
	@echo "install   build + start everything (Docker, idempotent) and seed demo data"
	@echo "up        build and start Docker services"
	@echo "down      stop Docker services (data volume kept)"
	@echo "logs      follow app logs"
	@echo "upgrade   backup + rebuild + migrate + restart (Docker)"
	@echo "backup    back up the database and attachments into data/backups"
	@echo "restore   restore a dump and its attachments archive (ARGS: path [--yes])"
	@echo "setup     create .venv and install dependencies (dev)"
	@echo "db-up     start PostgreSQL only (dev, localhost:5433)"
	@echo "db-down   stop PostgreSQL"
	@echo "db-logs   follow database logs"
	@echo "migrate   apply pending database migrations (host/dev)"
	@echo "seed      generate deterministic demo data (ARGS: --today YYYY-MM-DD, --reset)"
	@echo "user      create/reset a local login (ARGS: --email --name --role [--person] [--password] [--reset-password])"
	@echo "export-events  write work-data.events v1 JSON (ARGS: --since-seq 0 --out data/exports/events.json)"
	@echo "dev       run the API with reload on :8010 (dev)"
	@echo "frontend  npm install + tsc build into frontend/dist"
	@echo "test      run the test suite"
	@echo "lint      run ruff"

setup: $(PY)

$(PY): requirements-dev.txt requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -r requirements-dev.txt

db-up:
	docker compose up -d db --wait --wait-timeout 120

db-down:
	docker compose stop db

db-logs:
	docker compose logs -f db

migrate:
	PYTHONPATH=. $(PY) scripts/migrate.py

seed:
	PYTHONPATH=. $(PY) scripts/seed_demo.py $(ARGS)

user:
	PYTHONPATH=. $(PY) scripts/create_user.py $(ARGS)

export-events:
	PYTHONPATH=. $(PY) scripts/export_events.py $(ARGS)

import-context:
	PYTHONPATH=. $(PY) scripts/import_context.py $(if $(FILE),--file "$(FILE)",) $(ARGS)

digest:
	PYTHONPATH=. $(PY) scripts/send_digest.py $(ARGS)

dev:
	PYTHONPATH=. $(PY) -m uvicorn backend.app.main:app --reload --port 8010

frontend:
	cd frontend && ([ -d node_modules ] || npm install) && npm run build

test:
	PYTHONPATH=. $(PY) scripts/run_tests.py

lint:
	$(RUFF) check backend scripts tests

install:
	./scripts/install.sh

up:
	docker compose up -d --build --wait --wait-timeout 300

down:
	docker compose down

logs:
	docker compose logs -f app

upgrade:
	./scripts/upgrade.sh

backup:
	./scripts/backup.sh

restore:
	./scripts/restore.sh $(ARGS)
