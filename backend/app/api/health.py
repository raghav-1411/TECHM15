"""
Health endpoint for the Foundations layer.

``GET /api/v1/health/foundations``
Returns a JSON object with four readiness booleans, each probed lazily:

  {
    "neo4j":    bool,   // true iff USE_NEO4J=true and driver is responsive
    "qdrant":   bool,   // true iff USE_QDRANT=true and collection is reachable
    "embedding": bool,  // true iff EmbeddingService model is loaded
    "nli":      bool    // true iff NLIService backend is ready
  }

``false`` on any component means it is disabled or unreachable — it does NOT
crash the server.  Backend always boots on SQLite alone.
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.db.clients import neo4j_is_healthy, qdrant_is_healthy
from app.services.embedding import get_embedding_service
from app.services.nli import get_nli_service

router = APIRouter(prefix="/health", tags=["health"])


class FoundationsHealth(BaseModel):
    neo4j: bool
    qdrant: bool
    embedding: bool
    nli: bool


@router.get(
    "/foundations",
    response_model=FoundationsHealth,
    summary="Foundations layer readiness",
    description=(
        "Returns readiness booleans for Neo4j, Qdrant, EmbeddingService, and NLIService. "
        "'false' means the component is disabled or unreachable — not a server error."
    ),
)
async def foundations_health() -> FoundationsHealth:
    return FoundationsHealth(
        neo4j=neo4j_is_healthy(),
        qdrant=qdrant_is_healthy(),
        embedding=get_embedding_service().is_ready(),
        nli=get_nli_service().is_ready(),
    )
