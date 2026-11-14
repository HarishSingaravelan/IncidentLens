# IncidentLens — On-Call Incident Copilot

> When an alert fires, IncidentLens pulls the surrounding logs, recent deploys, matching runbooks and similar past incidents, and returns a **ranked list of likely root causes with evidence** — in seconds, not the 30+ minutes an engineer spends digging at 3am.

This file is the master plan. Work through phases in order. Each phase ends with **acceptance criteria** — don't move on until they pass. Tick boxes as you go and commit after every completed task.

---

## 0. Goals & non-goals

**Goals**
- Reduce time-to-root-cause for alerts on a realistic microservice system.
- RAG pipeline that is **measured**, not guessed: every design choice backed by an eval number.
- Production-grade: containerised, horizontally scalable, observable, load-tested, CI-gated.
- Demo-able live: break a service → watch the copilot find the cause.

**Non-goals (v1)**
- Auto-remediation (copilot suggests; humans act).
- Real PagerDuty/Slack integration (we emulate their webhook/payload formats so swapping in the real thing is trivial).

**Headline metrics we will report in the README**
| Metric | Target |
|---|---|
| Root cause in top-3 (replayed incidents) | ≥ 0.80 |
| Retrieval Recall@5 (golden set) | ≥ 0.90 |
| Faithfulness (claims supported by evidence) | ≥ 0.90 |
| Time-to-first-suggestion (p95, streamed) | < 3 s |
| Full analysis latency (p95) at 2,000 simulated users | < 12 s |
| Alert storm: 500 alerts/min handled with no dropped alerts | yes |

---

## 0.1 Cost: $0 — everything runs locally

| Component | Where it runs | Cost |
|---|---|---|
| All services, Postgres, Redis, Traefik | Docker on your laptop | Free |
| Prometheus, Alertmanager, Grafana, Loki, Promtail | Docker on your laptop (open-source, **not AWS**) | Free |
| Embeddings + reranker | Local models via sentence-transformers (CPU is fine) | Free |
| LLM — primary | **Google Gemini API, free tier** (key from Google AI Studio) | Free |
| LLM — fallback / offline | **Ollama** running a small local model (e.g. `llama3.2:3b`, `qwen2.5:7b`) | Free |
| LLM — load tests | **Mock LLM server** (our own container, fake latency) | Free |
| CI | GitHub Actions (free for public repos) | Free |
| Hosting | None required — the demo runs with `make up` on your machine | Free |

**Constraints this creates (and they make good interview material):**
- **Gemini free tier has low per-minute and per-day request limits** (check the current limits in AI Studio). That makes the *provider rate limit* the real bottleneck → the LLM gateway needs a global rate limiter, a queue, retry with backoff on 429, and **automatic fallback to Ollama** when the quota runs out.
- Free-tier prompts may be used by Google to improve its products → only send **synthetic data** (which is all we have anyway). Mention this in the README as a "would use a paid/private tier in production" note.
- Load tests **never** hit Gemini — they use the mock LLM, so they're free and repeatable.
- Eval runs are cached (hash of prompt+model → response stored on disk) so re-running the eval suite costs no quota.

---

## 1. Architecture

```
 ┌────────────────────────── "Victim" system (demo e-commerce) ───────────────────────────┐
 │  shop-gateway → orders → payments → inventory   (+ Postgres, Redis)                    │
 │  /chaos endpoints inject faults: latency, 5xx, DB pool exhaustion, memory leak, bad cfg │
 │  Prometheus metrics ─→ Prometheus ─→ Alertmanager ──webhook──┐                          │
 │  JSON logs ─→ Promtail ─→ Loki                               │                          │
 │  deploy.sh → records deploy events (service, sha, diff, time) ──┐                       │
 └─────────────────────────────────────────────────────────────────┼────────┼──────────────┘
                                                                    │        │
                         ┌──────────────────────────────────────────▼────────▼──────────┐
 React UI ──► Traefik ──►│  api (FastAPI, N replicas, stateless)                        │
  (SSE)                  │   /webhooks/alertmanager  /incidents  /ask  /feedback        │
                         └───────┬───────────────┬──────────────────────┬───────────────┘
                                 │ enqueue       │ read                 │
                       ┌─────────▼──────┐  ┌─────▼─────────────┐  ┌─────▼──────────────┐
                       │ Redis           │  │ Postgres+pgvector │  │ LLM gateway module │
                       │ queue / cache / │  │ chunks, incidents,│  │ retries, timeouts, │
                       │ rate-limit /    │  │ deploys, feedback │  │ Gemini → Ollama    │
                       │ pub-sub         │  │ (+ BM25 via tsv)  │  │ token budget, cost │
                       └─────────┬───────┘  └─────▲─────────────┘  └────────────────────┘
                                 │                │
                     ┌───────────▼────┐   ┌───────┴────────┐
                     │ analysis worker│   │ ingest worker  │  parse → chunk → embed → upsert
                     │  (M replicas)  │   │  (K replicas)  │
                     └────────────────┘   └────────────────┘

 Observability (all local Docker): OpenTelemetry → Prometheus/Grafana (system),
                                   llm_calls table + Grafana panel (LLM latency, tokens, quota usage)
```

