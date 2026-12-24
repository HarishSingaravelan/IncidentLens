# Load test results

All on one laptop (Windows, Docker Desktop, 20 vCPU VM, RTX 4050). Everything shares the machine:
k6, API replicas, worker, Postgres, Redis, the demo shop and monitoring. Numbers show **relative**
scaling and where things break, not absolute production capacity. The LLM is the mock provider
(3 s latency) so the test measures our system, not Gemini's quota or the GPU.

```bash
make loadtest-mode N=4          # mock LLM, rate limit lifted, 4 api replicas
make loadtest-responders PEAK=2000
make loadtest-storm
make loadtest-off
```

## Responders: 2,000 virtual users (k6)

Each user: list incidents, open one, 15% search, 3% ask the LLM, think 3–8 s. Ramp 0 → 500 → 2,000, hold 2 min.

| Run | Failed requests | Throughput | p50 | p95 |
|---|---|---|---|---|
| 1 replica, before fixes | **36.2%** | 135 req/s | 535 ms | 27.4 s |
| 4 replicas, after fixes | **0.72%** | **256 req/s** | 772 ms | 15.9 s |

### What broke, and the fixes

1. **CPU-bound inference starved the API.** ONNX Runtime uses one thread per core by default; a single
   cross-encoder rerank in the worker took all 20 cores (1,476% CPU) and the API's simple queries queued
   behind it. Fix: `ONNX_THREADS=2` for the embedder and reranker. Bounded inference can't take the I/O path down.
2. **A readiness probe turned slowness into an outage.** Under load the DB-backed `/readyz` timed out,
   Traefik removed the only replica, and 14,089 requests got 503 "no available server". Fix: the load
   balancer checks liveness (`/healthz`); readiness stays for start-up ordering.
3. **The incident list loaded ~430 KB of JSON it never used** (each incident's analysis, evidence and
   snapshot, ~9 KB × 50). Fix: `defer(Incident.analysis)` on the list query.
4. **The per-IP rate limit (100 req/s) blocks a single-IP load generator.** Expected; lifted for tests via
   `API_RATE_LIMIT`. Real users arrive from many IPs.

Remaining bottleneck at 2,000 users: machine CPU (p95 15.9 s at peak). Next steps: uvicorn workers per
replica, PgBouncer once replicas × pool size approaches Postgres `max_connections`, and moving k6 off the host.

## Alert storm (500 alerts/min, 3 min)

| Metric | Result |
|---|---|
| Webhook deliveries | 1,439 (480/min), **0 errors** |
| Webhook latency | p50 53 ms · p95 59 ms · **p99 84 ms** |
| Unique alerts stored (re-sends deduplicated on fingerprint + startsAt) | 535 |
| Incidents created / analysis jobs | **1 / 1** (causal grouping + deterministic job id) |
| Queue after the storm | 0 (drained) |

Caveat: the generator emits connected outages continuously, so the incident's sliding 15-minute window
never closed. A maximum incident duration would split a day-long storm; not implemented yet.

## Real model: incident analysis on vLLM

The tests above use a mock LLM. This one is separate and much smaller, and uses a real model: Qwen3-0.6B on vLLM
0.35.0 (RTX 4050 Laptop, 6 GB). `loadtest/llm_vllm.py` sends the 17 replayed incidents (about 3,000 prompt tokens each)
through the production prompt and LLM gateway. It does not include the API, queue or database. Prefix caching was off,
so repeated prompts could not make it look faster. Values are the median of 3 rounds; no analysis failed.

| Analyses at once | Analyses per minute | p50 | p95 |
|---|---|---|---|
| 1 | 18.2 | 3.2 s | 5.1 s |
| 2 | 26.4 | 3.4 s | 6.7 s |
| 4 | **34.5** | 6.1 s | 9.7 s |
| 8 | 36.0 | 11.5 s | 19.4 s |

About 4 at once is the useful limit on this GPU. Going to 8 adds 4% throughput and nearly doubles the wait.
