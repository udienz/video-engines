# Developer commands. See docs/development.md.

UV ?= uv
PNPM ?= corepack pnpm
PNPM_STORE_DIR ?= .pnpm-store
SMOKE_TIMEOUT ?= 90
# Where `make restic-password` writes the file the backup scripts read (RESTIC_PASSWORD_FILE).
RESTIC_PASSWORD_DIR ?= $(VE_DEV_SECRETS_DIR)
SECRETS_DIR ?= secrets
# --dev makes the files readable without root. For a real host: sudo make secrets SECRETS_MODE=
SECRETS_MODE ?= --dev
export VE_DEV_SECRETS_DIR := $(abspath $(SECRETS_DIR))
# The Telegram override is added only when its token file exists, so a host without one still starts.
TELEGRAM = $(if $(wildcard $(VE_DEV_SECRETS_DIR)/ve_notify_telegram_bot_token),-f infrastructure/compose/compose.telegram.yaml)
OIDC = $(if $(wildcard $(VE_DEV_SECRETS_DIR)/oidc_client_secret),-f infrastructure/compose/compose.oidc.yaml)
COMPOSE = docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml $(TELEGRAM) $(OIDC)

.DEFAULT_GOAL := help
.PHONY: help setup lint format typecheck test test-integration test-integration-ci docs-check test-local-render check dashboard-setup dashboard-generate-api dashboard-lint dashboard-typecheck dashboard-test dashboard-build dashboard-check db-upgrade db-check db-current db-revision env compose-config secrets up up-media up-render publish-workflow submitter restic-password smoke probe probe-igpu ingress-ca down logs ps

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

test-integration: ## All integration tests, FFmpeg ones included: run before a pull request (needs VE_TEST_* variables and FFmpeg)
	$(UV) run --locked pytest -m integration

test-integration-ci: ## The integration tests CI runs: no FFmpeg (needs VE_TEST_* variables)
	$(UV) run --locked pytest -m "integration and not ffmpeg"

test-local-render: ## Node tests of the local render tools (frame-state, 3D templates)
	npm ci --no-audit --no-fund --prefix workers/render/local/remotion
	node --test workers/render/local/shared/frame-state.test.mjs workers/render/local/remotion/src/three/three.test.mjs

docs-check: ## Broken links, missing anchors, orphan documents, links into docs/archive
	$(UV) run --locked python scripts/check_docs.py

check: lint typecheck test docs-check ## lint + typecheck + unit tests + docs check

dashboard-setup: ## Install dashboard workspace dependencies
	$(PNPM) install --frozen-lockfile --store-dir $(PNPM_STORE_DIR)

dashboard-generate-api: ## Generate the typed dashboard client from the API OpenAPI schema
	$(UV) run --locked python apps/dashboard/scripts/export_openapi.py > apps/dashboard/openapi.json
	$(PNPM) --filter @video-engines/dashboard generate:api

dashboard-lint: ## Lint the dashboard
	$(PNPM) --filter @video-engines/dashboard lint

dashboard-typecheck: ## Type-check the dashboard
	$(PNPM) --filter @video-engines/dashboard typecheck

dashboard-test: ## Run dashboard unit tests
	$(PNPM) --filter @video-engines/dashboard test

dashboard-build: ## Build the dashboard
	$(PNPM) --filter @video-engines/dashboard build

dashboard-check: dashboard-lint dashboard-typecheck dashboard-test dashboard-build ## Run all dashboard checks

db-upgrade: ## Apply all database migrations (needs VE_DATABASE_URL)
	$(UV) run --locked python -m ve_persistence.migrate upgrade

db-check: ## Fail if schema.py has changes without a migration (needs VE_DATABASE_URL)
	$(UV) run --locked python -m ve_persistence.migrate check

db-current: ## Show the migration revision applied to the database
	$(UV) run --locked python -m ve_persistence.migrate current

db-revision: ## Autogenerate a migration: make db-revision MSG="add x"
	@test -n "$(MSG)" || (echo 'usage: make db-revision MSG="describe the change"' && exit 2)
	$(UV) run --locked python -m ve_persistence.migrate revision -m "$(MSG)"

env: ## Create .env from config/.env.example if missing
	@test -f .env || (cp config/.env.example .env && echo "Created .env from config/.env.example")

secrets: ## Generate the internal secret files (idempotent; never overwrites)
	python3 scripts/make_secrets.py --dir $(SECRETS_DIR) $(SECRETS_MODE) $(SECRETS_ARGS)

compose-config: env secrets ## Validate the Compose file
	$(COMPOSE) config --quiet

up-media: env secrets ## Also build and start the FFmpeg worker (after make up)
	$(COMPOSE) --profile media up --detach --build --wait worker-media

# The render worker may use at most 90% of the cores of the host, unless VE_RENDER_CPUS says otherwise.
RENDER_CPUS ?= $(shell python3 -c "import os; print(round(os.cpu_count() * 0.9, 2))")

up-render: env secrets ## Also build and start the render worker (after make up; the image is about 1.7 GB, 7.7 GB with F5)
	VE_RENDER_CPUS=$${VE_RENDER_CPUS:-$(RENDER_CPUS)} $(COMPOSE) --profile render up --detach --build --wait worker-render worker-tts

WORKFLOW ?= production-render
publish-workflow: ## Publish config/workflows/$(WORKFLOW).json as workflow "production" (owner access configured)
	$(COMPOSE) exec -T api python -m ve_api.workflows publish --key production --file - \
		< config/workflows/$(WORKFLOW).json

submitter: ## Write the intake service token for video-editorial to the secrets directory (after make up)
	$(COMPOSE) run --rm --no-deps --user 0:0 -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.submitters enroll --name video-editorial \
		--token-file /out/ve_submitter_token --owner-uid $$(id -u)

restic-password: ## Write the restic password entered in the dashboard to the file the backup scripts read (after make up)
	$(COMPOSE) run --rm --no-deps --user 0:0 -v "$(RESTIC_PASSWORD_DIR):/out" api \
		python -m ve_orchestrator.credential_tool export backup.restic_password \
		--file /out/restic-password --owner-uid $$(id -u)

smoke: ## Run one echo task through the running dev topology (make up first)
	$(COMPOSE) exec -T orchestrator python -m ve_orchestrator.smoke --timeout $(SMOKE_TIMEOUT)

probe: env secrets ## Prove what a media worker can do on this host (CPU path; no device)
	$(COMPOSE) --profile media run --rm media-probe

probe-igpu: env secrets ## Same, with one render node passed in (set VE_RENDER_GID)
	$(COMPOSE) -f infrastructure/compose/compose.igpu.yaml --profile media run --rm media-probe

ingress-ca: ## Export the ingress root certificate and print how to trust it on each device
	python3 scripts/export_ingress_ca.py --out $(SECRETS_DIR)/video-engines-root.crt

up: env secrets ## Build and start the dev topology, wait until healthy
	$(COMPOSE) up --detach --build --wait

down: ## Stop the dev topology (keeps the database volume)
	$(COMPOSE) --profile media --profile render down

logs: ## Follow service logs
	$(COMPOSE) logs --follow

ps: ## Show service status
	$(COMPOSE) ps
