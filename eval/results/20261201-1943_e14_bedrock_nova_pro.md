# Eval: e14_bedrock_nova_pro

E14: Amazon Nova Pro on Bedrock generates (larger managed model); judged by local llama3 8B

- commit: `33a59c6-dirty` · prompt `rca-v1` · judge `faithfulness-v1` · 2026-12-01T19:43:10+00:00
- generator: `bedrock/us.amazon.nova-pro-v1:0` · judge: `ollama/llama3:latest`
- LLM cache: {'generator': '0 hit / 17 miss', 'judge': '0 hit / 17 miss'}

## Replay (17 incidents)

| metric | value |
|---|---|
| root cause top-1 | 70.6% |
| root cause top-3 | 76.5% |
| top-1 on decoy-deploy cases | 87.5% |
| context recall (key docs retrieved) | 54.4% |
| citation validity | 100.0% |
| faithfulness (LLM judge) | 100.0% |
| degraded analyses | 0 |
| LLM latency p50 / p95 | 4177 / 6356 ms |
| prompt tokens (mean) | 3092 |

| scenario | n | top-1 | top-3 |
|---|---|---|---|
| S1 | 3 | 100.0% | 100.0% |
| S2 | 3 | 100.0% | 100.0% |
| S3 | 3 | 0.0% | 0.0% |
| S4 | 2 | 100.0% | 100.0% |
| S5 | 3 | 100.0% | 100.0% |
| S6 | 2 | 50.0% | 100.0% |
| S7 | 1 | 0.0% | 0.0% |

| case | truth | predicted (ranked) | ok | context recall | judge |
|---|---|---|---|---|---|
| S1_leak_02 | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion` | ✓ | 75.0% | supported |
| S1_leak_04 | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion` | ✓ | 75.0% | supported |
| S1_leak_06_decoy | `payments.db_pool_exhaustion` | `payments.db_pool_exhaustion`, `orders.buggy_deploy` | ✓ | 75.0% | supported |
| S2_badcfg | `orders.bad_config_deploy` | `orders.bad_config_deploy`, `payments.db_pool_exhaustion` | ✓ | 40.0% | supported |
| S2_badcfg_after_gw | `orders.bad_config_deploy` | `orders.bad_config_deploy` | ✓ | 20.0% | supported |
| S2_badcfg_after_pay | `orders.bad_config_deploy` | `orders.bad_config_deploy`, `inventory.upstream_timeout` | ✓ | 20.0% | supported |
| S3_lat_1500 | `inventory.latency_cascade` | `orders.bad_config_deploy`, `orders.bad_config_deploy` | ✗ | 40.0% | supported |
| S3_lat_2500 | `inventory.latency_cascade` | `orders.bad_config_deploy`, `orders.bad_config_deploy` | ✗ | 40.0% | supported |
| S3_lat_4000_decoy | `inventory.latency_cascade` | `inventory.db_pool_exhaustion`, `orders.bad_config_deploy` | ✗ | 40.0% | supported |
| S4_leak | `gateway.memory_leak` | `gateway.memory_leak`, `inventory.upstream_timeout` | ✓ | 75.0% | supported |
| S4_leak_after_orders | `gateway.memory_leak` | `gateway.memory_leak`, `gateway.bad_config_deploy` | ✓ | 75.0% | supported |
| S5_provider | `payments.upstream_timeout` | `payments.upstream_timeout`, `orders.bad_config_deploy` | ✓ | 100.0% | supported |
| S5_provider_decoy_orders | `payments.upstream_timeout` | `payments.upstream_timeout`, `orders.buggy_deploy` | ✓ | 100.0% | supported |
| S5_provider_decoy_payments | `payments.upstream_timeout` | `payments.upstream_timeout` | ✓ | 100.0% | supported |
| S6_buggy | `payments.buggy_deploy` | `payments.upstream_timeout`, `payments.buggy_deploy` | top-3 | 50.0% | supported |
| S6_buggy_after_gw | `payments.buggy_deploy` | `payments.buggy_deploy`, `payments.upstream_timeout` | ✓ | 0.0% | supported |
| S7_stampede | `orders.cache_stampede` | `payments.buggy_deploy`, `payments.upstream_timeout` | ✗ | 0.0% | supported |
