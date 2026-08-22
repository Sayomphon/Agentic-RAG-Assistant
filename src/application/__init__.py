"""Public application-layer contracts shared by every presentation adapter."""

from src.application.models import (
    Citation,
    QueryCommand,
    QueryEvent,
    QueryResult,
    RetrievalRuntimeStatus,
    RetrievalSummary,
)
from src.application.service import (
    ApplicationResultError,
    RagApplicationService,
    build_application_service,
)

__all__ = [
    "ApplicationResultError",
    "Citation",
    "QueryCommand",
    "QueryEvent",
    "QueryResult",
    "RagApplicationService",
    "RetrievalRuntimeStatus",
    "RetrievalSummary",
    "build_application_service",
]
