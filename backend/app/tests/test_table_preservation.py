from app.parser.clause_extractor import extract_clauses
from app.parser.models import CanonicalBuffer, CharProvenance, SectionNode
from app.parser.table_extractor import build_table_artifact, serialize_table, table_payload


def _buffer(text: str) -> CanonicalBuffer:
    return CanonicalBuffer(
        text=text,
        provenance=[CharProvenance(page=1, original_offset=i) for i in range(len(text))],
    )


def test_table_artifact_preserves_matrix_and_classifies_service_levels():
    artifact = build_table_artifact(
        table_id="doc:t1",
        page=3,
        raw_rows=[
            ["Severity", "Response Time", "Service Credit"],
            ["P1", "1 hour", "25% of monthly fees"],
            ["P2", "4 hours", "10% of monthly fees"],
        ],
    )

    assert artifact is not None
    assert artifact.rows == 3
    assert artifact.cols == 3
    assert artifact.kind in {"service_levels", "penalties"}

    text = serialize_table(artifact)
    assert "[TABLE doc:t1 page=3 kind=" in text
    assert "| Severity | Response Time | Service Credit |" in text
    assert "| P1 | 1 hour | 25% of monthly fees |" in text

    payload = table_payload(artifact)
    assert payload["headers"] == ["Severity", "Response Time", "Service Credit"]
    assert payload["rows"][0] == ["P1", "1 hour", "25% of monthly fees"]
    assert payload["matrix"] == artifact.data


def test_extract_clauses_emits_anchored_table_span_without_flattening_into_prose():
    artifact = build_table_artifact(
        table_id="doc:t1",
        page=1,
        raw_rows=[
            ["Milestone", "Fee", "Due Date"],
            ["Design", "$10,000", "Jan 31"],
            ["Build", "$25,000", "Mar 31"],
        ],
    )
    assert artifact is not None

    table_text = serialize_table(artifact)
    text = (
        "1. Fees and Milestones\n"
        "Supplier shall invoice according to the table below.\n\n"
        f"{table_text}\n\n"
        "Customer shall pay undisputed invoices within thirty days."
    )
    artifact.char_start = text.index(table_text)
    artifact.char_end = artifact.char_start + len(table_text)
    artifact.text = table_text

    buf = _buffer(text)
    sections = [
        SectionNode(
            id="doc:s1",
            heading="1. Fees and Milestones",
            level=1,
            page=1,
            char_start=0,
            char_end=len(text),
        )
    ]

    clauses = extract_clauses(buf, sections, "doc", [artifact])
    table_clauses = [clause for clause in clauses if clause.is_table]
    prose_clauses = [clause for clause in clauses if not clause.is_table]

    assert len(table_clauses) == 1
    assert table_clauses[0].table_id == "doc:t1"
    assert table_clauses[0].text == table_text
    assert table_clauses[0].char_start == artifact.char_start
    assert all("[TABLE doc:t1" not in clause.text for clause in prose_clauses)
