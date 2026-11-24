"""Pydantic v2 public contracts for coordinating the payer-side agents."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..qpa_schemas import QPAValidationConfig, QPAValidationInput, QPAValidationOutput
from .py05_schemas import PY05DocumentInput, PY05DocumentProcessingResult
from ..py07_api_schemas import ExecuteAssessmentBody
from ..py07_execution_schemas import PY07ExecutionMode, PY07ExecutionResult
from ..agents.py07_eligibility_pathway.schemas import (EligibilityAssessmentRequest,
                                                         EligibilityAssessmentResponse, PY07Config)
from ..agents.py08_deadline_compliance.schemas import (DeadlineAssessmentRequest,
                                                        DeadlineAssessmentResponse, DeadlineRuleConfig)
from ..agents.py11_batching.schemas import BatchAssessmentRequest, BatchAssessmentResponse, BatchingConfig
from ..agents.py12_financial_exposure.schemas import (FinancialAssessmentRequest,
                                                       FinancialAssessmentResponse, PY12Config)
from ..agents.py13_dispute_triage.schemas import (TriageAssessmentRequest,
                                                   TriageAssessmentResponse, PY13Config)
from ..agents.py15_negotiation_strategy.schemas import (NegotiationAssessmentRequest,
                                                         NegotiationAssessmentResponse, PY15Config)
from ..agents.py16_idr_readiness.schemas import PY16Config, PY16Request, PY16Response


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AgentName(StrEnum):
    PY05 = "PY-05"
    PY07 = "PY-07"
    PY08 = "PY-08"
    PY11 = "PY-11"
    PY12 = "PY-12"
    PY13 = "PY-13"
    PY15 = "PY-15"
    PY16 = "PY-16"


class AgentRunStatus(StrEnum):
    SUCCESS = "SUCCESS"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    VALIDATION_FAILURE = "VALIDATION_FAILURE"
    EXECUTION_EXCEPTION = "EXECUTION_EXCEPTION"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    MISSING_RESULT = "MISSING_RESULT"
    SKIPPED = "SKIPPED"


class OverallExecutionStatus(StrEnum):
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class AgentExecutionMetadata(StrictModel):
    agent: AgentName
    status: AgentRunStatus
    result_status: str | None = None
    assessment_id: str | None = None
    message: str | None = None


class AgentExecutionError(StrictModel):
    agent: AgentName
    category: AgentRunStatus
    code: str
    message: str


class OrchestratorRequest(StrictModel):
    """Typed base payloads plus caller-owned context for downstream agents."""
    correlation_id: str = Field(min_length=1)
    dispute_id: str = Field(min_length=1)
    py05_input: QPAValidationInput
    py07_input: EligibilityAssessmentRequest
    py08_input: DeadlineAssessmentRequest
    py11_input: BatchAssessmentRequest
    py12_input: FinancialAssessmentRequest
    # These are context templates. Their upstream-context fields are replaced with the
    # actual typed results produced by this run; their caller-supplied metadata is kept.
    py13_context: TriageAssessmentRequest
    py15_context: NegotiationAssessmentRequest
    py16_context: PY16Request
    py05_config: QPAValidationConfig | None = None
    py05_document_input: PY05DocumentInput | None = None
    py07_config: PY07Config | None = None
    py07_execution_mode: PY07ExecutionMode = PY07ExecutionMode.LEGACY_COMPATIBLE
    py07_submission: ExecuteAssessmentBody | None = None
    py07_idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    py08_config: DeadlineRuleConfig | None = None
    py11_config: BatchingConfig | None = None
    py12_config: PY12Config | None = None
    py13_config: PY13Config | None = None
    py15_config: PY15Config | None = None
    py16_config: PY16Config | None = None


class OrchestratorResponse(StrictModel):
    correlation_id: str
    dispute_id: str
    overall_execution_status: OverallExecutionStatus
    py05_result: QPAValidationOutput | None = None
    py05_document_result: PY05DocumentProcessingResult | None = None
    py07_result: EligibilityAssessmentResponse | None = None
    py07_execution: PY07ExecutionResult | None = None
    py08_result: DeadlineAssessmentResponse | None = None
    py11_result: BatchAssessmentResponse | None = None
    py12_result: FinancialAssessmentResponse | None = None
    py13_result: TriageAssessmentResponse | None = None
    py15_result: NegotiationAssessmentResponse | None = None
    py16_result: PY16Response | None = None
    agent_execution: list[AgentExecutionMetadata] = Field(default_factory=list)
    agent_errors: list[AgentExecutionError] = Field(default_factory=list)
    human_review_required: bool
    human_review_reasons: list[str] = Field(default_factory=list)
    is_legal_determination: bool = False
    is_submission_authorization: bool = False
    validation_errors: list[str] = Field(default_factory=list)


AgentPayload = Any
