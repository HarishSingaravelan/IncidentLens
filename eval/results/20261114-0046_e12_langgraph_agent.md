# Eval: e12_langgraph_agent

Phase 12: LangGraph tool-calling investigation agent (llama3.2:3b) + v1 structured conclusion; compare with baseline pipeline

- commit: `a140416-dirty` · prompt `rca-v1` · judge `faithfulness-v1` · 2026-11-14T00:46:34+00:00
- generator: `ollama/llama3.2:3b` · judge: `ollama/llama3:latest`
- LLM cache: {'generator': '0 hit / 17 miss', 'judge': '0 hit / 17 miss'}

## Replay (17 incidents)

| metric | value |
|---|---|
| root cause top-1 | 64.7% |
| root cause top-3 | 82.4% |
| top-1 on decoy-deploy cases | 50.0% |
| context recall (key docs retrieved) | 61.5% |
| citation validity | 99.3% |
| faithfulness (LLM judge) | 97.1% |
| degraded analyses | 0 |
| LLM latency p50 / p95 | 8784 / 12197 ms |
| prompt tokens (mean) | 3287 |

| scenario | n | top-1 | top-3 |
|---|---|---|---|
| S1 | 3 | 100.0% | 100.0% |
| S2 | 3 | 100.0% | 100.0% |
| S3 | 3 | 66.7% | 100.0% |
| S4 | 2 | 50.0% | 100.0% |
| S5 | 3 | 66.7% | 100.0% |
| S6 | 2 | 0.0% | 0.0% |
| S7 | 1 | 0.0% | 0.0% |

| case | truth | predicted (ranked) | ok | context recall | judge |
|---|---|---|---|---|---|
| S1_leak_02 | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion`, `orders.buggy_deploy`, `payments.upstream_timeout` | ✓ | 75.0% | supported |
| S1_leak_04 | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion`, `orders.latency_cascade`, `payments.upstream_timeout` | ✓ | 75.0% | supported |
| S1_leak_06_decoy | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion`, `payments.buggy_deploy`, `payments.memory_leak` | ✓ | 75.0% | supported |
| S2_badcfg | `orders.bad_config_deploy` | `orders.bad_config_deploy`, `payments.buggy_deploy` | ✓ | 60.0% | supported |
| S2_badcfg_after_gw | `orders.bad_config_deploy` | `orders.bad_config_deploy`, `orders.bad_config_deploy`, `orders.bad_config_deploy` | ✓ | 40.0% | partially_supported |
| S2_badcfg_after_pay | `orders.bad_config_deploy` | `orders.bad_config_deploy`, `orders.bad_config_deploy`, `orders.bad_config_deploy` | ✓ | 60.0% | supported |
| S3_lat_1500 | `inventory.latency_cascade` | `inventory.latency_cascade`, `orders.bad_config_deploy`, `payments.upstream_timeout` | ✓ | 40.0% | supported |
| S3_lat_2500 | `inventory.latency_cascade` | `inventory.latency_cascade`, `inventory.latency_cascade`, `orders.memory_leak` | ✓ | 80.0% | supported |
| S3_lat_4000_decoy | `inventory.latency_cascade` | `orders.latency_cascade`, `inventory.latency_cascade`, `gateway.bad_config_deploy` | top-3 | 40.0% | supported |
| S4_leak | `gateway.memory_leak` | `gateway.memory_leak`, `orders.upstream_timeout` | ✓ | 75.0% | supported |
| S4_leak_after_orders | `gateway.memory_leak` | `orders.memory_leak`, `gateway.memory_leak`, `orders.upstream_timeout` | top-3 | 75.0% | supported |
| S5_provider | `payments.upstream_timeout` | `payments.upstream_timeout`, `payments.latency_cascade`, `orders.bad_config_deploy` | ✓ | 100.0% | supported |
| S5_provider_decoy_orders | `payments.upstream_timeout` | `payments.upstream_timeout`, `orders.bad_config_deploy`, `orders.buggy_deploy` | ✓ | 100.0% | supported |
| S5_provider_decoy_payments | `payments.upstream_timeout` | `orders.bad_config_deploy`, `payments.upstream_timeout`, `gateway.latency_cascade` | top-3 | 100.0% | supported |
| S6_buggy | `payments.buggy_deploy` | `payments.upstream_timeout` | ✗ | 50.0% | supported |
| S6_buggy_after_gw | `payments.buggy_deploy` | `payments.memory_leak`, `payments.upstream_timeout`, `payments.bad_config_deploy` | ✗ | 0.0% | supported |
| S7_stampede | `orders.cache_stampede` | `payments.latency_cascade`, `orders.bad_config_deploy`, `payments.upstream_timeout` | ✗ | 0.0% | supported |
