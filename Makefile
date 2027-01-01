# Developer commands. See docs/development.md.

UV ?= uv
PNPM ?= corepack pnpm
PNPM_STORE_DIR ?= .pnpm-store
SMOKE_TIMEOUT ?= 90
# pytest-xdist workers for the test targets: one fewer than the cores here, 4 in CI (its 4 vCPUs);
# PYTEST_WORKERS=0 runs serially.
PYTEST_WORKERS ?= $(shell n=$$(nproc 2>/dev/null || echo 2); echo $$((n > 1 ? n - 1 : 0)))
PYTEST_PARALLEL = -n $(PYTEST_WORKERS) --dist loadfile --durations=25
# Where `make restic-password` writes the file the backup scripts read (RESTIC_PASSWORD_FILE).
RESTIC_PASSWORD_DIR ?= $(VE_DEV_SECRETS_DIR)
SECRETS_DIR ?= secrets
NODE_NAMES ?= dev-node
VE_PRODUCTION_NODE_NAME ?= $(shell sed -n 's/^VE_PRODUCTION_NODE_NAME=//p' .env 2>/dev/null | tail -n 1)
VE_HOST_ARTIFACTS_DIR ?= $(shell sed -n 's/^VE_HOST_ARTIFACTS_DIR=//p' .env 2>/dev/null | tail -n 1)
# --dev makes the files readable without root. For a real host: sudo make secrets SECRETS_MODE=
SECRETS_MODE ?= --dev
export VE_DEV_SECRETS_DIR := $(abspath $(SECRETS_DIR))
# The Telegram override is added only when its token file exists, so a host without one still starts.
TELEGRAM = $(if $(wildcard $(VE_DEV_SECRETS_DIR)/ve_notify_telegram_bot_token),-f infrastructure/compose/compose.telegram.yaml)
OIDC = $(if $(wildcard $(VE_DEV_SECRETS_DIR)/oidc_client_secret),-f infrastructure/compose/compose.oidc.yaml)
# The services drop every capability, so a one-off container that writes a file into the host's
# secrets directory and gives it to the caller needs these two back.
AS_ROOT = --user 0:0 --cap-add DAC_OVERRIDE --cap-add CHOWN
COMPOSE = docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml $(TELEGRAM) $(OIDC)
COMPOSE_SOLO = docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.solo.yaml
COMPOSE_PROD = docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.production.yaml $(TELEGRAM) $(OIDC)
# CI/proof overlay: the render and TTS workers with a read-only root filesystem (SEC-04).
# `make up-render-ci` uses it, so the platforms and release-validation workflows prove both
# workers boot and register with no writable root but their scratch, /tmp and the Remotion cache.
COMPOSE_READ_ONLY = $(COMPOSE) -f infrastructure/compose/compose.read-only-render.yaml
# PREPROD: the same service definitions, an isolated project name, database, queue, secrets
# directory and ports (infrastructure/compose/compose.preprod.yaml).
COMPOSE_PREPROD = docker compose --env-file .env.preprod -p video-engines-preprod -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.preprod.yaml $(if $(wildcard $(PREPROD_SECRETS_DIR)/oidc_client_secret),-f infrastructure/compose/compose.oidc.yaml)

.DEFAULT_GOAL := help
.PHONY: help setup lint format typecheck test test-fast test-integration test-integration-ci test-maintenance docs-check test-local-render check dashboard-setup dashboard-generate-api dashboard-lint dashboard-typecheck dashboard-test dashboard-build dashboard-check db-upgrade db-check db-current db-revision env env-production images-build images-build-render compose-config compose-production-config secrets up up-media up-render up-render-ci up-production up-production-media up-production-render publish-workflow publish-workflow-production submitter submitter-production studio-runner studio-credentials studio-runner-production studio-credentials-production restic-password restic-password-production storage-init-production setup-link setup-link-production smoke smoke-production probe probe-production probe-igpu preprod-up preprod-down preprod-isolate preprod-unisolate preprod-config preprod-secrets preprod-probe preprod-bootstrap preprod-submitter preprod-fixture env-visual-lab visual-lab-secrets visual-lab-config visual-lab-network visual-lab-up visual-lab-stop visual-lab-down visual-lab-isolate visual-lab-unisolate visual-lab-status visual-lab-bootstrap visual-lab-backup visual-lab-restore-check ingress-ca ingress-ca-production down down-production logs logs-production ps ps-production

