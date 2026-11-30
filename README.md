# IncidentLens

**An on-call incident copilot.** When an alert fires, IncidentLens pulls the surrounding logs, recent deploys, matching runbooks and similar past incidents, then returns a ranked list of likely root causes, each backed by evidence.

> Status: **Phases 1–12 complete.** Measured results below; details in [eval/EXPERIMENTS.md](eval/EXPERIMENTS.md) and [loadtest/RESULTS.md](loadtest/RESULTS.md). See [plan.md](plan.md) for the full roadmap.

**Demo:** [3-minute narrated walkthrough (MP4)](docs/demo/incidentlens-demo.mp4) of a live S1 incident (payments leaks DB connections → correct root cause ranked #1). Run it yourself with [docs/DEMO.md](docs/DEMO.md). Moving to AWS (ECS Fargate, RDS + pgvector, Bedrock, AgentCore): [docs/AWS_PLAN.md](docs/AWS_PLAN.md).

## Results at a glance

| What | Result |
|---|---|
| Retrieval, 150 golden queries | Recall@5 **91.2%** hybrid (vector 86.8%, BM25 89.1%), **94.3%** with cross-encoder rerank |
| Root cause, 17 replayed incidents | top-1 **52.9%** → **64.7%** with the LangGraph agent (same 3B model); top-3 **88.2%** with llama3 8B |
| Citation validity | 99–100% (hallucinated evidence ids are stripped) |
| LLM-judge check (DeepEval vs custom judge) | κ = 0 between judges: faithfulness judges with an 8B model aren't reliable yet, so ground-truth accuracy stays primary ([details](eval/EXPERIMENTS.md#judging-the-judge-deepeval-vs-the-custom-faithfulness-judge)) |
| 2,000 concurrent users | **0.72%** errors, 256 req/s on 4 replicas (was 36% before 3 fixes the load test exposed) |
| Alert storm 480/min | webhook p99 **84 ms**, 0 errors, folded into **1** incident |
| Cost | **$0**: local Docker, Ollama on a laptop GPU, Gemini free tier optional |

Honest caveats: the eval sets are small (17 incidents, so ±1 case ≈ 6 points), the retrieval queries were written alongside the corpus, the faithfulness judge isn't calibrated against human labels yet, and load numbers come from one laptop.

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

Sign in with a demo user from `BOOTSTRAP_USERS` in `.env` (for example `oncall` / `change-me-oncall`, a responder). Set `AUTH_ENABLED=false` to skip login locally.

| URL | What |
|---|---|
| http://localhost | Web UI: incidents, timeline, hypotheses, Q&A, knowledge playground |
| http://localhost/api/docs | API docs (OpenAPI) |
| http://localhost/api/readyz | Readiness (Postgres + Redis) |
| http://localhost:8080 | Traefik dashboard |

Scale the API horizontally: `docker compose up -d --scale api=4`.

## The demo shop (the system being watched)

To have real incidents to diagnose, the repo includes a 4-service shop with full monitoring:

```
loadgen ──► gateway ──► orders ──┬──► inventory
  (15 rps)                 │     └──► payments ──► (external payment provider)
                           └──► shop-redis (catalogue cache)

Prometheus (9 alert rules) ──► Alertmanager ──webhook──► IncidentLens /api/webhooks/alertmanager
container logs ──► Alloy ──► Loki        deploys ──► IncidentLens /api/deploys
```

```bash
make victim-up            # core stack + shop + prometheus/alertmanager/loki
make chaos-list           # 8 failure scenarios with ground-truth root-cause labels
make chaos S=S1           # break something
make chaos-reset          # clear faults, roll back flagged deploys
make deploy SVC=orders    # a normal deploy (V=bad-config | buggy | leaky for bad ones)
```

| Scenario | Root cause | How it shows up |
|---|---|---|
| S1 | payments leaks DB connections | `QueuePool limit ... reached` errors, pool 100% |
| S2 | orders deploy with a wrong inventory URL | connection errors to inventory right after a deploy |
| S3 | inventory gets slow | latency cascades to orders and gateway, upstream timeouts |
| S4 | gateway deploy adds an unbounded cache | memory climbs, OOM kill, restart loop |
| S5 | payment provider stops responding | upstream timeouts, 504s |
| S6 | payments deploy drops EUR from the FX table | `KeyError: 'EUR'` on about 25% of checkouts |
| S7 | orders cache constantly evicted | cache hit rate collapses, inventory overloaded |
| S8 | decoy: harmless deploy + provider outage | tests that the copilot doesn't blame the deploy |

Faults look like real failures. Logs never mention fault injection, so the copilot has to diagnose from symptoms. Each run is recorded in `victim/.runs/` with its true label, for replay evaluation.

| URL | What |
|---|---|
| http://localhost:9090 | Prometheus (alerts tab) |
| http://localhost:9093 | Alertmanager |
| http://localhost:3100 | Loki API |
| http://localhost:8101-8104 | gateway / orders / payments / inventory |

## Knowledge base

| Source | Docs | Notes |
|---|---|---|
| `data/runbooks/` | 18 | one per alert, per service, plus procedures |
| `data/postmortems/internal/` | 30 | past shop incidents: 19 real failure modes, 11 distractors |
| `data/postmortems/public/` | 239 | real outages from [danluu/post-mortems](https://github.com/danluu/post-mortems), downloaded at setup (`make kb-public`) |

```bash
make seed                                  # ingest everything (idempotent: unchanged files are skipped)
curl "localhost/api/search?q=QueuePool+limit+reached&k=5"
curl -F file=@my-runbook.md "localhost/api/documents?kind=runbook"   # upload, ingested by the worker
```

The pipeline is parse → chunk → embed → upsert, keyed on a content hash. Changed files get a new version and deleted files are pruned. Chunking strategy and embedding model are config switches (`CHUNKER`, `EMBEDDING_MODEL`, `EMBEDDING_PROVIDER`), so Phase 8 can compare them. Embeddings come from **FastEmbed** (ONNX on CPU, no PyTorch in the image) or Ollama.

## How an incident is analysed

```
Alertmanager ─webhook─▶ intake: upsert + causal grouping (advisory lock) ─▶ deferred job (one per incident)
                                                                                │
             ┌──────────────── concurrent collectors, each with a timeout ──────┤
             │ Loki (aggregated in-Loki)  Prometheus  deploys (scored)  knowledge (hybrid+rerank, as_of)
             ▼
   evidence with ids (A1 L1 M1 D1 K1) ─▶ prompt rca-v1 ─▶ LLM gateway ─▶ JSON (fixed taxonomy)
                                                     Gemini ⇢ Ollama ⇢ degraded
             ─▶ citation validation ─▶ hypotheses + SSE progress ─▶ /api/incidents/{id}
```

```bash
make chaos S=S1                                   # break something
curl localhost/api/incidents                      # ~1 min later: one incident, ranked hypotheses
curl -N localhost/api/incidents/<id>/events       # live progress (SSE)
curl -X POST localhost/api/incidents/<id>/ask -H 'Content-Type: application/json' -d '{"question":"what should I check first?"}'
```

**What it gets right, and why:**
- **One outage, one incident:** alerts are grouped along the dependency graph in causal direction. Callers join as symptoms. A deeper service that starts failing minutes later is a new incident.
- **Start from the origin:** the deepest failing service with a cause-pointing alert anchors retrieval and deploy scoring, not whichever alert happened to fire first.
- **Deploys aren't guilty by recency:** the prompt requires a diff that explains the errors. The S8 decoy (a harmless deploy right before a provider outage) is answered correctly.
- **Never empty-handed:** if every LLM is down, the incident is still produced with full evidence and rule-based suspects.

## From diagnosis to a reviewed fix (human-in-the-loop)

Diagnosis is only half the job. A responder can turn a confirmed hypothesis into a proposed code fix, with **two human approval gates** and nothing deployed automatically:

```
👤 gate 1: "Approve & propose fix" on a hypothesis
      │
      ▼
 generate ─▶ validate ──pass──▶ review ⏸ ───────────── 👤 gate 2: approve / request changes / reject
    ▲           │ fail                │ approve ─▶ patch published (.patch, `git apply`, open a PR)
    └── repair ─┘ (≤3 attempts)       │ revise  ─▶ comment fed back ─▶ generate
                                      └ reject  ─▶ nothing changes
```

- **LangGraph workflow** (`backend/app/remediation/graph.py`) with `interrupt()` for the approval step and a **Postgres checkpointer** (`langgraph-checkpoint-postgres`): the run pauses with its full state saved, and a later worker job resumes it with the decision, even after a restart.
- **The model only sees and edits the failing service's own files** (`source:` in `data/topology.yaml`, mounted read-only). Edits are applied to in-memory copies, never the real files.
- **"Compile" step** (`backend/app/remediation/sandbox.py`): the patch must apply cleanly, compile with Python's compiler, stay small (≤80 changed lines), touch only allowed files and introduce no dangerous calls or imports (`subprocess`, `eval`...). Failures are fed back to the model for a repair turn.
- **Auditable:** who approved the diagnosis, who approved/rejected the patch and why, all stored with the remediation. Approving the diagnosis also confirms the root-cause label for the eval set.

## Retrieval

```
query ──┬─ dense: bge-small embeddings, pgvector HNSW ───────────────┐
        └─ sparse: Postgres full-text candidates, BM25 rescoring ────┴─ RRF fusion ─ ≤2 chunks/doc ─ cross-encoder rerank ─ top k
```

- **BM25 on Postgres:** `ts_rank` has no IDF, so candidates are rescored with Okapi BM25 using term statistics from `ts_stat()`. Rare identifiers (`QueuePool`, `inventory:8080`) decide the ranking.
- **Point-in-time (`as_of`):** when replaying an incident, documents written after it are invisible, so evaluation can't leak the answer.
- **Alert → query:** 1,000+ log lines are mined into a handful of signatures. The query uses the alerting service's own errors, not callers' "upstream X returned 500" pass-throughs.
- **Deploy suspects:** scored by recency *relative to the alert* × relation in the service graph (`data/topology.yaml`).

```bash
curl "localhost/api/search?q=QueuePool+limit+reached&mode=hybrid&rerank=true"
curl -X POST localhost/api/search/alert -H 'Content-Type: application/json'   -d '{"alertname":"DBPoolSaturated","labels":{"service":"payments"},"logs":[{"service":"payments","msg":"QueuePool limit of size 8 overflow 0 reached"}]}'
```

## Evaluation, experiments, load tests

```bash
make eval                                             # baseline: retrieval + replay suites
make eval CONFIG=eval/experiments/e12_langgraph_agent.yaml
make capture-replays                                  # record new replay incidents from live chaos runs
make loadtest-mode N=4 && make loadtest-responders && make loadtest-storm && make loadtest-off
```

- Every analysis stores a **snapshot of its raw inputs**, so any incident can be replayed offline with a different retrieval config, prompt, model or analyser (v1 pipeline vs v2 LangGraph agent).
- LLM calls in evals use exactly the configured model (no fallback) and are **cached on disk**, so re-runs are free and reproducible.
- Faithfulness is judged twice: a custom LLM judge and **DeepEval** (`make deepeval RUN=...`), and the two are compared against each other.
- CI runs lint, strict typing, tests (incl. a migration round-trip) and a **retrieval quality gate**.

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

FastAPI · SQLAlchemy 2 (async) · Alembic · Postgres 16 + pgvector · Redis 7 · arq · Traefik v3 · React 19 · Vite · TypeScript · Tailwind v4 · TanStack Query · Docker Compose · Prometheus · Alertmanager · Loki · Grafana Alloy · Grafana · LangGraph · LangChain · DeepEval · Ollama · Gemini · k6 · GitHub Actions
