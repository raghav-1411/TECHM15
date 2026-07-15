"""
Deterministic helpers for preserving structured contract tables.

The parser keeps tables as first-class artifacts instead of flattening them
into prose.  Each table gets:
  - normalized cells
  - stable markdown-like text inserted into the canonical buffer
  - a coarse legal kind used by downstream risk checks
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List

from app.parser.models import TableArtifact


_FEE_TERMS = {
    "fee", "fees", "rate", "rates", "price", "pricing", "cost", "amount",
    "invoice", "payment", "milestone payment", "total",
}
_PENALTY_TERMS = {
    "penalty", "penalties", "credit", "credits", "service credit",
    "liquidated damages", "damages", "remedy", "remedies",
}
_MILESTONE_TERMS = {
    "milestone", "deliverable", "delivery", "acceptance", "due date",
    "target date", "completion", "phase",
}
_SERVICE_LEVEL_TERMS = {
    "sla", "service level", "uptime", "availability", "response time",
    "resolution time", "severity", "priority", "support",
}


def normalize_table(raw_rows: Iterable[Iterable[Any]]) -> list[list[str]]:
    """Return a rectangular, whitespace-normalized table."""
    rows: list[list[str]] = []
    width = 0
    for raw_row in raw_rows:
        row = [_clean_cell(cell) for cell in raw_row]
        if any(cell for cell in row):
            rows.append(row)
            width = max(width, len(row))

    if width == 0:
        return []

    return [row + [""] * (width - len(row)) for row in rows]


def build_table_artifact(
    *,
    table_id: str,
    page: int,
    raw_rows: Iterable[Iterable[Any]],
    bbox: dict[str, float] | None = None,
) -> TableArtifact | None:
    """Create a TableArtifact, or None when the table has no useful cells."""
    rows = normalize_table(raw_rows)
    if not rows:
        return None
    kind = classify_table_kind(rows)
    return TableArtifact(
        id=table_id,
        page=page,
        rows=len(rows),
        cols=max(len(row) for row in rows),
        data=rows,
        bbox=bbox,
        kind=kind,
    )


def classify_table_kind(rows: list[list[str]]) -> str:
    """Classify the contract table into a coarse downstream risk category.

    The header row is weighted more heavily than the body: headers name what
    a column *is* (e.g. "Service Credit"), while body cells often echo
    unrelated terms (e.g. a fee amount inside a penalty table) that would
    otherwise bias a flat term count toward the wrong kind.
    """
    header = " ".join(cell.lower() for cell in rows[0]) if rows else ""
    body = " ".join(cell.lower() for row in rows[1:8] for cell in row)
    scores = {
        "fees": _score(header, _FEE_TERMS) * 3 + _score(body, _FEE_TERMS),
        "penalties": _score(header, _PENALTY_TERMS) * 3 + _score(body, _PENALTY_TERMS),
        "milestones": _score(header, _MILESTONE_TERMS) * 3 + _score(body, _MILESTONE_TERMS),
        "service_levels": _score(header, _SERVICE_LEVEL_TERMS) * 3 + _score(body, _SERVICE_LEVEL_TERMS),
    }
    best_kind, best_score = max(scores.items(), key=lambda item: item[1])
    return best_kind if best_score > 0 else "general"


def serialize_table(tbl: TableArtifact) -> str:
    """
    Serialize a structured table into stable canonical text.

    Markdown-like pipes keep row/column boundaries visible to retrieval,
    classifiers, and citations while preserving the original cell matrix in
    StructuredTableRecord.data.
    """
    lines = [
        f"[TABLE {tbl.id} page={tbl.page} kind={tbl.kind}]",
        f"rows={tbl.rows} cols={tbl.cols}",
    ]
    for row in tbl.data:
        cells = [str(cell) if cell is not None else "" for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append(f"[/TABLE {tbl.id}]")
    return "\n".join(lines)


def table_payload(tbl: TableArtifact) -> dict[str, Any]:
    """JSON payload persisted for the structured table store."""
    headers: List[str] = tbl.data[0] if tbl.data else []
    body = tbl.data[1:] if len(tbl.data) > 1 else []
    return {
        "kind": tbl.kind,
        "headers": headers,
        "rows": body,
        "matrix": tbl.data,
        "bbox": tbl.bbox,
    }


def _clean_cell(cell: Any) -> str:
    if cell is None:
        return ""
    value = str(cell).replace("\r", "\n")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{2,}", "\n", value)
    return value.strip()


def _score(text: str, terms: set[str]) -> int:
    return sum(1 for term in terms if term in text)
