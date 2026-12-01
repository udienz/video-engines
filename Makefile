# Developer commands. See docs/development.md.

UV ?= uv
COMPOSE := docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml

.DEFAULT_GOAL := help
.PHONY: help setup lint format typecheck test test-integration docs-check check env compose-config up down logs ps

help: ## List commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install all workspace packages and dev tools from uv.lock
	$(UV) sync --locked --all-packages

lint: ## ruff lint and format check
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .

format: ## Apply ruff fixes and formatting
	$(UV) run --locked ruff check --fix .
	$(UV) run --locked ruff format .

typecheck: ## mypy (strict) on all service and package sources
	$(UV) run --locked mypy

test: ## Unit tests
	$(UV) run --locked pytest -m "not integration"

test-integration: ## Tests against real PostgreSQL and Redis (needs VE_TEST_* variables)
	$(UV) run --locked pytest -m integration

docs-check: ## Broken links, missing anchors, orphan documents, links into docs/archive
	$(UV) run --locked python scripts/check_docs.py

check: lint typecheck test docs-check ## lint + typecheck + unit tests + docs check

env: ## Create .env from config/.env.example if missing
	@test -f .env || (cp config/.env.example .env && echo "Created .env from config/.env.example")

compose-config: env ## Validate the Compose file
	$(COMPOSE) config --quiet

up: env ## Build and start the dev topology, wait until healthy
	$(COMPOSE) up --detach --build --wait

down: ## Stop the dev topology (keeps the database volume)
	$(COMPOSE) down

logs: ## Follow service logs
	$(COMPOSE) logs --follow

ps: ## Show service status
	$(COMPOSE) ps