help: ## List commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install all workspace packages and dev tools from uv.lock
	@case "$$($(UV) --version 2>/dev/null)" in "uv 0.13."*) ;; *) \
		echo "This repository needs uv 0.13.x. Install it, open a new terminal, then run make setup again:"; \
		echo "  curl -LsSf https://astral.sh/uv/0.13.10/install.sh | sh"; exit 1;; esac
	$(UV) sync --locked --all-packages

lint: ## ruff lint and format check
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .

format: ## Apply ruff fixes and formatting
	$(UV) run --locked ruff check --fix .
	$(UV) run --locked ruff format .

typecheck: ## mypy (strict) on all service and package sources
	$(UV) run --locked mypy

test: ## Unit tests (PYTEST_WORKERS=0 for a serial run)
	$(UV) run --locked pytest $(PYTEST_PARALLEL) -m "not integration"

test-integration: ## All integration tests, FFmpeg ones included: run before a pull request (needs VE_TEST_* variables and FFmpeg)
	$(UV) run --locked pytest $(PYTEST_PARALLEL) -m integration

test-integration-ci: ## The integration tests of a release tag: no FFmpeg, no maintenance suite (needs VE_TEST_* variables)
	$(UV) run --locked pytest $(PYTEST_PARALLEL) -m "integration and not ffmpeg and not maintenance"

test-fast: ## lint + typecheck + unit and contract tests: the fast profile, no database
	$(MAKE) lint typecheck test

test-maintenance: ## Legacy import, backfill, and Studio history: the maintenance profile (needs VE_TEST_* variables)
	$(UV) run --locked pytest $(PYTEST_PARALLEL) -m maintenance

test-local-render: ## Node tests of the local render tools (frame-state, 3D templates, shared scenes)
	npm ci --no-audit --no-fund --prefix workers/render/local/remotion
	npm ci --no-audit --no-fund --prefix workers/render/remotion
	node --test workers/render/local/shared/frame-state.test.mjs workers/render/local/remotion/src/three/three.test.mjs \
		workers/render/remotion/src/shared/scene-3d.test.mjs workers/render/remotion/src/shared/scene-3d-build.test.mjs \
		workers/render/remotion/src/shared/scene-deck.test.mjs \
		workers/render/remotion/src/shared/scene-story.test.mjs \
		workers/render/remotion/src/shared/scene-3d-catalogue.test.mjs

docs-check: ## Broken links, missing anchors, orphan documents, links into docs/archive
	$(UV) run --locked python scripts/check_docs.py
	$(UV) run --locked python scripts/gen_settings_doc.py --check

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

dashboard-i18n: ## Fail when a translated string is missing from the English catalog
	cd apps/dashboard && node scripts/check-i18n.mjs

dashboard-check: dashboard-lint dashboard-typecheck dashboard-i18n dashboard-test dashboard-build ## Run all dashboard checks

db-upgrade: ## Apply all database migrations (needs VE_DATABASE_URL)
	$(UV) run --locked python -m ve_persistence.migrate upgrade

db-check: ## Fail if schema.py has changes without a migration (needs VE_DATABASE_URL)
	$(UV) run --locked python -m ve_persistence.migrate check

db-current: ## Show the migration revision applied to the database
	$(UV) run --locked python -m ve_persistence.migrate current

db-revision: ## Autogenerate a migration: make db-revision MSG="add x"
	@test -n "$(MSG)" || (echo 'usage: make db-revision MSG="describe the change"' && exit 2)
	$(UV) run --locked python -m ve_persistence.migrate revision -m "$(MSG)"

env: ## Create development .env from config/.env.example if missing
	@test -f .env || (cp config/.env.example .env && echo "Created .env from config/.env.example")

env-production: ## Create production .env from config/.env.production.example if missing
	@test -f .env || (cp config/.env.production.example .env && echo "Created .env from config/.env.production.example")

env-preprod: ## Create PREPROD .env.preprod from config/.env.preprod.example if missing
	@test -f .env.preprod || (cp config/.env.preprod.example .env.preprod && echo "Created .env.preprod from config/.env.preprod.example")

