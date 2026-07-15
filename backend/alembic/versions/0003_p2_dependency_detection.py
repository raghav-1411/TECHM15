"""P2: Clause Dependency Detection

Revision ID: 0003
Revises: 0002
Create Date: 2026-07-15

Changes:
  - New table: dependency_edges  (DEPENDS_ON, EXPLICITLY_REFERENCES, DEFINES_TERM, CONFLICTS_WITH)
  - New table: defined_terms
  - New table: conflict_reports
  - Indexes: ix_dependency_edges_document_id, ix_dependency_edges_edge_type,
             ix_defined_terms_document_id, ix_conflict_reports_document_id
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── dependency_edges ──────────────────────────────────────────────────────
    op.create_table(
        "dependency_edges",
        sa.Column("edge_id", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(64), nullable=False),
        sa.Column(
            "edge_type",
            sa.String(32),
            sa.CheckConstraint(
                "edge_type IN ('DEPENDS_ON','EXPLICITLY_REFERENCES','DEFINES_TERM','CONFLICTS_WITH')",
                name="ck_dep_edges_edge_type",
            ),
            nullable=False,
        ),
        sa.Column(
            "source_clause_id",
            sa.String(64),
            sa.ForeignKey("clauses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_id", sa.String(64), nullable=False),
        sa.Column(
            "target_kind",
            sa.String(16),
            sa.CheckConstraint(
                "target_kind IN ('clause','section','term')",
                name="ck_dep_edges_target_kind",
            ),
            nullable=False,
        ),
        # circular_ref is non-null only when edge_type='CONFLICTS_WITH'
        sa.Column("circular_ref", sa.Boolean, nullable=True),
        # nli_label / nli_score are non-null only when resolution='nli'
        sa.Column(
            "nli_label",
            sa.String(16),
            sa.CheckConstraint(
                "nli_label IS NULL OR nli_label IN ('entail','contradict','neutral')",
                name="ck_dep_edges_nli_label",
            ),
            nullable=True,
        ),
        sa.Column(
            "nli_score",
            sa.Float,
            sa.CheckConstraint(
                "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
                name="ck_dep_edges_nli_score",
            ),
            nullable=True,
        ),
        sa.Column(
            "resolution",
            sa.String(8),
            sa.CheckConstraint(
                "resolution IN ('rule','nli')",
                name="ck_dep_edges_resolution",
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        # Natural-key uniqueness for idempotent upsert
        sa.UniqueConstraint(
            "source_clause_id", "target_id", "edge_type",
            name="uq_dep_edges_natural_key",
        ),
    )
    op.create_index(
        "ix_dependency_edges_document_id", "dependency_edges", ["document_id"]
    )
    op.create_index(
        "ix_dependency_edges_edge_type", "dependency_edges", ["edge_type"]
    )

    # ── defined_terms ─────────────────────────────────────────────────────────
    op.create_table(
        "defined_terms",
        sa.Column("term_id", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(64), nullable=False),
        sa.Column("term", sa.String(512), nullable=False),
        sa.Column("aliases", sa.JSON, nullable=True),           # list[str]
        sa.Column("defining_clause_id", sa.String(64), nullable=True),
        sa.Column("defined", sa.Boolean, nullable=False),
        sa.Column("duplicate", sa.Boolean, nullable=False, server_default="0"),
        sa.Column("usage_clause_ids", sa.JSON, nullable=True),  # list[str]
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_defined_terms_document_id", "defined_terms", ["document_id"]
    )

    # ── conflict_reports ──────────────────────────────────────────────────────
    op.create_table(
        "conflict_reports",
        sa.Column("report_id", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(64), nullable=False),
        sa.Column(
            "conflict_type",
            sa.String(32),
            sa.CheckConstraint(
                "conflict_type IN ("
                "'circular_reference','direct_contradiction',"
                "'unresolved_reference','undefined_term','duplicate_definition')",
                name="ck_conflict_reports_type",
            ),
            nullable=False,
        ),
        sa.Column("clause_ids", sa.JSON, nullable=True),   # list[str]
        sa.Column("edge_ids", sa.JSON, nullable=True),     # list[str]
        sa.Column(
            "nli_label",
            sa.String(16),
            sa.CheckConstraint(
                "nli_label IS NULL OR nli_label IN ('entail','contradict','neutral')",
                name="ck_conflict_reports_nli_label",
            ),
            nullable=True,
        ),
        sa.Column(
            "nli_score",
            sa.Float,
            sa.CheckConstraint(
                "nli_score IS NULL OR (nli_score >= 0.0 AND nli_score <= 1.0)",
                name="ck_conflict_reports_nli_score",
            ),
            nullable=True,
        ),
        sa.Column("detail", sa.JSON, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_conflict_reports_document_id", "conflict_reports", ["document_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_conflict_reports_document_id", table_name="conflict_reports")
    op.drop_table("conflict_reports")

    op.drop_index("ix_defined_terms_document_id", table_name="defined_terms")
    op.drop_table("defined_terms")

    op.drop_index("ix_dependency_edges_edge_type", table_name="dependency_edges")
    op.drop_index("ix_dependency_edges_document_id", table_name="dependency_edges")
    op.drop_table("dependency_edges")
