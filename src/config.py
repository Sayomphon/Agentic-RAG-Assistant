"""Centralized configuration for the Agentic RAG system.

Intended responsibility:
    Hold every tunable value in one place. Each setting has a sensible
    default and can be overridden via an environment variable of the
    same name (loaded from ``.env`` by python-dotenv). Secrets such as
    OPENAI_API_KEY live ONLY in the environment, never in code.
"""

import math
import os
import re
from dataclasses import dataclass

from dotenv import load_dotenv

from src.security.secrets import load_secret

load_dotenv()


def openai_api_key() -> str | None:
    """Return the OpenAI credential from env or a mounted secret file."""
    return load_secret("OPENAI_API_KEY")


def openai_credential_configured() -> bool:
    """Return whether a non-blank OpenAI credential is configured."""
    return openai_api_key() is not None


def _env_bool(name: str, default: bool) -> bool:
    """Read one strict boolean setting and fail fast on ambiguous values."""
    raw = os.getenv(name, str(default)).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(
        f"{name} must be one of true/false, yes/no, on/off, or 1/0; "
        f"received {raw!r}."
    )


def _env_optional_float(
    name: str,
    default: float | None = None,
) -> float | None:
    """Read an optional numeric gate with an explicit disable sentinel."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    raw = raw.strip()
    if raw.lower() in {"none", "off", "disabled"}:
        return None
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number; received {raw!r}.")
    return value


def _env_choice(name: str, default: str, allowed: frozenset[str]) -> str:
    """Read and validate one case-insensitive enumerated setting."""
    value = os.getenv(name, default).strip().lower()
    if value not in allowed:
        choices = ", ".join(sorted(allowed))
        raise ValueError(f"{name} must be one of {choices}; received {value!r}.")
    return value


def _env_revision(name: str, default: str) -> str:
    """Require an immutable 40-character Git commit for remote model loads."""
    value = os.getenv(name, default).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(
            f"{name} must be a full 40-character hexadecimal commit SHA."
        )
    return value


def _env_positive_int(name: str, default: int) -> int:
    """Read a strictly positive integer setting."""
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero; received {value!r}.")
    return value


def _env_positive_float(name: str, default: float) -> float:
    """Read a finite, strictly positive floating-point setting."""
    value = float(os.getenv(name, str(default)))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number; received {value!r}.")
    return value


def _env_bounded_float(
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    """Read a finite floating-point setting within an inclusive range."""
    value = float(os.getenv(name, str(default)))
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(
            f"{name} must be between {minimum} and {maximum}; "
            f"received {value!r}."
        )
    return value


def _env_non_blank(name: str, default: str) -> str:
    """Read a string setting and reject blank values."""
    value = os.getenv(name, default).strip()
    if not value:
        raise ValueError(f"{name} must not be blank.")
    return value


def _env_non_negative_int(name: str, default: int) -> int:
    """Read an integer setting that may be zero but never negative."""
    value = int(os.getenv(name, str(default)))
    if value < 0:
        raise ValueError(f"{name} must not be negative; received {value!r}.")
    return value


def _env_csv(
    name: str,
    default: str,
    *,
    allow_empty: bool = False,
) -> tuple[str, ...]:
    """Read a comma-separated list without accepting blank members."""
    raw = os.getenv(name, default).strip()
    if not raw and allow_empty:
        return ()
    values = tuple(value.strip() for value in raw.split(","))
    if not values or any(not value for value in values):
        raise ValueError(f"{name} must contain comma-separated non-empty values.")
    return values


def _env_mapping(
    name: str,
    default: str = "",
    *,
    allow_empty: bool = False,
) -> tuple[tuple[str, str], ...]:
    """Read a deterministic ``external=internal`` claim mapping."""
    raw = os.getenv(name, default).strip()
    if not raw and allow_empty:
        return ()
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in raw.split(","):
        source, separator, target = item.partition("=")
        source = source.strip()
        target = target.strip()
        if not separator or not source or not target or source in seen:
            raise ValueError(
                f"{name} must contain unique comma-separated external=internal pairs."
            )
        seen.add(source)
        entries.append((source, target))
    return tuple(entries)


@dataclass(frozen=True)
class RetrievalProfile:
    """Named, reviewable retrieval settings applied before env overrides."""

    search_mode: str
    candidate_k: int
    top_k: int
    hybrid_min_cosine: float
    reranker_min_score: float | None
    reranker_batch_size: int
    reranker_max_length: int
    reranker_timeout_seconds: float
    max_context_chars: int
    reranker_failure_policy: str
    secondary_policy: str


_RETRIEVAL_PROFILES = {
    # Importing/running the code without a .env file remains offline-safe.
    "keyword_safe": RetrievalProfile(
        search_mode="keyword",
        candidate_k=12,
        top_k=6,
        hybrid_min_cosine=0.20,
        reranker_min_score=0.01,
        reranker_batch_size=4,
        reranker_max_length=512,
        reranker_timeout_seconds=10.0,
        max_context_chars=6_000,
        reranker_failure_policy="fail_closed",
        secondary_policy="emergency_low_risk_only",
    ),
    # Historical Step 3 v1 profile retained for reproducible comparisons.
    "track_a_balanced_v1": RetrievalProfile(
        search_mode="hybrid",
        candidate_k=12,
        top_k=6,
        hybrid_min_cosine=0.20,
        reranker_min_score=0.01,
        reranker_batch_size=4,
        reranker_max_length=512,
        reranker_timeout_seconds=10.0,
        max_context_chars=6_000,
        reranker_failure_policy="fail_closed",
        secondary_policy="all_supported",
    ),
    # Approved by Track A R3 v5, R4 closure v3, and Human/Product gates.
    "track_a_balanced_v2": RetrievalProfile(
        search_mode="hybrid",
        candidate_k=10,
        top_k=6,
        hybrid_min_cosine=0.20,
        reranker_min_score=0.01,
        reranker_batch_size=4,
        reranker_max_length=128,
        reranker_timeout_seconds=10.0,
        max_context_chars=6_000,
        reranker_failure_policy="fail_closed",
        secondary_policy="emergency_low_risk_only",
    ),
}

RETRIEVAL_PROFILE: str = _env_choice(
    "RETRIEVAL_PROFILE",
    "keyword_safe",
    frozenset(_RETRIEVAL_PROFILES),
)
ACTIVE_RETRIEVAL_PROFILE = _RETRIEVAL_PROFILES[RETRIEVAL_PROFILE]


# LLM
MODEL_NAME: str = os.getenv("MODEL_NAME", "gpt-5-mini")
TEMPERATURE: float = float(os.getenv("TEMPERATURE", "0"))

# Knowledge base / retrieval — the assignment's required artifact is the
# single `knowledge_base.txt` at the repository root, so that is the default.
# KB_PATH may also point at a directory of .txt files (ingested in
# sorted-filename order) when a corpus is split across domains.
KB_PATH: str = os.getenv("KB_PATH", "knowledge_base.txt")
TOP_K: int = int(os.getenv("TOP_K", str(ACTIVE_RETRIEVAL_PROFILE.top_k)))
CANDIDATE_K: int = int(
    os.getenv("CANDIDATE_K", str(ACTIVE_RETRIEVAL_PROFILE.candidate_k))
)
# BM25 is only the ranking layer. A minimum matched-term gate in the retriever
# rejects documents that score from one incidental word in a longer query.
MIN_SCORE: float = float(os.getenv("MIN_SCORE", "2.0"))
MIN_MATCHED_TERMS: int = int(os.getenv("MIN_MATCHED_TERMS", "2"))
MIN_RELATIVE_SCORE: float = float(os.getenv("MIN_RELATIVE_SCORE", "0.55"))
TITLE_BOOST: float = float(os.getenv("TITLE_BOOST", "1.5"))
THAI_TOKENIZER_ENABLED: bool = _env_bool("THAI_TOKENIZER_ENABLED", True)

# Retrieval mode. Existing names remain stable; explicit ``*_local`` aliases
# distinguish the in-process baseline from the opt-in Qdrant backend.
SEARCH_MODE: str = _env_choice(
    "SEARCH_MODE",
    ACTIVE_RETRIEVAL_PROFILE.search_mode,
    frozenset(
        {
            "keyword",
            "semantic",
            "semantic_local",
            "hybrid",
            "hybrid_local",
            "qdrant",
            "enterprise",
        }
    ),
)

# Agentic retry loop: total search attempts per query (first attempt included).
# When an attempt yields zero snippets, the query rewriter proposes a new
# search query and the retriever tries again, up to this bound.
MAX_SEARCH_ATTEMPTS: int = int(os.getenv("MAX_SEARCH_ATTEMPTS", "3"))

# Dense retrieval (used by "semantic" and "hybrid" modes only)
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
# Cosine relevance gate. Cosine similarity is never zero, so without this
# gate unanswerable queries would always surface the least-unrelated chunk.
# Tuned on measured data (July 2026, text-embedding-3-small, 54-chunk KB):
# full-sentence answerable queries scored >= 0.426 against their target
# section; unanswerable queries peaked at 0.369 ("employee home addresses").
# 0.38 sits just above that negative ceiling. Ultra-terse positives
# ("quit my job" = 0.345) fall below the gate and degrade to "not found" —
# a deliberate trade: a missed answer is recoverable, a fabricated one is not.
MIN_COSINE: float = float(os.getenv("MIN_COSINE", "0.38"))
# Hybrid retrieval has a local answerability gate after fusion. Its measured
# multilingual optimum can therefore be more permissive than semantic-only
# mode without weakening the latter's deterministic dense-side safety gate.
HYBRID_MIN_COSINE: float = float(
    os.getenv(
        "HYBRID_MIN_COSINE",
        str(ACTIVE_RETRIEVAL_PROFILE.hybrid_min_cosine),
    )
)
EMBEDDING_CACHE_DIR: str = os.getenv("EMBEDDING_CACHE_DIR", ".cache")
EMBEDDING_VERSION: str = os.getenv("EMBEDDING_VERSION", "v1")

# Enterprise Phase 1 — Qdrant and incremental ingestion. Qdrant remains
# opt-in; importing/running keyword mode does not import its client library.
QDRANT_URL: str = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_API_KEY: str | None = load_secret("QDRANT_API_KEY")
QDRANT_COLLECTION: str = os.getenv("QDRANT_COLLECTION", "enterprise_kb_v1")
QDRANT_TIMEOUT_SECONDS: float = _env_positive_float("QDRANT_TIMEOUT_SECONDS", 5.0)
QDRANT_SNAPSHOT_DIR: str = os.getenv(
    "QDRANT_SNAPSHOT_DIR",
    ".cache/operations/qdrant_snapshots",
).strip()
if not QDRANT_SNAPSHOT_DIR:
    raise ValueError("QDRANT_SNAPSHOT_DIR must not be blank.")
QDRANT_SNAPSHOT_MAX_BYTES: int = _env_positive_int(
    "QDRANT_SNAPSHOT_MAX_BYTES",
    20 * 1024 * 1024 * 1024,
)
QDRANT_SNAPSHOT_TIMEOUT_SECONDS: float = _env_positive_float(
    "QDRANT_SNAPSHOT_TIMEOUT_SECONDS",
    300.0,
)
QDRANT_MAX_RETRIES: int = _env_non_negative_int("QDRANT_MAX_RETRIES", 2)
QDRANT_RETRY_BASE_SECONDS: float = _env_positive_float(
    "QDRANT_RETRY_BASE_SECONDS",
    0.1,
)
QDRANT_RETRY_MAX_SECONDS: float = _env_positive_float(
    "QDRANT_RETRY_MAX_SECONDS",
    1.0,
)
if QDRANT_RETRY_MAX_SECONDS < QDRANT_RETRY_BASE_SECONDS:
    raise ValueError(
        "QDRANT_RETRY_MAX_SECONDS must be at least QDRANT_RETRY_BASE_SECONDS."
    )
QDRANT_MIN_SCORE: float = float(os.getenv("QDRANT_MIN_SCORE", str(MIN_COSINE)))
DEFAULT_TENANT_ID: str = os.getenv("DEFAULT_TENANT_ID", "siam-innovate").strip()
if not DEFAULT_TENANT_ID:
    raise ValueError("DEFAULT_TENANT_ID must not be blank.")

# Enterprise Phase 2 — ACL-aware hybrid retrieval. These starting values are
# bounded hypotheses from the implementation plan and must be tuned with the
# versioned Phase 2 evaluation rather than treated as universal constants.
# The protected Hybrid path must not inherit the stricter dense-only Qdrant
# gate. Track A A5 measured 0.20 with the same corpus/model (August 2026),
# while 0.38 reduced direct Thai recall to 0.10 in the Phase 2 project-corpus
# run. Fusion and the pinned reranker provide the later relevance boundary.
ENTERPRISE_DENSE_MIN_SCORE: float = _env_bounded_float(
    "ENTERPRISE_DENSE_MIN_SCORE",
    HYBRID_MIN_COSINE,
    minimum=-1.0,
    maximum=1.0,
)
ENTERPRISE_LEXICAL_CANDIDATE_K: int = _env_positive_int(
    "ENTERPRISE_LEXICAL_CANDIDATE_K",
    30,
)
ENTERPRISE_DENSE_CANDIDATE_K: int = _env_positive_int(
    "ENTERPRISE_DENSE_CANDIDATE_K",
    30,
)
ENTERPRISE_FUSION_CANDIDATE_K: int = _env_positive_int(
    "ENTERPRISE_FUSION_CANDIDATE_K",
    40,
)
ENTERPRISE_RERANK_CANDIDATE_K: int = _env_positive_int(
    "ENTERPRISE_RERANK_CANDIDATE_K",
    20,
)
ENTERPRISE_MAX_TOP_K: int = _env_positive_int("ENTERPRISE_MAX_TOP_K", 8)
ENTERPRISE_LEXICAL_PAGE_SIZE: int = _env_positive_int(
    "ENTERPRISE_LEXICAL_PAGE_SIZE",
    256,
)
ENTERPRISE_LEXICAL_MAX_CHUNKS: int = _env_positive_int(
    "ENTERPRISE_LEXICAL_MAX_CHUNKS",
    10_000,
)
if ENTERPRISE_LEXICAL_MAX_CHUNKS < ENTERPRISE_LEXICAL_PAGE_SIZE:
    raise ValueError(
        "ENTERPRISE_LEXICAL_MAX_CHUNKS must be at least "
        "ENTERPRISE_LEXICAL_PAGE_SIZE."
    )
if ENTERPRISE_RERANK_CANDIDATE_K > ENTERPRISE_FUSION_CANDIDATE_K:
    raise ValueError(
        "ENTERPRISE_RERANK_CANDIDATE_K must not exceed "
        "ENTERPRISE_FUSION_CANDIDATE_K."
    )

# POC-only trusted application identity. A blank user ID intentionally means
# "not configured" and causes enterprise mode to fail closed. Phase 5 replaces
# this adapter with validated OIDC claims; never treat these values as login.
ENTERPRISE_POC_USER_ID: str | None = (
    os.getenv("ENTERPRISE_POC_USER_ID", "").strip() or None
)
ENTERPRISE_POC_TENANT_ID: str = os.getenv(
    "ENTERPRISE_POC_TENANT_ID",
    DEFAULT_TENANT_ID,
).strip()
ENTERPRISE_POC_ACL_GROUPS: tuple[str, ...] = _env_csv(
    "ENTERPRISE_POC_ACL_GROUPS",
    "employee",
    allow_empty=True,
)
ENTERPRISE_POC_ALLOWED_CLASSIFICATIONS: tuple[str, ...] = _env_csv(
    "ENTERPRISE_POC_ALLOWED_CLASSIFICATIONS",
    "public,internal",
)

INGESTION_BATCH_SIZE: int = _env_positive_int("INGESTION_BATCH_SIZE", 64)
INGESTION_DELETE_MODE: str = _env_choice(
    "INGESTION_DELETE_MODE",
    "tombstone",
    frozenset({"tombstone", "hard"}),
)
INGESTION_PROMPT_INJECTION_POLICY: str = _env_choice(
    "INGESTION_PROMPT_INJECTION_POLICY",
    "audit",
    frozenset({"off", "audit", "block"}),
)
INGESTION_SECURITY_SCAN_MAX_CHARS: int = _env_positive_int(
    "INGESTION_SECURITY_SCAN_MAX_CHARS",
    200_000,
)
CHUNKING_VERSION: str = os.getenv("CHUNKING_VERSION", "section-v1").strip()
if not CHUNKING_VERSION:
    raise ValueError("CHUNKING_VERSION must not be blank.")

# Hybrid fusion ("rrf" is rank-based and scale-free; "weighted" kept for
# evaluation comparison — see src/retrievers/hybrid.py for the rationale)
FUSION_METHOD: str = os.getenv("FUSION_METHOD", "rrf")
RRF_K: int = int(os.getenv("RRF_K", "60"))
DENSE_WEIGHT: float = float(os.getenv("DENSE_WEIGHT", "0.5"))

# Local multilingual reranking. The revision pins model code and weights to a
# reviewed immutable snapshot instead of trusting a moving Hub branch.
RERANKER_ENABLED: bool = _env_bool("RERANKER_ENABLED", True)
RERANKER_MODEL: str = os.getenv(
    "RERANKER_MODEL", "BAAI/bge-reranker-v2-m3"
)
RERANKER_MODEL_REVISION: str = _env_revision(
    "RERANKER_MODEL_REVISION",
    "b4019bcd5cae485c342f61fe5889c2c800c5abec",
)
RERANKER_CACHE_DIR: str = os.getenv(
    "RERANKER_CACHE_DIR", ".cache/reranker"
)
RERANKER_DEVICE: str = os.getenv("RERANKER_DEVICE", "")
RERANKER_BATCH_SIZE: int = int(
    os.getenv(
        "RERANKER_BATCH_SIZE",
        str(ACTIVE_RETRIEVAL_PROFILE.reranker_batch_size),
    )
)
RERANKER_TIMEOUT_SECONDS: float = float(
    os.getenv(
        "RERANKER_TIMEOUT_SECONDS",
        str(ACTIVE_RETRIEVAL_PROFILE.reranker_timeout_seconds),
    )
)
RERANKER_MAX_CANDIDATES: int = int(
    os.getenv("RERANKER_MAX_CANDIDATES", "30")
)
RERANKER_MAX_LENGTH: int = int(
    os.getenv(
        "RERANKER_MAX_LENGTH",
        str(ACTIVE_RETRIEVAL_PROFILE.reranker_max_length),
    )
)
RERANKER_MIN_SCORE: float | None = _env_optional_float(
    "RERANKER_MIN_SCORE",
    ACTIVE_RETRIEVAL_PROFILE.reranker_min_score,
)
RERANKER_LOCAL_FILES_ONLY: bool = _env_bool(
    "RERANKER_LOCAL_FILES_ONLY", False
)
RERANKER_FAILURE_POLICY: str = _env_choice(
    "RERANKER_FAILURE_POLICY",
    ACTIVE_RETRIEVAL_PROFILE.reranker_failure_policy,
    frozenset({"fail_closed", "conservative", "fusion_order"}),
)
RERANKER_SECONDARY_POLICY: str = _env_choice(
    "RERANKER_SECONDARY_POLICY",
    ACTIVE_RETRIEVAL_PROFILE.secondary_policy,
    frozenset({"all_supported", "emergency_low_risk_only"}),
)

# Smaller secondary reranker. The immutable revision is the reviewed
# Hugging Face snapshot, not a moving branch. It is loaded lazily and never
# enables remote model code.
RERANKER_FALLBACK_ENABLED: bool = _env_bool(
    "RERANKER_FALLBACK_ENABLED", True
)
RERANKER_FALLBACK_MODEL: str = os.getenv(
    "RERANKER_FALLBACK_MODEL", "BAAI/bge-reranker-base"
)
RERANKER_FALLBACK_MODEL_REVISION: str = _env_revision(
    "RERANKER_FALLBACK_MODEL_REVISION",
    "2cfc18c9415c912f9d8155881c133215df768a70",
)
RERANKER_FALLBACK_CACHE_DIR: str = os.getenv(
    "RERANKER_FALLBACK_CACHE_DIR", ".cache/reranker-fallback"
)
RERANKER_FALLBACK_MAX_LENGTH: int = int(
    os.getenv("RERANKER_FALLBACK_MAX_LENGTH", "512")
)
# Score scales are model-specific and unbounded, so the secondary threshold
# is deliberately independent from the primary model's tuned gate.
RERANKER_FALLBACK_MIN_SCORE: float | None = _env_optional_float(
    "RERANKER_FALLBACK_MIN_SCORE",
    0.01,
)

# Grounding context
MAX_CONTEXT_CHARS: int = int(
    os.getenv(
        "MAX_CONTEXT_CHARS",
        str(ACTIVE_RETRIEVAL_PROFILE.max_context_chars),
    )
)
CONTEXT_DUPLICATE_THRESHOLD: float = float(
    os.getenv("CONTEXT_DUPLICATE_THRESHOLD", "0.90")
)
CONTEXT_MIN_BODY_CHARS: int = int(
    os.getenv("CONTEXT_MIN_BODY_CHARS", "80")
)

# Enterprise Phase 3 — HTTP trust boundary and production-style runtime.
# The API is protected-mode-only by default. Enabling a legacy mode is an
# explicit local compatibility choice and must not be used as an ACL bypass.
API_ENVIRONMENT: str = _env_choice(
    "API_ENVIRONMENT",
    "development",
    frozenset({"development", "staging", "production"}),
)
API_HOST: str = os.getenv("API_HOST", "127.0.0.1").strip()
if not API_HOST:
    raise ValueError("API_HOST must not be blank.")
API_PORT: int = _env_positive_int("API_PORT", 8000)
API_TRUSTED_HOSTS: tuple[str, ...] = _env_csv(
    "API_TRUSTED_HOSTS",
    "localhost,127.0.0.1,testserver",
)
API_DEFAULT_SEARCH_MODE: str = _env_choice(
    "API_DEFAULT_SEARCH_MODE",
    "enterprise",
    frozenset(
        {
            "keyword",
            "semantic",
            "semantic_local",
            "hybrid",
            "hybrid_local",
            "qdrant",
            "enterprise",
        }
    ),
)
API_ALLOWED_SEARCH_MODES: tuple[str, ...] = _env_csv(
    "API_ALLOWED_SEARCH_MODES",
    "enterprise",
)
_API_KNOWN_SEARCH_MODES = frozenset(
    {
        "keyword",
        "semantic",
        "semantic_local",
        "hybrid",
        "hybrid_local",
        "qdrant",
        "enterprise",
    }
)
if (
    any(mode not in _API_KNOWN_SEARCH_MODES for mode in API_ALLOWED_SEARCH_MODES)
    or len(set(API_ALLOWED_SEARCH_MODES)) != len(API_ALLOWED_SEARCH_MODES)
):
    raise ValueError(
        "API_ALLOWED_SEARCH_MODES must contain unique supported retrieval modes."
    )
if API_DEFAULT_SEARCH_MODE not in API_ALLOWED_SEARCH_MODES:
    raise ValueError(
        "API_DEFAULT_SEARCH_MODE must be present in API_ALLOWED_SEARCH_MODES."
    )
API_IDENTITY_MODE: str = _env_choice(
    "API_IDENTITY_MODE",
    "development_fixture" if API_ENVIRONMENT == "development" else "disabled",
    frozenset({"development_fixture", "disabled", "oidc"}),
)
if API_IDENTITY_MODE == "development_fixture" and API_ENVIRONMENT != "development":
    raise ValueError(
        "API_IDENTITY_MODE=development_fixture is allowed only in development."
    )
if (
    API_ENVIRONMENT != "development"
    and "enterprise" in API_ALLOWED_SEARCH_MODES
    and API_IDENTITY_MODE != "oidc"
):
    raise ValueError(
        "Protected staging/production API modes require API_IDENTITY_MODE=oidc."
    )

# Enterprise Phase 5 — OIDC access-token validation and claim mapping. Blank
# values remain import-safe for development; OIDC mode validates every required
# setting below before the API starts.
OIDC_ISSUER: str = os.getenv("OIDC_ISSUER", "").strip()
OIDC_AUDIENCE: str = os.getenv("OIDC_AUDIENCE", "").strip()
OIDC_JWKS_URL: str = os.getenv("OIDC_JWKS_URL", "").strip()
OIDC_ALGORITHMS: tuple[str, ...] = _env_csv("OIDC_ALGORITHMS", "RS256")
OIDC_USER_CLAIM: str = os.getenv("OIDC_USER_CLAIM", "sub").strip()
OIDC_TENANT_CLAIM: str = os.getenv("OIDC_TENANT_CLAIM", "tid").strip()
OIDC_GROUPS_CLAIM: str = os.getenv("OIDC_GROUPS_CLAIM", "groups").strip()
OIDC_ROLES_CLAIM: str = os.getenv("OIDC_ROLES_CLAIM", "roles").strip()
OIDC_TENANT_MAPPINGS: tuple[tuple[str, str], ...] = _env_mapping(
    "OIDC_TENANT_MAPPINGS",
    allow_empty=True,
)
OIDC_GROUP_MAPPINGS: tuple[tuple[str, str], ...] = _env_mapping(
    "OIDC_GROUP_MAPPINGS",
    allow_empty=True,
)
OIDC_ROLE_MAPPINGS: tuple[tuple[str, str], ...] = _env_mapping(
    "OIDC_ROLE_MAPPINGS",
    allow_empty=True,
)
OIDC_ALLOWED_CLASSIFICATIONS: tuple[str, ...] = _env_csv(
    "OIDC_ALLOWED_CLASSIFICATIONS",
    "public,internal",
)
OIDC_AUTHORIZED_PARTIES: tuple[str, ...] = _env_csv(
    "OIDC_AUTHORIZED_PARTIES",
    "",
    allow_empty=True,
)
OIDC_CLOCK_SKEW_SECONDS: int = _env_non_negative_int(
    "OIDC_CLOCK_SKEW_SECONDS",
    60,
)
OIDC_MAX_TOKEN_AGE_SECONDS: int = _env_positive_int(
    "OIDC_MAX_TOKEN_AGE_SECONDS",
    3_600,
)
OIDC_MAX_TOKEN_CHARS: int = _env_positive_int("OIDC_MAX_TOKEN_CHARS", 16_384)
OIDC_JWKS_TIMEOUT_SECONDS: float = _env_positive_float(
    "OIDC_JWKS_TIMEOUT_SECONDS",
    5.0,
)
OIDC_JWKS_CACHE_SECONDS: int = _env_positive_int(
    "OIDC_JWKS_CACHE_SECONDS",
    300,
)
if API_IDENTITY_MODE == "oidc":
    required_oidc_values = {
        "OIDC_ISSUER": OIDC_ISSUER,
        "OIDC_AUDIENCE": OIDC_AUDIENCE,
        "OIDC_JWKS_URL": OIDC_JWKS_URL,
        "OIDC_USER_CLAIM": OIDC_USER_CLAIM,
        "OIDC_TENANT_CLAIM": OIDC_TENANT_CLAIM,
        "OIDC_GROUPS_CLAIM": OIDC_GROUPS_CLAIM,
        "OIDC_ROLES_CLAIM": OIDC_ROLES_CLAIM,
    }
    missing_oidc = sorted(
        name for name, value in required_oidc_values.items() if not value
    )
    if missing_oidc or not OIDC_TENANT_MAPPINGS:
        names = ", ".join(
            [
                *missing_oidc,
                *([] if OIDC_TENANT_MAPPINGS else ["OIDC_TENANT_MAPPINGS"]),
            ]
        )
        raise ValueError(f"OIDC mode requires configured values: {names}.")
API_MAX_QUERY_CHARS: int = _env_positive_int("API_MAX_QUERY_CHARS", 4_000)
API_MAX_CONVERSATION_ID_CHARS: int = _env_positive_int(
    "API_MAX_CONVERSATION_ID_CHARS",
    128,
)
API_MAX_TOP_K: int = _env_positive_int("API_MAX_TOP_K", ENTERPRISE_MAX_TOP_K)
if API_MAX_TOP_K > ENTERPRISE_MAX_TOP_K and "enterprise" in API_ALLOWED_SEARCH_MODES:
    raise ValueError(
        "API_MAX_TOP_K must not exceed ENTERPRISE_MAX_TOP_K when enterprise mode is allowed."
    )
API_PROVIDER_MAX_RETRIES: int = _env_non_negative_int(
    "API_PROVIDER_MAX_RETRIES",
    2,
)
API_MAX_OUTPUT_TOKENS: int = _env_positive_int(
    "API_MAX_OUTPUT_TOKENS",
    2_048,
)
API_ROUTER_TIMEOUT_SECONDS: float = _env_positive_float(
    "API_ROUTER_TIMEOUT_SECONDS",
    15.0,
)
API_RETRIEVAL_LLM_TIMEOUT_SECONDS: float = _env_positive_float(
    "API_RETRIEVAL_LLM_TIMEOUT_SECONDS",
    15.0,
)
API_EMBEDDING_TIMEOUT_SECONDS: float = _env_positive_float(
    "API_EMBEDDING_TIMEOUT_SECONDS",
    15.0,
)
API_GENERATION_TIMEOUT_SECONDS: float = _env_positive_float(
    "API_GENERATION_TIMEOUT_SECONDS",
    30.0,
)
API_OVERALL_REQUEST_TIMEOUT_SECONDS: float = _env_positive_float(
    "API_OVERALL_REQUEST_TIMEOUT_SECONDS",
    60.0,
)
API_MAX_CONCURRENT_QUERIES: int = _env_positive_int(
    "API_MAX_CONCURRENT_QUERIES",
    8,
)
API_RATE_LIMIT_REQUESTS: int = _env_positive_int(
    "API_RATE_LIMIT_REQUESTS",
    30,
)
API_RATE_LIMIT_WINDOW_SECONDS: float = _env_positive_float(
    "API_RATE_LIMIT_WINDOW_SECONDS",
    60.0,
)
API_RATE_LIMIT_MAX_PRINCIPALS: int = _env_positive_int(
    "API_RATE_LIMIT_MAX_PRINCIPALS",
    10_000,
)
API_CIRCUIT_FAILURE_THRESHOLD: int = _env_positive_int(
    "API_CIRCUIT_FAILURE_THRESHOLD",
    5,
)
API_CIRCUIT_RECOVERY_SECONDS: float = _env_positive_float(
    "API_CIRCUIT_RECOVERY_SECONDS",
    30.0,
)
API_INGESTION_SOURCE_ROOT: str = os.getenv(
    "API_INGESTION_SOURCE_ROOT",
    ".",
).strip()
if not API_INGESTION_SOURCE_ROOT:
    raise ValueError("API_INGESTION_SOURCE_ROOT must not be blank.")
API_INGESTION_JOB_DIR: str = os.getenv(
    "API_INGESTION_JOB_DIR",
    ".cache/api/ingestion_jobs",
).strip()
if not API_INGESTION_JOB_DIR:
    raise ValueError("API_INGESTION_JOB_DIR must not be blank.")
API_INGESTION_WORKERS: int = _env_positive_int("API_INGESTION_WORKERS", 1)
API_INGESTION_MAX_PENDING_JOBS: int = _env_positive_int(
    "API_INGESTION_MAX_PENDING_JOBS",
    100,
)
API_ALLOW_CORPUS_EMBEDDINGS: bool = _env_bool(
    "API_ALLOW_CORPUS_EMBEDDINGS",
    False,
)
API_INGESTION_CLASSIFICATION: str = os.getenv(
    "API_INGESTION_CLASSIFICATION",
    "internal",
).strip()
if not API_INGESTION_CLASSIFICATION:
    raise ValueError("API_INGESTION_CLASSIFICATION must not be blank.")
API_INGESTION_ACL_GROUPS: tuple[str, ...] = _env_csv(
    "API_INGESTION_ACL_GROUPS",
    "employee",
    allow_empty=True,
)
API_INGESTION_REQUIRED_ROLES: tuple[str, ...] = _env_csv(
    "API_INGESTION_REQUIRED_ROLES",
    "rag_ingestor" if API_IDENTITY_MODE == "oidc" else "",
    allow_empty=True,
)

# Enterprise Phase 4 — content-free telemetry. Manual instrumentation is
# disabled by default, and content capture is an intentionally unsupported
# setting rather than an opt-in switch that could cross the data boundary.
OTEL_ENABLED: bool = _env_bool("OTEL_ENABLED", False)
OTEL_SERVICE_NAME: str = _env_non_blank(
    "OTEL_SERVICE_NAME",
    "enterprise-agentic-rag",
)
OTEL_SERVICE_VERSION: str = _env_non_blank(
    "OTEL_SERVICE_VERSION",
    "track-b-phase4-v1",
)
OTEL_EXPORTER_OTLP_ENDPOINT: str = _env_non_blank(
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "http://localhost:4317",
)
OTEL_EXPORTER_OTLP_INSECURE: bool = _env_bool(
    "OTEL_EXPORTER_OTLP_INSECURE",
    True,
)
OTEL_TRACE_SAMPLE_RATIO: float = _env_bounded_float(
    "OTEL_TRACE_SAMPLE_RATIO",
    1.0,
    minimum=0.0,
    maximum=1.0,
)
OTEL_CAPTURE_CONTENT: bool = _env_bool("OTEL_CAPTURE_CONTENT", False)
if OTEL_CAPTURE_CONTENT:
    raise ValueError(
        "OTEL_CAPTURE_CONTENT=true is unsupported because telemetry must remain "
        "content-free."
    )
STRUCTURED_LOGGING_ENABLED: bool = _env_bool(
    "STRUCTURED_LOGGING_ENABLED",
    False,
)
TELEMETRY_MAX_ATTRIBUTE_CHARS: int = _env_positive_int(
    "TELEMETRY_MAX_ATTRIBUTE_CHARS",
    256,
)
API_FEEDBACK_DIR: str = _env_non_blank(
    "API_FEEDBACK_DIR",
    ".cache/api/feedback",
)
API_FEEDBACK_ENABLED: bool = _env_bool("API_FEEDBACK_ENABLED", False)
API_FEEDBACK_MAX_RECORDS: int = _env_positive_int(
    "API_FEEDBACK_MAX_RECORDS",
    10_000,
)
API_FEEDBACK_MAX_AGE_DAYS: int = _env_positive_int(
    "API_FEEDBACK_MAX_AGE_DAYS",
    90,
)