PREPROD_SECRETS_DIR ?= secrets-preprod
# --dev keeps the files readable by the current user; on a real host pass PREPROD_SECRETS_MODE= .
PREPROD_SECRETS_MODE ?= --dev
# The candidate release under acceptance: the tag every service uses unless a per-service
# variable below names another (a release is a set of tags; unchanged services keep theirs).
PREPROD_IMAGE_TAG ?= preprod
# Acceptance of the optional local image provider needs a model directory on this host; it stays
# off by default so a machine without the model still brings PREPROD up.
PREPROD_LOCAL_IMAGE ?= 0
# 1 builds the images from the checked-out commit; 0 uses the tags already on the host, which is
# how a release candidate is accepted (the images were built and tagged by the release build).
PREPROD_BUILD ?= 1
# Where the production stack answers on this host. PREPROD is denied this address while it runs,
# so no acceptance worker can reach a production queue, API or gateway by accident. Empty (the
# default) skips the rule: set it on a host where PREPROD shares a machine with production.
PREPROD_DENY_TARGET ?=
PREPROD_NETWORKS ?= control node workers

preprod-secrets: ## Generate the PREPROD secret files (never reused from development or production)
	python3 scripts/make_secrets.py --dir $(PREPROD_SECRETS_DIR) --nodes $$(sed -n 's/^VE_PRODUCTION_NODE_NAME=//p' .env.preprod | tail -n 1) $(PREPROD_SECRETS_MODE)

preprod-config: env-preprod ## Validate the PREPROD Compose configuration
	$(MAKE) preprod-secrets
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) $(COMPOSE_PREPROD) config --quiet

# The acceptance copy builds the same images as production; the tag is the candidate release.
preprod-up: env-preprod ## Build and start the isolated PREPROD stack (control plane, media, render, Libra TTS)
	python3 scripts/visual_lab.py guard preprod
	$(MAKE) preprod-secrets
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) VE_IMAGE_TAG=$(PREPROD_IMAGE_TAG) $(COMPOSE_PREPROD) --profile media --profile render $(if $(filter 1,$(PREPROD_LOCAL_IMAGE)),--profile image-local) up --detach $(if $(filter 1,$(PREPROD_BUILD)),--build) --scale media-probe=0 --wait

