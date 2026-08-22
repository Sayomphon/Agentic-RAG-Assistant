"""FastAPI application factory for Enterprise Phase 3."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import APIRouter, Depends, FastAPI, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.application import QueryCommand, QueryResult, RagApplicationService
from src.application.service import build_application_service
from src.api.context import (
    RequestContextMiddleware,
    current_request_id,
    current_trace_id,
)
from src.api.dependencies import (
    ApiDependencies,
    IdentityProvider,
    adapt_identity_provider,
    build_identity_provider,
    get_dependencies,
    get_trusted_identity,
)
from src.api.errors import ApiError, install_exception_handlers
from src.api.jobs import (
    IngestionJob,
    IngestionJobManager,
    IngestionQueueFull,
    build_ingestion_job_manager,
)
from src.api.schemas import (
    CitationResponse,
    ErrorResponse,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    IngestionJobRequest,
    IngestionJobResponse,
    QueryRequest,
    QueryResponse,
    RetrievalResponse,
)
from src.api.settings import ApiSettings
from src.api.security import SecurityHeadersMiddleware
from src.api.runtime import QueryRuntime, QueryRuntimeSettings, principal_key
from src.config import openai_credential_configured
from src.observability.logging import configure_structured_logging
from src.observability.tracing import TraceSettings, TracingRuntime, current_tracing
from src.evaluation.feedback import (
    FeedbackAlreadySubmitted,
    FeedbackStore,
    FeedbackTraceNotOwned,
    build_feedback_store,
)
from src.security import IdentityContext


def _has_required_role(
    identity: IdentityContext,
    required_roles: tuple[str, ...],
) -> bool:
    """Return whether identity has at least one server-required role."""
    return not required_roles or bool(set(identity.roles) & set(required_roles))


def _query_response(result: QueryResult) -> QueryResponse:
    """Map an application result without exposing snippets or raw state."""
    return QueryResponse(
        request_id=current_request_id(),
        trace_id=current_trace_id(),
        conversation_id=result.conversation_id,
        answer=result.answer,
        route=result.route,  # type: ignore[arg-type]
        citations=[
            CitationResponse(
                title=citation.title,
                document_id=citation.document_id,
                document_version=citation.document_version,
                source_uri=citation.source_uri,
            )
            for citation in result.citations
        ],
        retrieval=RetrievalResponse(
            mode=result.retrieval.mode,  # type: ignore[arg-type]
            attempts=result.retrieval.attempts,
            fallback=result.retrieval.fallback,
        ),
    )


def _ingestion_job_response(job: IngestionJob) -> IngestionJobResponse:
    """Map internal job state without exposing a resolved filesystem path."""
    return IngestionJobResponse(
        job_id=job.job_id,
        source=job.source,
        tenant_id=job.tenant_id,
        submitted_by=job.submitted_by,
        dry_run=job.dry_run,
        status=job.status,  # type: ignore[arg-type]
        submitted_at=job.submitted_at,
        started_at=job.started_at,
        ended_at=job.ended_at,
        counts=dict(job.counts),
        error_code=job.error_code,
        error_summary=job.error_summary,
        config_version=job.config_version,
    )


def _api_router(settings: ApiSettings, *, feedback_enabled: bool) -> APIRouter:
    """Build versioned and operational endpoints for one settings object."""
    router = APIRouter()

    @router.post(
        "/v1/query",
        response_model=QueryResponse,
        responses={
            401: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
            504: {"model": ErrorResponse},
        },
    )
    async def query(
        request: Request,
        body: QueryRequest,
        dependencies: ApiDependencies = Depends(get_dependencies),
        identity: IdentityContext | None = Depends(get_trusted_identity),
    ) -> QueryResponse:
        """Execute one bounded query through the shared application service."""
        mode = body.retrieval.mode
        if (
            len(body.query) > settings.max_query_chars
            or (
                body.conversation_id is not None
                and len(body.conversation_id) > settings.max_conversation_id_chars
            )
            or body.retrieval.top_k > settings.max_top_k
        ):
            dependencies.query_runtime.metrics.record_security("resource_limit")
            raise ApiError(
                status_code=422,
                code="INVALID_REQUEST",
                message="The request exceeds a configured resource limit.",
                retryable=False,
            )
        if mode not in settings.allowed_search_modes:
            dependencies.query_runtime.metrics.record_security("mode_rejected")
            raise ApiError(
                status_code=422,
                code="RETRIEVAL_MODE_NOT_ALLOWED",
                message="The requested retrieval mode is not enabled.",
                retryable=False,
            )
        if mode == "enterprise" and identity is None:
            dependencies.query_runtime.metrics.record_security(
                "authentication_required"
            )
            raise ApiError(
                status_code=401,
                code="AUTHENTICATION_REQUIRED",
                message="A trusted identity is required for protected retrieval.",
                retryable=False,
            )
        command = QueryCommand(
            query=body.query,
            conversation_id=body.conversation_id,
            mode=mode,
            top_k=body.retrieval.top_k,
            identity=identity if mode == "enterprise" else None,
        )
        request_principal = principal_key(
            identity,
            request.client.host if request.client else "unknown",
        )
        result = await dependencies.query_runtime.execute(
            command,
            principal=request_principal,
            tenant_id=identity.tenant_id if identity else None,
        )
        if feedback_enabled:
            dependencies.feedback_store.register_trace(
                current_trace_id(),
                request_principal,
                route=result.route,
                retrieval_mode=result.retrieval.mode,
            )
        return _query_response(result)

    @router.post(
        "/v1/feedback",
        response_model=FeedbackResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            401: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            409: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
        },
    )
    async def submit_feedback(
        body: FeedbackRequest,
        dependencies: ApiDependencies = Depends(get_dependencies),
        identity: IdentityContext | None = Depends(get_trusted_identity),
    ) -> FeedbackResponse:
        """Persist one content-free event for a trace owned by the caller."""
        if not feedback_enabled:
            raise ApiError(
                status_code=404,
                code="FEEDBACK_DISABLED",
                message="Feedback collection is not enabled.",
                retryable=False,
            )
        if identity is None:
            dependencies.query_runtime.metrics.record_security(
                "authentication_required"
            )
            raise ApiError(
                status_code=401,
                code="AUTHENTICATION_REQUIRED",
                message="A trusted identity is required for feedback.",
                retryable=False,
            )
        tracing = current_tracing()
        with tracing.span("rag.feedback.submit"):
            try:
                record = dependencies.feedback_store.submit(
                    trace_id=body.trace_id,
                    principal_hash=principal_key(identity, "unknown"),
                    rating=body.rating,
                    reason_code=body.reason_code,
                )
            except FeedbackTraceNotOwned as exc:
                raise ApiError(
                    status_code=404,
                    code="FEEDBACK_TRACE_NOT_FOUND",
                    message="The feedback trace was not found.",
                    retryable=False,
                ) from exc
            except FeedbackAlreadySubmitted as exc:
                raise ApiError(
                    status_code=409,
                    code="FEEDBACK_ALREADY_SUBMITTED",
                    message="Feedback was already submitted for this trace.",
                    retryable=False,
                ) from exc
        return FeedbackResponse(
            feedback_id=record.feedback_id,
            trace_id=record.trace_id,
            rating=record.rating,  # type: ignore[arg-type]
            reason_code=record.reason_code,
            route=record.route,  # type: ignore[arg-type]
            retrieval_mode=record.retrieval_mode,  # type: ignore[arg-type]
            submitted_at=record.submitted_at,  # type: ignore[arg-type]
        )

    @router.post(
        "/v1/ingestion/jobs",
        response_model=IngestionJobResponse,
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            401: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def submit_ingestion_job(
        body: IngestionJobRequest,
        dependencies: ApiDependencies = Depends(get_dependencies),
        identity: IdentityContext | None = Depends(get_trusted_identity),
    ) -> IngestionJobResponse:
        """Submit one validated local source under trusted tenant policy."""
        if identity is None:
            raise ApiError(
                status_code=401,
                code="AUTHENTICATION_REQUIRED",
                message="A trusted identity is required for ingestion.",
                retryable=False,
            )
        if not _has_required_role(identity, settings.ingestion_required_roles):
            raise ApiError(
                status_code=403,
                code="AUTHORIZATION_DENIED",
                message="The authenticated identity cannot perform this operation.",
                retryable=False,
            )
        try:
            job = dependencies.ingestion_jobs.submit(
                source=body.source,
                tenant_id=identity.tenant_id,
                submitted_by=identity.user_id,
                dry_run=body.dry_run,
            )
        except IngestionQueueFull as exc:
            raise ApiError(
                status_code=503,
                code="INGESTION_QUEUE_FULL",
                message="The ingestion queue cannot accept another job.",
                retryable=True,
            ) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise ApiError(
                status_code=422,
                code="INVALID_INGESTION_SOURCE",
                message="The ingestion source is invalid or unavailable.",
                retryable=False,
            ) from exc
        return _ingestion_job_response(job)

    @router.get(
        "/v1/ingestion/jobs/{job_id}",
        response_model=IngestionJobResponse,
        responses={
            401: {"model": ErrorResponse},
            403: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
        },
    )
    async def get_ingestion_job(
        job_id: str,
        dependencies: ApiDependencies = Depends(get_dependencies),
        identity: IdentityContext | None = Depends(get_trusted_identity),
    ) -> IngestionJobResponse:
        """Return only a job submitted by the same trusted principal."""
        if identity is None:
            raise ApiError(
                status_code=401,
                code="AUTHENTICATION_REQUIRED",
                message="A trusted identity is required for ingestion.",
                retryable=False,
            )
        if not _has_required_role(identity, settings.ingestion_required_roles):
            raise ApiError(
                status_code=403,
                code="AUTHORIZATION_DENIED",
                message="The authenticated identity cannot perform this operation.",
                retryable=False,
            )
        try:
            job = dependencies.ingestion_jobs.get(job_id)
        except (FileNotFoundError, ValueError):
            job = None
        if (
            job is None
            or job.tenant_id != identity.tenant_id
            or job.submitted_by != identity.user_id
        ):
            raise ApiError(
                status_code=404,
                code="INGESTION_JOB_NOT_FOUND",
                message="The ingestion job was not found.",
                retryable=False,
            )
        return _ingestion_job_response(job)

    @router.get("/health/live", response_model=HealthResponse)
    async def live() -> HealthResponse:
        """Return liveness without touching a provider or retrieval backend."""
        return HealthResponse(status="ok", checks={"process": "serving"})

    @router.get(
        "/health/ready",
        response_model=HealthResponse,
        responses={503: {"model": ErrorResponse}},
    )
    async def ready(
        dependencies: ApiDependencies = Depends(get_dependencies),
    ) -> HealthResponse:
        """Check local configuration and the default retrieval runtime."""
        credential_configured = openai_credential_configured()
        checks = {
            "application": "ready",
            "credential": "configured" if credential_configured else "missing",
            "identity": "not_required",
            "retrieval": "unknown",
        }
        ready_state = credential_configured
        if settings.default_search_mode == "enterprise":
            identity_ready = dependencies.identity_provider.ready()
            checks["identity"] = "configured" if identity_ready else "missing"
            ready_state = ready_state and identity_ready
        if ready_state:
            runtime = await run_in_threadpool(
                dependencies.service.prepare_retriever,
                settings.default_search_mode,
            )
            checks["retrieval"] = "ready" if runtime.available else "unavailable"
            ready_state = ready_state and runtime.available
        else:
            checks["retrieval"] = "not_checked"
        response = HealthResponse(
            status="ok" if ready_state else "not_ready",
            checks=checks,
        )
        if not ready_state:
            raise ApiError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="SERVICE_NOT_READY",
                message="The service has not completed readiness requirements.",
                retryable=True,
            )
        return response

    @router.get(
        "/metrics",
        response_class=PlainTextResponse,
        include_in_schema=True,
    )
    async def metrics(
        dependencies: ApiDependencies = Depends(get_dependencies),
    ) -> PlainTextResponse:
        """Expose a minimal content-free metric until Phase 4 instrumentation."""
        return PlainTextResponse(
            dependencies.query_runtime.metrics.render_prometheus(
                circuit_state=dependencies.query_runtime.circuit_breaker.state,
            ),
            media_type="text/plain; version=0.0.4",
        )

    return router


def create_app(
    *,
    service: RagApplicationService | None = None,
    identity_provider: IdentityProvider | None = None,
    settings: ApiSettings | None = None,
    query_runtime: QueryRuntime | None = None,
    ingestion_jobs: IngestionJobManager | None = None,
    tracing_runtime: TracingRuntime | None = None,
    feedback_store: FeedbackStore | None = None,
    feedback_enabled: bool | None = None,
) -> FastAPI:
    """Create one dependency-injected FastAPI application.

    Args:
        service: Shared RAG application service; built lazily when omitted.
        identity_provider: Trusted identity source; selected from settings when omitted.
        settings: Validated deployment settings; central config is used when omitted.
        query_runtime: Bounded execution policy; central config is used when omitted.
        ingestion_jobs: Bounded background ingestion manager; built when omitted.
        tracing_runtime: Optional process-local manual tracing runtime.
        feedback_store: Content-free feedback store; central config is used when omitted.
        feedback_enabled: Explicit feedback-collection switch for this deployment.

    Returns:
        A configured FastAPI application with versioned and operational routes.
    """
    resolved_settings = settings or ApiSettings.from_config()
    if feedback_enabled is None:
        from src.config import API_FEEDBACK_ENABLED

        feedback_enabled = API_FEEDBACK_ENABLED
    resolved_tracing = tracing_runtime or TracingRuntime(TraceSettings.from_config())
    from src.config import STRUCTURED_LOGGING_ENABLED, TELEMETRY_MAX_ATTRIBUTE_CHARS

    configure_structured_logging(
        enabled=STRUCTURED_LOGGING_ENABLED,
        max_chars=TELEMETRY_MAX_ATTRIBUTE_CHARS,
    )
    resolved_service = service or build_application_service()
    resolved_query_runtime = query_runtime or QueryRuntime(
        resolved_service,
        settings=QueryRuntimeSettings.from_config(),
    )
    dependencies = ApiDependencies(
        service=resolved_service,
        identity_provider=adapt_identity_provider(
            identity_provider or build_identity_provider(resolved_settings)
        ),
        query_runtime=resolved_query_runtime,
        ingestion_jobs=(
            ingestion_jobs
            or build_ingestion_job_manager(resolved_query_runtime.metrics)
        ),
        feedback_store=feedback_store or build_feedback_store(),
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Install and release process-scoped dependencies without provider warmup."""
        application.state.dependencies = dependencies
        application.state.started = True
        dependencies.ingestion_jobs.recover_interrupted()
        try:
            yield
        finally:
            application.state.started = False
            dependencies.ingestion_jobs.close()
            dependencies.query_runtime.close()
            resolved_tracing.shutdown()

    application = FastAPI(
        title="Enterprise Agentic RAG API",
        version="1.0.0",
        docs_url="/docs" if resolved_settings.environment == "development" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.state.dependencies = dependencies
    application.state.started = False
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(resolved_settings.trusted_hosts),
        www_redirect=False,
    )
    application.add_middleware(
        SecurityHeadersMiddleware,
        production=resolved_settings.environment == "production",
    )
    # Context remains outermost so even rejected Host headers receive a safe
    # server request ID for incident correlation.
    application.add_middleware(RequestContextMiddleware, tracing=resolved_tracing)
    install_exception_handlers(application)
    application.include_router(
        _api_router(resolved_settings, feedback_enabled=feedback_enabled)
    )
    return application
