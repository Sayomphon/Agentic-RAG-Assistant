# Track A Decision Record V2

- Recommendation: `APPROVE`
- Technical evidence status: `complete`
- Automated closure gate: `passed`
- Human/Domain review: `APPROVED`
- Product/Business decision: `APPROVED`
- R4 closure authorization: `granted`
- Merge authorization granted: `True`
- Approved profile: `track_a_balanced_v2`
- Source commit: `c04d1f5a7d07dc108e572658742b7ea8ee44a4db`
- Tag candidate: `track-a-v1.0.0`
- Accepted risks: `none`
- Authorized at: 2026-08-06
- Authorizer role: PR Maintainer / Release Manager / Business Sponsor

## Evidence deltas

- R3 v2 → v5: R3 v5 preserved historical v2 and failed v3/v4 evidence, selected track_a_balanced_v2, passed all 40 answer cases with citation validity, citation coverage, faithfulness, and Thai-language appropriateness at 1.0, recorded zero unsupported high-risk claims and provider failures, and passed all 12 performance and failure-path scenarios.
- Failed R3 v3 resolution: R3 v3 was preserved as failed evidence after four answerable cases degraded to fail-closed responses; structured repair was introduced in v4 and the remaining language and claim-safety gaps were closed in v5 without lowering hard gates.
- Failed R3 v4 resolution: R3 v4 was preserved as failed evidence after two answerable cases still degraded and Thai-language appropriateness fell below target; v5 added explicit target-language enforcement and selective claim-level validation so safe claims survive while unsupported claims are dropped or fail closed.
- Phase 0 v2 → v3: Enterprise Phase 0 v3 regenerated the final source-tree and runtime identities, evaluated all 40 cases across keyword, semantic, and hybrid modes, passed 242 unit tests, 15 regression cases, and 9 contract tests, and recorded zero query, provider, reranker, or fallback failures.
- Performance discrepancy: The approved Candidate 10 production profile passed warm retrieval p95 at 2726.47 ms against the 3000 ms target and primary reranker p95 at 849.14 ms against the 2000 ms target; Candidate 30 remains a documented stress-only scenario, while Phase 0 v3 hybrid p95 was 1608.39 ms with no runtime failures.

## Merge authorization

Merge is authorized only for the exact source commit and closure-evidence hash recorded above. Any source or evidence change invalidates this authorization and returns the flow to M2.