# Two chains are needed: traffic to a published port is rewritten before it reaches DOCKER-USER,
# so the rule there matches the address the packet was sent to (conntrack), and the INPUT rule
# covers the addresses the host itself owns.
# The project name is a parameter so the Visual Lab (its own project, same treatment) reuses the
# rules instead of duplicating them.
ISOLATE_PROJECT ?= video-engines-preprod
# The rules deny only new connections: dropping every packet from a PREPROD subnet to the
# production address also ate the reply of connections a reverse proxy forwards into a published
# port, which is how the edge nginx reaches the Visual Lab.
_isolate:
	@[ -n "$(PREPROD_DENY_TARGET)" ] || { echo "PREPROD_DENY_TARGET is empty: no isolation rule"; exit 0; }; \
	for net in $(PREPROD_NETWORKS); do \
		subnet=$$(docker network inspect $(ISOLATE_PROJECT)_$$net -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' 2>/dev/null); \
		[ -n "$$subnet" ] || { echo "no network $(ISOLATE_PROJECT)_$$net, start the stack first"; exit 1; }; \
		sudo iptables -C INPUT -s $$subnet -d $(PREPROD_DENY_TARGET) -m conntrack --ctstate NEW -j DROP 2>/dev/null \
			|| sudo iptables -I INPUT 1 -s $$subnet -d $(PREPROD_DENY_TARGET) -m conntrack --ctstate NEW -j DROP; \
		sudo iptables -C DOCKER-USER -s $$subnet -m conntrack --ctstate NEW --ctorigdst $(PREPROD_DENY_TARGET) -j DROP 2>/dev/null \
			|| sudo iptables -I DOCKER-USER 1 -s $$subnet -m conntrack --ctstate NEW --ctorigdst $(PREPROD_DENY_TARGET) -j DROP; \
		echo "$(ISOLATE_PROJECT) $$subnet denied $(PREPROD_DENY_TARGET)"; \
	done

_unisolate:
	@[ -n "$(PREPROD_DENY_TARGET)" ] || { echo "PREPROD_DENY_TARGET is empty: no isolation rule"; exit 0; }; \
	for net in $(PREPROD_NETWORKS); do \
		subnet=$$(docker network inspect $(ISOLATE_PROJECT)_$$net -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' 2>/dev/null); \
		[ -n "$$subnet" ] || continue; \
		while sudo iptables -C INPUT -s $$subnet -d $(PREPROD_DENY_TARGET) -m conntrack --ctstate NEW -j DROP 2>/dev/null; do \
			sudo iptables -D INPUT -s $$subnet -d $(PREPROD_DENY_TARGET) -m conntrack --ctstate NEW -j DROP; \
		done; \
		while sudo iptables -C DOCKER-USER -s $$subnet -m conntrack --ctstate NEW --ctorigdst $(PREPROD_DENY_TARGET) -j DROP 2>/dev/null; do \
			sudo iptables -D DOCKER-USER -s $$subnet -m conntrack --ctstate NEW --ctorigdst $(PREPROD_DENY_TARGET) -j DROP; \
		done; \
	done

preprod-isolate: env-preprod ## Deny the PREPROD networks any contact with the production stack
	@$(MAKE) --no-print-directory _isolate ISOLATE_PROJECT=video-engines-preprod

preprod-unisolate: ## Remove the rules preprod-isolate added
	@$(MAKE) --no-print-directory _unisolate ISOLATE_PROJECT=video-engines-preprod

preprod-down: env-preprod ## Stop PREPROD and delete its volumes (acceptance data is disposable)
	-$(MAKE) preprod-unisolate
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) $(COMPOSE_PREPROD) --profile media --profile render $(if $(filter 1,$(PREPROD_LOCAL_IMAGE)),--profile image-local) down --volumes --timeout 60

preprod-probe: env-preprod ## Run the FFmpeg and VA-API probe once in PREPROD
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) $(COMPOSE_PREPROD) run --rm --no-deps media-probe

preprod-bootstrap: env-preprod ## Publish the workflow definitions into PREPROD
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) $(COMPOSE_PREPROD) \
		run --rm --no-deps -T \
		-v "$(CURDIR)/scripts/preprod_bootstrap.py:/preprod_bootstrap.py:ro" \
		-v "$(CURDIR)/config/workflows:/workflows:ro" \
		api python /preprod_bootstrap.py /workflows

preprod-submitter: env-preprod ## Write the PREPROD intake token the acceptance fixture sends with
	VE_DEV_SECRETS_DIR=$(abspath $(PREPROD_SECRETS_DIR)) $(COMPOSE_PREPROD) \
		run --rm --no-deps -T $(AS_ROOT) -v "$(abspath $(PREPROD_SECRETS_DIR)):/out" api \
		python -m ve_api.submitters enroll --name preprod-acceptance \
		--token-file /out/ve_submitter_token --owner-uid $$(id -u)

FIXTURE_ARGS ?=
preprod-fixture: env-preprod ## Submit the acceptance fixture package and follow it to the end
	python3 scripts/preprod_fixture.py --api http://127.0.0.1:$$(sed -n 's/^VE_DEV_API_PORT=//p' .env.preprod | tail -n 1) \
		--token-file $(abspath $(PREPROD_SECRETS_DIR))/ve_submitter_token $(FIXTURE_ARGS)

