# DeepEval: 20261114-0046_e12_langgraph_agent

Top-1 hypothesis of each replay case, judged by `ollama/llama3:latest` through DeepEval.

| metric | value |
|---|---|
| DeepEval Faithfulness (mean) | 41.7% |
| DeepEval Contextual Relevancy (mean) | 71.6% |
| custom judge faithfulness (mean) | 97.1% |
| DeepEval vs custom judge, pass/fail agreement | 41.2% (n=17) |
| Cohen's kappa (DeepEval vs custom) | 0.00 |
| DeepEval faithfulness when top-1 was right / wrong | 35.9% (n=11) / 52.2% (n=6) |

| case | truth | top-1 right | DeepEval faithfulness | DeepEval relevancy | custom judge |
|---|---|---|---|---|---|
| S1_leak_02 | `payments.db_pool_exhaustion` | ✓ | 0.67 | 1.00 | supported |
| S1_leak_04 | `payments.db_pool_exhaustion` | ✓ | 0.00 | 0.86 | supported |
| S1_leak_06_decoy | `payments.db_pool_exhaustion` | ✓ | 0.20 | 0.65 | supported |
| S2_badcfg | `orders.bad_config_deploy` | ✓ | 0.80 | 0.83 | supported |
| S2_badcfg_after_gw | `orders.bad_config_deploy` | ✓ | 0.20 | 0.67 | partially_supported |
| S2_badcfg_after_pay | `orders.bad_config_deploy` | ✓ | 0.80 | 1.00 | supported |
| S3_lat_1500 | `inventory.latency_cascade` | ✓ | 0.25 | 0.80 | supported |
| S3_lat_2500 | `inventory.latency_cascade` | ✓ | 0.20 | 0.50 | supported |
| S3_lat_4000_decoy | `inventory.latency_cascade` | ✗ | 0.25 | 0.60 | supported |
| S4_leak | `gateway.memory_leak` | ✓ | 0.33 | 0.73 | supported |
| S4_leak_after_orders | `gateway.memory_leak` | ✗ | 0.25 | 0.54 | supported |
| S5_provider | `payments.upstream_timeout` | ✓ | 0.50 | 0.93 | supported |
| S5_provider_decoy_orders | `payments.upstream_timeout` | ✓ | 0.00 | 0.92 | supported |
| S5_provider_decoy_payments | `payments.upstream_timeout` | ✗ | 0.67 | 0.78 | supported |
| S6_buggy | `payments.buggy_deploy` | ✗ | 1.00 | 0.55 | supported |
| S6_buggy_after_gw | `payments.buggy_deploy` | ✗ | 0.17 | 0.67 | supported |
| S7_stampede | `orders.cache_stampede` | ✗ | 0.80 | 0.14 | supported |
