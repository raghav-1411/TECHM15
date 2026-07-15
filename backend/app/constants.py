"""
Domain constants for LexGuard AI.

This module is the single source of truth for:
  - Graph node labels
  - Edge types (grouped by owning pipeline)
  - Domain enumerations

No other module may define these values independently.
"""
from __future__ import annotations

from enum import Enum


# ── Graph node labels ─────────────────────────────────────────────────────────

class NodeLabel(str, Enum):
    """Canonical Neo4j node labels."""
    DOCUMENT = "Document"
    SECTION = "Section"
    CLAUSE = "Clause"
    TAXONOMY_CATEGORY = "Taxonomy_Category"
    PLAYBOOK_RULE = "Playbook_Rule"
    STRUCTURED_TABLE = "Structured_Table"


# ── Edge types (ownership by pipeline) ────────────────────────────────────────

class P1EdgeType(str, Enum):
    """Edges created by Pipeline 1 (Clause Detection & Classification)."""
    HAS_SECTION = "HAS_SECTION"
    CONTAINS_CLAUSE = "CONTAINS_CLAUSE"
    CLASSIFIED_AS = "CLASSIFIED_AS"
    CONTAINS_TABLE_DATA = "CONTAINS_TABLE_DATA"


class P2EdgeType(str, Enum):
    """Edges created by Pipeline 2 (Clause Dependency Detection)."""
    DEPENDS_ON = "DEPENDS_ON"
    EXPLICITLY_REFERENCES = "EXPLICITLY_REFERENCES"
    DEFINES_TERM = "DEFINES_TERM"
    CONFLICTS_WITH = "CONFLICTS_WITH"


class TargetKind(str, Enum):
    """The kind of entity a dependency edge points to."""
    CLAUSE = "clause"
    SECTION = "section"
    TERM = "term"


class ConflictType(str, Enum):
    """Classification of a detected conflict."""
    CIRCULAR_REFERENCE = "circular_reference"
    DIRECT_CONTRADICTION = "direct_contradiction"
    UNRESOLVED_REFERENCE = "unresolved_reference"
    UNDEFINED_TERM = "undefined_term"
    DUPLICATE_DEFINITION = "duplicate_definition"


class Resolution(str, Enum):
    """How a dependency edge was resolved."""
    RULE = "rule"
    NLI = "nli"


class P3EdgeType(str, Enum):
    """Edges created by Pipeline 3 (Cross-Document Alignment)."""
    GOVERNED_BY = "GOVERNED_BY"
    OVERRIDES = "OVERRIDES"
    AMENDS = "AMENDS"
    CONTAINS_EXHIBIT = "CONTAINS_EXHIBIT"
    # Cross-document contradiction between clauses in different family
    # members (distinct from P2's within-document CONFLICTS_WITH).
    CONTRADICTS = "CONTRADICTS"


# ── P3: Cross-Document Alignment ──────────────────────────────────────────────

class DocumentRole(str, Enum):
    """Role of a document within a contract family."""
    MSA = "MSA"
    SOW = "SOW"
    EXHIBIT = "EXHIBIT"
    AMENDMENT = "AMENDMENT"
    UNKNOWN = "UNKNOWN"


class Priority(str, Enum):
    """Priority level for a cross-document alignment edge."""
    HIGH = "high"
    NORMAL = "normal"


class ResolutionRule(str, Enum):
    """Rule applied by the priority resolver."""
    SOW_OVERRIDE = "SOW_OVERRIDE"
    LATEST_AMENDMENT = "LATEST_AMENDMENT"
    SOW_INHERIT = "SOW_INHERIT"
    BASE_MSA = "BASE_MSA"


class GapStatus(str, Enum):
    """Status of an evidence gap (missing exhibit/schedule)."""
    UNEVALUABLE = "UNEVALUABLE"


class P4EdgeType(str, Enum):
    """Edges created by Pipeline 4 (Legal Playbook Alignment)."""
    COMPLIES_WITH = "COMPLIES_WITH"
    VIOLATES = "VIOLATES"
    DEVIATES_FROM = "DEVIATES_FROM"
    REQUIRES_APPROVAL_FROM = "REQUIRES_APPROVAL_FROM"