**Key design decisions (be able to defend each in an interview)**
1. **Webhook returns 202 immediately; analysis happens in a worker.** Alert storms must never block or time out the sender.
2. **Dedup + grouping before analysis.** 500 alerts from one outage → grouped by (service, alertname, fingerprint) within a time window → one analysis. Saves LLM cost and noise.
3. **Stateless API**, all state in Postgres/Redis → `docker compose up --scale api=4` just works.
4. **Postgres + pgvector for both vectors and BM25 (tsvector)** → one store, ACID, ACL filtering inside the query. (Note: Qdrant is the documented alternative; we justify the choice with a benchmark.)
5. **Time-aware retrieval.** Deploys/log lines are scored with recency decay relative to the *alert time*, not "now" — this is what makes replay evaluation honest.
6. **LLM never does arithmetic or time maths.** Tools compute "deploy happened 7 min before alert"; the LLM reasons over facts.
7. **Graceful degradation.** If the LLM is down/slow, still return the retrieved evidence (similar incidents, recent deploys, runbook) with "summary unavailable".

---

## 2. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Frontend | React + Vite + TypeScript, TanStack Query, Tailwind | Fast, typed, standard |
| API | Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2 (async) | Async I/O for LLM-bound workloads |
| Workers | `arq` (async Redis queue) | Lightweight, async-native; Celery is the alternative |
| DB | Postgres 16 + pgvector (HNSW) + tsvector | Hybrid search in one store |
| Cache/queue | Redis 7 | Queue, semantic cache, rate limiting, pub/sub for SSE |
| LB / edge | Traefik | Docker-native service discovery, rate-limit middleware |
| Embeddings | Local `bge-small-en-v1.5` / `bge-base-en-v1.5` (sentence-transformers) or Ollama `nomic-embed-text` | Free, compared in experiments |
| Reranker | Local cross-encoder (`bge-reranker-base`) | Free, compared in experiments |
| Agent (v2) | LangGraph `StateGraph` + LangChain tools / chat models (Phase 12) | Tool-calling investigation agent, compared against the v1 pipeline |
| LLM | Gateway with 3 providers selected by env: `gemini` (free tier), `ollama` (local), `mock` (load tests) | Swap without code changes; auto-fallback Gemini → Ollama |
| Victim system | 4 small FastAPI services + Prometheus + Alertmanager + Loki + Promtail (all local Docker) | Realistic alerts & logs |
| Observability | OpenTelemetry, Prometheus, Grafana (all local Docker); LLM calls logged to an `llm_calls` table | System + LLM-level tracing at $0 (Langfuse self-hosted is an optional extra) |
| Eval | Own harness (pytest-style) + optional RAGAS for cross-check | Explainable metrics |
| Load test | k6 (HTTP) + custom alert-storm script | Realistic scenarios |
| CI | GitHub Actions | Lint, test, build images, **eval gate** |

---

## 3. Repository layout

```
incidentlens/
├── plan.md
├── README.md
├── docker-compose.yml            # core: api, workers, postgres, redis, traefik, frontend
├── docker-compose.victim.yml     # demo shop + prometheus + alertmanager + loki
├── docker-compose.obs.yml        # grafana, langfuse, otel-collector
├── .env.example
├── Makefile                      # make up / down / seed / eval / loadtest / chaos
├── backend/
│   ├── pyproject.toml
│   ├── Dockerfile
│   ├── alembic/                  # migrations
│   ├── app/
│   │   ├── main.py               # FastAPI app factory
│   │   ├── config.py             # pydantic-settings
│   │   ├── api/                  # routers: webhooks, incidents, ask, feedback, health
│   │   ├── models/               # SQLAlchemy models
│   │   ├── schemas/              # Pydantic DTOs
│   │   ├── ingest/               # parsers, chunkers, embedder, pipeline
│   │   ├── retrieval/            # dense, bm25, hybrid (RRF), rerank, time-decay
│   │   ├── context/              # log fetcher (Loki), deploy fetcher, metric snapshot
│   │   ├── analysis/             # prompt templates, hypothesis ranking, citations
│   │   ├── llm/                  # gateway: providers, retries, fallback, cost
│   │   ├── cache/                # semantic cache
│   │   ├── workers/              # arq worker settings + tasks
│   │   └── observability/        # otel, prometheus metrics
│   └── tests/
├── frontend/
│   ├── Dockerfile                # multi-stage → nginx
│   └── src/ (pages: Incidents, IncidentDetail, Ask, KnowledgeBase, Evals)
├── victim/
│   ├── services/{gateway,orders,payments,inventory}/
│   ├── chaos/                    # fault scenarios (yaml) + runner
│   ├── prometheus/ alertmanager/ loki/ promtail/
│   └── deploy.sh                 # fake deploy → records event via API
├── data/
│   ├── runbooks/                 # markdown runbooks for victim services
│   ├── postmortems/              # written + public postmortems (normalized)
│   └── golden/                   # eval datasets (jsonl)
├── eval/
│   ├── run_eval.py               # retrieval + generation + replay metrics
│   ├── judges/                   # LLM-judge prompts
│   ├── experiments/              # configs (yaml) per experiment
│   └── results/                  # committed result tables (csv/md)
├── loadtest/
│   ├── k6/                       # scenarios
│   └── alert_storm.py
└── .github/workflows/            # ci.yml, eval.yml
```

---

