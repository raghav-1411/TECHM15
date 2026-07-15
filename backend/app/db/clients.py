"""
Lazy/optional client factories for Neo4j and Qdrant.

Both clients are gated by feature flags in Settings:
  - ``USE_NEO4J=true``  → open a Neo4j Driver
  - ``USE_QDRANT=true`` → open a Qdrant client

When a flag is ``false`` (or the service is unreachable), the factory
returns ``None`` so the backend boots successfully on SQLite alone.
"""
from __future__ import annotations

import logging
from typing import Optional

from app.config import get_settings

logger = logging.getLogger(__name__)

# Optional lazy imports — avoid hard import errors when drivers are absent
try:
    from neo4j import GraphDatabase, Driver as Neo4jDriver  # type: ignore[import]
    _NEO4J_AVAILABLE = True
except ImportError:
    _NEO4J_AVAILABLE = False
    Neo4jDriver = None  # type: ignore[assignment, misc]

try:
    from qdrant_client import QdrantClient  # type: ignore[import]
    _QDRANT_AVAILABLE = True
except ImportError:
    _QDRANT_AVAILABLE = False
    QdrantClient = None  # type: ignore[assignment, misc]


# ── Neo4j ─────────────────────────────────────────────────────────────────────

_neo4j_driver: Optional[object] = None


def get_neo4j_driver() -> Optional[object]:
    """
    Return the singleton Neo4j Driver, or ``None`` if Neo4j is disabled /
    unreachable.

    The driver is opened lazily on first call and reused thereafter.
    Never raises — logs a warning and returns ``None`` on failure.
    """
    global _neo4j_driver

    settings = get_settings()
    if not settings.USE_NEO4J:
        return None
    if _neo4j_driver is not None:
        return _neo4j_driver

    if not _NEO4J_AVAILABLE:
        logger.warning("neo4j package not installed; Neo4j disabled.")
        return None

    try:
        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        )
        # Smoke-test connectivity (non-fatal)
        driver.verify_connectivity()
        _neo4j_driver = driver
        logger.info("Neo4j driver connected to %s", settings.NEO4J_URI)
    except Exception as exc:
        logger.warning("Neo4j unreachable (%s); running without graph store.", exc)
        _neo4j_driver = None

    return _neo4j_driver


def close_neo4j_driver() -> None:
    """Close the Neo4j driver on application shutdown."""
    global _neo4j_driver
    if _neo4j_driver is not None:
        try:
            _neo4j_driver.close()  # type: ignore[union-attr]
        except Exception:
            pass
        _neo4j_driver = None


# ── Qdrant ────────────────────────────────────────────────────────────────────

_qdrant_client: Optional[object] = None


def get_qdrant_client() -> Optional[object]:
    """
    Return the singleton Qdrant client, or ``None`` if Qdrant is disabled /
    unreachable.

    Never raises — logs a warning and returns ``None`` on failure.
    """
    global _qdrant_client

    settings = get_settings()
    if not settings.USE_QDRANT:
        return None
    if _qdrant_client is not None:
        return _qdrant_client

    if not _QDRANT_AVAILABLE:
        logger.warning("qdrant-client package not installed; Qdrant disabled.")
        return None

    try:
        client = QdrantClient(url=settings.QDRANT_URL)
        # Quick connectivity check
        client.get_collections()
        _qdrant_client = client
        logger.info("Qdrant client connected to %s", settings.QDRANT_URL)
    except Exception as exc:
        logger.warning("Qdrant unreachable (%s); running without vector store.", exc)
        _qdrant_client = None

    return _qdrant_client


def close_qdrant_client() -> None:
    """Close the Qdrant client on application shutdown."""
    global _qdrant_client
    if _qdrant_client is not None:
        try:
            _qdrant_client.close()  # type: ignore[union-attr]
        except Exception:
            pass
        _qdrant_client = None


# ── Health probes ─────────────────────────────────────────────────────────────

def neo4j_is_healthy() -> bool:
    """Return ``True`` if Neo4j is enabled and responsive."""
    driver = get_neo4j_driver()
    if driver is None:
        return False
    try:
        with driver.session() as session:  # type: ignore[union-attr]
            session.run("RETURN 1").single()
        return True
    except Exception:
        return False


def qdrant_is_healthy() -> bool:
    """Return ``True`` if Qdrant is enabled and responsive."""
    client = get_qdrant_client()
    if client is None:
        return False
    try:
        client.get_collections()  # type: ignore[union-attr]
        return True
    except Exception:
        return False
