"""
Pydantic I/O schemas for P4: Legal Playbook Alignment.

Invariants enforced here:
  - ``severity`` (policy) and ``extraction_confidence`` / ``confidence``
    (measurement) are always SEPARATE fields — never combined into one score.
  - ``grounding_verified`` is read-only from P4's perspective; set exclusively
    by ``citation_agent``.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

from app.constants import Severity


# ── Playbook ingestion ───────────────────────────────────────────────────────

class PlaybookRuleIn(BaseModel):
    """A single rule within a playbook registration payload."""
    rule_key: str = Field(..., min_length=1)
    category: str = Field(..., min_length=1)
    statement: str = Field(..., min_length=1)
    preferred_language: Optional[str] = None
    severity: str
    mandatory: bool = False
    approver_role: Optional[str] = None

    @field_validator("severity")
    @classmethod
    def _validate_severity(cls, v: str) -> str:
        valid = {s.value for s in Severity}
        if v not in valid:
            raise ValueError(f"severity must be one of {sorted(valid)}, got '{v}'")
        return v


class PlaybookIn(BaseModel):
    """Request body to register/version a playbook."""
    name: str = Field(..., min_length=1, max_length=255)
    version: int = Field(..., ge=1)
    rules: List[PlaybookRuleIn] = Field(..., min_length=1)


class PlaybookCreated(BaseModel):
    """Response after registering a playbook."""
    playbook_id: str
    version: int
    rule_count: int


# ── Compliance run trigger ───────────────────────────────────────────────────

class ComplianceRunRequest(BaseModel):
    """Request body to trigger a compliance run."""
    playbook_id: Optional[str] = None
    version: Optional[int] = None


class ComplianceRunResponse(BaseModel):
    """Response after enqueuing a compliance run."""
    run_id: str
    status: str = "queued"


# ── Compliance finding / report ──────────────────────────────────────────────

class ComplianceFinding(BaseModel):
    """
    A single P4 compliance finding.

    ``severity`` and ``extraction_confidence``/``confidence`` are DISTINCT
    fields — severity is a policy fact from the governing rule;
    extraction_confidence/confidence are measurements. Never blended.
    """
    id: str
    clause_id: str
    rule_id: Optional[str] = None
    status: str  # ComplianceStatus value
    severity: Optional[str] = None                 # policy — from Playbook_Rule
    extraction_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)  # from P1
    risk_level: Optional[str] = None
    risk_category: Optional[str] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)  # raw NLI
    nli_label: Optional[str] = None
    unfair_labels: List[str] = Field(default_factory=list)
    condition_clause_id: Optional[str] = None
    effective_source: Optional[str] = None
    grounding_verified: bool = False  # read-only here; set only by citation_agent


class ComplianceSummary(BaseModel):
    compliant: int = 0
    deviating: int = 0
    violating: int = 0
    conditional: int = 0
    no_rule: int = 0
    unevaluable: int = 0


class ComplianceReport(BaseModel):
    """Structured compliance report for GET /documents/{id}/compliance."""
    document_id: str
    playbook_id: Optional[str] = None
    playbook_version: Optional[int] = None
    findings: List[ComplianceFinding] = Field(default_factory=list)
    summary: ComplianceSummary = Field(default_factory=ComplianceSummary)


# ── Approval routing ──────────────────────────────────────────────────────────

class ApprovalTask(BaseModel):
    id: str
    finding_id: str
    rule_id: Optional[str] = None
    approver_role: str
    state: str  # ReviewActionState value


class ApprovalsResponse(BaseModel):
    approvals: List[ApprovalTask] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    """Request body for POST /approvals/{id}/route."""
    decision: str  # "approve" | "reject" | "reassign"
    approver_role: Optional[str] = None  # caller's claimed role; must match resolved approver_role
    note: Optional[str] = None

    @field_validator("decision")
    @classmethod
    def _validate_decision(cls, v: str) -> str:
        valid = {"approve", "reject", "reassign"}
        if v not in valid:
            raise ValueError(f"decision must be one of {sorted(valid)}, got '{v}'")
        return v


class ApprovalDecisionResponse(BaseModel):
    approval_id: str
    state: str


# ── Internal orchestration result ────────────────────────────────────────────

class ComplianceRunResult(BaseModel):
    """Result of a full ComplianceEvaluator.run() call."""
    document_id: str
    playbook_id: str
    playbook_version: int
    findings: List[ComplianceFinding] = Field(default_factory=list)
    approvals: List[ApprovalTask] = Field(default_factory=list)