# --- Visual Lab: the persistent PREPROD copy -------------------
# The same service definitions as PREPROD, its own project, secrets, node and bind-mounted data.
# It publishes no host port: the edge nginx reaches its ingress over the dedicated
# `visual-lab-edge` Docker network (decision X13). `visual-lab-debug` adds loopback-only ports.
# The deploy directory holds the environment file and the secrets beside the checkout; a plain
# development checkout keeps both in its root. Whichever `.env.visual-lab` exists wins.
VISUAL_LAB_ENV_FILE ?= $(if $(wildcard ../.env.visual-lab),../.env.visual-lab,.env.visual-lab)
# The Visual Lab keeps its secrets beside its environment file, not inside the checkout: the
# deploy directory survives a `git clean`. An explicit VISUAL_LAB_SECRETS_DIR still wins.
VISUAL_LAB_SECRETS_DIR ?= $(or $(shell sed -n 's/^VE_DEV_SECRETS_DIR=//p' $(VISUAL_LAB_ENV_FILE) 2>/dev/null | tail -n 1),secrets-visual-lab)
VISUAL_LAB_SECRETS_MODE ?= --dev
VISUAL_LAB_DEBUG ?= 0
VISUAL_LAB_COMPOSE = docker compose --env-file $(VISUAL_LAB_ENV_FILE) -p video-engines-visual-lab -f infrastructure/compose/compose.dev.yaml -f infrastructure/compose/compose.visual-lab.yaml $(if $(filter 1 true yes,$(VISUAL_LAB_DEBUG)),-f infrastructure/compose/compose.visual-lab-debug.yaml) $(if $(wildcard $(VISUAL_LAB_SECRETS_DIR)/oidc_client_secret),-f infrastructure/compose/compose.oidc.yaml)
VISUAL_LAB_NODE = $(shell sed -n 's/^VE_PRODUCTION_NODE_NAME=//p' $(VISUAL_LAB_ENV_FILE) 2>/dev/null | tail -n 1)
VISUAL_LAB_BACKUP_DIR ?= backups/visual-lab
# The candidate the lab runs. It is a set of image tags: unchanged services keep theirs.
VISUAL_LAB_IMAGE_TAG ?= $(shell sed -n 's/^VE_IMAGE_TAG=//p' $(VISUAL_LAB_ENV_FILE) 2>/dev/null | tail -n 1)

env-visual-lab: ## Create $(VISUAL_LAB_ENV_FILE) from config/.env.visual-lab.example if missing
	@test -f $(VISUAL_LAB_ENV_FILE) || (cp config/.env.visual-lab.example $(VISUAL_LAB_ENV_FILE) && echo "Created $(VISUAL_LAB_ENV_FILE) from config/.env.visual-lab.example")

visual-lab-secrets: env-visual-lab ## Generate the Visual Lab secret files (never shared with another stack)
	python3 scripts/make_secrets.py --dir $(VISUAL_LAB_SECRETS_DIR) --nodes $(VISUAL_LAB_NODE) $(VISUAL_LAB_SECRETS_MODE)

visual-lab-config: env-visual-lab ## Validate the Visual Lab Compose configuration
	$(MAKE) visual-lab-secrets
	VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) $(VISUAL_LAB_COMPOSE) config --quiet

visual-lab-up: env-visual-lab visual-lab-network ## Start the persistent Visual Lab (keeps all data between runs)
	python3 scripts/visual_lab.py --env-file $(VISUAL_LAB_ENV_FILE) guard visual-lab
	python3 scripts/visual_lab.py --env-file $(VISUAL_LAB_ENV_FILE) prepare
	@$(MAKE) visual-lab-config
	VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) VE_IMAGE_TAG=$(VISUAL_LAB_IMAGE_TAG) $(VISUAL_LAB_COMPOSE) \
		--profile render up --detach --wait
	@$(MAKE) --no-print-directory visual-lab-isolate

visual-lab-isolate: env-visual-lab ## Deny the Visual Lab networks any contact with the production stack
	@$(MAKE) --no-print-directory _isolate ISOLATE_PROJECT=video-engines-visual-lab

visual-lab-unisolate: ## Remove the rules visual-lab-isolate added
	@$(MAKE) --no-print-directory _unisolate ISOLATE_PROJECT=video-engines-visual-lab

visual-lab-stop: env-visual-lab ## Stop the Visual Lab, keeping containers, volumes and data
	VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) $(VISUAL_LAB_COMPOSE) \
		--profile render stop --timeout 60

visual-lab-down: env-visual-lab ## Remove the Visual Lab containers and networks (data stays on the binds)
	-$(MAKE) visual-lab-unisolate
	VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) $(VISUAL_LAB_COMPOSE) \
		--profile render down --volumes --timeout 60

