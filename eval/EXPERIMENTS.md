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
| v1 pipeline, **Amazon Nova Lite** on Bedrock (E13) | 64.7% | 64.7% | 75.0% | 54.4% | 100% | **2.8 s** |
| v1 pipeline, **Amazon Nova Pro** on Bedrock (E14) | **70.6%** | 76.5% | **87.5%** | 54.4% | 100% | 4.2 s |
| v1 pipeline, **Qwen3-0.6B on vLLM** (E15) | 41.2% | 47.1% | 50.0% | 54.4% | 100% | 4.2 s |

\* E12 latency counts only the final structured call; the agent's tool-calling turns run through LangChain and are not included, so real end-to-end latency is higher.

Per scenario (top-1): baseline fails S1 (pool leak), S6 (buggy deploy) and S7 (cache stampede); the 8B model fixes S1 (0% to 100%); the agent fixes S1 and S2/S3 partially. **S6 and S7 fail in every configuration.** Their context recall is 0–50%: the right postmortems are not being retrieved, so these are retrieval/query-construction problems, not model problems. That is the next thing to fix.

What the agent actually does: in 15 of 17 cases it makes exactly **one** extra `search_knowledge` call with a more specific query. Its gain comes from targeted second-round retrieval (context recall +7 pts), not from long tool loops.

**Managed models on Bedrock (E13, E14, Dec 2026).** Same pipeline, prompt and evidence; only the generator changes (`LLM_PROVIDER=bedrock`).

- **Nova Pro is the best analyser measured so far:** top-1 70.6% (+17.7 points over the 3B baseline, +5.9 over the agent) and 87.5% on the deploy decoy, at 4.2 s p50 instead of 18 s on the laptop GPU.
- **Nova Lite matches the agent's top-1 (64.7%) with a single call**, at 2.8 s. Its top-3 equals its top-1 because it usually returns one confident hypothesis instead of three, which makes it a worse shortlist than llama3 8B (88.2% top-3).
- **Cost per analysis** (≈3,090 input tokens; 300 output for Lite, 450 for Pro), at launch list prices: Nova Lite ≈ $0.0003, Nova Pro ≈ $0.004. Both full 17-incident runs together cost under $0.10.
- Context recall is unchanged (54.4%): S6 and S7 still fail on retrieval, which no generator can fix.

**Self-hosted on vLLM (E15, Dec 2026).** Qwen3-0.6B on the laptop GPU (vLLM 0.35.0, `LLM_PROVIDER=vllm`), same pipeline, prompt and evidence.

- **Lowest accuracy measured so far:** top-1 41.2% (7 of 17), against 52.9% for llama3.2 3B and 70.6% for Nova Pro. It is a very small model, chosen to test the serving path, not to replace the others.
- Every answer was valid JSON with valid citations, because vLLM constrains the output to the schema. Constrained output fixes the format, not the reasoning.
- One incident is 5.9 points on this set, so small differences between models mean little.
- No judge was run, so faithfulness is not measured.

**Production decision:** keep the v1 pipeline as default (predictable latency and cost); the agent is available behind `analyzer: agent`. A natural next step is routing: single-service alerts → pipeline, multi-service/low-confidence incidents → agent.

## Judging the judge: DeepEval vs the custom faithfulness judge

`make deepeval RUN=eval/results/<run>.json` re-scores a finished replay run with [DeepEval](https://github.com/confident-ai/deepeval) (`FaithfulnessMetric`, `ContextualRelevancyMetric`) using the same local judge model (`ollama/llama3:latest`). Nothing is regenerated: each case's top-1 hypothesis and the full text of the evidence it cites are stored in the results file. Code: `backend/app/evaluation/deepeval_suite.py`.

| Run (top-1 hypothesis, 17 cases) | custom judge faithfulness | DeepEval Faithfulness | DeepEval Contextual Relevancy | pass/fail agreement | Cohen's κ |
|---|---|---|---|---|---|
| baseline, v1 pipeline | 97.1% | 27.0% | 62.3% | 17.6% | 0.00 |
| E12, LangGraph agent | 97.1% | 41.7% | **71.6%** | 41.2% | 0.00 |

DeepEval faithfulness when top-1 was right / wrong: baseline 29.6% / 24.1%, agent 35.9% / 52.2%.

What this shows:

- **The custom judge is too lenient.** It marks almost everything "supported", including hedged answers like "memory leak *or* pool exhaustion, possibly due to a recent deploy" that DeepEval correctly penalises claim by claim.
- **DeepEval with an 8B judge is too noisy to trust either.** Some of its reasons are illogical: in S2 it scores a correct, well-cited answer 0.00 because the context "does not explicitly rule out" the claims.
- **The two judges don't agree (κ = 0), and neither separates right answers from wrong ones.** Faithfulness ("is it backed by the cited evidence?") is not correctness ("is it the real root cause?"). That is why top-1/top-3 accuracy against ground-truth labels stays the primary metric, and judge scores are secondary.
- **Contextual relevancy moves the right way:** 62% → 72% with the agent, matching its context-recall gain (+7 pts). Its second targeted `search_knowledge` call fetches more relevant evidence.

Next steps: label `eval/calibration/to_label.csv` by hand and compute both judges' agreement with humans; try a stronger judge (Gemini free tier) through DeepEval's model interface; only then report faithfulness as a headline number.
