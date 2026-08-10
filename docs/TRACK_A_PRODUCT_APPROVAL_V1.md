# Track A Product/Business Approval V1

- Decision: `APPROVED`
- Decided at: 2026-08-06
- Owner role: AI Engineer
- Approved profile: `track_a_balanced_v2`
- Intended environment: Controlled enterprise pilot with authenticated users, approved knowledge sources, audit logging, rate limits, and production monitoring enabled.
- Risk acceptance: `none`

## Limitations

- The evaluated corpus and 40-case dataset do not establish correctness for knowledge sources or use cases outside the approved scope.
- Candidate 30 is a stress scenario and exceeds the production warm-latency target; the approved production profile remains Candidate 10.
- The secondary reranker remains a resiliency path with lower multi-section quality than the selected primary profile.
- The system must fail closed when evidence is insufficient or a repaired claim cannot be validated.

## Rollback triggers

- Any unsupported high-risk claim or leakage of credentials, personal data, or restricted source content.
- Citation validity, citation coverage, faithfulness, or Thai-language appropriateness falls below the approved R3 v5 gate.
- Warm retrieval p95 exceeds 3000 ms or primary local-reranker p95 exceeds 2000 ms for the defined monitoring window.
- Peak RSS exceeds 6144 MiB, failure paths produce an unhandled exception, or fail-closed behavior is bypassed.
- Dataset, corpus, profile, source-tree, or evidence hashes differ from the approved package.