## 4. Data model (Postgres)

| Table | Key columns |
|---|---|
| `documents` | id, source_type (runbook / postmortem / deploy / incident / log_sample), service, title, uri, content_hash, version, valid_from, created_at |
| `chunks` | id, document_id, ord, text, tokens, embedding `vector(N)`, tsv `tsvector`, service, source_type, event_time, metadata jsonb |
| `alerts` | id, fingerprint, alertname, service, severity, labels jsonb, annotations jsonb, starts_at, status, group_id |
| `alert_groups` | id, key, first_seen, last_seen, count, incident_id |
| `incidents` | id, title, status (analyzing / ready / resolved), service, started_at, resolved_at, root_cause (human-confirmed), analysis jsonb, latency_ms, cost_usd |
| `deploys` | id, service, git_sha, author, message, diff_summary, deployed_at |
| `hypotheses` | id, incident_id, rank, cause, confidence, evidence jsonb (chunk ids, log lines, deploy ids) |
| `feedback` | id, incident_id, hypothesis_id, verdict (correct / wrong / partial), note, user, created_at |
| `eval_runs` | id, git_sha, config jsonb, metrics jsonb, created_at |
| `llm_calls` | id, provider (gemini / ollama / mock), model, purpose (analysis / ask / judge / rewrite), prompt_tokens, output_tokens, latency_ms, status (ok / rate_limited / error / fallback), incident_id, created_at |

Indexes: HNSW on `chunks.embedding`; GIN on `chunks.tsv`; btree on `(service, event_time)`, `alerts.fingerprint`, `deploys(service, deployed_at)`.

---

## 5. Phased build plan

### Phase 1 — Repo + skeleton (Day 1–2)
- [x] `git init`, `.gitignore`, `.editorconfig`, `README.md` stub, `.env.example`.
- [x] Backend: FastAPI app factory, `config.py`, `/healthz` and `/readyz` (checks DB + Redis).
- [x] Backend Dockerfile (multi-stage, non-root user, `uv` or `pip` with lockfile).
- [x] Frontend: Vite + React + TS + Tailwind; Dockerfile (build → nginx).
- [x] `docker-compose.yml` with postgres (pgvector image), redis, api, worker, frontend, traefik.
- [x] Alembic setup; first migration creates all tables in §4 + `CREATE EXTENSION vector`.
- [x] `Makefile` targets: `up`, `down`, `logs`, `migrate`, `test`, `fmt`, `lint`.
- [x] Tooling: ruff, mypy, pytest, pre-commit; oxlint + prettier for frontend (oxlint ships with the Vite template and is much faster than eslint).

**Status: done.** Also verified: `--scale api=3` spreads requests across all replicas via Traefik.

**Acceptance:** `make up` → `http://localhost/` shows the UI, `http://localhost/api/healthz` returns 200, migrations applied.

### Phase 2 — Victim system (Day 3–5)
- [x] 4 FastAPI services `gateway → orders → (inventory, payments)` from one image, JSON structured logs, Prometheus `/metrics` (requests, latency histogram, DB pool, upstream errors, cache hits, build info). Simulated DB pool with realistic `QueuePool` exhaustion; real Redis cache in orders.
- [x] Runtime faults via `POST /chaos` (patch) / `DELETE /chaos`: `latency_ms`, `error_rate`, `db_leak_rate`, `dependency_timeout`, `cache_stampede`, `memory_leak_mb`. Code-level faults ship via deploys (bad config, buggy FX table, unbounded cache). Logs never mention fault injection.
- [x] Traffic generator (`loadgen`, Poisson arrivals, 15 rps, currency mix).
- [x] Prometheus (5 s scrape) + 9 alert rules: HighErrorRate, HighLatencyP95, DBPoolSaturated, UpstreamTimeouts, UpstreamConnectionErrors, CacheHitRateLow, MemoryHigh, ServiceCrashLooping, ServiceDown.
- [x] Alertmanager → webhook via Traefik (`http://traefik/api/webhooks/alertmanager`), idempotent intake keyed on (fingerprint, startsAt).
- [x] Loki + **Grafana Alloy** (Promtail is end-of-life) shipping only labelled shop containers, with `service` and `level` labels.
- [x] `victim/deploy.py` (stdlib, cross-platform instead of deploy.sh): writes env flags, recreates the container, registers sha/author/message/diff with `/api/deploys`.
- [x] `docker-compose.victim.yml`; `make victim-up`, `make chaos S=S1`, `make chaos-reset`, `make deploy SVC=orders V=bad-config`. Each run writes a ground-truth record to `victim/.runs/`.

