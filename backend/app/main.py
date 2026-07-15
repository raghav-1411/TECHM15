"""
LexGuard AI — FastAPI application factory.

``create_app()`` is the single entry point.  It:
  1. Mounts the CORS middleware (origins from ``Settings``).
  2. Registers global exception handlers.
  3. Mounts all routers under ``/api/v1``.
  4. Wires startup/shutdown lifespan hooks for lazy clients and resident models.

Architecture layer: api/ → workflows/ → agents/ → domain modules → db/
(Never skip two layers.)

Secrets: sourced only via ``get_settings()``; credentials are never logged.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.config import get_settings
from app.db.clients import close_neo4j_driver, close_qdrant_client
from app.services.embedding import ModelUnavailable, get_embedding_service
from app.services.nli import get_nli_service

logger = logging.getLogger(__name__)


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Startup: open lazy clients and optionally pre-load resident models.
    Shutdown: close Neo4j / Qdrant sessions.
    """
    settings = get_settings()

    # Pre-load embedding model (non-fatal: logs warning on failure)
    try:
        get_embedding_service().load()
    except ModelUnavailable as exc:
        logger.warning("Embedding model not loaded at startup: %s", exc)

    # Pre-load NLI model (non-fatal: local backend only; Claude is stateless)
    try:
        get_nli_service().load()
    except ModelUnavailable as exc:
        logger.warning("NLI model not loaded at startup: %s", exc)

    logger.info("LexGuard AI started (DATABASE_URL=%s)", settings.DATABASE_URL)

    yield  # application is running

    # Shutdown
    close_neo4j_driver()
    close_qdrant_client()
    logger.info("LexGuard AI shut down cleanly.")


# ── Application factory ───────────────────────────────────────────────────────

def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="LexGuard AI",
        description=(
            "Enterprise Contract & SOW Risk Analyzer — "
            "hybrid neuro-symbolic platform for legal document analysis."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    # ── CORS ──────────────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Exception handlers ────────────────────────────────────────────────────

    @app.exception_handler(ModelUnavailable)
    async def _model_unavailable_handler(
        request: Request, exc: ModelUnavailable
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "error": "model_unavailable"},
        )

    @app.exception_handler(ValidationError)
    async def _validation_error_handler(
        request: Request, exc: ValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": exc.errors(), "error": "validation_error"},
        )

    @app.exception_handler(NotImplementedError)
    async def _not_implemented_handler(
        request: Request, exc: NotImplementedError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=501,
            content={
                "detail": str(exc) or "Not implemented",
                "error": "not_implemented",
            },
        )

    # ── Routers ───────────────────────────────────────────────────────────────
    from app.api.health import router as health_router
    from app.api.documents import router as documents_router
    from app.api.dependencies import router as dependencies_router
    from app.api.families import router as families_router
    from app.api.compliance import router as compliance_router
    from app.api.redlines import router as redlines_router
    from app.api.citations import router as citations_router

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(dependencies_router, prefix="/api/v1")
    app.include_router(families_router, prefix="/api/v1")
    app.include_router(compliance_router, prefix="/api/v1")
    app.include_router(redlines_router, prefix="/api/v1")
    app.include_router(citations_router, prefix="/api/v1")

    return app


# ── ASGI entry point ──────────────────────────────────────────────────────────
# Usage: uvicorn app.main:app --reload --port 8000

app = create_app()
