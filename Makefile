# IncidentLens developer commands.
# Windows: use the MSYS2 make (C:\msys64\usr\bin\make.exe) or run the commands by hand.

COMPOSE := docker compose
BACKEND := backend
# virtualenv layout differs on Windows (Scripts/) vs Linux/macOS (bin/)
ifneq ($(or $(filter Windows_NT,$(OS)),$(wildcard $(BACKEND)/.venv/Scripts)),)
BIN     := .venv/Scripts
else
BIN     := .venv/bin
endif

.PHONY: help up down restart logs ps scale migrate revision \
        venv test lint fmt typecheck fe-install fe-lint fe-build check clean

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-12s %s\n", $$1, $$2}'

# ---------- stack ----------
up: .env ## build and start the whole stack (http://localhost)
	$(COMPOSE) up -d --build

down: ## stop the stack (keeps data volumes)
	$(COMPOSE) down

restart: down up ## restart the stack

logs: ## follow logs (make logs S=api)
	$(COMPOSE) logs -f $(S)

ps: ## show service status
	$(COMPOSE) ps

scale: ## scale api replicas (make scale N=4)
	$(COMPOSE) up -d --scale api=$(N) api

.env:
	cp .env.example .env

# ---------- database ----------
migrate: ## apply migrations
	$(COMPOSE) run --rm migrate

revision: ## autogenerate a migration against the local DB (make revision M="add x")
	cd $(BACKEND) && POSTGRES_HOST=localhost POSTGRES_PORT=5433 $(BIN)/alembic revision --autogenerate -m "$(M)"

# ---------- backend ----------
venv: ## create backend virtualenv with dev deps
	python -m venv $(BACKEND)/.venv
	$(BACKEND)/$(BIN)/python -m pip install -e "$(BACKEND)[dev]"

test: ## run backend tests
	cd $(BACKEND) && $(BIN)/python -m pytest -q

lint: ## ruff lint + format check
	cd $(BACKEND) && $(BIN)/ruff check . && $(BIN)/ruff format --check .

fmt: ## auto-format backend and frontend
	cd $(BACKEND) && $(BIN)/ruff check --fix . && $(BIN)/ruff format .
	cd frontend && npm run format

typecheck: ## mypy strict
	cd $(BACKEND) && $(BIN)/mypy app

# ---------- frontend ----------
fe-install: ## install frontend deps
	cd frontend && npm ci

fe-lint: ## oxlint + prettier check
	cd frontend && npm run lint && npm run format:check

fe-build: ## typecheck + production build
	cd frontend && npm run build

# ---------- everything CI runs ----------
check: lint typecheck test fe-lint fe-build ## run all checks

clean: ## stop stack and DELETE data volumes
	$(COMPOSE) down -v
