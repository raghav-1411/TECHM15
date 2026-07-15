"""
Completeness gate for P3: Cross-Document Alignment.

``check(family_clauses, family_members, family_id, run_id, db) -> GateResult``

Resolves every referenced exhibit/schedule to a present family member.
For each unresolved reference:
  - Runs BLAST_RADIUS to enumerate all dependent clauses
  - Marks them UNEVALUABLE
  - Emits an EvidenceGap with verbatim missing_document_ref
  - Records a CONTAINS_EXHIBIT gap edge

FAILS CLOSED: the affected subgraph does NOT proceed to Stage 3.
No content is inferred for the missing document.

INVARIANT: This module NEVER calls the LLM API.
           BLAST_RADIUS is a deterministic graph traversal.
           No content is ever inferred for missing documents.
"""
from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Set

from app.config import get_settings
from app.schemas.family import EvidenceGapSchema, GateResult

logger = logging.getLogger(__name__)


# ── Exhibit reference grammar ─────────────────────────────────────────────────

_EXHIBIT_PATTERNS = [
    re.compile(r"\bExhibit\s+([A-Z](?:\s*[-–]\s*\w+)*)\b", re.IGNORECASE),
    re.compile(r"\bSchedule\s+([A-Z0-9](?:\s*[-–]\s*\w+)*)\b", re.IGNORECASE),
    re.compile(r"\bAnnex\s+([A-Z0-9](?:\s*[-–]\s*\w+)*)\b", re.IGNORECASE),
    re.compile(r"\bAddendum\s+([A-Z0-9](?:\s*[-–]\s*\w+)*)\b", re.IGNORECASE),
    re.compile(r"\bAttachment\s+([A-Z0-9](?:\s*[-–]\s*\w+)*)\b", re.IGNORECASE),
]

# Longer exhibit names like "Exhibit C — Security Requirements"
_EXHIBIT_FULL_PATTERN = re.compile(
    r"\b(Exhibit|Schedule|Annex|Addendum|Attachment)\s+([A-Z0-9]+)"
    r"(?:\s*[—\-–]\s*([\w\s]+?))?(?=[,;.\)]|\s|$)",
    re.IGNORECASE | re.MULTILINE,
)


def _extract_exhibit_refs(text: str) -> List[str]:
    """
    Extract verbatim exhibit/schedule reference strings from clause text.

    Returns a list of verbatim reference strings (e.g. "Exhibit C",
    "Schedule A — Pricing", "Exhibit C — Security Requirements").
    """
    refs: List[str] = []
    for match in _EXHIBIT_FULL_PATTERN.finditer(text):
        label_type = match.group(1)
        label_id = match.group(2)
        label_name = match.group(3)
        if label_name:
            verbatim = f"{label_type} {label_id} — {label_name.strip()}"
        else:
            verbatim = f"{label_type} {label_id}"
        refs.append(verbatim)
    return refs


def _normalize_ref(ref: str) -> str:
    """
    Normalize a reference string for matching (lowercase, collapse separators).

    Filenames use underscores/hyphens where free text uses spaces or em-dashes
    (e.g. "Exhibit_A_Pricing.pdf" vs. "Exhibit A — Pricing"), so all of
    ``_``, ``-``, ``–``, ``—`` are folded to a single space before comparing.
    """
    normalized = re.sub(r"[_\-–—]+", " ", ref.strip().lower())
    return re.sub(r"\s+", " ", normalized).strip()


def _blast_radius(
    referencing_clause_id: str,
    all_edges: List[dict],
    all_clause_ids: Set[str],
) -> List[str]:
    """
    BFS/DFS over the dependency graph to find all clauses that depend on the
    referencing clause (direct + transitive).

    Parameters
    ----------
    referencing_clause_id:
        The clause that references the missing exhibit.
    all_edges:
        All P2 dependency edges for the family (source → target).
    all_clause_ids:
        All clause IDs in the family (for validation).

    Returns
    -------
    list[str]
        Complete set of dependent clause IDs (inclusive of the referencing clause).
    """
    # Build adjacency: target_id → list of source_clause_ids that depend on it
    # A clause "depends on" the referencing clause if there's a DEPENDS_ON or
    # EXPLICITLY_REFERENCES edge pointing to it.
    dependents: Dict[str, Set[str]] = {}
    for edge in all_edges:
        tgt = edge.get("target_id") or edge.get("target_clause_id")
        src = edge.get("source_clause_id")
        if tgt and src:
            dependents.setdefault(tgt, set()).add(src)

    # BFS from the referencing clause outward
    visited: Set[str] = {referencing_clause_id}
    queue = [referencing_clause_id]

    while queue:
        current = queue.pop(0)
        for dep_src in dependents.get(current, set()):
            if dep_src not in visited:
                visited.add(dep_src)
                queue.append(dep_src)

    return list(visited)


