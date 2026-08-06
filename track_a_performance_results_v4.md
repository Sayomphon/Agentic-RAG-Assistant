# Track A R3 — Performance and Failure Benchmark

- Generated at: 2026-08-06T15:34:02+07:00
- Host: macOS-26.3.1-arm64-arm-64bit / arm64
- Model download time is reported separately as `0 ms`: every scenario ran from an immutable local cache with remote access disabled.
- Cold model scenarios execute in fresh subprocesses; warm scenarios run all 40 frozen cases.
- Query embedding latency is replayed from the verified prepared cache; local reranker/context latency is measured in this run.

## Scenario matrix

| Scenario | State | Load ms | Reranker p95 | E2E p95 | Peak RSS | Secondary use | Result |
|---|---|---:|---:|---:|---:|---:|---|
| Primary model cold start | cold | 2821.9 | 2610.2 ms | 8089.0 ms | 2180.9 MiB | 0.0% | PASS |
| Primary model warm inference | warm | 2327.4 | 836.3 ms | 2702.3 ms | 2213.5 MiB | 0.0% | PASS |
| Secondary model cold start | cold | 2847.9 | 1205.0 ms | 6683.9 ms | 1350.4 MiB | 0.0% | PASS |
| Secondary model warm inference | warm | 2495.8 | 437.9 ms | 2306.8 ms | 1416.0 MiB | 0.0% | PASS |
| Reranker disabled | warm | 0.0 | 0.0 ms | 1940.7 ms | 278.9 MiB | 0.0% | PASS |
| Selected Candidate 10 | warm | 2327.4 | 836.3 ms | 2702.3 ms | 2213.5 MiB | 0.0% | PASS |
| Candidate 30 | warm | 2353.9 | 3477.6 ms | 4103.6 ms | 2195.7 MiB | 0.0% | PASS |
| Primary timeout → Secondary | failure | 3214.4 | 0.0 ms | 0.0 ms | 1350.3 MiB | 100.0% | PASS |
| Both fail → Fail closed | failure | 0.0 | 0.0 ms | 0.0 ms | 278.3 MiB | 100.0% | PASS |
| Concurrent requests / Busy policy | concurrent | 0.0 | 0.0 ms | 0.0 ms | 279.0 MiB | 50.0% | PASS |
| Citation repair succeeds within one attempt | repair | 0.0 | 0.0 ms | 0.3 ms | 277.5 MiB | 0.0% | PASS |
| Citation repair fails closed | repair | 0.0 | 0.0 ms | 0.3 ms | 276.9 MiB | 0.0% | PASS |

## Guardrails

- Warm retrieval p95 (selected candidate): 2702.3 ms / ≤3000 ms
- Primary local reranker p95: 836.3 ms / ≤2000 ms
- Maximum peak RSS: 2213.5 MiB / ≤6144 MiB
- Both-fail closed: True
- Concurrent Busy path Secondary usage: 50.0%
- Overall performance gate: **PASS**
