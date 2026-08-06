# Track A R3 — Performance and Failure Benchmark

- Generated at: 2026-08-06T16:16:32+07:00
- Host: macOS-26.3.1-arm64-arm-64bit / arm64
- Model download time is reported separately as `0 ms`: every scenario ran from an immutable local cache with remote access disabled.
- Cold model scenarios execute in fresh subprocesses; warm scenarios run all 40 frozen cases.
- Query embedding latency is replayed from the verified prepared cache; local reranker/context latency is measured in this run.

## Scenario matrix

| Scenario | State | Load ms | Reranker p95 | E2E p95 | Peak RSS | Secondary use | Result |
|---|---|---:|---:|---:|---:|---:|---|
| Primary model cold start | cold | 3068.1 | 3072.3 ms | 8551.1 ms | 2190.7 MiB | 0.0% | PASS |
| Primary model warm inference | warm | 2571.1 | 849.1 ms | 2726.5 ms | 2213.7 MiB | 0.0% | PASS |
| Secondary model cold start | cold | 2862.5 | 1164.2 ms | 6643.1 ms | 1350.1 MiB | 0.0% | PASS |
| Secondary model warm inference | warm | 2524.7 | 488.8 ms | 2292.9 ms | 1413.5 MiB | 0.0% | PASS |
| Reranker disabled | warm | 0.0 | 0.0 ms | 1940.6 ms | 278.6 MiB | 0.0% | PASS |
| Selected Candidate 10 | warm | 2571.1 | 849.1 ms | 2726.5 ms | 2213.7 MiB | 0.0% | PASS |
| Candidate 30 | warm | 2384.3 | 5301.0 ms | 6271.9 ms | 2215.6 MiB | 0.0% | PASS |
| Primary timeout → Secondary | failure | 4635.8 | 0.0 ms | 0.0 ms | 1250.7 MiB | 100.0% | PASS |
| Both fail → Fail closed | failure | 0.0 | 0.0 ms | 0.0 ms | 277.8 MiB | 100.0% | PASS |
| Concurrent requests / Busy policy | concurrent | 0.0 | 0.0 ms | 0.0 ms | 278.9 MiB | 50.0% | PASS |
| Citation repair succeeds within one attempt | repair | 0.0 | 0.0 ms | 0.6 ms | 277.3 MiB | 0.0% | PASS |
| Citation repair fails closed | repair | 0.0 | 0.0 ms | 0.3 ms | 277.8 MiB | 0.0% | PASS |

## Guardrails

- Warm retrieval p95 (selected candidate): 2726.5 ms / ≤3000 ms
- Primary local reranker p95: 849.1 ms / ≤2000 ms
- Maximum peak RSS: 2215.6 MiB / ≤6144 MiB
- Both-fail closed: True
- Concurrent Busy path Secondary usage: 50.0%
- Overall performance gate: **PASS**
