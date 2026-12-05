PYTHON ?= python
COMPOSE := docker compose
COMPOSE_PROD := docker compose -f docker-compose.prod.yml --env-file .env.production
VERSION = $(shell sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' package.json)
TEST_DATABASE_URL ?= postgresql+psycopg://ragfinance:ragfinance@localhost:5432/ragfinance_test
PROD_API_BASE_URL ?= https://rag-api.weaveward.com

.PHONY: help version install install-ml hooks db db-stop db-migrate admin api web up down \
	lint lint-backend lint-frontend typecheck test test-backend test-frontend test-db test-integration \
	build ci ingest eval web-preview web-deploy prod-config prod-up prod-down prod-logs prod-admin

help: ## List the available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

version: ## Print the version from the root package.json
	@echo $(VERSION)

install: ## Install the backend dev dependencies and the frontend dependencies
	$(PYTHON) -m pip install -r backend/requirements-dev.txt
	npm --prefix frontend ci

install-ml: ## Install fastembed for local embeddings and reranking on the CPU
	$(PYTHON) -m pip install -r backend/requirements-local-ml.txt

hooks: ## Install the git hooks from lefthook.yml
	npx --yes lefthook@2.2.1 install

db: ## Start PostgreSQL with pgvector in Docker
	$(COMPOSE) up -d db

db-stop: ## Stop the local Docker services, keeping their volumes
	$(COMPOSE) down

db-migrate: ## Apply the Alembic migrations to DATABASE_URL
	$(PYTHON) -m alembic -c backend/alembic.ini upgrade head

admin: ## Create an admin user: make admin EMAIL=you@example.com (prompts for the password)
	@test -n "$(EMAIL)" || (echo "Set EMAIL, for example: make admin EMAIL=you@example.com" && exit 1)
	$(PYTHON) -m backend.scripts.create_user --email $(EMAIL) --role admin

api: ## Run the API with reload on :8000
	$(PYTHON) -m uvicorn backend.main:app --reload --port 8000

web: ## Run the frontend dev server on :3010
	npm --prefix frontend run dev

up: ## Build and start db, backend and frontend in Docker
	APP_VERSION=$(VERSION) $(COMPOSE) --profile app up -d --build

down: ## Stop the Docker stack, keeping its volumes
	$(COMPOSE) --profile app down

lint: lint-backend lint-frontend ## Ruff, ESLint and Biome

lint-backend: ## Ruff on the Python code
	$(PYTHON) -m ruff check .

lint-frontend: ## ESLint on the frontend, and Biome on the files listed in frontend/biome.json
	npm --prefix frontend run lint
	npm --prefix frontend run lint:biome

typecheck: ## TypeScript typecheck of the frontend
	npm --prefix frontend run typecheck

test: test-backend test-frontend ## Backend unit tests and frontend tests

test-backend: ## Backend unit tests, no database needed
	$(PYTHON) -m pytest backend/tests/unit -q

test-frontend: ## Frontend tests with Vitest
	npm --prefix frontend test

test-db: ## Create and migrate the ragfinance_test database in the Docker db
	-$(COMPOSE) exec -T db psql -U ragfinance -d ragfinance -c "CREATE DATABASE ragfinance_test"
	DATABASE_URL=$(TEST_DATABASE_URL) $(PYTHON) -m alembic -c backend/alembic.ini upgrade head

test-integration: ## Backend integration tests against ragfinance_test (run make test-db first)
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) $(PYTHON) -m pytest backend/tests/integration -q

build: ## Production build of the frontend
	npm --prefix frontend run build

ci: lint typecheck test build ## Everything the CI workflow runs

ingest: ## Ingest new and changed documents from the official sources
	$(PYTHON) -m backend.scripts.ingest update

eval: ## Retrieval evaluation, no LLM calls
	$(PYTHON) -m backend.evaluation.run

web-preview: ## Build the web app for Cloudflare Workers and serve it locally with wrangler
	npm --prefix frontend run preview

web-deploy: ## Build the web app against the production API and deploy it to Cloudflare Workers
	NEXT_PUBLIC_API_BASE_URL=$(PROD_API_BASE_URL) npm --prefix frontend run deploy

prod-config: ## Validate docker-compose.prod.yml against .env.production
	APP_VERSION=$(VERSION) $(COMPOSE_PROD) config --quiet

prod-up: ## Build and start db, backend and the Cloudflare Tunnel on the production host
	APP_VERSION=$(VERSION) $(COMPOSE_PROD) up -d --build

prod-down: ## Stop the production stack, keeping its volumes
	APP_VERSION=$(VERSION) $(COMPOSE_PROD) down

prod-logs: ## Follow the production logs
	APP_VERSION=$(VERSION) $(COMPOSE_PROD) logs -f --tail=200

prod-admin: ## Create an admin in production: make prod-admin EMAIL=you@example.com
	@test -n "$(EMAIL)" || (echo "Set EMAIL, for example: make prod-admin EMAIL=you@example.com" && exit 1)
	APP_VERSION=$(VERSION) $(COMPOSE_PROD) exec backend python -m backend.scripts.create_user --email $(EMAIL) --role admin