def check(
    family_clauses: List[dict],
    family_members: List[dict],
    family_id: str,
    run_id: str,
    dependency_edges: Optional[List[dict]] = None,
    db: Optional[Any] = None,
) -> GateResult:
    """
    Check that all referenced exhibits/schedules are present in the family.

    Parameters
    ----------
    family_clauses:
        All clauses from all documents in the family.
        Each dict: {id, document_id, text, page, char_start, char_end}.
    family_members:
        List of {document_id, filename, role} dicts for the family.
    family_id:
        Family identifier.
    run_id:
        Current alignment run ID.
    dependency_edges:
        Optional P2 edges to use for BLAST_RADIUS traversal.
    db:
        Not used directly; present for future persistence hook.

    Returns
    -------
    GateResult
        passed=True if all references are resolved.
        passed=False if any reference is unresolved (gate fails closed).
        gaps contains EvidenceGap entries for each unresolved reference.
        unevaluable_clause_ids contains all affected clause IDs.
    """
    settings = get_settings()

    if not settings.P3_COMPLETENESS_GATE_ENABLED:
        logger.warning(
            "P3_COMPLETENESS_GATE_ENABLED=false — completeness gate BYPASSED for family %s. "
            "This must NEVER be used in production.",
            family_id,
        )
        return GateResult(passed=True, gaps=[], unevaluable_clause_ids=[])

    # Build a set of "present" exhibit references from family member filenames
    # normalized for matching
    present_filenames: Set[str] = set()
    for member in family_members:
        filename = member.get("filename", "")
        present_filenames.add(_normalize_ref(filename))
        # Also match against the stem without extension
        stem = re.sub(r"\.[a-z]{2,5}$", "", filename, flags=re.IGNORECASE)
        present_filenames.add(_normalize_ref(stem))

    # Scan all clauses for exhibit references
    all_clause_ids: Set[str] = {c["id"] for c in family_clauses}
    dep_edges = dependency_edges or []

    gaps: List[EvidenceGapSchema] = []
    unevaluable_ids: Set[str] = set()

    # Track which missing refs we've already seen (one gap per unique missing ref)
    seen_missing: Dict[str, EvidenceGapSchema] = {}

    for clause in family_clauses:
        clause_id = clause["id"]
        text = clause.get("text", "")
        refs = _extract_exhibit_refs(text)

        for ref in refs:
            normalized = _normalize_ref(ref)

            # Check if this exhibit is present in the family
            matched = any(
                normalized in present_fn or present_fn in normalized
                for present_fn in present_filenames
            )
            if matched:
                continue  # exhibit is present — no gap

            # Missing exhibit — compute blast radius
            if normalized in seen_missing:
                # Already recorded this gap — just add to dependent IDs
                existing_gap = seen_missing[normalized]
                blast = _blast_radius(clause_id, dep_edges, all_clause_ids)
                existing_dep_ids = existing_gap.dependent_clause_ids or []
                merged = list(set(existing_dep_ids) | set(blast))
                seen_missing[normalized] = EvidenceGapSchema(
                    gap_id=existing_gap.gap_id,
                    family_id=family_id,
                    run_id=run_id,
                    missing_document_ref=ref,  # verbatim
                    referencing_clause_id=existing_gap.referencing_clause_id,
                    dependent_clause_ids=merged,
                    status="UNEVALUABLE",
                )
                unevaluable_ids.update(blast)
                continue

            blast = _blast_radius(clause_id, dep_edges, all_clause_ids)
            unevaluable_ids.update(blast)

            gap = EvidenceGapSchema(
                gap_id=str(uuid.uuid4()),
                family_id=family_id,
                run_id=run_id,
                missing_document_ref=ref,  # verbatim — never inferred
                referencing_clause_id=clause_id,
                dependent_clause_ids=blast,
                status="UNEVALUABLE",
            )
            seen_missing[normalized] = gap

            logger.warning(
                "Completeness gate: missing '%s' referenced in clause %s; "
                "%d dependent clauses marked UNEVALUABLE",
                ref,
                clause_id,
                len(blast),
            )

    gaps = list(seen_missing.values())
    passed = len(gaps) == 0

    if not passed:
        logger.warning(
            "Completeness gate FAILED for family %s: %d missing references, "
            "%d unevaluable clauses",
            family_id,
            len(gaps),
            len(unevaluable_ids),
        )
    else:
        logger.info("Completeness gate PASSED for family %s", family_id)

    return GateResult(
        passed=passed,
        gaps=gaps,
        unevaluable_clause_ids=list(unevaluable_ids),
    )
