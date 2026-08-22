# Phase 5 Load and Failure Verification Matrix

สถานะ: `LOCAL_DETERMINISTIC_PASS — REPRESENTATIVE_ENVIRONMENT_PENDING`

| Scenario | Local deterministic evidence | Remaining production evidence |
|---|---|---|
| Concurrent/burst queries | `tests.test_load_test`, API semaphore/rate tests | SLO p50/p95/p99 at approved concurrency/data/model |
| Slow LLM/overall timeout | `tests.test_api_runtime.QueryRuntimeTests` | Provider/network latency distribution |
| Embedding failure/timeout | dense fallback + ingestion retry/failure tests | Live provider timeout and budget alarms |
| Qdrant unavailable/restart | factory fail-closed/degradation and snapshot transport tests | Pod/node restart and network partition |
| Reranker failure | primary/secondary/fail-closed tests | Target hardware memory-pressure test |
| Partial ingestion | embedding/Qdrant failure leaves existing state tests | Multi-batch live interruption/recovery |
| Queue saturation | bounded ingestion/query queue tests | Multi-replica/shared-state behavior |
| Disk/write failure | atomic manifest/job write failure boundaries | Volume full/read-only/remount drill |

Load runner เก็บเฉพาะ counts/status/latency ไม่มี query, answer, snippet หรือ raw error
non-loopback target ต้อง HTTPS และใช้ทั้ง `--allow-non-loopback-target` กับ
`--allow-query-transfer`; token อ่านจาก `LOAD_TEST_BEARER_TOKEN` หรือ `_FILE`

Local/mock result ใช้ยืนยัน harness contract เท่านั้น ไม่ใช่ production sizing หรือ SLO approval
