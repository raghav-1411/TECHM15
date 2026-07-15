"""
Role classifier for P3: Cross-Document Alignment.

``classify_role(document_id, filename, first_page_text) -> RoleLabel``

Signals used (in priority order):
  1. Filename cue — regex patterns on the filename
  2. Header cue — regex patterns on the first-page text / section headings
  3. Zero-shot tiebreaker — shared zeroshot() interface via NLI service
     (only when P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED=true)

Convergence rules:
  - All signals agree → high confidence role
  - Signals disagree OR confidence < P3_ROLE_CONFIDENCE_FLOOR
    → UNKNOWN + needs_human_confirmation=true

INVARIANT: This module NEVER calls the LLM API directly.
           Zero-shot classification routes through app.services.nli (local backend).
           This module NEVER imports anthropic, transformers, or torch directly.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from app.config import get_settings
from app.constants import DocumentRole
from app.schemas.family import RoleLabel

try:
    from app.services.nli import get_nli_service
except ImportError:  # pragma: no cover — NLI backend deps not installed
    get_nli_service = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


# ── Filename cue patterns ─────────────────────────────────────────────────────

_FILENAME_PATTERNS: list[tuple[re.Pattern[str], DocumentRole]] = [
    (re.compile(r"\bmsa\b", re.IGNORECASE), DocumentRole.MSA),
    (re.compile(r"\bmaster[\s_-]?service[\s_-]?agreement\b", re.IGNORECASE), DocumentRole.MSA),
    (re.compile(r"\bmaster[\s_-]?services[\s_-]?agreement\b", re.IGNORECASE), DocumentRole.MSA),
    (re.compile(r"\bsow\b", re.IGNORECASE), DocumentRole.SOW),
    (re.compile(r"\bstatement[\s_-]?of[\s_-]?work\b", re.IGNORECASE), DocumentRole.SOW),
    (re.compile(r"\bamend(?:ment)?\b", re.IGNORECASE), DocumentRole.AMENDMENT),
    (re.compile(r"\bexhibit\b", re.IGNORECASE), DocumentRole.EXHIBIT),
    (re.compile(r"\bschedule\b", re.IGNORECASE), DocumentRole.EXHIBIT),
    (re.compile(r"\bannex\b", re.IGNORECASE), DocumentRole.EXHIBIT),
    (re.compile(r"\baddendum\b", re.IGNORECASE), DocumentRole.EXHIBIT),
]


def _filename_cue(filename: str) -> tuple[Optional[DocumentRole], float]:
    """Return (role, confidence) from filename patterns, or (None, 0.0)."""
    # Strip extension for cleaner matching
    stem = re.sub(r"\.[a-z]{2,5}$", "", filename, flags=re.IGNORECASE)
    # Normalize separators to spaces so \b boundaries work (underscore is a
    # word character, so "agreement_v2" would otherwise never hit a \b).
    stem = re.sub(r"[_\-]+", " ", stem)
    matches: list[DocumentRole] = []
    for pattern, role in _FILENAME_PATTERNS:
        if pattern.search(stem):
            matches.append(role)

    if not matches:
        return None, 0.0
    # If all matches agree on the same role → confident
    unique = set(matches)
    if len(unique) == 1:
        return unique.pop(), 0.85
    # Multiple conflicting cues in filename → low confidence
    return None, 0.3


# ── Header cue patterns ───────────────────────────────────────────────────────

_HEADER_PATTERNS: list[tuple[re.Pattern[str], DocumentRole]] = [
    (re.compile(r"\bmaster\s+(?:service|services)\s+agreement\b", re.IGNORECASE), DocumentRole.MSA),
    (re.compile(r"\bmaster\s+agreement\b", re.IGNORECASE), DocumentRole.MSA),
    (re.compile(r"\bstatement\s+of\s+work\b", re.IGNORECASE), DocumentRole.SOW),
    (re.compile(r"\bsow\s+no\.?\s*\d+\b", re.IGNORECASE), DocumentRole.SOW),
    (re.compile(r"\bwork\s+order\b", re.IGNORECASE), DocumentRole.SOW),
    (re.compile(r"\bamendment\s+no\.?\s*\d+\b", re.IGNORECASE), DocumentRole.AMENDMENT),
    (re.compile(r"\bamendment\s+to\b", re.IGNORECASE), DocumentRole.AMENDMENT),
    (re.compile(r"\bexhibit\s+[A-Z]\b", re.IGNORECASE), DocumentRole.EXHIBIT),
    (re.compile(r"\bschedule\s+[A-Z0-9]\b", re.IGNORECASE), DocumentRole.EXHIBIT),
    (re.compile(r"\bannex\s+[A-Z0-9]\b", re.IGNORECASE), DocumentRole.EXHIBIT),
]


#: When more than one role's patterns match a header, narrower/structural
#: roles win over MSA — subordinate documents (SOW, amendments, exhibits)
#: routinely reference "the Master Service Agreement" in their own header
#: as boilerplate, which must not drown out their own, more specific cue.
_HEADER_CONFLICT_PRIORITY: list[DocumentRole] = [
    DocumentRole.EXHIBIT,
    DocumentRole.AMENDMENT,
    DocumentRole.SOW,
    DocumentRole.MSA,
]


def _header_cue(first_page_text: str) -> tuple[Optional[DocumentRole], float]:
    """Return (role, confidence) from first-page header patterns, or (None, 0.0)."""
    # Only look at the first ~2000 chars (headers are near the top)
    excerpt = first_page_text[:2000]
    matched_roles: set[DocumentRole] = set()
    for pattern, role in _HEADER_PATTERNS:
        if pattern.search(excerpt):
            matched_roles.add(role)

    if not matched_roles:
        return None, 0.0
    if len(matched_roles) == 1:
        return matched_roles.pop(), 0.90  # headers are more reliable than filenames
    for role in _HEADER_CONFLICT_PRIORITY:
        if role in matched_roles:
            return role, 0.75
    return None, 0.3


# ── Zero-shot tiebreaker ──────────────────────────────────────────────────────

_ZEROSHOT_HYPOTHESES: dict[DocumentRole, str] = {
    DocumentRole.MSA: "This document is a master service agreement.",
    DocumentRole.SOW: "This document is a statement of work.",
    DocumentRole.AMENDMENT: "This document is an amendment to a contract.",
    DocumentRole.EXHIBIT: "This document is an exhibit or schedule attached to a contract.",
}


def _zeroshot_role(
    first_page_text: str,
    hint_role: Optional[DocumentRole] = None,
) -> tuple[Optional[DocumentRole], float, str, float]:
    """
    Run zero-shot classification via the shared NLI service.

    ``hint_role`` (typically the header-cue or filename-cue role, when one
    fired) breaks ties among equally-scored entailments in its favor —
    otherwise dict iteration order would arbitrarily pick a winner.

    Returns (role, confidence, raw_label, raw_score).
    Routes through NLIService — never imports transformers/anthropic directly.
    """
    if get_nli_service is None:
        return None, 0.0, "", 0.0

    nli_svc = get_nli_service()
    # Use first 1000 chars as premise for speed
    premise = first_page_text[:1000]

    best_role: Optional[DocumentRole] = None
    best_score = 0.0
    best_label = ""

    for role, hypothesis in _ZEROSHOT_HYPOTHESES.items():
        try:
            result = nli_svc.nli(premise=premise, hypothesis=hypothesis)
            label = result["label"]
            score = result["score"]
            if label != "entail":
                continue
            is_tiebreak_win = score == best_score and role == hint_role and best_role != hint_role
            if score > best_score or is_tiebreak_win:
                best_score = score
                best_role = role
                best_label = label
        except Exception as exc:
            logger.warning("NLI zero-shot failed for role %s: %s", role, exc)

    return best_role, best_score, best_label, best_score


# ── Amendment date extraction ─────────────────────────────────────────────────

_DATE_PATTERNS = [
    re.compile(r"effective\s+(?:as\s+of\s+)?(?:date\s*[:=]\s*)?(\d{4}-\d{2}-\d{2})", re.IGNORECASE),
    re.compile(r"effective\s+(?:as\s+of\s+)?(\w+ \d{1,2},\s+\d{4})", re.IGNORECASE),
    re.compile(r"dated\s+(\w+ \d{1,2},\s+\d{4})", re.IGNORECASE),
    re.compile(r"dated\s+(\d{4}-\d{2}-\d{2})", re.IGNORECASE),
]


def _extract_amendment_date(first_page_text: str) -> Optional[str]:
    """Extract effective date from amendment text (best-effort, stdlib only)."""
    for pattern in _DATE_PATTERNS:
        match = pattern.search(first_page_text[:3000])
        if match:
            return match.group(1)
    return None


# ── Main classifier ───────────────────────────────────────────────────────────

def classify_role(
    document_id: str,
    filename: str,
    first_page_text: str,
    family_id: str,
) -> RoleLabel:
    """
    Classify the role of a document within a contract family.

    Parameters
    ----------
    document_id:
        Unique document identifier.
    filename:
        Original filename (used for filename-cue matching).
    first_page_text:
        Extracted text from the first page (used for header-cue + zero-shot).
    family_id:
        Family this document belongs to.

    Returns
    -------
    RoleLabel
        Contains role, confidence, per-signal evidence, and needs_human_confirmation flag.
    """
    settings = get_settings()

    # Signal 1: filename cue
    fn_role, fn_confidence = _filename_cue(filename)

    # Signal 2: header cue
    hdr_role, hdr_confidence = _header_cue(first_page_text)

    # Signal 3: zero-shot (gated by feature flag)
    zs_role: Optional[DocumentRole] = None
    zs_score: float = 0.0
    zs_label: str = ""
    if settings.P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED:
        hint_role = hdr_role or fn_role
        zs_role, zs_score, zs_label, _ = _zeroshot_role(first_page_text, hint_role=hint_role)
    else:
        logger.debug(
            "P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED=false; skipping zero-shot for %s",
            document_id,
        )

    signals = {
        "filename_cue": fn_role.value if fn_role else None,
        "filename_confidence": fn_confidence,
        "header_cue": hdr_role.value if hdr_role else None,
        "header_confidence": hdr_confidence,
        "zeroshot_label": zs_role.value if zs_role else None,
        "zeroshot_score": zs_score,
    }

    # Convergence: collect non-None signals
    signal_roles: list[DocumentRole] = [r for r in [fn_role, hdr_role, zs_role] if r is not None]
    unique_roles = set(signal_roles)

    if not signal_roles:
        # No signal fired at all
        return RoleLabel(
            document_id=document_id,
            family_id=family_id,
            role=DocumentRole.UNKNOWN.value,
            confidence=0.0,
            signals=signals,
            needs_human_confirmation=True,
        )

    if len(unique_roles) == 1:
        # All signals agree
        agreed_role = unique_roles.pop()
        # Weighted average confidence
        confidences = [c for c in [fn_confidence, hdr_confidence, zs_score] if c > 0.0]
        avg_confidence = sum(confidences) / len(confidences) if confidences else 0.0

        # Extract amendment date if applicable
        amendment_date = None
        if agreed_role == DocumentRole.AMENDMENT:
            amendment_date = _extract_amendment_date(first_page_text)

        needs_human = avg_confidence < settings.P3_ROLE_CONFIDENCE_FLOOR

        return RoleLabel(
            document_id=document_id,
            family_id=family_id,
            role=agreed_role.value if not needs_human else DocumentRole.UNKNOWN.value,
            confidence=avg_confidence,
            signals=signals,
            needs_human_confirmation=needs_human,
            amendment_effective_date=amendment_date,
        )

    # Signals disagree — pick best-confidence signal as tiebreaker
    # but always flag for human confirmation
    best_role_candidate: Optional[DocumentRole] = None
    best_conf = 0.0
    for role, conf in [(fn_role, fn_confidence), (hdr_role, hdr_confidence), (zs_role, zs_score)]:
        if role is not None and conf > best_conf:
            best_conf = conf
            best_role_candidate = role

    final_confidence = best_conf
    final_needs_human = (
        final_confidence < settings.P3_ROLE_CONFIDENCE_FLOOR
        or len(unique_roles) > 1
    )

    return RoleLabel(
        document_id=document_id,
        family_id=family_id,
        role=DocumentRole.UNKNOWN.value if final_needs_human else (
            best_role_candidate.value if best_role_candidate else DocumentRole.UNKNOWN.value
        ),
        confidence=final_confidence,
        signals=signals,
        needs_human_confirmation=final_needs_human,
    )
