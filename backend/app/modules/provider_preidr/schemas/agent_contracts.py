"""Versioned, strict references passed between provider pre-IDR agents."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


Hash256 = str


class AgentContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["1.0"] = "1.0"


class ArtifactRef(AgentContract):
    artifact_type: str = Field(min_length=1, max_length=64)
    artifact_id: UUID
    version: str = Field(min_length=1, max_length=64)
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: str = Field(min_length=1, max_length=32)


class ClaimContextRef(AgentContract):
    canonical_claim_id: UUID
    claim_version: int = Field(ge=1)
    provider_organization_id: UUID
    canonical_claim_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class A02AnalysisRef(AgentContract):
    analysis_id: UUID
    analysis_version: int = Field(ge=1)
    source_snapshot_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["COMPLETED", "FAILED"]
    canonical_claim_reference: ClaimContextRef


class A03AssessmentRef(AgentContract):
    assessment_id: UUID
    assessment_version: int = Field(ge=1)
    analysis: A02AnalysisRef


class A04InterpretationRef(AgentContract):
    assessment_id: UUID
    claim_reference: ClaimContextRef
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    rule_or_model_version: str = Field(min_length=1)


class A05DeterminationRef(AgentContract):
    determination_id: UUID
    claim_reference: ClaimContextRef
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    rule_version: str = Field(min_length=1)


class A06AssessmentRef(AgentContract):
    assessment_id: UUID
    claim_reference: ClaimContextRef
    input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    trigger_event_ids: tuple[UUID, ...] = ()


class DocumentEvidenceRef(AgentContract):
    document_id: UUID
    document_version: int = Field(ge=1)
    processing_run_id: UUID
    page_number: int | None = Field(default=None, ge=1)
    chunk_id: str | None = Field(default=None, min_length=1, max_length=256)
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    extraction_confidence: float | None = Field(default=None, ge=0, le=1)


class A10AssessmentRef(AgentContract):
    assessment_id: UUID
    assessment_version: int = Field(ge=1)
    checklist_version: str = Field(min_length=1, max_length=64)
    readiness_status: Literal[
        "READY", "PARTIALLY_READY", "NOT_READY", "INSUFFICIENT_DATA"
    ]
    dispute_reference: UUID
    evidence_references: tuple[DocumentEvidenceRef, ...] = ()


class AgentRunEnvelope(AgentContract):
    agent_id: str = Field(min_length=1, max_length=32)
    run_id: UUID
    organization_id: UUID
    dispute_id: UUID | None = None
    claim_reference: ClaimContextRef | None = None
    input_artifact_references: tuple[ArtifactRef, ...] = ()
    output_artifact_reference: ArtifactRef | None = None
    execution_status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    rule_version: str = Field(min_length=1, max_length=64)
    model_version: str | None = Field(default=None, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)
    started_at: datetime
    completed_at: datetime | None = None
    audit_actor: UUID


class DocumentClaimAssociation(AgentContract):
    """Contract for a future tenant-validated document/claim association."""

    document_id: UUID
    document_version: int = Field(ge=1)
    canonical_claim_id: UUID
    provider_organization_id: UUID
    provenance: Literal["USER_SELECTED", "SYSTEM_MATCHED", "IMPORTED"]
    associated_by_user_id: UUID
    associated_at: datetime
