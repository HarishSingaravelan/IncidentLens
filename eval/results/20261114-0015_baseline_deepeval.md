# DeepEval: 20261114-0015_baseline

Top-1 hypothesis of each replay case, judged by `ollama/llama3:latest` through DeepEval.

| metric | value |
|---|---|
| DeepEval Faithfulness (mean) | 27.0% |
| DeepEval Contextual Relevancy (mean) | 62.3% |
| custom judge faithfulness (mean) | 97.1% |
| DeepEval vs custom judge, pass/fail agreement | 17.6% (n=17) |
| Cohen's kappa (DeepEval vs custom) | 0.00 |
| DeepEval faithfulness when top-1 was right / wrong | 29.6% (n=9) / 24.1% (n=8) |

| case | truth | top-1 right | DeepEval faithfulness | DeepEval relevancy | custom judge |
|---|---|---|---|---|---|
| S1_leak_02 | `payments.db_pool_exhaustion` | ✗ | 0.00 | 0.70 | supported |
| S1_leak_04 | `payments.db_pool_exhaustion` | ✗ | 0.14 | 0.64 | supported |
| S1_leak_06_decoy | `payments.db_pool_exhaustion` | ✗ | 0.25 | 0.43 | supported |
| S2_badcfg | `orders.bad_config_deploy` | ✓ | 0.00 | 0.50 | supported |
| S2_badcfg_after_gw | `orders.bad_config_deploy` | ✓ | 0.00 | 0.50 | supported |
| S2_badcfg_after_pay | `orders.bad_config_deploy` | ✓ | 0.00 | 0.83 | supported |
| S3_lat_1500 | `inventory.latency_cascade` | ✗ | 0.17 | 0.50 | supported |
| S3_lat_2500 | `inventory.latency_cascade` | ✓ | 0.40 | 0.78 | supported |
| S3_lat_4000_decoy | `inventory.latency_cascade` | ✗ | 0.20 | 0.33 | supported |
| S4_leak | `gateway.memory_leak` | ✓ | 0.17 | 0.59 | supported |
| S4_leak_after_orders | `gateway.memory_leak` | ✓ | 0.60 | 0.50 | supported |
| S5_provider | `payments.upstream_timeout` | ✓ | 0.25 | 0.84 | supported |
| S5_provider_decoy_orders | `payments.upstream_timeout` | ✓ | 0.25 | 0.88 | supported |
| S5_provider_decoy_payments | `payments.upstream_timeout` | ✓ | 1.00 | 0.91 | supported |
| S6_buggy | `payments.buggy_deploy` | ✗ | 0.50 | 0.78 | supported |
| S6_buggy_after_gw | `payments.buggy_deploy` | ✗ | 0.33 | 0.71 | partially_supported |
| S7_stampede | `orders.cache_stampede` | ✗ | 0.33 | 0.17 | supported |
