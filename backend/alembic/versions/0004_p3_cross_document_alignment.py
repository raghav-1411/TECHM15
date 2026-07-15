"""P3: Cross-Document Alignment

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-15

Changes:
  - New table: document_families
  - New table: family_members
  - New table: document_role_labels
  - New table: alignment_edges
  - New table: evidence_gaps
  - New table: priority_resolutions
  - Indexes: ix_alignment_edges_run_id, ix_alignment_edges_type,
             ix_evidence_gaps_family_id, ix_priority_resolutions_run_id,
             ix_family_members_family_id
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── document_families ─────────────────────────────────────────────────────
    op.create_table(
        "document_families",
        sa.Column("family_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    # ── family_members ────────────────────────────────────────────────────────
    op.create_table(
        "family_members",
        sa.Column(
            "family_id",
            sa.String(64),
            sa.ForeignKey("document_families.family_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "document_id",
            sa.String(64),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index(
        "ix_family_members_family_id", "family_members", ["family_id"]
    )

    # ── document_role_labels ──────────────────────────────────────────────────
    op.create_table(
        "document_role_labels",
        sa.Column(
            "document_id",
            sa.String(64),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "family_id",
            sa.String(64),
            sa.ForeignKey("document_families.family_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role",
            sa.String(16),
            sa.CheckConstraint(
                "role IN ('MSA','SOW','EXHIBIT','AMENDMENT','UNKNOWN')",
                name="ck_document_role_labels_role",
            ),
            nullable=False,
        ),
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column("signals", sa.JSON, nullable=True),
        sa.Column(
            "needs_human_confirmation",
            sa.Boolean,
            nullable=False,
            server_default="0",
        ),
        sa.Column("amendment_effective_date", sa.String(32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    # ── alignment_edges ───────────────────────────────────────────────────────
    op.create_table(
        "alignment_edges",
        sa.Column("edge_id", sa.String(64), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column(
            "edge_type",
            sa.String(32),
            sa.CheckConstraint(
                "edge_type IN ('GOVERNED_BY','OVERRIDES','AMENDS','CONTAINS_EXHIBIT')",
                name="ck_alignment_edges_edge_type",
            ),
            nullable=False,
        ),
        sa.Column("source_clause_id", sa.String(64), nullable=False),
        # target_clause_id NULL only when type='CONTAINS_EXHIBIT'
        sa.Column("target_clause_id", sa.String(64), nullable=True),
        sa.Column("source_document_id", sa.String(64), nullable=False),
        sa.Column("target_document_id", sa.String(64), nullable=True),
        sa.Column(
            "priority",
            sa.String(8),
            sa.CheckConstraint(
                "priority IS NULL OR priority IN ('high','normal')",
                name="ck_alignment_edges_priority",
            ),
            nullable=True,
        ),
        sa.Column(
            "nli_label",
            sa.String(16),
            sa.CheckConstraint(
                "nli_label IS NULL OR nli_label IN ('entailment','contradiction','neutral')",
                name="ck_alignment_edges_nli_label",
            ),
            nullable=True,
        ),
        sa.Column(
            "nli_score",
            sa.Float,
            sa.CheckConstraint(
                "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
                name="ck_alignment_edges_nli_score",
            ),
            nullable=True,
        ),
        sa.Column("lexical_trigger", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        # Natural-key uniqueness for idempotent upsert
        sa.UniqueConstraint(
            "edge_type", "source_clause_id", "target_clause_id",
            name="uq_alignment_edges_natural_key",
        ),
    )
    op.create_index(
        "ix_alignment_edges_run_id", "alignment_edges", ["run_id"]
    )
    op.create_index(
        "ix_alignment_edges_type", "alignment_edges", ["edge_type"]
    )

    # ── evidence_gaps ─────────────────────────────────────────────────────────
    op.create_table(
        "evidence_gaps",
        sa.Column("gap_id", sa.String(64), primary_key=True),
        sa.Column(
            "family_id",
            sa.String(64),
            sa.ForeignKey("document_families.family_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("missing_document_ref", sa.String(512), nullable=False),
        sa.Column("referencing_clause_id", sa.String(64), nullable=False),
        sa.Column("dependent_clause_ids", sa.JSON, nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="UNEVALUABLE"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_evidence_gaps_family_id", "evidence_gaps", ["family_id"]
    )

    # ── priority_resolutions ──────────────────────────────────────────────────
    op.create_table(
        "priority_resolutions",
        sa.Column("resolution_id", sa.String(64), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("winning_clause_id", sa.String(64), nullable=False),
        sa.Column("superseded_clause_id", sa.String(64), nullable=False),
        sa.Column(
            "rule_applied",
            sa.String(32),
            sa.CheckConstraint(
                "rule_applied IN ('SOW_OVERRIDE','LATEST_AMENDMENT','SOW_INHERIT','BASE_MSA')",
                name="ck_priority_resolutions_rule_applied",
            ),
            nullable=False,
        ),
        sa.Column(
            "priority",
            sa.String(8),
            sa.CheckConstraint(
                "priority IN ('high','normal')",
                name="ck_priority_resolutions_priority",
            ),
            nullable=False,
        ),
        sa.Column("rationale", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_priority_resolutions_run_id", "priority_resolutions", ["run_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_priority_resolutions_run_id", table_name="priority_resolutions")
    op.drop_table("priority_resolutions")

    op.drop_index("ix_evidence_gaps_family_id", table_name="evidence_gaps")
    op.drop_table("evidence_gaps")

    op.drop_index("ix_alignment_edges_type", table_name="alignment_edges")
    op.drop_index("ix_alignment_edges_run_id", table_name="alignment_edges")
    op.drop_table("alignment_edges")

    op.drop_table("document_role_labels")

    op.drop_index("ix_family_members_family_id", table_name="family_members")
    op.drop_table("family_members")

    op.drop_table("document_families")
