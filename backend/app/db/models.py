"""
SQLAlchemy ORM models for LexGuard AI.

Default database: SQLite (``DATABASE_URL=sqlite:///./lexguard.db``).
Switch to Postgres in production by setting ``DATABASE_URL`` — no call-site
changes required.

Clause Store invariants enforced here (matching Pydantic schema):
  - ``char_end > char_start``
  - ``page >= 1``
  - ``char_start >= 0``
  - ``0.0 <= extraction_confidence <= 1.0``
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ── Users ─────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    documents: Mapped[list["Document"]] = relationship(back_populates="owner")


# ── Documents ─────────────────────────────────────────────────────────────────

class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_content_hash", "content_hash", unique=True),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    doc_type: Mapped[Optional[str]] = mapped_column(String(32))
    # P1 additions
    source_type: Mapped[Optional[str]] = mapped_column(String(8))
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(48), default="processing", nullable=False)
    page_count: Mapped[Optional[int]] = mapped_column(Integer)
    char_count: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    owner: Mapped[Optional["User"]] = relationship(back_populates="documents")
    clauses: Mapped[list["ClauseRecord"]] = relationship(back_populates="document")
    sections: Mapped[list["SectionRecord"]] = relationship(back_populates="document")


# ── Clauses ───────────────────────────────────────────────────────────────────

class ClauseRecord(Base):
    """
    Persistent Clause Store.

    Enforces the invariant that every clause span is non-empty, 1-indexed,
    and carries a bounded extraction confidence.
    """
    __tablename__ = "clauses"
    __table_args__ = (
        CheckConstraint("char_end > char_start", name="ck_clauses_span_nonempty"),
        CheckConstraint("page >= 1", name="ck_clauses_page_ge1"),
        CheckConstraint("char_start >= 0", name="ck_clauses_char_start_ge0"),
        CheckConstraint(
            "extraction_confidence >= 0.0 AND extraction_confidence <= 1.0",
            name="ck_clauses_confidence_range",
        ),
        Index("ix_clauses_document_id", "document_id"),
        Index("ix_clauses_section_id", "section_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[Optional[str]] = mapped_column(String(64))

    text: Mapped[str] = mapped_column(Text, nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)

    taxonomy_labels: Mapped[Optional[dict]] = mapped_column(JSON)  # list[{category, confidence}]
    extraction_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    embedding_id: Mapped[Optional[str]] = mapped_column(String(64))
    # P1 additions
    is_table: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    flags: Mapped[Optional[list]] = mapped_column(JSON)  # list[str]

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    document: Mapped["Document"] = relationship(back_populates="clauses")
    findings: Mapped[list["Finding"]] = relationship(back_populates="clause")


# ── Sections ─────────────────────────────────────────────────────────────────

class SectionRecord(Base):
    """Persistent section tree node for a document."""
    __tablename__ = "sections"
    __table_args__ = (
        CheckConstraint("char_end > char_start", name="ck_sections_span_nonempty"),
        CheckConstraint("page >= 1", name="ck_sections_page_ge1"),
        Index("ix_sections_document_id", "document_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    parent_section_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    heading: Mapped[Optional[str]] = mapped_column(Text)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    document: Mapped["Document"] = relationship(back_populates="sections")
    structured_tables: Mapped[list["StructuredTableRecord"]] = relationship(
        back_populates="section"
    )


# ── Structured tables ─────────────────────────────────────────────────────────

class StructuredTableRecord(Base):
    """A captured table artifact from PDF parsing."""
    __tablename__ = "structured_tables"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    clause_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("clauses.id", ondelete="SET NULL"), nullable=True
    )
    section_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True
    )
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    rows: Mapped[int] = mapped_column(Integer, nullable=False)
    cols: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    section: Mapped[Optional["SectionRecord"]] = relationship(back_populates="structured_tables")


# ── Findings ──────────────────────────────────────────────────────────────────

class Finding(Base):
    """
    ``severity`` (policy, from a Playbook_Rule) and ``confidence`` (raw P4 NLI
    score) are kept as SEPARATE columns and must never be blended.
    ``extraction_confidence`` is a P1 Clause concept, not duplicated here —
    read it off the related ``ClauseRecord`` instead.
    """
    __tablename__ = "findings"
    __table_args__ = (
        CheckConstraint(
            "status IS NULL OR status IN "
            "('COMPLIANT','DEVIATING','VIOLATING','CONDITIONAL','NO_RULE','UNEVALUABLE')",
            name="ck_findings_status",
        ),
        CheckConstraint(
            "nli_label IS NULL OR nli_label IN ('entail','contradict','neutral')",
            name="ck_findings_nli_label",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
            name="ck_findings_confidence_range",
        ),
        Index("ix_findings_clause_id", "clause_id"),
        Index("ix_findings_rule_id", "rule_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    clause_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[Optional[str]] = mapped_column(String(64))
    severity: Mapped[Optional[str]] = mapped_column(String(16))
    description: Mapped[Optional[str]] = mapped_column(Text)

    # Grounding invariant: set ONLY by citation_agent.py
    grounding_verified: Mapped[bool] = mapped_column(Boolean, default=False)

    # ── P4: Legal Playbook Alignment additions ───────────────────────────────
    rule_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("playbook_rules.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    risk_level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    risk_category: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # raw NLI
    nli_label: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    unfair_labels: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    condition_clause_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    effective_source: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    playbook_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    playbook_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    clause: Mapped["ClauseRecord"] = relationship(back_populates="findings")
    review_actions: Mapped[list["ReviewAction"]] = relationship(back_populates="finding")
    rule: Mapped[Optional["PlaybookRule"]] = relationship()


# ── Review actions ────────────────────────────────────────────────────────────

class ReviewAction(Base):
    __tablename__ = "review_actions"
    __table_args__ = (
        CheckConstraint(
            "state IS NULL OR state IN ('PENDING','APPROVED','REJECTED','REASSIGNED')",
            name="ck_review_actions_state",
        ),
        Index("ix_review_actions_state", "state"),
        Index("ix_review_actions_redline_id", "redline_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    finding_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("findings.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)  # accept|reject|escalate
    note: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # ── P4: approval-routing additions ───────────────────────────────────────
    rule_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("playbook_rules.id", ondelete="SET NULL"), nullable=True
    )
    approver_role: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    state: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    audit_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("audit_events.id", ondelete="SET NULL"), nullable=True
    )

    # ── P5: redline accept/reject additions ──────────────────────────────────
    redline_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("proposed_redlines.redline_id", ondelete="CASCADE"),
        nullable=True,
    )
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    finding: Mapped["Finding"] = relationship(back_populates="review_actions")


# ── P4: Legal Playbook Alignment ─────────────────────────────────────────────

class Playbook(Base):
    """A versioned legal playbook (a named collection of Playbook_Rule)."""
    __tablename__ = "playbooks"
    __table_args__ = (
        Index("ix_playbooks_name", "name"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    rules: Mapped[list["PlaybookRule"]] = relationship(back_populates="playbook")


class PlaybookRule(Base):
    """
    A single playbook rule.

    Invariant: ``severity`` is a policy fact from the playbook — it is never
    combined with a clause's ``extraction_confidence`` or an NLI ``confidence``.
    """
    __tablename__ = "playbook_rules"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('CRITICAL','HIGH','MEDIUM','LOW','INFO')",
            name="ck_playbook_rules_severity",
        ),
        Index("ix_playbook_rules_playbook_id", "playbook_id"),
        Index("ix_playbook_rules_category", "category"),
        Index(
            "ix_playbook_rules_unique_key_version",
            "playbook_id", "rule_key", "version",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    playbook_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("playbooks.id", ondelete="CASCADE"), nullable=False
    )
    rule_key: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    preferred_language: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approver_role: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    embedding_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    playbook: Mapped["Playbook"] = relationship(back_populates="rules")


# ── P2: Dependency Edges ─────────────────────────────────────────────────────

class DependencyEdge(Base):
    """
    Relational store for P2 dependency graph edges.

    Invariants enforced by constraints:
      - nli_score NULL or in [0.0, 1.0]
      - nli_label/nli_score non-null only when resolution='nli'
      - circular_ref non-null only when edge_type='CONFLICTS_WITH'
      - Natural key (source_clause_id, target_id, edge_type) is unique for idempotent upsert.
    """
    __tablename__ = "dependency_edges"
    __table_args__ = (
        CheckConstraint(
            "edge_type IN ('DEPENDS_ON','EXPLICITLY_REFERENCES','DEFINES_TERM','CONFLICTS_WITH')",
            name="ck_dep_edges_edge_type",
        ),
        CheckConstraint(
            "target_kind IN ('clause','section','term')",
            name="ck_dep_edges_target_kind",
        ),
        CheckConstraint(
            "nli_label IS NULL OR nli_label IN ('entail','contradict','neutral')",
            name="ck_dep_edges_nli_label",
        ),
        CheckConstraint(
            "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
            name="ck_dep_edges_nli_score",
        ),
        CheckConstraint(
            "resolution IN ('rule','nli')",
            name="ck_dep_edges_resolution",
        ),
        Index("ix_dependency_edges_document_id", "document_id"),
        Index("ix_dependency_edges_edge_type", "edge_type"),
    )

    edge_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_clause_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    circular_ref: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    nli_label: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    nli_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DefinedTermRecord(Base):
    """Persisted defined-term index entry for a document."""
    __tablename__ = "defined_terms"
    __table_args__ = (
        Index("ix_defined_terms_document_id", "document_id"),
    )

    term_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    term: Mapped[str] = mapped_column(String(512), nullable=False)
    aliases: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    defining_clause_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    defined: Mapped[bool] = mapped_column(Boolean, nullable=False)
    duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    usage_clause_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ConflictReport(Base):
    """Persisted conflict report for a document run."""
    __tablename__ = "conflict_reports"
    __table_args__ = (
        CheckConstraint(
            "conflict_type IN ("
            "'circular_reference','direct_contradiction',"
            "'unresolved_reference','undefined_term','duplicate_definition')",
            name="ck_conflict_reports_type",
        ),
        CheckConstraint(
            "nli_label IS NULL OR nli_label IN ('entail','contradict','neutral')",
            name="ck_conflict_reports_nli_label",
        ),
        CheckConstraint(
            "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
            name="ck_conflict_reports_nli_score",
        ),
        Index("ix_conflict_reports_document_id", "document_id"),
    )

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conflict_type: Mapped[str] = mapped_column(String(32), nullable=False)
    clause_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    edge_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    nli_label: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    nli_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    detail: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# ── P3: Cross-Document Alignment ─────────────────────────────────────────────

class DocumentFamily(Base):
    """A named group of related documents (MSA + SOWs + exhibits + amendments)."""
    __tablename__ = "document_families"

    family_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    members: Mapped[list["FamilyMember"]] = relationship(back_populates="family")
    role_labels: Mapped[list["DocumentRoleLabel"]] = relationship(back_populates="family")
    evidence_gaps: Mapped[list["EvidenceGap"]] = relationship(back_populates="family")


class FamilyMember(Base):
    """Association between a family and a document."""
    __tablename__ = "family_members"
    __table_args__ = (
        Index("ix_family_members_family_id", "family_id"),
    )

    family_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("document_families.family_id", ondelete="CASCADE"),
        primary_key=True,
    )
    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )

    family: Mapped["DocumentFamily"] = relationship(back_populates="members")


class DocumentRoleLabel(Base):
    """Assigned role for a document within a family."""
    __tablename__ = "document_role_labels"

    document_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    family_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("document_families.family_id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    signals: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    needs_human_confirmation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    amendment_effective_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    family: Mapped["DocumentFamily"] = relationship(back_populates="role_labels")


class AlignmentEdge(Base):
    """
    Cross-document alignment edge persisted by P3.

    Invariants:
      - nli_score NULL or in [0.0, 1.0]; never blended into priority
      - priority/nli_label non-null only for their applicable edge types
      - target_clause_id NULL only when type='CONTAINS_EXHIBIT'
      - Natural key (type, source_clause_id, target_clause_id) unique for idempotent upsert
    """
    __tablename__ = "alignment_edges"
    __table_args__ = (
        CheckConstraint(
            "edge_type IN ('GOVERNED_BY','OVERRIDES','AMENDS','CONTAINS_EXHIBIT')",
            name="ck_alignment_edges_edge_type",
        ),
        CheckConstraint(
            "nli_label IS NULL OR nli_label IN ('entailment','contradiction','neutral')",
            name="ck_alignment_edges_nli_label",
        ),
        CheckConstraint(
            "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
            name="ck_alignment_edges_nli_score",
        ),
        CheckConstraint(
            "priority IS NULL OR priority IN ('high','normal')",
            name="ck_alignment_edges_priority",
        ),
        Index("ix_alignment_edges_run_id", "run_id"),
        Index("ix_alignment_edges_type", "edge_type"),
    )

    edge_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_clause_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_clause_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    source_document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_document_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    priority: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    nli_label: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    nli_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lexical_trigger: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EvidenceGap(Base):
    """Recorded gap when a referenced exhibit/schedule is missing from the family."""
    __tablename__ = "evidence_gaps"
    __table_args__ = (
        Index("ix_evidence_gaps_family_id", "family_id"),
    )

    gap_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("document_families.family_id", ondelete="CASCADE"),
        nullable=False,
    )
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    missing_document_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    referencing_clause_id: Mapped[str] = mapped_column(String(64), nullable=False)
    dependent_clause_ids: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="UNEVALUABLE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    family: Mapped["DocumentFamily"] = relationship(back_populates="evidence_gaps")


class PriorityResolution(Base):
    """Record of a priority resolution decision made by the P3 resolver."""
    __tablename__ = "priority_resolutions"
    __table_args__ = (
        Index("ix_priority_resolutions_run_id", "run_id"),
    )

    resolution_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    winning_clause_id: Mapped[str] = mapped_column(String(64), nullable=False)
    superseded_clause_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_applied: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(String(8), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# ── P5: Redline Suggestions ───────────────────────────────────────────────────

class ProposedRedline(Base):
    """
    A single proposed edit against a P3-effective governing clause, generated
    in response to a P4 ``VIOLATES``/``DEVIATES_FROM`` finding.

    Invariant: ``grounding_verified`` defaults false and is written ONLY by
    ``citation_agent`` (string-match verification) — P5 never sets it.
    Invariant: ``nli_score`` (raw NLI confidence) and the playbook's
    ``severity`` (on the linked ``Finding``) are never blended.
    """
    __tablename__ = "proposed_redlines"
    __table_args__ = (
        CheckConstraint(
            "operation IN ('insert','delete','replace')",
            name="ck_proposed_redlines_operation",
        ),
        CheckConstraint(
            "status IN ('PENDING','VALIDATED','REJECTED','UNRESOLVED','UNEVALUABLE','ACCEPTED')",
            name="ck_proposed_redlines_status",
        ),
        CheckConstraint(
            "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
            name="ck_proposed_redlines_nli_score",
        ),
        Index("ix_proposed_redlines_finding_id", "finding_id"),
        Index("ix_proposed_redlines_status", "status"),
        Index(
            "ix_proposed_redlines_dedup",
            "finding_id", "target_clause_id", "based_on_fallback", "operation", "revised_text",
            unique=True,
        ),
    )

    redline_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    finding_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("findings.id", ondelete="CASCADE"), nullable=False
    )
    target_clause_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False
    )
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    based_on_fallback: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("playbook_rules.id", ondelete="SET NULL"), nullable=True
    )
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    revised_text: Mapped[str] = mapped_column(Text, nullable=False)
    quoted_span: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)  # {page,char_start,char_end}
    nli_validated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    nli_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Grounding invariant: set ONLY by citation_agent.py — P5 never writes this.
    grounding_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    finding: Mapped["Finding"] = relationship()
    target_clause: Mapped["ClauseRecord"] = relationship()


# ── Audit events (hash-chained) ───────────────────────────────────────────────

class AuditEvent(Base):
    """
    Append-only audit ledger.  Each row's ``chain_hash`` is SHA-256 of
    (previous_chain_hash + this row's payload), forming a tamper-evident chain.
    """
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[Optional[str]] = mapped_column(String(64))
    payload: Mapped[Optional[dict]] = mapped_column(JSON)
    chain_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# ── Citations (evidence grounding) ─────────────────────────────────────────────

class Citation(Base):
    """
    Evidence-grounding record for a Finding or ProposedRedline.

    Written exclusively by ``app.agents.citation_agent`` via deterministic
    string-match verification against the anchored ``ClauseRecord`` — never
    by an LLM. ``verified`` mirrors (and is the audit trail for) the
    ``grounding_verified`` boolean on the parent Finding/ProposedRedline row.
    """
    __tablename__ = "citations"
    __table_args__ = (
        CheckConstraint(
            "finding_id IS NOT NULL OR redline_id IS NOT NULL",
            name="ck_citations_anchor_present",
        ),
        Index("ix_citations_finding_id", "finding_id"),
        Index("ix_citations_redline_id", "redline_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    finding_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("findings.id", ondelete="CASCADE"), nullable=True
    )
    redline_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("proposed_redlines.redline_id", ondelete="CASCADE"), nullable=True
    )
    clause_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False
    )
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mismatch_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
