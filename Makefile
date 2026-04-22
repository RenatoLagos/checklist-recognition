# Daymark — developer workflow shortcuts.
#
# All commands wrap `docker compose` so the developer never has to remember
# the repo-root-relative compose file path or the `--project-directory` flag.
# Run `make help` (the default target) for a concise list.

SHELL := /bin/bash

# Disable BuildKit bake. Compose v2 enables bake by default, and bake has a
# known path-resolution bug when combined with --project-directory: it prepends
# the user home dir instead of the project root, giving errors like
# `resolve : lstat /home/<user>/infra: no such file or directory`.
# Classic docker-buildx builder works fine; use it.
export COMPOSE_BAKE := false

# Single source of truth for the compose invocation. Every target below reuses
# this so swapping the compose file or adding a global flag touches one line.
COMPOSE = docker compose --env-file .env -f infra/docker/docker-compose.yml --project-directory .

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

db-migrate: ## alembic upgrade head inside the api container.
	$(COMPOSE) exec api alembic upgrade head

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

test-api: ## Run pytest inside the api container.
	$(COMPOSE) exec api pytest -v

shell-api: ## Interactive bash shell in the api container.
	$(COMPOSE) exec api bash

psql: ## psql prompt against the dev database.
	$(COMPOSE) exec db psql -U daymark -d daymark
