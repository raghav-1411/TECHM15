"""
Priority resolver for P3: Cross-Document Alignment.

``resolve(edges, role_labels) -> list[PriorityResolution]``

Deterministic priority rules — NO model in the loop.

Priority hierarchy (highest → lowest):
  SOW_OVERRIDE > SOW_INHERIT > LATEST_AMENDMENT > BASE_MSA

Rules:
  1. SOW_OVERRIDE: SOW clause OVERRIDES MSA clause
     → priority=high, supersedes MSA clause
  2. LATEST_AMENDMENT: amendment clause AMENDS base MSA/SOW
     → sort by effective date, pick latest, demote earlier amendments
  3. SOW_INHERIT: SOW clause GOVERNED_BY MSA clause
     → priority=normal, SOW inherits MSA obligation
  4. BASE_MSA: fallback — MSA clause with no SOW counterpart
     → priority=normal

INVARIANT: This module NEVER calls the LLM API.
           nli_score is NEVER used to determine priority.
           Priority is solely a function of document role + relationship type + amendment date.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import date
from typing import Dict, List, Optional

from app.constants import Priority, ResolutionRule
from app.schemas.family import AlignmentEdgeSchema, PriorityResolutionSchema, RoleLabel

logger = logging.getLogger(__name__)


# ── Date parsing (stdlib re + datetime) ──────────────────────────────────────

_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_LONGFORM_DATE = re.compile(
    r"(\w+)\s+(\d{1,2}),?\s+(\d{4})", re.IGNORECASE
)


def _parse_date(date_str: Optional[str]) -> Optional[date]:
    """Parse a date string into a date object (best-effort, stdlib only)."""
    if not date_str:
        return None

    m = _ISO_DATE.search(date_str)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    m = _LONGFORM_DATE.search(date_str)
    if m:
        month_name = m.group(1).lower()
        month = _MONTH_NAMES.get(month_name)
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(2)))
            except ValueError:
                pass

    return None


# ── Priority resolver ─────────────────────────────────────────────────────────

def resolve(
    edges: List[AlignmentEdgeSchema],
    role_labels: List[RoleLabel],
) -> List[PriorityResolutionSchema]:
    """
    Apply deterministic priority rules to a set of alignment edges.

    Parameters
    ----------
    edges:
        All alignment edges produced by the relationship classifier.
    role_labels:
        Role labels for all documents in the family.

    Returns
    -------
    list[PriorityResolution]
        One resolution record per edge that has a deterministic priority outcome.
        Each record carries a human-readable rationale.

    Invariant: nli_score from any edge is NEVER consulted here.
    """
    # Build role map: document_id → RoleLabel
    role_map: Dict[str, RoleLabel] = {rl.document_id: rl for rl in role_labels}

    resolutions: List[PriorityResolutionSchema] = []

    # Group AMENDS edges by target_document_id for amendment-chain resolution
    amends_chains: Dict[str, List[AlignmentEdgeSchema]] = {}
    for edge in edges:
        if edge.edge_type == "AMENDS":
            target_doc = edge.target_document_id or ""
            amends_chains.setdefault(target_doc, []).append(edge)

    # Resolve AMENDS chains: select latest amendment by effective date
    resolved_amendment_edge_ids: set[str] = set()
    for target_doc_id, amend_edges in amends_chains.items():
        if len(amend_edges) <= 1:
            continue  # no chain to resolve

        # Sort by amendment effective date descending (latest first)
        def _edge_date(e: AlignmentEdgeSchema) -> date:
            src_role = role_map.get(e.source_document_id)
            date_str = src_role.amendment_effective_date if src_role else None
            return _parse_date(date_str) or date(1970, 1, 1)

        sorted_amends = sorted(amend_edges, key=_edge_date, reverse=True)
        winner = sorted_amends[0]
        superseded = sorted_amends[1:]

        winner_date = _edge_date(winner)
        for sup_edge in superseded:
            sup_date = _edge_date(sup_edge)
            resolutions.append(
                PriorityResolutionSchema(
                    resolution_id=str(uuid.uuid4()),
                    run_id=winner.run_id,
                    winning_clause_id=winner.source_clause_id,
                    superseded_clause_id=sup_edge.source_clause_id,
                    rule_applied=ResolutionRule.LATEST_AMENDMENT.value,
                    priority=Priority.NORMAL.value,
                    rationale=(
                        f"Amendment dated {winner_date} supersedes amendment dated {sup_date}. "
                        f"LATEST_AMENDMENT rule: most recent effective date takes precedence. "
                        f"nli_score is provenance only and was NOT used in this determination."
                    ),
                )
            )
            resolved_amendment_edge_ids.add(sup_edge.edge_id)

    # Resolve per-edge based on edge type and role context
    for edge in edges:
        src_role = role_map.get(edge.source_document_id)
        tgt_role = role_map.get(edge.target_document_id or "")

        src_role_val = src_role.role if src_role else "UNKNOWN"
        tgt_role_val = tgt_role.role if tgt_role else "UNKNOWN"

        if edge.edge_type == "OVERRIDES":
            # Rule 1: SOW_OVERRIDE — SOW takes precedence over MSA
            resolutions.append(
                PriorityResolutionSchema(
                    resolution_id=str(uuid.uuid4()),
                    run_id=edge.run_id,
                    winning_clause_id=edge.source_clause_id,
                    superseded_clause_id=edge.target_clause_id or "",
                    rule_applied=ResolutionRule.SOW_OVERRIDE.value,
                    priority=Priority.HIGH.value,
                    rationale=(
                        f"{src_role_val} clause explicitly overrides {tgt_role_val} clause. "
                        f"SOW_OVERRIDE rule: specific SOW terms supersede general MSA terms. "
                        f"Lexical trigger: {edge.lexical_trigger or 'none'}. "
                        f"nli_score={edge.nli_score} is provenance only — not used for priority."
                    ),
                )
            )

        elif edge.edge_type == "GOVERNED_BY":
            # Rule 3: SOW_INHERIT — SOW clause inherits MSA obligation
            resolutions.append(
                PriorityResolutionSchema(
                    resolution_id=str(uuid.uuid4()),
                    run_id=edge.run_id,
                    winning_clause_id=edge.target_clause_id or "",  # MSA is the authority
                    superseded_clause_id=edge.source_clause_id,  # SOW inherits from MSA
                    rule_applied=ResolutionRule.SOW_INHERIT.value,
                    priority=Priority.NORMAL.value,
                    rationale=(
                        f"{src_role_val} clause is governed by {tgt_role_val} clause. "
                        f"SOW_INHERIT rule: SOW obligation flows from MSA base terms. "
                        f"nli_score={edge.nli_score} is provenance only — not used for priority."
                    ),
                )
            )

        elif edge.edge_type == "AMENDS":
            if edge.edge_id not in resolved_amendment_edge_ids:
                # Single amendment (no chain) — use LATEST_AMENDMENT rule
                resolutions.append(
                    PriorityResolutionSchema(
                        resolution_id=str(uuid.uuid4()),
                        run_id=edge.run_id,
                        winning_clause_id=edge.source_clause_id,  # amendment wins
                        superseded_clause_id=edge.target_clause_id or "",
                        rule_applied=ResolutionRule.LATEST_AMENDMENT.value,
                        priority=Priority.NORMAL.value,
                        rationale=(
                            f"Amendment ({src_role_val}) modifies base clause ({tgt_role_val}). "
                            f"LATEST_AMENDMENT rule: amendment terms supersede base terms. "
                            f"Effective date: "
                            f"{(src_role.amendment_effective_date if src_role else None) or 'unknown'}. "
                            f"nli_score={edge.nli_score} is provenance only — not used for priority."
                        ),
                    )
                )

        elif edge.edge_type == "CONTAINS_EXHIBIT":
            # Exhibit reference gap — no priority resolution needed
            pass

    logger.info(
        "Priority resolver: %d resolutions from %d edges",
        len(resolutions),
        len(edges),
    )
    return resolutions
