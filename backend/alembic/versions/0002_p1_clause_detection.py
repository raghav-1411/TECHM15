"""P1: Clause Detection additions

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-15

Changes:
  - clauses: add ``is_table BOOLEAN``, ``flags JSON``
  - documents: add ``source_type``, ``content_hash`` (unique), ``status``
  - New table: sections
  - New table: structured_tables
  - Indexes: ix_documents_content_hash
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── Extend clauses table ──────────────────────────────────────────────────
    with op.batch_alter_table("clauses") as batch_op:
        batch_op.add_column(
            sa.Column("is_table", sa.Boolean, nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("flags", sa.JSON, nullable=True)
        )

    # ── Extend documents table ────────────────────────────────────────────────
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column("source_type", sa.String(8), nullable=True)
        )
        batch_op.add_column(
            sa.Column("content_hash", sa.String(64), nullable=True, unique=True)
        )
        batch_op.add_column(
            sa.Column(
                "status",
                sa.String(48),
                nullable=False,
                server_default="processing",
            )
        )

    op.create_index("ix_documents_content_hash", "documents", ["content_hash"], unique=True)

    # ── sections ──────────────────────────────────────────────────────────────
    op.create_table(
        "sections",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(64),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("parent_section_id", sa.String(64), nullable=True),
        sa.Column("heading", sa.Text, nullable=True),
        sa.Column("page", sa.Integer, nullable=False),
        sa.Column("char_start", sa.Integer, nullable=False),
        sa.Column("char_end", sa.Integer, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("char_end > char_start", name="ck_sections_span_nonempty"),
        sa.CheckConstraint("page >= 1", name="ck_sections_page_ge1"),
    )
    op.create_index("ix_sections_document_id", "sections", ["document_id"])

    # ── structured_tables ─────────────────────────────────────────────────────
    op.create_table(
        "structured_tables",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("clause_id", sa.String(64), sa.ForeignKey("clauses.id", ondelete="SET NULL"), nullable=True),
        sa.Column("section_id", sa.String(64), sa.ForeignKey("sections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("page", sa.Integer, nullable=False),
        sa.Column("rows", sa.Integer, nullable=False),
        sa.Column("cols", sa.Integer, nullable=False),
        sa.Column("data", sa.JSON, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("structured_tables")
    op.drop_index("ix_sections_document_id", table_name="sections")
    op.drop_table("sections")
    op.drop_index("ix_documents_content_hash", table_name="documents")
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("status")
        batch_op.drop_column("content_hash")
        batch_op.drop_column("source_type")
    with op.batch_alter_table("clauses") as batch_op:
        batch_op.drop_column("flags")
        batch_op.drop_column("is_table")
