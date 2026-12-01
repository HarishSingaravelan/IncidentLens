# IncidentLens developer commands.
# Windows: use the MSYS2 make (C:\msys64\usr\bin\make.exe) or run the commands by hand.

# `docker compose` (plugin) when it works; otherwise the standalone docker-compose binary.
# MSYS2 make on Windows drops the env vars Docker uses to locate its CLI plugins.
COMPOSE := $(shell docker compose version >/dev/null 2>&1 && echo "docker compose" || echo "docker-compose")
VICTIM  := $(COMPOSE) -f docker-compose.yml -f docker-compose.victim.yml
BACKEND := backend
# virtualenv layout differs on Windows (Scripts/) vs Linux/macOS (bin/)
ifneq ($(or $(filter Windows_NT,$(OS)),$(wildcard $(BACKEND)/.venv/Scripts)),)
BIN     := .venv/Scripts
else
BIN     := .venv/bin
endif

.PHONY: help up down restart logs ps scale migrate revision \
        venv test lint fmt typecheck fe-install fe-lint fe-build check clean         victim-up victim-down victim-logs chaos-list chaos chaos-status chaos-reset deploy kb-public seed eval capture-replays loadtest-mode loadtest-responders loadtest-storm loadtest-off demo-video deepeval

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

# ---------- demo shop (victim) + monitoring ----------
victim-up: .env ## start core stack + demo shop + prometheus/alertmanager/loki
	$(VICTIM) up -d --build

victim-down: ## stop everything (core + demo shop)
	$(VICTIM) down

victim-up-aws: .env ## like victim-up, but the LLM is Amazon Bedrock (needs `aws configure`)
	$(VICTIM) -f docker-compose.aws.yml up -d --build

bedrock-check: ## one tiny Bedrock call with your AWS CLI profile (costs a fraction of a cent)
	aws bedrock-runtime converse --model-id $(or $(MODEL),us.amazon.nova-lite-v1:0) 	  --messages '[{"role":"user","content":[{"text":"Reply with: ok"}]}]' 	  --inference-config '{"maxTokens":10}' --query "{text:output.message.content[0].text,usage:usage}"

victim-logs: ## follow demo shop logs (make victim-logs S=payments)
	$(VICTIM) logs -f $(or $(S),gateway orders payments inventory)

chaos-list: ## list failure scenarios
	python victim/chaos.py list

chaos: ## run a failure scenario (make chaos S=S1)
	python victim/chaos.py run $(S)

chaos-status: ## show active faults and deploy flags
	python victim/chaos.py status

chaos-reset: ## clear all faults and roll back flagged deploys
	python victim/chaos.py reset

deploy: ## fake deploy (make deploy SVC=orders V=bad-config)
	python victim/deploy.py $(SVC) --variant $(or $(V),benign)

# ---------- knowledge base ----------
kb-public: ## download public postmortems into data/postmortems/public
	python scripts/import_public_postmortems.py

seed: ## ingest the knowledge base (downloads public postmortems first if missing)
	@ls data/postmortems/public/PUB-*.md >/dev/null 2>&1 || python scripts/import_public_postmortems.py
	$(COMPOSE) exec -T worker python -m app.ingest.cli

# ---------- evaluation ----------
# runs on the host against the local stack (Postgres :5433, Redis, Ollama on localhost)
EVAL_ENV := POSTGRES_HOST=localhost POSTGRES_PORT=5433 REDIS_URL=redis://localhost:6379/0             OLLAMA_BASE_URL=http://localhost:11434 MODEL_CACHE_DIR=../.models DATA_DIR=../data

eval: ## run an experiment (make eval CONFIG=eval/experiments/baseline.yaml [SUITE=retrieval|replay])
	cd $(BACKEND) && $(EVAL_ENV) $(BIN)/python -m app.evaluation.run --config ../$(or $(CONFIG),eval/experiments/baseline.yaml) $(if $(SUITE),--suite $(SUITE))

deepeval: ## score a replay run with DeepEval (make deepeval RUN=eval/results/<run>.json), needs pip install -e ".[eval]"
	cd $(BACKEND) && $(EVAL_ENV) $(BIN)/python -m app.evaluation.deepeval_suite ../$(RUN)

# Docker on Windows needs C:/... paths, not MSYS /c/... paths
K6_DIR := $(shell cygpath -m "$(CURDIR)/loadtest/k6" 2>/dev/null || echo "$(CURDIR)/loadtest/k6")
LOADTEST_ENV :=LLM_PROVIDER=mock LLM_FALLBACK_PROVIDER=none MOCK_LLM_LATENCY_MS=3000 API_RATE_LIMIT=100000 API_RATE_BURST=100000

loadtest-mode: ## switch api/worker to mock LLM + no rate limit (make loadtest-mode N=4)
	$(LOADTEST_ENV) $(COMPOSE) up -d --build --scale api=$(or $(N),1) api worker

loadtest-responders: ## k6: up to PEAK virtual responders (default 2000)
	MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" docker run --rm --network incidentlens_default -v "$(K6_DIR):/scripts" -e PEAK=$(or $(PEAK),2000) grafana/k6:0.57.0 run /scripts/responders.js

loadtest-storm: ## alert storm: 500 alerts/min for 3 min
	python loadtest/alert_storm.py --rate 500 --minutes 3

loadtest-off: ## back to normal LLM providers and rate limit
	$(COMPOSE) up -d --scale api=1 api worker

capture-replays: ## record replay eval cases from live scenario runs (~2 h)
	python scripts/capture_replays.py

demo-video: ## record a narrated walkthrough MP4 (make demo-video ID=<incident id> [VARIANT=short]), needs playwright edge-tts imageio-ffmpeg
	python scripts/record_demo.py $(ID) --variant $(or $(VARIANT),full)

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