class ComplianceStatus(str, Enum):
    """P4 clause-level compliance verdict."""
    COMPLIANT = "COMPLIANT"
    DEVIATING = "DEVIATING"
    VIOLATING = "VIOLATING"
    CONDITIONAL = "CONDITIONAL"
    NO_RULE = "NO_RULE"
    UNEVALUABLE = "UNEVALUABLE"


class ReviewActionState(str, Enum):
    """State of a P4 approval-routing task (ORM ``review_actions``)."""
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REASSIGNED = "REASSIGNED"


class P5EdgeType(str, Enum):
    """Edges created by Pipeline 5 (Redline Suggestions)."""
    MODIFIES = "MODIFIES"
    BASED_ON_FALLBACK = "BASED_ON_FALLBACK"
    ACCEPTS = "ACCEPTS"
    REJECTS = "REJECTS"
    HAS_SOURCE_CITATION = "HAS_SOURCE_CITATION"


class RedlineOperation(str, Enum):
    """A single word-level edit operation within a proposed redline."""
    INSERT = "insert"
    DELETE = "delete"
    REPLACE = "replace"


class RedlineStatus(str, Enum):
    """Lifecycle status of a P5 ``ProposedRedline`` row."""
    PENDING = "PENDING"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"
    UNRESOLVED = "UNRESOLVED"
    UNEVALUABLE = "UNEVALUABLE"
    ACCEPTED = "ACCEPTED"


class ReviewActionType(str, Enum):
    """Action recorded against a ``Proposed_Redline`` in the audit ledger."""
    ACCEPT = "accept"
    REJECT = "reject"


# ── P1: Source types, document status, clause flags ──────────────────────────

class SourceType(str, Enum):
    """MIME-derived document source type."""
    PDF = "pdf"
    TXT = "txt"
    HTM = "htm"


class DocumentStatus(str, Enum):
    """Lifecycle status of an ingested document."""
    PROCESSING = "processing"
    COMPLETE = "complete"
    UNPROCESSABLE_NO_TEXT_LAYER = "UNPROCESSABLE_NO_TEXT_LAYER"
    PARTIAL = "partial"


class ClauseFlag(str, Enum):
    """Flags attached to a clause by the P1 classifier."""
    LOW_CONFIDENCE = "low_confidence"
    UNCLASSIFIED = "unclassified"


# ── NLI ───────────────────────────────────────────────────────────────────────

class NLILabel(str, Enum):
    """Uniform NLI output labels (local & Claude backends share this)."""
    ENTAIL = "entail"
    CONTRADICT = "contradict"
    NEUTRAL = "neutral"


class NLIBackend(str, Enum):
    """NLI backend selector (mirrors NLI_BACKEND env var)."""
    LOCAL = "local"
    CLAUDE = "claude"


# ── Document types ────────────────────────────────────────────────────────────

class DocumentType(str, Enum):
    MSA = "MSA"
    SOW = "SOW"
    AMENDMENT = "AMENDMENT"
    EXHIBIT = "EXHIBIT"
    NDA = "NDA"
    OTHER = "OTHER"


# ── Risk / severity ───────────────────────────────────────────────────────────

class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class RiskCategory(str, Enum):
    PAYMENT = "PAYMENT"
    LIABILITY = "LIABILITY"
    INDEMNIFICATION = "INDEMNIFICATION"
    IP = "IP"
    TERMINATION = "TERMINATION"
    CONFIDENTIALITY = "CONFIDENTIALITY"
    COMPLIANCE = "COMPLIANCE"
    DISPUTE_RESOLUTION = "DISPUTE_RESOLUTION"
    OTHER = "OTHER"


# ── Edge type ownership map ───────────────────────────────────────────────────
# Maps pipeline name → its EdgeType enum.  Used by graph/schema.py for
# conflict detection at test time.

PIPELINE_EDGE_OWNERSHIP: dict[str, type[Enum]] = {
    "P1": P1EdgeType,
    "P2": P2EdgeType,
    "P3": P3EdgeType,
    "P4": P4EdgeType,
    "P5": P5EdgeType,
}
