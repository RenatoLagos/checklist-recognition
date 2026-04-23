# Daymark — developer workflow shortcuts.
#
# All commands wrap `docker compose` so the developer never has to remember
# the repo-root-relative compose file path or the `--project-directory` flag.
# Run `make help` (the default target) for a concise list.

SHELL := /bin/bash

# Single source of truth for the compose invocation.
#
# Note on --project-directory: we deliberately DO NOT pass it. Compose v2 with
# BuildKit bake has a path-resolution bug when --project-directory is combined
# with relative build.context entries, failing as
# `resolve : lstat /home/<user>/infra: no such file or directory`.
# Without --project-directory, compose uses the compose file's directory as the
# project base; relative paths in the compose file (build.context: ../..,
# volumes: ../../data, etc.) resolve correctly from there, and --env-file is
# an explicit path so POSTGRES_PASSWORD/DAYMARK_USER_EMAIL are still found.
#
# MUST be run from the repo root so `--env-file .env` resolves to the real file.
COMPOSE = docker compose --env-file .env -f infra/docker/docker-compose.yml

.PHONY: help up up-build rebuild down logs db-migrate db-revision db-downgrade db-reset test-api shell-api psql

.DEFAULT_GOAL := help

help: ## Show this help.
	@echo "Daymark — make targets:"
	@echo ""
	@echo "  up              Boot the full stack (db + api + web) and wait for health."
	@echo "  up-build        Same as 'up' but forces a rebuild of api/web images."
	@echo "  rebuild         down -v + up --build (use after Dockerfile or pyproject changes)."
	@echo "  down            Stop the stack and remove volumes."
	@echo "  logs            Tail logs from every service."
	@echo ""
	@echo "  db-migrate      Run 'alembic upgrade head' inside the api container."
	@echo "  db-revision     Create a new Alembic revision. Usage: make db-revision MSG=\"add foo\""
	@echo "  db-downgrade    Roll the DB back one revision."
	@echo "  db-reset        Full wipe: down -v, up --build, db-migrate."
	@echo ""
	@echo "  test-api        Run pytest inside the api container."
	@echo "  shell-api       Open an interactive bash shell in the api container."
	@echo "  psql            Open a psql prompt against the dev database."

up: ## Boot the full stack.
	$(COMPOSE) up --wait

up-build: ## Boot the full stack, forcing image rebuild.
	$(COMPOSE) up --wait --build

rebuild: ## Wipe and rebuild from zero (needed after Dockerfile or pyproject changes).
	$(COMPOSE) down -v
	$(COMPOSE) up --wait --build

down: ## Stop the stack and remove volumes.
	$(COMPOSE) down -v

logs: ## Tail logs from every service.
	$(COMPOSE) logs -f

db-migrate: ## alembic upgrade head inside the api container, then restart api so the lifespan seed re-runs against the now-migrated schema.
	$(COMPOSE) exec api alembic upgrade head
	$(COMPOSE) restart api
	$(COMPOSE) up -d --wait --no-recreate api

db-revision: ## Create a new Alembic revision. Requires MSG="...".
	@if [ -z "$(MSG)" ]; then \
		echo "Usage: make db-revision MSG=\"short description\""; \
		exit 2; \
	fi
	$(COMPOSE) exec api alembic revision -m "$(MSG)"

db-downgrade: ## Roll the DB back one revision.
	$(COMPOSE) exec api alembic downgrade -1

db-reset: ## Full wipe + rebuild + fresh migrate (destructive: drops the volume and rebuilds images).
	$(COMPOSE) down -v
	$(COMPOSE) up --wait --build
	$(COMPOSE) exec api alembic upgrade head
	$(COMPOSE) restart api
	$(COMPOSE) up -d --wait --no-recreate api

test-api: ## Run pytest inside the api container.
	$(COMPOSE) exec api pytest -v

shell-api: ## Interactive bash shell in the api container.
	$(COMPOSE) exec api bash

psql: ## psql prompt against the dev database.
	$(COMPOSE) exec db psql -U daymark -d daymark
