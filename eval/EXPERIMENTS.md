# Experiments

Every number below comes from a file in `eval/results/` produced by `make eval CONFIG=...`.
Configs live in `eval/experiments/`. LLM responses are cached, so any run can be reproduced.

## Datasets

| Set | Size | What |
|---|---|---|
| `data/golden/retrieval.jsonl` | 150 queries | 6 types: symptom (35), question (40), paraphrase (25), identifier (20), hard negative (15), public (15). Relevance is per **document** (path/title), so labels survive chunking changes. |
| `data/golden/replay/*.json` | 17 incidents | Frozen snapshots of live analyses (alerts, Loki log counts, metrics, deploys) from **fresh** scenario runs (not the runs used for tuning), with ground-truth labels. 8 have a decoy deploy shipped just before the real fault. |

**Limitations.** The retrieval queries were written by the same author as the corpus, so they may be easier than real on-call queries. 17 replay cases means one case is about 5.9 points: differences of one or two cases are within noise. The faithfulness judge is **not calibrated yet** (it rated some wrong answers "supported"); treat top-1 accuracy as the primary metric until `eval/calibration` has human labels.

## Retrieval (150 queries, document-level)

| Config | Recall@5 | MRR | nDCG@10 | p50 latency | Decision |
|---|---|---|---|---|---|
| Vector only (bge-small, HNSW) | 86.8% | 0.877 | 0.857 | 73 ms | |
| BM25 only (Postgres FTS + BM25 rescoring) | 89.1% | 0.888 | 0.871 | **24 ms** | |
| **Hybrid, RRF** (interactive search) | 91.2% | 0.894 | 0.883 | 98 ms | ✅ default |
| Hybrid + cross-encoder rerank | **94.3%** | **0.915** | **0.909** | 1,050 ms | ✅ background analysis only |
| Vector + rerank | 91.7% | 0.904 | 0.891 | 2,357 ms | |
| Hybrid, HNSW `ef_search=10` | 91.2% | 0.894 | 0.883 | 108 ms | no effect at 349 chunks |

- Hybrid beats either retriever alone (+4.4 pts Recall@5 over vector-only); BM25 alone beats vector-only on this corpus because incident text is full of exact identifiers.
- Reranking adds +3.1 pts but costs about 10× latency: worth it inside a 10–60 s background analysis, not in an interactive search box.
- Weakest query type is **paraphrase** (Recall@5 76.7% hybrid): queries that share no keywords with the document.
- HNSW tuning doesn't matter at this corpus size; it would at 100k+ chunks.

## Root-cause analysis (17 replayed incidents)

| Analyser | top-1 | top-3 | decoy top-1 | context recall | citation validity | LLM latency p50 |
|---|---|---|---|---|---|---|
| v1 pipeline, llama3.2 3B (baseline) | 52.9% | 64.7% | 62.5% | 54.4% | 99.6% | 18 s |
| v1 pipeline, **llama3 8B** (E9) | 58.8% | **88.2%** | 62.5% | 54.4% | 100% | 47 s |
| **v2 LangGraph agent**, llama3.2 3B (E12) | **64.7%** | 82.4% | 50.0% | **61.5%** | 99.3% | 9 s* |

\* E12 latency counts only the final structured call; the agent's tool-calling turns run through LangChain and are not included, so real end-to-end latency is higher.

Per scenario (top-1): baseline fails S1 (pool leak), S6 (buggy deploy) and S7 (cache stampede); the 8B model fixes S1 (0% to 100%); the agent fixes S1 and S2/S3 partially. **S6 and S7 fail in every configuration.** Their context recall is 0–50%: the right postmortems are not being retrieved, so these are retrieval/query-construction problems, not model problems. That is the next thing to fix.

What the agent actually does: in 15 of 17 cases it makes exactly **one** extra `search_knowledge` call with a more specific query. Its gain comes from targeted second-round retrieval (context recall +7 pts), not from long tool loops.

**Production decision:** keep the v1 pipeline as default (predictable latency and cost); the agent is available behind `analyzer: agent`. A natural next step is routing: single-service alerts → pipeline, multi-service/low-confidence incidents → agent.