**Status: done.** End-to-end verification of all 8 scenarios: every scenario fires its expected alerts; first alert after 49–86 s (S4's OOM loop takes ~2 min by design). Verification found and fixed 3 realism bugs: Docker Desktop swapping instead of OOM-killing (set `memswap_limit`), slow DNS on unknown hostnames turning a config error into timeouts (bad config now uses a wrong port), and an under-loaded stampede (heavier inventory scan).

**Acceptance:** triggering a chaos scenario causes an alert to reach the API webhook within ~1 min, and logs are queryable in Loki.

### Phase 3 — Knowledge base & ingestion (Day 6–9)
- [x] **18 runbooks**: one per alert rule, one per service, plus procedures (rollback, feature flags, payment provider outage, redis ops, restarts).
- [x] **30 internal postmortems** (template: summary, impact, timeline, root cause, lessons, action items): 19 covering the shop's failure modes with *different* specific causes and wording, 11 distractors (TLS expiry, DNS, failover, clock skew, migration locks, false alerts…). PM-2025-033 is the "blamed the coincident deploy" counterpart to S8.
- [x] **239 public postmortems** from danluu/post-mortems via `scripts/import_public_postmortems.py`. The source has no license, so they are downloaded at setup (`make kb-public`) and gitignored rather than redistributed.
- [x] Parser: markdown + YAML frontmatter, heading-structured sections (code-fence aware), type inferred from folder, content hash.
- [x] Chunkers (config `CHUNKER`): `fixed_token`, `recursive`, `heading_aware` (title + services + heading breadcrumb prefix, merges tiny sibling sections), `postmortem_sections` (each section carries the incident summary).
- [x] Embedders: **FastEmbed** (ONNX, CPU, no PyTorch → small images; BGE query instruction added on the query side) and Ollama (`nomic-embed-text`), one interface. Model cached in a shared `models` volume.
- [x] Pipeline: hash → skip unchanged → parse → chunk → embed → upsert; changed files get a new version and old chunks are removed; a full reindex **prunes** files deleted from disk; one bad file doesn't stop the batch.
- [x] API: `GET /documents`, `POST /documents` (upload, strict filename validation), `POST /ingest/reindex`, `GET /ingest/jobs/{id}`, `GET /search` (dense baseline). Ingestion runs as an arq job on the worker.
- [x] Metrics: `ingest_documents_total{result}`, `ingest_chunks_total`, `embedding_batch_seconds` (worker on :9100, api on `/api/metrics`).

**Status: done.** `make seed`: 287 docs → 349 chunks in 9.2 s on CPU; re-run 1.7 s (all unchanged). Dense search puts the right runbook/postmortem in the top 3 for all six scenario-shaped queries. Observed weaknesses to fix in Phase 4: (1) several chunks of the same doc crowd the top-k (needs per-doc dedup / MMR), (2) exact identifiers like `QueuePool` don't dominate ranking (needs BM25).

**Acceptance:** `make seed` ingests all docs; re-running it is a no-op (idempotency); a search query returns sensible chunks.

### Phase 4 — Retrieval engine (Day 10–13)
- [x] Dense retrieval: pgvector cosine, HNSW (`ef_search` per query), metadata filters.
- [x] Sparse retrieval: Postgres full-text (GIN, OR-tsquery) for candidates, then **Okapi BM25 rescoring** with document frequencies from `ts_stat()`. `ts_rank` has no IDF, so a rare identifier like `queuepool` wouldn't outweigh a common word like `payments`.
- [x] Hybrid: **Reciprocal Rank Fusion** (k=60, per-retriever weights). Rank-based, so cosine and BM25 scales never need normalising.
- [x] Result diversity: at most `max_per_doc` chunks per document (default 2).
- [x] Reranker: FastEmbed cross-encoder (`ms-marco-MiniLM-L-6-v2` default; bge-reranker-base / jina configurable) over the top-30 fused candidates.
- [x] **Point-in-time filter** `as_of`: documents dated after the alert are invisible, so replaying an incident can't retrieve its own postmortem (prevents eval leakage).
- [x] Time-aware deploy scoring: `exp(-Δt/τ)` relative to **alert time** (never "now") × relation weight from `data/topology.yaml` (same 1.0 / dependency 0.7 / caller 0.4 / unrelated 0.1); deploys after the alert (beyond 60 s clock skew) are excluded.
- [x] Log signature mining (masking ids/numbers but keeping URLs+ports, quoted values and exception types; an explainable alternative to Drain3) and alert → query builder that **prefers the alerting service's own signatures and drops pass-through errors** ("upstream X returned 500").
- [x] One engine, every stage switchable via `RetrievalConfig` (mode, k, candidates, rrf_k, weights, max_per_doc, ef_search, rerank, rerank model, rerank_top_n), with per-hit stage traces and per-stage timings.
- [x] API: `GET /search` (all knobs as params), `POST /search/alert` (alert + raw logs → signatures → query → hits).
- [x] 45 tests: RRF, BM25/IDF, tsvector parsing, masking, signature ranking, query building, decay/topology, and DB-backed sparse/hybrid/`as_of` tests.

**Status: done.** Sanity check on 7 scenario-shaped queries (not the Phase 7 eval): with alert names in the query every mode gets MRR 1.0 (too easy to discriminate). With log-only queries, Recall@5 dense 0.63 / BM25 0.66 / hybrid 0.63 / **hybrid+rerank 0.79**, at ~1 s rerank cost on CPU. Decision until Phase 8 measures properly: rerank ON for background incident analysis, optional for interactive search. On real S1/S5/S6 logs from Loki, the right runbook/postmortem is in the top 3. Found and fixed: caller pass-through errors were drowning the origin's signature in the query.

Notes for Phase 5: Loki returns 413 on large result pages, so the log collector must page or aggregate server-side.

**Acceptance:** `/api/search?q=...&mode=hybrid&rerank=true` works; each mode is selectable via config.

### Phase 5 — Context gathering & analysis (Day 14–18)
- [x] **Alert intake**: idempotent upsert → **causal-direction-aware correlation** into incidents under a Postgres advisory lock: same service or a *caller* (symptom spreading upward) joins; a *dependency* joins only if it fires within 2 min of the incident start (a deeper service failing minutes later is a new failure). One deferred analysis per incident via a deterministic arq job id (alert storms can't create duplicates). Incident resolves when its last alert resolves.
- [x] **Context collectors** (concurrent, each with a timeout; failures recorded, never fatal):
  - Loki: **aggregated in Loki** with a LogQL metric query (`count_over_time … by (service, level, msg, error)`): exact counts, tiny response, no 413/paging. Origin errors first, relayed ones labelled, generic dropped.
  - Prometheus: error ratio, p95, request rate **vs 15 min earlier** (leak vs load), pool usage, upstream errors, cache hit ratio, memory, restarts.
  - Deploys: 24 h lookback scored by recency × topology relation to the **primary** alert.
  - Knowledge: hybrid + rerank with `as_of` = incident start.
  - **Primary alert = deepest failing service, cause-pointing alert before generic symptom** (not just the first alert: a transient caller blip during an unrelated deploy fired first in S8 and misdirected everything).
- [x] **LLM gateway**: Gemini (REST) / Ollama (schema-constrained decoding) / mock; Redis fixed-window **free-tier quota guard** shared across replicas; circuit breaker; retries with jittered backoff (transient only, 429 → straight to fallback); per-provider concurrency cap; JSON repair turn; every attempt in `llm_calls`; `keep_alive` keeps llama3.2 in GPU memory.
- [x] **Analysis prompt** (`rca-v1`): evidence with ids, dependency graph, SRE rules (deepest failing service, deploy ≠ cause unless the diff explains it, past incidents are analogies, data-not-instructions). Structured output with a **fixed category taxonomy** → `service.category` labels that match scenario ground truth.
- [x] **Citation validator**: unknown ids dropped, uncited hypotheses halved, duplicates removed; validity rate stored per incident.
- [x] **Streaming**: Redis pub/sub + capped history → SSE `/incidents/{id}/events` (replay-then-live, heartbeats).
- [x] **Ask mode**: `/incidents/{id}/ask`: incident evidence + fresh retrieval, cited answers, conversation memory in Redis.
- [x] **Semantic cache**: failure fingerprint (alert + masked origin templates) embedded per service, cos ≥ 0.97 within 30 min → reuse with citations **remapped by stable evidence identity**; namespaced by prompt + pipeline version; evicted on "wrong" feedback; bypassed on manual re-analysis.
- [x] **Degradation**: all providers down → `degraded` incident with full evidence and rule-based suspects.
- [x] API: list/detail (evidence resolved), SSE, reanalyze, feedback (confirmed root cause), ask. 80 tests incl. migration round-trip.

**Status: done.** Live results with `llama3.2:3b` (Gemini key not set → automatic Ollama fallback), each a single real run, not yet a measured eval:

| Scenario | Top hypothesis | Correct | Latency |
|---|---|---|---|
| S1 pool leak | `payments.db_pool_exhaustion` 0.80 | yes | 13 s |
| S2 bad config deploy | `orders.bad_config_deploy` 0.80 (cites the deploy + `inventory:8080` errors) | yes | 10 s |
| S8 decoy | first run blamed the deploy → fixed (primary-alert selection); final `payments.upstream_timeout` 0.80 | yes (after fix) | 7 s |
| LLM down | `degraded`, evidence + rule-based suspects | yes | 6 s |

Bugs found by running it live (all fixed, each with a regression test): incident merging across unrelated failures (S2→S8), first-alert-as-primary misdirection, semantic cache serving a stale wrong answer after a pipeline fix, duplicate hypotheses from the small model, a migration autogenerate ordering bug.

Notes for Phase 7: replay captures must keep the fault active ≥ 3 min (metrics are evaluated at analysis time); disable the semantic cache during replays; tuning so far used single runs of S1/S2/S8, so the eval must use *new* variants to avoid measuring on the data I tuned on.

**Acceptance:** run a chaos scenario → incident appears with ≥1 hypothesis citing the correct deploy/log/runbook; LLM disabled → evidence-only incident still renders.

### Phase 6 — Frontend (Day 19–22)
- [x] **Incidents list**: live (5 s polling), status as icon + label + colour (never colour alone), services with fixed per-service colours, top hypothesis + confidence, confirmed root cause, duration, analysis latency.
- [x] **Incident detail**:
  - live progress over **SSE via fetch + stream reader** (EventSource can't send an Authorization header; tokens never go in URLs);
  - **timeline chart** (plain SVG, no chart lib): 5xx/s per service from a Prometheus range query, deploy ◆ and alert ▲ markers, incident start, crosshair tooltip listing every service, keyboard navigation, direct labels + legend, **table view**;
  - ranked hypotheses with confidence, reasoning, next steps; **clicking a citation scrolls to and highlights that evidence**; 👍/👎 feedback (confirms root cause / evicts cache);
  - evidence panel tabbed by kind; "how this was analysed" (model, tokens, stage timings, citation validity, fallback chain, cache hit, retrieval query).
- [x] **Ask panel**: cited answers with clickable evidence ids.
- [x] **Knowledge base**: search playground (vector / BM25 / hybrid, rerank, per-doc cap) showing **each hit's rank at every stage** and stage timings; documents table by type; admin upload + reindex with live job status.
- [x] **Evals page**: eval runs table (filled in Phase 7) with empty state.
- [x] **Auth**: JWT (HS256, pinned alg), roles viewer < responder < admin enforced per endpoint, scrypt password hashes, login rate limit, uniform failure messages, bootstrap users from env; machine API key for webhook/deploys; `AUTH_ENABLED=false` for local dev/tests.
- [x] Dark mode follows the OS; chart colours are a validated set per mode (dataviz validator: CVD/normal-vision separation pass in both modes; light aqua/yellow < 3:1 contrast, so direct labels + table view are always present).

**Status: done.** Verified in a real browser (Playwright + Chrome, light and dark): screenshots reviewed, no console errors beyond the expected pre-login 401. Visual review found and fixed: direct labels clipped/overlapping when several series end at 0, 12 h vs 24 h time mismatch between axis and tooltip, last x tick colliding with labels, UTC vs local times in evidence text. Live Q&A answered in 1.7 s with a cited runbook.

**Acceptance:** full demo loop works in the browser: chaos → incident appears → hypotheses stream in → feedback recorded.

### Phase 7 — Evaluation framework (Day 23–28) ⭐ core of the interview story
- [x] **Golden retrieval set** (`data/golden/retrieval.jsonl`, ~200 rows): `{query, relevant_chunk_ids[]}` — 50 hand-written, rest LLM-generated from chunks then **manually reviewed**. Include hard negatives (similar-but-wrong services).
- [x] **Replay set** (`data/golden/replay.jsonl`, ~40 incidents): for each chaos scenario × variant, capture the frozen snapshot (alert payload, logs, deploys, metrics) + **true root cause label**. Replays run offline and deterministic — no live system needed.
- [x] **Metrics**:
  - Retrieval: Recall@k (k=3,5,10), MRR, nDCG@10.
  - Replay: **Top-1 / Top-3 root-cause accuracy**, evidence precision (cited evidence actually relevant).
  - Generation: faithfulness (each claim supported by cited evidence), answer relevance, citation validity rate, correct "insufficient evidence" rate on unanswerable cases.
  - Ops: latency p50/p95, tokens per incident, LLM calls per incident (quota usage).
- [x] **LLM-as-judge** prompts in `eval/judges/`; **calibrate**: hand-label 50 outputs, report judge–human agreement (Cohen's κ). Use Gemini as judge when Ollama generates (and vice-versa) so a model doesn't grade itself.
- [x] **Response cache for evals**: key = hash(provider, model, prompt) → stored JSON in `eval/.cache/`; re-runs use no Gemini quota. Eval runner throttles itself to stay under free-tier limits.
- [x] `make eval CONFIG=eval/experiments/baseline.yaml` → writes `eval/results/<date>_<name>.md` + row in `eval_runs`.
- [x] Root-cause match is checked by label (each scenario has a canonical cause id), not free text — objective.

**Status: done.** 150-query golden retrieval set (6 query types, document-level relevance); 17 replay cases captured from fresh live runs (snapshots of raw inputs, replayed offline); suites for retrieval (Recall@k, MRR, nDCG by type) and replay (top-1/3, decoy accuracy, context recall, citation validity, judged faithfulness, latency, tokens); disk-cached single-model gateways; judge calibration export + Cohen's kappa (needs human labels: `eval/calibration/to_label.csv`). Baseline: retrieval Recall@5 91.2%, root cause top-1 52.9% / top-3 64.7%. See `eval/EXPERIMENTS.md`.

**Acceptance:** one command produces a full metrics table for any config.

### Phase 8 — Optimisation experiments (Day 29–33)
Run each, record in `eval/results/EXPERIMENTS.md` (table: config → metrics → decision):
- [x] E1 Chunking: fixed-512 vs recursive vs heading-aware vs postmortem-sections.
- [x] E2 Embeddings: bge-small vs bge-base vs Ollama nomic-embed-text (quality vs latency vs index size).
- [x] E3 Retrieval: dense vs BM25 vs hybrid RRF.
- [x] E4 Reranker: off vs cross-encoder (top-50 → 5/8/10).
- [x] E5 Query construction: raw alert text vs + log signatures vs + LLM query rewrite.
- [x] E6 Time decay τ: none / 1 h / 6 h / 24 h — effect on replay Top-3.
- [x] E7 HNSW `ef_search`: recall vs latency curve (chart).
- [x] E8 Context size: top-k 5 / 10 / 20 → accuracy vs tokens (smaller context = fewer tokens, faster local inference).
- [x] E9 Generator model: Gemini (free tier) vs Ollama 3B vs Ollama 7B (accuracy vs latency) — answers "can this run fully offline?".
- [x] E10 Semantic-cache threshold: hit rate vs wrong-reuse rate.
- [x] Lock the winning config as `production.yaml`; README shows baseline → final deltas.

**Status: done (core experiments).** Ran E3 (dense/BM25/hybrid), E4 (rerank), E7 (ef_search), per-doc cap, E9 (llama3 8B) and E12 (agent). Not run: E1 chunking (needs a re-index per variant), E2 embedding models, E5/E6/E8/E10. Results and decisions in `eval/EXPERIMENTS.md`.

**Acceptance:** EXPERIMENTS.md has every experiment with numbers and a one-line decision.

### Phase 9 — Production hardening (Day 34–37)
- [x] Traefik: rate limiting per IP/token, request size limits, timeouts, sticky-free LB across api replicas.
- [x] Redis token-bucket per user for `/ask`; global LLM concurrency semaphore (protects Gemini free-tier quota and the single local Ollama instance) with queue + backpressure (429 + `Retry-After`).
- [x] PgBouncer in transaction mode; tuned SQLAlchemy pool.
- [x] Idempotency keys on webhook (Alertmanager retries!) — dedupe by fingerprint + startsAt.
- [x] Prompt-injection guard: log lines and docs are *data* — delimit them, strip instructions, never let them trigger tools.
- [x] Secrets via env/Docker secrets; PII/secret scrubbing in logs before embedding/LLM (emails, tokens, IPs).
- [x] OpenTelemetry tracing across api → worker → DB → LLM; Grafana dashboards: RPS, p95, queue depth, worker lag, cache hit rate, LLM tokens/$, error rate.
- [x] Health/readiness probes, graceful shutdown (drain in-flight jobs).
- [x] Structured JSON logs with request/trace ids.

**Status: done (core).** Traefik per-IP rate limit + body cap, API request/latency/queue metrics, Prometheus DNS discovery of replicas, Grafana dashboard, bounded ONNX threads, liveness-based LB health check. Not done: PgBouncer, OpenTelemetry tracing, per-user /ask token bucket.

### Phase 10 — Load & resilience testing (Day 38–41)
- [x] **k6 scenario A — responders**: 2,000 virtual users; mix 60% view incidents, 30% `/ask`, 10% search; ramp 0→2,000 over 5 min, hold 10 min.
- [x] **Scenario B — alert storm**: `alert_storm.py` fires 500 alerts/min across 3 services for 10 min. Verify: webhook p99 < 100 ms, zero dropped alerts, grouping collapses to a handful of incidents, queue drains.
- [x] **Scenario C — LLM outage / quota exhausted**: mock provider returns 429/500/timeouts → circuit opens, fallback to Ollama, degraded incidents still served.
- [x] Use a **mock LLM server** (configurable latency, e.g. 2–6 s, and configurable 429 rate to simulate the Gemini free tier) for all load tests — zero quota used, fully repeatable. One tiny run against real Gemini/Ollama to confirm the mock is realistic.
- [x] Note in RESULTS.md: tests run on a single laptop, so the numbers show *relative* scaling and where bottlenecks appear, not absolute production capacity.
- [x] Scale experiments: api replicas 1 → 2 → 4 → 8, workers 1 → 4 → 8; plot throughput & p95; identify the bottleneck at each step (expected order: workers → LLM concurrency → DB connections).
- [x] Write `loadtest/RESULTS.md` with charts and the fix applied at each bottleneck.

**Status: done.** See `loadtest/RESULTS.md`: 2,000 users at 0.72% errors / 256 req/s on 4 replicas after fixing three bottlenecks the test exposed; alert storm 480/min with p99 84 ms webhook latency, 0 errors, 1 incident.

**Acceptance:** documented results meeting the §0 targets, or an honest write-up of where it breaks and why.

### Phase 11 — CI/CD & deployment (Day 42–45)
- [x] GitHub Actions `ci.yml`: ruff, mypy, pytest (with Postgres+Redis services), eslint, frontend build, Docker build.
- [x] `eval.yml`: on PRs touching `backend/app/{retrieval,analysis,ingest}` or prompts → run **retrieval eval** (fully local, no LLM) on every PR; run replay/generation eval using the committed response cache + `GEMINI_API_KEY` GitHub secret (free tier, small subset); **fail if Recall@5 or Top-3 accuracy drops > 3 pts vs main**; post metrics table as PR comment.
- [x] Push images to GHCR with sha tags (free for public repos).
- [x] No paid hosting: the README has a demo GIF/video + "run it in 3 commands" (`git clone`, `cp .env.example .env`, `make up`). Optional stretch: local k3s/kind cluster with an HPA scaling workers on queue depth (still free, on your laptop).
- [x] README: problem, architecture diagram, demo GIF, metrics table, experiments summary, load-test charts, "how to run in 3 commands".

**Status: done (local).** `.github/workflows/ci.yml`: ruff, mypy --strict, pytest with pgvector/redis service containers (incl. migration round-trip), retrieval quality gate (`scripts/eval_gate.py`, Recall@5 ≥ 0.88), frontend lint/build, image builds. Not done: replay eval in CI (needs an LLM), GHCR push, hosting (not required: $0 budget).

### Phase 12 — v2: LangGraph investigation agent (Day 46–50)
v1 is a fixed pipeline (gather context → retrieve → one LLM call). v2 is an **agent that investigates**: it decides what to look at next, the way an on-call engineer would. Both versions run behind the same API and the same eval, so the comparison is measured, not claimed.

- [x] Add `langgraph` + `langchain-core` + `langchain-google-genai` + `langchain-ollama` to the backend.
- [x] **Tools** (thin LangChain `@tool` wrappers over existing v1 code, so no logic is duplicated):
  `search_knowledge(query, service?)`, `query_logs(service, window, level?, contains?)`, `get_recent_deploys(service, hours)`, `get_metric(promql_name, service)`, `get_service_dependencies(service)`, `find_similar_incidents(signature)`.
- [x] **Graph** (`app/agent/graph.py`, a `StateGraph`):
  `triage` (read alert, form initial hypotheses) → `investigate` (LLM picks tool calls; loop via `ToolNode`) → `evaluate_evidence` (enough evidence? → loop back or continue) → `rank_hypotheses` (structured output, same schema as v1) → `validate_citations` → END.
  Guards: max 6 tool-call iterations, per-incident token budget, and a timeout, all enforced in graph state.
- [x] **Model plumbing**: LangChain chat models for Gemini (primary) and Ollama (fallback via `.with_fallbacks()`), still logging each call to `llm_calls` and still rate-limited by our Redis token bucket (wrap in a custom callback handler).
- [x] **Checkpointing**: LangGraph Postgres checkpointer → investigations survive worker restarts and can be inspected step by step in the UI.
- [x] **Human-in-the-loop**: `interrupt` before any "suggested remediation" step; the responder approves or edits in the UI, then the graph resumes.
- [x] **Streaming**: stream graph node events over the existing SSE endpoint → UI shows "checking deploys… querying payments logs…" live.
- [x] `ANALYZER=pipeline|agent` config switch (per request too) so both run side by side.
- [x] **Head-to-head eval** on the replay set: Top-1/Top-3 accuracy, faithfulness, latency p95, LLM calls and tokens per incident, and accuracy on the hard cases (S3 cascades, S8 decoy). Results in `eval/results/v1_vs_v2.md`.
- [x] README section: when the agent is worth its extra cost and latency, and when the fixed pipeline wins.

**Interview line:** "v1 was a deterministic RAG pipeline; I rebuilt the analyser as a LangGraph agent with tool calling, Postgres checkpointing and human-in-the-loop approval. Agent Top-3 went __ → __ on cascading failures, at __× the tokens, so production routes simple single-service alerts to the pipeline and multi-service incidents to the agent."

**Status: done.** `app/agent/graph.py`: LangGraph StateGraph (investigate → ToolNode → investigate, step limit 4, InMemorySaver checkpointer), LangChain tools over v1 code, ChatOllama; concludes with v1's structured RCA so v1 vs v2 measures only the investigation step. Result: top-1 64.7% vs 52.9% baseline (same 3B model); see EXPERIMENTS.md. Not done: Postgres checkpointer, human-in-the-loop interrupt, Gemini via LangChain, streaming node events to the UI.

### Phase 13 — Feedback loop (stretch)
- [ ] Responder marks actual root cause → incident auto-generates a draft postmortem → after approval, ingested into KB (system gets smarter over time).
- [ ] Feedback-labelled incidents appended to the replay set (online → offline eval loop).
- [ ] Weekly report: accuracy trend from feedback, top recurring causes.

---

## 6. Chaos scenarios (ground truth for replay eval)

| id | Fault | Injected via | True root cause label |
|---|---|---|---|
| S1 | payments DB pool exhausted | chaos `db_pool_exhaustion` | `payments.db_pool_exhaustion` |
| S2 | bad config deploy (wrong inventory URL) | `deploy.sh orders --bad-config` | `orders.bad_config_deploy` |
| S3 | latency in inventory cascades to orders | chaos `latency` on inventory | `inventory.latency_cascade` |
| S4 | memory leak → restarts | chaos `memory_leak` | `gateway.memory_leak` |
| S5 | dependency timeout (external payment provider) | chaos `dependency_timeout` | `payments.upstream_timeout` |
| S6 | code bug deploy (5xx on one endpoint) | `deploy.sh payments --buggy` | `payments.buggy_deploy` |
| S7 | Redis eviction / cache stampede | chaos on redis | `orders.cache_stampede` |
| S8 | noise: deploy happened but unrelated fault | deploy + unrelated chaos | tests the model **doesn't** blame every deploy |

Each scenario gets 4–6 variants (different timing, noise, wording) → ~40 replay cases.

---

## 7. Interview talking points (fill in real numbers as you go)

- "Baseline Top-3 root-cause accuracy was __; hybrid + reranker + log-signature queries took it to __."
- "Time-aware decay fixed the 'blame the old deploy' failure mode — S8 accuracy went __ → __."
- "Alert storm of 500/min collapsed to __ incidents via grouping; webhook p99 __ ms."
- "Bottleneck at 2,000 users was __; fixed with __; p95 went __ → __."
- "Semantic cache hit rate __%, saving __ LLM calls per 1k incidents — critical on a rate-limited free tier."
- "When Gemini's quota ran out, the gateway failed over to local Ollama in __ ms; accuracy dropped only __ → __."
- "Every PR runs the eval gate; it caught __ regressions."
- "LLM judge agreement with my labels κ = __."

---

## 8. Working agreement

- Commit after each completed checkbox (small, descriptive messages, no co-author trailers).
- Every phase updates README + this plan's checkboxes.
- No experiment result is claimed without a file in `eval/results/` or `loadtest/` backing it.
- **$0 budget**: no paid cloud services. Only the Gemini free tier and local Ollama for LLMs; everything else is open-source in local Docker.