visual-lab-network: ## Create the lab networks shared with the edge nginx and the image router
	@docker network inspect visual-lab-edge >/dev/null 2>&1 || docker network create --driver bridge --label com.udienz.stack=visual-lab visual-lab-edge
	@docker network inspect visual-lab-9router >/dev/null 2>&1 || docker network create --driver bridge --label com.udienz.stack=visual-lab visual-lab-9router
	@echo "visual-lab-edge exists; attach the edge nginx with:"
	@echo "  docker network connect visual-lab-edge edge-nginx   # once; /srv/edge/compose.yaml keeps it"
	@echo "visual-lab-9router exists; attach the image router with:"
	@echo "  docker network connect visual-lab-9router 9router   # once; the router's compose keeps it"

visual-lab-status: env-visual-lab ## Show the Visual Lab containers and probe readiness
	@VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) $(VISUAL_LAB_COMPOSE) --profile render ps
	@python3 scripts/visual_lab.py --env-file $(VISUAL_LAB_ENV_FILE) status

visual-lab-bootstrap: env-visual-lab ## Publish the workflow definitions into the Visual Lab
	VE_DEV_SECRETS_DIR=$(abspath $(VISUAL_LAB_SECRETS_DIR)) $(VISUAL_LAB_COMPOSE) \
		run --rm --no-deps -T -e VE_BOOTSTRAP_OWNER=visual-lab \
		-v "$(CURDIR)/scripts/preprod_bootstrap.py:/preprod_bootstrap.py:ro" \
		-v "$(CURDIR)/config/workflows:/workflows:ro" \
		api python /preprod_bootstrap.py /workflows

visual-lab-backup: env-visual-lab ## Dump the Visual Lab database and archive the object store
	python3 scripts/visual_lab.py --env-file $(VISUAL_LAB_ENV_FILE) backup $(VISUAL_LAB_BACKUP_DIR)

visual-lab-restore-check: env-visual-lab ## Restore the newest dump into a throwaway database and count tables
	python3 scripts/visual_lab.py --env-file $(VISUAL_LAB_ENV_FILE) restore-check \
		"$$(ls -1t $(VISUAL_LAB_BACKUP_DIR)/*-database.dump 2>/dev/null | head -n 1)" \
		--report $(VISUAL_LAB_BACKUP_DIR)/restore-check.json

secrets: ## Generate the internal secret files (idempotent; never overwrites)
	python3 scripts/make_secrets.py --dir $(SECRETS_DIR) --nodes $(NODE_NAMES) $(SECRETS_MODE) $(SECRETS_ARGS)

compose-config: env ## Validate both development and production Compose configurations
	$(MAKE) secrets NODE_NAMES=dev-node,$(VE_PRODUCTION_NODE_NAME)
	$(COMPOSE) config --quiet
	$(COMPOSE_PROD) config --quiet
	$(COMPOSE_SOLO) config --quiet
	$(COMPOSE_READ_ONLY) --profile render config --quiet
	@# An overlay's `command` replaces the whole list; without its python prefix no worker can enroll.
	@$(COMPOSE_PROD) --profile '*' config --format json | python3 -c 'import json, sys; bad = [n for n, s in json.load(sys.stdin)["services"].items() if n.startswith("enroll-") and s["command"][:3] != ["python", "-m", "ve_worker_gateway.enroll"]]; sys.exit(f"wrong enroll command: {bad}" if bad else 0)'

compose-production-config: env-production ## Validate the production Compose configuration (requires production secret files)
	$(COMPOSE_PROD) config --quiet

up-media: env secrets ## Also build and start the FFmpeg worker (after make up)
	$(COMPOSE) --profile media up --detach --build --wait worker-media

# The render worker may use at most 90% of the cores Docker has (on Docker Desktop fewer than the
# computer), unless VE_RENDER_CPUS says otherwise, in the environment or in .env.
RENDER_CPUS ?= $(or $(VE_RENDER_CPUS),$(shell sed -n 's/^VE_RENDER_CPUS=//p' .env 2>/dev/null | tail -n 1),$(shell docker info --format '{{.NCPU}}' 2>/dev/null | python3 -c "print(round(int(input()) * 0.9, 2))" 2>/dev/null),1)

up-render: env secrets ## Also build and start the render worker and Libra TTS worker (after make up)
	VE_RENDER_CPUS=$(RENDER_CPUS) $(COMPOSE) --profile render up --detach --build --wait worker-render worker-tts

