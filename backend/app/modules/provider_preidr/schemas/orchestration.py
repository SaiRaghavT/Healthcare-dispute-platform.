"""Pydantic contracts for the Agent A02 Phase 4 orchestration pipeline."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimConsistencyResult,
    ClaimFinancialAnalysis,
    RemittanceReconciliationResult,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyDetectionResult
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationResult,
)
from backend.app.modules.provider_preidr.schemas.warnings import AnalysisWarning

SourceType = Literal["STAGED", "CANONICAL"]
PipelineAnalysisStatus = Literal["COMPLETED", "FAILED"]


class A02PipelineResult(BaseModel):
    """Structured result returned by the Agent A02 Phase 4 end-to-end orchestrator."""

    model_config = ConfigDict(extra="forbid")

    analysis_id: UUID
    source_type: SourceType
    source_id: UUID
    dispute_id: UUID | None = None
    analysis_version: int = Field(ge=1)
    is_latest: bool
    analysis_status: PipelineAnalysisStatus
    source_snapshot_hash: str
    financial: ClaimFinancialAnalysis
    consistency: ClaimConsistencyResult
    remittance: RemittanceReconciliationResult
    claim_record_adjustment_comparison: RemittanceReconciliationResult
    segmentation: ClaimSegmentationResult
    anomaly: AnomalyDetectionResult
    warnings: list[str] = Field(default_factory=list)
    structured_warnings: list[AnalysisWarning] = Field(default_factory=list)
    stale_retries: int = Field(default=0, ge=0)
    deadlock_retries: int = Field(default=0, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

