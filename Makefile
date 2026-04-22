# Daymark — developer workflow shortcuts.
#
# All commands wrap `docker compose` so the developer never has to remember
# the repo-root-relative compose file path or the `--project-directory` flag.
# Run `make help` (the default target) for a concise list.

SHELL := /bin/bash

# Single source of truth for the compose invocation. Every target below reuses
# this so swapping the compose file or adding a global flag touches one line.
COMPOSE = docker compose --env-file .env -f infra/docker/docker-compose.yml --project-directory .

.PHONY: help up down logs db-migrate db-revision db-downgrade db-reset test-api shell-api psql

.DEFAULT_GOAL := help

help: ## Show this help.
	@echo "Daymark — make targets:"
	@echo ""
	@echo "  up              Boot the full stack (db + api + web) and wait for health."
	@echo "  down            Stop the stack and remove volumes."
	@echo "  logs            Tail logs from every service."
	@echo ""
	@echo "  db-migrate      Run 'alembic upgrade head' inside the api container."
	@echo "  db-revision     Create a new Alembic revision. Usage: make db-revision MSG=\"add foo\""
	@echo "  db-downgrade    Roll the DB back one revision."
	@echo "  db-reset        Full wipe: down -v, up, db-migrate."
	@echo ""
	@echo "  test-api        Run pytest inside the api container."
	@echo "  shell-api       Open an interactive bash shell in the api container."
	@echo "  psql            Open a psql prompt against the dev database."

up: ## Boot the full stack.
	$(COMPOSE) up --wait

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

db-reset: ## Full wipe + fresh migrate (destructive: drops the volume).
	$(COMPOSE) down -v
	$(COMPOSE) up --wait
	$(COMPOSE) exec api alembic upgrade head

test-api: ## Run pytest inside the api container.
	$(COMPOSE) exec api pytest -v

shell-api: ## Interactive bash shell in the api container.
	$(COMPOSE) exec api bash

psql: ## psql prompt against the dev database.
	$(COMPOSE) exec db psql -U daymark -d daymark
