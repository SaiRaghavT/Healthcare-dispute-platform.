"""LangGraph-compatible shared state for eight-agent orchestration."""
from __future__ import annotations

from typing import Any, TypedDict

from .orchestrator_schemas import (AgentExecutionError, AgentExecutionMetadata,
                                   OrchestratorRequest, OrchestratorResponse)
from ..qpa_schemas import QPAValidationOutput
from .py05_schemas import PY05DocumentProcessingResult
from ..py07_execution_schemas import PY07ExecutionResult
from ..agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from ..agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from ..agents.py11_batching.schemas import BatchAssessmentResponse
from ..agents.py12_financial_exposure.schemas import FinancialAssessmentResponse
from ..agents.py13_dispute_triage.schemas import TriageAssessmentResponse
from ..agents.py15_negotiation_strategy.schemas import NegotiationAssessmentResponse
from ..agents.py16_idr_readiness.schemas import PY16Response


class PayerOrchestratorState(TypedDict, total=False):
    payload: OrchestratorRequest | dict[str, Any]
    request: OrchestratorRequest
    correlation_id: str
    dispute_id: str
    initial_agent_inputs: dict[str, Any]
    py05_result: QPAValidationOutput | None
    py05_document_result: PY05DocumentProcessingResult | None
    py07_result: EligibilityAssessmentResponse | None
    py07_execution: PY07ExecutionResult | None
    py08_result: DeadlineAssessmentResponse | None
    py11_result: BatchAssessmentResponse | None
    py12_result: FinancialAssessmentResponse | None
    py13_result: TriageAssessmentResponse | None
    py15_result: NegotiationAssessmentResponse | None
    py16_result: PY16Response | None
    py05_metadata: AgentExecutionMetadata
    py07_metadata: AgentExecutionMetadata
    py08_metadata: AgentExecutionMetadata
    py11_metadata: AgentExecutionMetadata
    py12_metadata: AgentExecutionMetadata
    py13_metadata: AgentExecutionMetadata
    py15_metadata: AgentExecutionMetadata
    py16_metadata: AgentExecutionMetadata
    py05_error: AgentExecutionError | None
    py07_error: AgentExecutionError | None
    py08_error: AgentExecutionError | None
    py11_error: AgentExecutionError | None
    py12_error: AgentExecutionError | None
    py13_error: AgentExecutionError | None
    py15_error: AgentExecutionError | None
    py16_error: AgentExecutionError | None
    agent_execution: dict[str, AgentExecutionMetadata]
    agent_errors: list[AgentExecutionError]
    human_review_required: bool
    human_review_reasons: list[str]
    overall_execution_status: str
    response: OrchestratorResponse
    validation_errors: list[str]
