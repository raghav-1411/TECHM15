"""
Citations & evidence grounding API router.

Routes
------
GET /api/v1/citations/{kind}/{id}  — resolve a finding/redline/clause id to
                                      its exact page/char span and section
                                      breadcrumb.

This router is read-only: it resolves records already written by
``app.agents.citation_agent``. It never sets ``grounding_verified``.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agents import citation_agent
from app.config import get_settings
from app.schemas.citation import CitationResponse

router = APIRouter(prefix="/citations", tags=["citations"])


def _get_db_session():
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False}
        if "sqlite" in settings.DATABASE_URL
        else {},
    )
    Session = sessionmaker(bind=engine)
    return Session()


@router.get("/{kind}/{obj_id}", response_model=CitationResponse)
def get_citation(kind: Literal["finding", "redline", "clause"], obj_id: str) -> CitationResponse:
    db = _get_db_session()
    try:
        result = citation_agent.resolve_citation(kind, obj_id, db)
        if result is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "CITATION_NOT_FOUND",
                        "type": "not_found",
                        "message": f"No {kind} found with id '{obj_id}'.",
                    }
                },
            )
        return result
    finally:
        db.close()
