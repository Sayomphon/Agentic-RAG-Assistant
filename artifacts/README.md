# Evaluation Artifacts

Generated reports are kept outside the repository root so application code,
configuration, and documentation remain easy to scan.

## Layout

- `releases/track-a-v1.0.0/` contains the complete Track A release evidence,
  including historical baselines, rejected R3 measurements, approved R3 v5,
  R4 closure, and Enterprise Phase 0 checkpoints.
- `evaluation/legacy/` contains pre-Track-A demonstration and benchmark
  reports that are still linked from the main README.
- `evaluation/enterprise_phase2_security_v1.*` is deterministic synthetic
  ACL/leakage evidence. `enterprise_phase2_project_corpus_v1.*` is the
  separately versioned server-backed real-embedding/Primary-reranker evidence;
  it does not claim production business acceptance.
- `evaluation/enterprise_phase4_continuous_v2.*` is provider-free,
  aggregate-only gap-closure evidence for the 120-case catalog. It adds the
  blocking `nDCG@6` gate and does not claim live-stack, model/Human-review,
  representative-latency or production approval evidence.
- Phase 4's source-of-truth catalog and extension live under
  `src/evaluation/datasets/`. Provider-free generated reports are written only
  to an explicit output directory and are not release evidence until reviewed
  and promoted into a new versioned release directory.

## Immutability and compatibility

Files under `releases/track-a-v1.0.0/` retain their original filenames,
contents, byte counts, and SHA-256 digests. Some JSON and Markdown evidence
therefore records its original repository-root path as a stable logical
identity. `src/evaluation/artifact_paths.py` maps those legacy identities to
the physical archive location without rewriting release evidence.

The signed release state remains reproducible from Git tag
`track-a-v1.0.0`. Do not overwrite an existing release artifact. A new
evaluation generation must use a new versioned filename and, when released,
a new release directory.

The Phase 4 writer refuses to overwrite either member of its JSON/Markdown
evidence pair. Feedback files under `.cache/api/feedback/` are bounded
operational inputs, not evaluation evidence and never update a golden dataset.
