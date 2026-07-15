"""
Settings for LexGuard AI.

Single source of truth for all configuration.  All code must call
`get_settings()` — never read `os.environ` directly.
"""
from __future__ import annotations

from functools import lru_cache
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str = "sqlite:///./lexguard.db"

    # ── Neo4j ─────────────────────────────────────────────────────────────────
    USE_NEO4J: bool = False
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "lexguard_dev"

    # ── Qdrant ────────────────────────────────────────────────────────────────
    USE_QDRANT: bool = False
    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_COLLECTION: str = "clauses"

    # ── Embeddings ────────────────────────────────────────────────────────────
    EMBEDDING_MODEL: str = "BAAI/bge-large-en-v1.5"
    EMBEDDING_DIM: int = 1024
    EMBEDDING_DEVICE: str = "cpu"

    # ── NLI ───────────────────────────────────────────────────────────────────
    NLI_BACKEND: str = "local"  # "local" | "claude"
    NLI_MODEL: str = "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli"

    # ── Anthropic (only when NLI_BACKEND="claude") ────────────────────────────
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-opus-4-5"

    # ── Storage ───────────────────────────────────────────────────────────────
    DATA_DIR: str = "./data"
    HF_HOME: str = "./.hf_cache"

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS_ORIGINS: List[str] = ["http://localhost:3000", "http://localhost:3001"]

    # ── P1: Clause Detection & Classification ─────────────────────────────────
    P1_CLASSIFIER_BACKEND: str = "nli"  # "nli" | "claude"
    P1_LABEL_THRESHOLD: float = 0.35
    P1_LOW_CONFIDENCE_THRESHOLD: float = 0.50
    P1_NO_TEXT_LAYER_CHAR_THRESHOLD: int = 50
    P1_MAX_UPLOAD_MB: int = 25
    P1_ALLOWED_MIME: List[str] = ["application/pdf", "text/plain", "text/html"]
    P1_TAXONOMY_PATH: str = "./data/taxonomy/ledgar_cuad_labels.json"

    # ── Celery ────────────────────────────────────────────────────────────────
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    # ── P2: Clause Dependency Detection ──────────────────────────────────────
    # Master enable: when False all P2 endpoints return 501
    P2_DEPENDENCY_DETECTION: bool = False
    # Gates NLI-based implicit inference (runs after deterministic spine)
    P2_ENABLE_IMPLICIT_NLI: bool = False
    # Cosine similarity floor for NLI candidate pair pre-filter
    P2_NLI_SIM_THRESHOLD: float = 0.60
    # Hard cap on NLI candidate pairs per document run
    P2_NLI_MAX_PAIRS: int = 500
    # Batch size for shared nli() calls
    P2_NLI_BATCH_SIZE: int = 16

    # ── P3: Cross-Document Alignment ──────────────────────────────────────────
    # Master enable: when False all P3 endpoints return 501
    P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED: bool = False
    # Exhibit-completeness gate (fail-closed; must not be disabled in production)
    P3_COMPLETENESS_GATE_ENABLED: bool = True
    # Allows staged enablement of the zero-shot role tiebreaker
    P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED: bool = True
    # Qdrant top-k MSA clauses retrieved per SOW/exhibit/amendment clause
    P3_CANDIDATE_TOP_K: int = 10
    # Cosine similarity floor for cross-document candidate pair admission
    P3_PAIR_SIM_THRESHOLD: float = 0.62
    # Hard cap on NLI candidate pairs per family run (cost guardrail)
    P3_NLI_MAX_PAIRS: int = 800
    # Batch size for shared nli() calls in P3
    P3_NLI_BATCH_SIZE: int = 16
    # Below this role confidence the role is UNKNOWN + needs_human_confirmation=true
    P3_ROLE_CONFIDENCE_FLOOR: float = 0.55

    # ── P4: Legal Playbook Alignment ──────────────────────────────────────────
    # Master enable: when False all P4 endpoints return 501
    ENABLE_P4_COMPLIANCE: bool = False
    # Independently toggles Stage 4 unfair-term screening
    UNFAIR_TOS_SCREENING: bool = False
    # Qdrant collection holding embedded playbook rule statements
    QDRANT_PLAYBOOK_COLLECTION: str = "playbook_rules"
    # Top-k playbook rules retrieved per clause
    PLAYBOOK_RETRIEVAL_TOPK: int = 5
    # Cosine similarity floor for governing-rule retrieval; below → NO_RULE
    PLAYBOOK_RETRIEVAL_THRESHOLD: float = 0.62

    # ── P5: Redline Suggestions ───────────────────────────────────────────────
    # Master enable: when False all P5 endpoints return 501
    P5_REDLINE_ENABLED: bool = False
    # Gates the Claude synthesis leg (Stage 3); off → skeleton-only diff
    P5_LLM_SYNTHESIS_ENABLED: bool = False
    # Entailment score floor for the NLI hard gate (Stage 4)
    P5_NLI_THRESHOLD: float = 0.85
    # Bounded regeneration attempts on NLI gate failure
    P5_MAX_REDLINE_RETRIES: int = 2
    # Export gate: require grounding_verified (set only by citation_agent)
    P5_EXPORT_REQUIRE_GROUNDING: bool = True

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors(cls, v: object) -> object:
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @field_validator("P1_ALLOWED_MIME", mode="before")
    @classmethod
    def _parse_allowed_mime(cls, v: object) -> object:
        if isinstance(v, str):
            return [m.strip() for m in v.split(",") if m.strip()]
        return v

    @field_validator("NLI_BACKEND")
    @classmethod
    def _validate_nli_backend(cls, v: str) -> str:
        allowed = {"local", "claude"}
        if v not in allowed:
            raise ValueError(f"NLI_BACKEND must be one of {allowed}, got '{v}'")
        return v

    @field_validator("P1_CLASSIFIER_BACKEND")
    @classmethod
    def _validate_p1_classifier_backend(cls, v: str) -> str:
        allowed = {"nli", "claude"}
        if v not in allowed:
            raise ValueError(f"P1_CLASSIFIER_BACKEND must be one of {allowed}, got '{v}'")
        return v

    @field_validator("EMBEDDING_DEVICE")
    @classmethod
    def _validate_device(cls, v: str) -> str:
        allowed = {"cpu", "cuda", "mps"}
        if v not in allowed:
            raise ValueError(f"EMBEDDING_DEVICE must be one of {allowed}, got '{v}'")
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the singleton Settings instance.  Cached after first call."""
    return Settings()
