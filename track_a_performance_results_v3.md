# Track A R3 — Performance and Failure Benchmark

- Generated at: 2026-08-06T14:44:17+07:00
- Host: macOS-26.3.1-arm64-arm-64bit / arm64
- Model download time is reported separately as `0 ms`: every scenario ran from an immutable local cache with remote access disabled.
- Cold model scenarios execute in fresh subprocesses; warm scenarios run all 40 frozen cases.
- Query embedding latency is replayed from the verified prepared cache; local reranker/context latency is measured in this run.

## Scenario matrix

| Scenario | State | Load ms | Reranker p95 | E2E p95 | Peak RSS | Secondary use | Result |
|---|---|---:|---:|---:|---:|---:|---|
| Primary model cold start | cold | 2804.2 | 2616.3 ms | 8095.1 ms | 2185.4 MiB | 0.0% | PASS |
| Primary model warm inference | warm | 2361.4 | 887.4 ms | 2705.1 ms | 2213.5 MiB | 0.0% | PASS |
| Secondary model cold start | cold | 2991.5 | 1171.8 ms | 6651.0 ms | 1355.4 MiB | 0.0% | PASS |
| Secondary model warm inference | warm | 2826.1 | 462.9 ms | 2353.5 ms | 1420.2 MiB | 0.0% | PASS |
| Reranker disabled | warm | 0.0 | 0.0 ms | 1940.7 ms | 279.2 MiB | 0.0% | PASS |
| Selected Candidate 10 | warm | 2361.4 | 887.4 ms | 2705.1 ms | 2213.5 MiB | 0.0% | PASS |
| Candidate 30 | warm | 2685.0 | 5888.3 ms | 7119.6 ms | 2218.6 MiB | 0.0% | PASS |
| Primary timeout → Secondary | failure | 4249.7 | 0.0 ms | 0.0 ms | 1351.3 MiB | 100.0% | PASS |
| Both fail → Fail closed | failure | 0.0 | 0.0 ms | 0.0 ms | 278.9 MiB | 100.0% | PASS |
| Concurrent requests / Busy policy | concurrent | 0.0 | 0.0 ms | 0.0 ms | 278.9 MiB | 50.0% | PASS |
| Citation repair succeeds within one attempt | repair | 0.0 | 0.0 ms | 0.4 ms | 278.3 MiB | 0.0% | PASS |
| Citation repair fails closed | repair | 0.0 | 0.0 ms | 0.6 ms | 277.5 MiB | 0.0% | PASS |

## Guardrails

- Warm retrieval p95 (selected candidate): 2705.1 ms / ≤3000 ms
- Primary local reranker p95: 887.4 ms / ≤2000 ms
- Maximum peak RSS: 2218.6 MiB / ≤6144 MiB
- Both-fail closed: True
- Concurrent Busy path Secondary usage: 50.0%
- Overall performance gate: **PASS**
