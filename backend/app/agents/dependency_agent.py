"""
Dependency agent for P2: Clause Dependency Detection.

This agent is the LangGraph-compatible node that runs
``DependencyResolver.run()`` within the supervisor topology.

Wire-up: parse → graph_builder → dependency → …

The agent receives a ``ReviewState`` dict and returns an updated copy with
the dependency result fields populated.

INVARIANT: This agent never calls the LLM API directly.
           It delegates to DependencyResolver which delegates to the shared
           NLI service (via nli_adapter).
           Citation.verified / Finding.grounding_verified are NEVER set here.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from app.config import get_settings
from app.graph.dependency import DependencyResolver, DependencyResult

logger = logging.getLogger(__name__)


def dependency_agent(state: Dict[str, Any]) -> Dict[str, Any]:
    """
    LangGraph node: run P2 dependency detection for the document in state.

    Reads from state:
      - ``document_id``       (str) — required
      - ``db``                (Session) — required
      - ``driver``            (Any | None) — optional Neo4j driver
      - ``nli_backend``       (str | None) — optional per-run override
      - ``force``             (bool) — default False

    Writes to state:
      - ``dependency_result``       (DependencyResult | None)
      - ``dependency_error``        (str | None) — set on failure

    Returns the updated state dict.
    """
    settings = get_settings()

    if not settings.P2_DEPENDENCY_DETECTION:
        logger.info("P2_DEPENDENCY_DETECTION=false; dependency agent skipped")
        state["dependency_result"] = None
        state["dependency_error"] = "P2_DEPENDENCY_DETECTION is disabled"
        return state

    document_id: Optional[str] = state.get("document_id")
    if not document_id:
        logger.error("dependency_agent: document_id not in state")
        state["dependency_result"] = None
        state["dependency_error"] = "document_id not found in state"
        return state

    db = state.get("db")
    if db is None:
        logger.error("dependency_agent: db session not in state")
        state["dependency_result"] = None
        state["dependency_error"] = "db session not in state"
        return state

    driver = state.get("driver")
    nli_backend: Optional[str] = state.get("nli_backend")
    force: bool = bool(state.get("force", False))

    resolver = DependencyResolver(nli_backend_override=nli_backend)

    try:
        result: DependencyResult = resolver.run(
            document_id=document_id,
            db=db,
            driver=driver,
            force=force,
        )
        state["dependency_result"] = result
        state["dependency_error"] = None
        logger.info(
            "dependency_agent: completed for %s — %d edges, is_dag=%s",
            document_id,
            len(result.edge_ids),
            result.is_dag,
        )
    except Exception as exc:
        logger.exception("dependency_agent: unexpected error for %s", document_id)
        state["dependency_result"] = None
        state["dependency_error"] = str(exc)

    return state
