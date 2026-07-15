"""
Table-driven deviation scoring & risk tagging for P4.

``score(nli_label, rule_severity, mandatory, condition_met) -> RiskTag``

INVARIANT: This module is purely deterministic — no learned parameters,
no LLM calls.  Confidence (NLI raw score / extraction_confidence) is never
read or combined here; risk tagging depends only on the NLI *label*, the
playbook rule's declared severity/mandatory flag, and P2 condition state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.constants import ComplianceStatus, NLILabel, RiskCategory, Severity

_VALID_CATEGORIES = {c.value for c in RiskCategory}


@dataclass(frozen=True)
class RiskTag:
    status: str          # ComplianceStatus value
    severity: Optional[str]     # Severity value, or None when COMPLIANT
    risk_category: Optional[str]  # RiskCategory value
    risk_level: Optional[str]   # e.g. "mandatory-violation", "standard-deviation"


def _map_category(category: str) -> str:
    """Map a playbook rule's taxonomy category onto RiskCategory (fallback OTHER)."""
    upper = (category or "").upper()
    return upper if upper in _VALID_CATEGORIES else RiskCategory.OTHER.value


def score(
    nli_label: str,
    rule_severity: str,
    mandatory: bool,
    rule_category: str,
    condition_met: bool = True,
    condition_clause_id: Optional[str] = None,
) -> RiskTag:
    """
    Deterministic mapping:

      (nli_label, rule.severity, rule.mandatory, P2 condition_state)
        -> (ComplianceStatus, Severity, RiskCategory, risk_level)

    An unmet P2 activating condition always yields CONDITIONAL, regardless
    of the NLI verdict — the clause cannot yet be judged.
    """
    risk_category = _map_category(rule_category)

    if not condition_met:
        return RiskTag(
            status=ComplianceStatus.CONDITIONAL.value,
            severity=rule_severity,
            risk_category=risk_category,
            risk_level="conditional",
        )

    if nli_label == NLILabel.ENTAIL.value:
        return RiskTag(
            status=ComplianceStatus.COMPLIANT.value,
            severity=None,
            risk_category=risk_category,
            risk_level="none",
        )

    if nli_label == NLILabel.CONTRADICT.value:
        return RiskTag(
            status=ComplianceStatus.VIOLATING.value,
            severity=rule_severity,
            risk_category=risk_category,
            risk_level="mandatory-violation" if mandatory else "standard-violation",
        )

    # neutral
    return RiskTag(
        status=ComplianceStatus.DEVIATING.value,
        severity=rule_severity,
        risk_category=risk_category,
        risk_level="mandatory-deviation" if mandatory else "standard-deviation",
    )
