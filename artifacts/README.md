# Evaluation Artifacts

Generated reports are kept outside the repository root so application code,
configuration, and documentation remain easy to scan.

## Layout

- `releases/track-a-v1.0.0/` contains the complete Track A release evidence,
  including historical baselines, rejected R3 measurements, approved R3 v5,
  R4 closure, and Enterprise Phase 0 checkpoints.
- `evaluation/legacy/` contains pre-Track-A demonstration and benchmark
  reports that are still linked from the main README.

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