up-render-ci: env secrets ## Build and start the render and TTS workers for CI, read-only root (after make up)
	VE_RENDER_CPUS=$(RENDER_CPUS) $(COMPOSE_READ_ONLY) --profile render up --detach --build --wait worker-render worker-tts

up-production: env-production ## Build and start the production control plane (requires strict secrets and mounted artifact disk)
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE= (strict permissions); generate secrets separately with sudo make secrets" && exit 2)
	$(COMPOSE_PROD) config --quiet
	$(COMPOSE_PROD) up --detach --build --wait

up-production-media: env-production ## Build and start the production FFmpeg worker
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE=" && exit 2)
	$(COMPOSE_PROD) config --quiet
	$(COMPOSE_PROD) --profile media up --detach --build --wait worker-media

up-production-render: env-production ## Build and start the production render worker and Libra TTS worker
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE=" && exit 2)
	$(COMPOSE_PROD) config --quiet
	$(COMPOSE_PROD) --profile render up --detach --build --wait worker-render worker-tts

storage-init-production: env-production ## Initialize the dedicated artifact disk once (run only after verifying the mount)
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE=" && exit 2)
	@test -n "$(VE_HOST_ARTIFACTS_DIR)" || (echo "VE_HOST_ARTIFACTS_DIR is required" && exit 2)
	@test -d "$(VE_HOST_ARTIFACTS_DIR)/staging" -a -d "$(VE_HOST_ARTIFACTS_DIR)/objects" || (echo "Create and mount VE_HOST_ARTIFACTS_DIR/{staging,objects} before initialization" && exit 2)
	$(COMPOSE_PROD) build api
	$(COMPOSE_PROD) run --rm --no-deps --entrypoint python storage-init -m ve_artifacts init

WORKFLOW ?= production-render
publish-workflow: ## Publish config/workflows/$(WORKFLOW).json as workflow "production" (dev topology)
	$(COMPOSE) exec -T api python -m ve_api.workflows publish --key production --file - \
		< config/workflows/$(WORKFLOW).json

publish-workflow-production: ## Publish config/workflows/$(WORKFLOW).json to the production control plane
	$(COMPOSE_PROD) exec -T api python -m ve_api.workflows publish --key production --file - \
		< config/workflows/$(WORKFLOW).json

submitter: ## Write the intake service token for a system that sends finished packages to the secrets directory (dev topology)
	$(COMPOSE) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.submitters enroll --name video-editorial \
		--token-file /out/ve_submitter_token --owner-uid $$(id -u)

studio-runner: ## Write the Studio runner token to the secrets directory (dev topology)
	$(COMPOSE) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.studio.credentials enroll --name studio-runner --scope runner \
		--token-file /out/ve_studio_runner_token --owner-uid $$(id -u)

studio-credentials: ## Create the submitter and inventory credentials named studio (dev topology)
	$(COMPOSE) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.submitters enroll --name studio \
		--token-file /out/ve_studio_submitter_token --owner-uid $$(id -u)
	$(COMPOSE) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.inventory_producers enroll --producer studio \
		--token-file /out/ve_studio_inventory_token --owner-uid $$(id -u)

studio-runner-production: ## Write the Studio runner token to the production secrets directory (move it to /etc/ve-studio-runner, see the Studio runbook)
	$(COMPOSE_PROD) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.studio.credentials enroll --name studio-runner --scope runner \
		--token-file /out/ve_studio_runner_token --owner-uid $$(id -u)

studio-credentials-production: ## Register the submitter and inventory producer named studio in production (Studio sends in process; the tokens are not used)
	$(COMPOSE_PROD) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.submitters enroll --name studio \
		--token-file /out/ve_studio_submitter_token --owner-uid $$(id -u)
	$(COMPOSE_PROD) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.inventory_producers enroll --producer studio \
		--token-file /out/ve_studio_inventory_token --owner-uid $$(id -u)

submitter-production: ## Write the intake service token for a system that sends finished packages to production secrets
	$(COMPOSE_PROD) run --rm --no-deps $(AS_ROOT) -v "$(VE_DEV_SECRETS_DIR):/out" api \
		python -m ve_api.submitters enroll --name video-editorial \
		--token-file /out/ve_submitter_token --owner-uid $$(id -u)

