# IncidentLens

**An on-call incident copilot.** When an alert fires, IncidentLens pulls the surrounding logs, recent deploys, matching runbooks and similar past incidents, then returns a ranked list of likely root causes, each backed by evidence.

> Status: **Phase 1 (foundation) complete.** See [plan.md](plan.md) for the full roadmap.

## Why

During an incident, engineers spend most of their time *finding context*: has this happened before? What changed? Which runbook applies? IncidentLens automates that search and measures how well it does it. Every retrieval and prompt change is scored against replayed incidents with known root causes.

## Architecture (current)

```
browser ──► Traefik :80 ──┬── /api/*  ──► api (FastAPI, N replicas) ──► Postgres 16 + pgvector
                          │                         │                   Redis 7 (queue, cache)
                          └── /*      ──► frontend (React, nginx)       ▲
                                                    worker (arq) ───────┘
```

- **Stateless API replicas** behind Traefik, which only routes to replicas whose `/api/readyz` passes.
- **Postgres + pgvector** stores the vectors (HNSW index), the full-text index (GIN on `tsvector`) and the relational data, all in one transactional store.
- **Background workers** (arq on Redis) handle ingestion and incident analysis, so webhooks return immediately.

## Quick start

Requirements: Docker Desktop. Optional: [Ollama](https://ollama.com) and a free [Gemini API key](https://aistudio.google.com/apikey).

```bash
cp .env.example .env        # add GEMINI_API_KEY if you have one
docker compose up -d --build
```

| URL | What |
|---|---|
| http://localhost | Web UI |
| http://localhost/api/docs | API docs (OpenAPI) |
| http://localhost/api/readyz | Readiness (Postgres + Redis) |
| http://localhost:8080 | Traefik dashboard |

Scale the API horizontally: `docker compose up -d --scale api=4`.

## Development

```bash
make venv          # backend virtualenv + dev deps
make fe-install    # frontend deps
make check         # ruff, mypy --strict, pytest, oxlint, prettier, frontend build
make revision M="describe change"   # new Alembic migration
```

Frontend dev server with hot reload: `cd frontend && npm run dev` (http://localhost:5173, which proxies `/api` to the Docker stack).

## Cost

$0. Everything runs locally in Docker. The LLMs are the Gemini free tier and local Ollama, and load tests use a mock LLM. Gemini free-tier prompts may be used by Google to improve its products, so only synthetic data is sent.

## Tech stack

FastAPI · SQLAlchemy 2 (async) · Alembic · Postgres 16 + pgvector · Redis 7 · arq · Traefik v3 · React 19 · Vite · TypeScript · Tailwind v4 · TanStack Query · Docker Compose
