"""Deterministic discovery of local text knowledge sources."""

from __future__ import annotations

from pathlib import Path

from src.ingestion.schemas import SourceRecord


class SourceDiscoveryError(ValueError):
    """Raised when a requested source cannot be discovered safely."""


def canonical_source_uri(path: Path, *, project_root: Path | None = None) -> str:
    """Return a portable URI inside the project and a file URI outside it."""
    resolved = path.expanduser().resolve(strict=True)
    root = (project_root or Path.cwd()).expanduser().resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_uri()


def discover_text_sources(
    source: str | Path,
    *,
    project_root: Path | None = None,
    allow_empty: bool = False,
) -> tuple[SourceRecord, ...]:
    """Discover one text file or the direct text-file children of a directory.

    Directory discovery is deliberately non-recursive and best-first sorted by
    canonical URI. This matches the existing corpus behavior and prevents a
    broad path from silently ingesting unexpected nested data.
    """
    requested = Path(source).expanduser()
    if not requested.exists():
        raise FileNotFoundError(f"Knowledge source not found: {requested.resolve()}")

    root = (project_root or Path.cwd()).expanduser().resolve()
    resolved = requested.resolve(strict=True)
    scope = canonical_source_uri(resolved, project_root=root)

    if resolved.is_file():
        if resolved.suffix.lower() != ".txt":
            raise SourceDiscoveryError(
                f"Unsupported source type for '{resolved.name}'; Phase 1 accepts .txt files."
            )
        files = [resolved]
    elif resolved.is_dir():
        files = sorted(
            {path.resolve(strict=True) for path in resolved.glob("*.txt") if path.is_file()},
            key=lambda path: canonical_source_uri(path, project_root=root),
        )
        if not files and not allow_empty:
            raise SourceDiscoveryError(
                f"Knowledge source directory '{resolved}' contains no .txt files."
            )
    else:
        raise SourceDiscoveryError(f"Unsupported knowledge source: {resolved}")

    return tuple(
        SourceRecord(
            path=path,
            source_uri=canonical_source_uri(path, project_root=root),
            source_file=path.name,
            source_system="local_file",
            ingestion_scope=scope,
        )
        for path in files
    )