restic-password: ## Write the restic password entered in the dashboard to the file the backup scripts read (dev topology)
	$(COMPOSE) run --rm --no-deps $(AS_ROOT) -v "$(RESTIC_PASSWORD_DIR):/out" api \
		python -m ve_orchestrator.credential_tool export backup.restic_password \
		--file /out/restic-password --owner-uid $$(id -u)

restic-password-production: ## Export the production Restic password to the production secrets directory
	$(COMPOSE_PROD) run --rm --no-deps $(AS_ROOT) -v "$(RESTIC_PASSWORD_DIR):/out" api \
		python -m ve_orchestrator.credential_tool export backup.restic_password \
		--file /out/restic-password --owner-uid $$(id -u)

smoke: ## Run one echo task through the running dev topology (make up first)
	$(COMPOSE) exec -T orchestrator python -m ve_orchestrator.smoke --timeout $(SMOKE_TIMEOUT)

smoke-production: env-production ## Run an echo smoke task using a temporary dev-only worker on the production node
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE=" && exit 2)
	@set -e; $(COMPOSE_PROD) --profile dev-only up --detach --build --wait worker-dev; status=0; $(COMPOSE_PROD) exec -T orchestrator python -m ve_orchestrator.smoke --timeout $(SMOKE_TIMEOUT) || status=$?; $(COMPOSE_PROD) --profile dev-only stop worker-dev || true; exit $status

probe: env secrets ## Prove what a media worker can do on this host (CPU path; no device)
	@$(COMPOSE) --profile media build --quiet worker-media
	$(COMPOSE) --profile media run --rm media-probe

probe-production: env-production ## Prove the production media worker capability on this host
	@test -z "$(SECRETS_MODE)" || (echo "Production requires SECRETS_MODE=" && exit 2)
	@$(COMPOSE_PROD) --profile media build --quiet worker-media
	$(COMPOSE_PROD) --profile media run --rm media-probe

probe-igpu: env secrets ## Same, with one render node passed in (set VE_RENDER_GID)
	@$(COMPOSE) --profile media build --quiet worker-media
	$(COMPOSE) -f infrastructure/compose/compose.igpu.yaml --profile media run --rm media-probe

ingress-ca: ## Export the ingress root certificate and print how to trust it on each device
	python3 scripts/export_ingress_ca.py --out $(SECRETS_DIR)/video-engines-root.crt

ingress-ca-production: ## Export the production ingress root certificate
	python3 scripts/export_ingress_ca.py --out $(SECRETS_DIR)/video-engines-root.crt

images-build: env ## Build the images of the dev topology without starting anything
	$(COMPOSE) --profile media --profile render build

images-build-render: env ## Build only the render and TTS worker images
	$(COMPOSE) --profile render build worker-render

up: env secrets ## Build and start the dev topology, wait until healthy
	$(COMPOSE) up --detach --build --wait
	-@$(COMPOSE) exec -T api python -m ve_api.bootstrap link --if-needed --origin "$(SETUP_ORIGIN)"

# The dashboard's address on this machine, for the link that creates the first account.
SETUP_ORIGIN ?= https://127.0.0.1:$(or $(shell sed -n 's/^VE_DEV_HTTPS_PORT=//p' .env 2>/dev/null | tail -n 1),8443)
setup-link: ## Print a one-time link that creates the first account in the browser
	@$(COMPOSE) exec -T api python -m ve_api.bootstrap link --origin "$(SETUP_ORIGIN)"

setup-link-production: ## The same link for the production topology; set SETUP_ORIGIN to the dashboard's address
	@$(COMPOSE_PROD) exec -T api python -m ve_api.bootstrap link --origin "$(SETUP_ORIGIN)"

down: ## Stop the dev topology (keeps the database volume)
	$(COMPOSE) --profile media --profile render down

down-production: ## Stop all production profiles (keeps named data volumes)
	$(COMPOSE_PROD) --profile dev-only --profile media --profile render --profile remote down

logs: ## Follow service logs
	$(COMPOSE) logs --follow

logs-production: ## Follow production service logs
	$(COMPOSE_PROD) logs --follow

ps: ## Show service status
	$(COMPOSE) ps

ps-production: ## Show production service status
	$(COMPOSE_PROD) ps
