"""LangGraph orchestration for the payer Pre-IDR agents."""

import asyncio
import base64
import binascii
import hashlib
import inspect
import logging
import multiprocessing
import time
from collections.abc import Mapping
from multiprocessing.connection import Connection
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from psycopg2 import Error as PsycopgError

from backend.app.core.llm import LLMConfigurationError, get_shared_llm_service
from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import (
    initialize_review_lifecycle,
)
from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)
from backend.app.modules.payer_preidr.agents.communication_quality_agent import (
    communication_quality_agent,
)
from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)
from backend.app.modules.payer_preidr.agents.dispute_intake_agent import (
    DisputeIntakeAgent,
)
from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    document_intelligence_agent,
)
from backend.app.modules.payer_preidr.agents.evidence_readiness_agent import (
    evidence_readiness_agent,
)
from backend.app.modules.payer_preidr.agents.qpa_validation_agent import (
    qpa_validation_agent,
)
from backend.app.modules.payer_preidr.agents.eligibility_pathway_agent import (
    eligibility_pathway_agent,
)
from backend.app.modules.payer_preidr.agents.deadline_compliance_agent import (
    deadline_compliance_agent,
)
from backend.app.modules.payer_preidr.agents.similar_dispute_agent import (
    similar_dispute_agent,
)
from backend.app.modules.payer_preidr.services.upstream_adapter_service import (
    run_py11_for_workflow,
    run_py12_for_workflow,
    run_py13_for_workflow,
    run_py15_for_workflow,
    run_py16_for_workflow,
)
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    evaluate_policy_runtime_governance,
    resolve_runtime_agent_config,
    strip_governance_metadata,
)
from backend.app.modules.payer_preidr.agent_registry import (
    PAYER_PREIDR_AGENT_IDS,
    PAYER_PREIDR_NODE_BY_AGENT,
)
from backend.app.modules.payer_preidr.graph.payment_validation_graph import (
    payment_validation_graph,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    MAX_FILE_SIZE,
    DocumentExtractionError,
)
from backend.app.modules.payer_preidr.services.intake_service import (
    get_duplicate_check_status,
    validate_intake,
)
from backend.app.modules.payer_preidr.services.workflow_failure_service import (
    BusinessRuleFailure,
    ClassifiedWorkflowFailure,
    classify_failure,
)
from backend.app.modules.payer_preidr.services.workflow_business_status import (
    derive_business_status,
)
from backend.app.modules.payer_preidr.services.document_upload_service import (
    MAX_TOTAL_UPLOAD_SIZE,
    MAX_WORKFLOW_DOCUMENTS,
)


logger = logging.getLogger(__name__)


class PreIDRWorkflowState(TypedDict, total=False):
    workflow_id: str
    organization_id: str
    audit_actor: str
    lease_token: str
    trace_id: str
    intake_payload: dict[str, Any]
    filename: str
    content: bytes
    document_id: str
    upload_sha256: str
    duplicate_of: str
    uploaded_documents: list[dict[str, Any]]
    dispute: dict[str, Any]
    duplicate_check_status: str
    duplicate_check_review_required: bool
    document_result: dict[str, Any]
    document_results: list[dict[str, Any]]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    qpa_input: dict[str, Any]
    qpa_rules: dict[str, Any]
    qpa_validation_result: dict[str, Any]
    payment_rules: dict[str, Any]
    payment_validation_result: dict[str, Any]
    eligibility_input: dict[str, Any]
    eligibility_rules: dict[str, Any]
    eligibility_pathway_result: dict[str, Any]
    deadline_input: dict[str, Any]
    deadline_rules: dict[str, Any]
    crm_events: list[dict[str, Any]]
    deadline_compliance_result: dict[str, Any]
    evidence_rules: dict[str, Any]
    evidence_readiness_result: dict[str, Any]
    communication_draft: str
    generate_communication_draft: bool
    communication_template: str
    communication_quality_result: dict[str, Any]
    similar_dispute_result: dict[str, Any]
    batching_input: dict[str, Any]
    batching_config: dict[str, Any]
    batching_result: dict[str, Any]
    financial_input: dict[str, Any]
    financial_config: dict[str, Any]
    financial_exposure_result: dict[str, Any]
    triage_input: dict[str, Any]
    triage_config: dict[str, Any]
    dispute_triage_result: dict[str, Any]
    negotiation_input: dict[str, Any]
    negotiation_config: dict[str, Any]
    negotiation_strategy_result: dict[str, Any]
    readiness_input: dict[str, Any]
    readiness_config: dict[str, Any]
    idr_readiness_result: dict[str, Any]
    review_lifecycle: dict[str, Any]
    rule_configuration_snapshot: dict[str, Any]
    agent_status: dict[str, str]
    errors: list[dict[str, Any]]
    workflow_status: str
    business_status: str


_AGENTS = PAYER_PREIDR_AGENT_IDS
DOCUMENT_TIMEOUT_SECONDS = 30
_DOCUMENT_WORKER_LIMIT = asyncio.Semaphore(2)


class IsolatedWorkerError(Exception):
    def __init__(self, error_type: str, category: str, retryable: bool):
        super().__init__(error_type)
        self.failure_category = category
        self.retryable = retryable


DocumentWorkerError = ClassifiedWorkflowFailure


def _failure_category(error: Exception) -> tuple[str, bool]:
    return classify_failure(error)


def _validate_agent_output(
    agent: str,
    result: Any,
    *,
    status_field: str,
    valid_statuses: tuple[str, ...],
    required_types: Mapping[str, type | tuple[type, ...]],
) -> dict[str, Any]:
    if not isinstance(result, Mapping):
        raise ClassifiedWorkflowFailure(
            f"{agent} returned no mapping result.",
            "PERMANENT_PROCESSING",
        )
    if any(
        field not in result or not isinstance(result[field], expected_type)
        for field, expected_type in required_types.items()
    ):
        raise ClassifiedWorkflowFailure(
            f"{agent} returned an incomplete result contract.",
            "PERMANENT_PROCESSING",
        )
    if result.get(status_field) not in valid_statuses:
        raise ClassifiedWorkflowFailure(
            f"{agent} returned an unsupported result status.",
            "PERMANENT_PROCESSING",
        )
    return dict(result)


def _process_entry(connection: Connection, target, args: tuple[Any, ...]) -> None:
    try:
        connection.send((True, target(*args)))
    except Exception as exc:
        category, retryable = _failure_category(exc)
        connection.send(
            (
                False,
                {
                    "type": type(exc).__name__,
                    "category": category,
                    "retryable": retryable,
                },
            )
        )
    finally:
        connection.close()


def _process_document(filename: str, content: bytes):
    return document_intelligence_agent.process_document(filename, content)


def _stop_process(process: multiprocessing.Process) -> None:
    if process.is_alive():
        process.terminate()
        process.join(timeout=1)
    if process.is_alive():
        process.kill()
        process.join(timeout=1)


async def _run_isolated_process(target, args: tuple[Any, ...], timeout: float):
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_process_entry,
        args=(sender, target, args),
        daemon=True,
    )
    try:
        process.start()
    except Exception:
        receiver.close()
        sender.close()
        raise
    sender.close()
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while asyncio.get_running_loop().time() < deadline:
            if receiver.poll():
                try:
                    succeeded, value = receiver.recv()
                except EOFError as exc:
                    raise IsolatedWorkerError(
                        "Worker exited without a result.",
                        "TRANSIENT_INFRASTRUCTURE",
                        True,
                    ) from exc
                await asyncio.to_thread(process.join, 1)
                if process.is_alive():
                    _stop_process(process)
                if not succeeded:
                    raise IsolatedWorkerError(
                        value["type"],
                        value["category"],
                        value["retryable"],
                    )
                return value
            if not process.is_alive():
                raise IsolatedWorkerError(
                    "Worker exited without a result.",
                    "TRANSIENT_INFRASTRUCTURE",
                    True,
                )
            await asyncio.sleep(0.05)
        _stop_process(process)
        raise asyncio.TimeoutError
    except asyncio.CancelledError:
        _stop_process(process)
        raise
    finally:
        receiver.close()
        sender.close()
        if process.is_alive():
            _stop_process(process)
        process.close()


async def _analyze_document_isolated(filename: str, content: bytes):
    try:
        async with _DOCUMENT_WORKER_LIMIT:
            return await _run_isolated_process(
                _process_document,
                (filename, content),
                DOCUMENT_TIMEOUT_SECONDS,
            )
    except IsolatedWorkerError as exc:
        if exc.failure_category == "INVALID_INPUT":
            raise DocumentExtractionError("Document could not be analyzed.") from None
        raise DocumentWorkerError(
            "Document worker failed.",
            exc.failure_category,
        ) from None
    except (OSError, multiprocessing.ProcessError):
        raise DocumentWorkerError(
            "Document worker could not start.",
            "TRANSIENT_INFRASTRUCTURE",
        ) from None
    except RuntimeError as exc:
        raise DocumentWorkerError(
            "Document worker could not start.",
            _failure_category(exc)[0],
        ) from None


def _find_existing_with_retry(payload: dict[str, Any], organization_id: str):
    """Retry the read-only database lookup once after a transient connection error."""
    for attempt in range(2):
        try:
            return dispute_repository.find_existing_disputes(payload, organization_id)
        except (PsycopgError, RuntimeError) as exc:
            if _failure_category(exc)[0] != "DATABASE_CONNECTION":
                raise
            if attempt:
                raise
            time.sleep(0.1)


def _failed(
    state: PreIDRWorkflowState,
    agent: str,
    code: str,
    message: str,
    retryable: bool = False,
    failure_category: str = "PERMANENT_PROCESSING",
):
    logger.warning(
        "Pre-IDR workflow %s agent %s failed with %s",
        state.get("workflow_id", "unknown"),
        agent,
        code,
    )
    statuses = dict(state.get("agent_status", {}))
    statuses[agent] = "FAILED"
    return {
        "agent_status": statuses,
        "errors": [
            *state.get("errors", []),
            {
                "agent": agent,
                "code": code,
                "message": message,
                "retryable": retryable,
                "failure_category": failure_category,
            },
        ],
    }


def _persistable_state(state: PreIDRWorkflowState, duration_ms: int) -> dict[str, Any]:
    keys = (
        "dispute",
        "duplicate_check_status",
        "duplicate_check_review_required",
        "document_result",
        "document_results",
        "uploaded_documents",
        "reconciliation_result",
        "validation_result",
        "qpa_input",
        "qpa_validation_result",
        "payment_validation_result",
        "eligibility_input",
        "eligibility_rules",
        "eligibility_pathway_result",
        "deadline_input",
        "deadline_rules",
        "crm_events",
        "deadline_compliance_result",
        "evidence_readiness_result",
        "communication_draft",
        "generate_communication_draft",
        "communication_template",
        "communication_quality_result",
        "similar_dispute_result",
        "batching_input",
        "batching_config",
        "batching_result",
        "financial_input",
        "financial_config",
        "financial_exposure_result",
        "triage_input",
        "triage_config",
        "dispute_triage_result",
        "negotiation_input",
        "negotiation_config",
        "negotiation_strategy_result",
        "readiness_input",
        "readiness_config",
        "idr_readiness_result",
        "review_lifecycle",
        "rule_configuration_snapshot",
        "agent_status",
        "errors",
    )
    saved = {key: state[key] for key in keys if key in state}
    saved["last_duration_ms"] = duration_ms
    return saved


def _persist_checkpoint(
    state: PreIDRWorkflowState,
    updates: dict[str, Any],
    agent: str,
    duration_ms: int,
    terminal_status: str = "RUNNING",
) -> dict[str, Any]:
    merged = {**state, **updates}
    if state.get("lease_token"):
        workflow_repository.checkpoint(
            execution_id=state["workflow_id"],
            organization_id=state["organization_id"],
            lease_token=state["lease_token"],
            stage=agent,
            agent_status=merged.get("agent_status", {}),
            errors=merged.get("errors", []),
            workflow_state=_persistable_state(merged, duration_ms),
            overall_status=terminal_status,
            dispute_id=(merged.get("dispute") or {}).get("id"),
        )
    status = (
        merged.get("workflow_status", "PENDING")
        if agent == "FINALIZE"
        else merged.get("agent_status", {}).get(agent, "PENDING")
    )
    logger.info(
        "Pre-IDR agent execution workflow_id=%s trace_id=%s agent=%s status=%s duration_ms=%d",
        state.get("workflow_id", "unknown"),
        state.get("trace_id", state.get("workflow_id", "unknown")),
        agent,
        status,
        duration_ms,
    )
    return updates


def _checkpoint_node(agent: str, node):
    async def run(state: PreIDRWorkflowState):
        started = time.monotonic()
        result = node(state)
        if inspect.isawaitable(result):
            result = await result
        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        terminal_status = (
            result.get("workflow_status", "RUNNING")
            if agent == "FINALIZE"
            else "RUNNING"
        )
        return _persist_checkpoint(
            state,
            result,
            agent,
            duration_ms,
            terminal_status,
        )

    return run


_SAFE_LLM_ERROR_MESSAGES: dict[str, str] = {
    "LLM_CONFIGURATION_ERROR": "AI enrichment is unavailable due to an LLM configuration error.",
    "LLM_AUTH_ERROR": "AI enrichment is unavailable due to an AI provider authentication error.",
    "LLM_BAD_REQUEST": "AI enrichment is unavailable because the AI provider rejected the request.",
    "LLM_RATE_LIMITED": "AI enrichment is temporarily unavailable due to AI provider rate limiting.",
    "LLM_UPSTREAM_ERROR": "AI enrichment is temporarily unavailable due to an AI provider outage.",
    "LLM_TIMEOUT": "AI enrichment timed out; deterministic workflow results were preserved.",
    "LLM_NETWORK_ERROR": "AI enrichment is unavailable due to a network error.",
    "LLM_SCHEMA_ERROR": "AI enrichment returned an invalid structured response.",
    "LLM_REFUSAL": "AI enrichment was declined by the AI provider.",
    "LLM_REDIRECT_BLOCKED": "AI enrichment request redirect was blocked.",
    "LLM_SIMULATED_ERROR": "AI enrichment simulated failure occurred.",
    "LLM_ERROR": "AI enrichment is currently unavailable.",
}


def _safe_llm_error(provider_error_code: str | None) -> tuple[str, str]:
    normalized = (
        provider_error_code
        if isinstance(provider_error_code, str) and provider_error_code in _SAFE_LLM_ERROR_MESSAGES
        else "LLM_ERROR"
    )
    return normalized, _SAFE_LLM_ERROR_MESSAGES[normalized]


def _resolve_llm_service():
    """Return configured SharedLLMService or a static sanitized configuration error."""
    try:
        return get_shared_llm_service(), None
    except LLMConfigurationError as exc:
        logger.warning(
            "Shared LLM configuration invalid error_type=%s",
            type(exc).__name__,
        )
        return None, _SAFE_LLM_ERROR_MESSAGES["LLM_CONFIGURATION_ERROR"]


def _llm_error_entry(
    agent: str,
    provider_error_code: str,
) -> dict[str, Any]:
    safe_code, safe_message = _safe_llm_error(provider_error_code)
    return {
        "agent": agent,
        "code": "LLM_ERROR",
        "message": f"{safe_message} ({safe_code})",
        "retryable": False,
        "failure_category": "PERMANENT_PROCESSING",
    }


def _record_llm_unavailable(
    state: PreIDRWorkflowState,
    agent: str,
    target_result: dict[str, Any],
    *,
    provider_error_code: str,
    message: str | None = None,
    materially_affects_decision: bool,
    review_field: str | None = "review_required",
) -> list[dict[str, Any]]:
    del message  # Never propagate raw exception or environment text into persisted error details.
    safe_code, safe_message = _safe_llm_error(provider_error_code)
    target_result["ai_enrichment"] = {
        "available": False,
        "status": "UNAVAILABLE",
        "source": "DETERMINISTIC_FALLBACK",
        "error_code": "LLM_ERROR",
        "provider_error_code": safe_code,
        "message": safe_message,
        "material_review_required": materially_affects_decision,
        "redaction_applied": False,
    }
    if materially_affects_decision and review_field and review_field in target_result:
        target_result[review_field] = True
    return [
        *state.get("errors", []),
        _llm_error_entry(agent, safe_code),
    ]


def _apply_llm_enrichment(
    state: PreIDRWorkflowState,
    agent: str,
    target_result: dict[str, Any],
    field_key: str,
    llm_output: Any,
    *,
    materially_affects_decision: bool,
    review_field: str | None = "review_required",
) -> list[dict[str, Any]] | None:
    target_result[field_key] = llm_output.model_dump(mode="python")
    if getattr(llm_output, "ai_enrichment_available", False) and getattr(
        llm_output, "llm_status", None
    ) in ("SUCCEEDED", "MOCK"):
        target_result["ai_enrichment"] = {
            "available": True,
            "status": llm_output.llm_status,
            "source": llm_output.source,
            "redaction_applied": bool(getattr(llm_output, "redaction_applied", False)),
        }
        return None

    safe_code, safe_message = _safe_llm_error(getattr(llm_output, "error_code", None))
    target_result["ai_enrichment"] = {
        "available": False,
        "status": "UNAVAILABLE",
        "source": getattr(llm_output, "source", "DETERMINISTIC_FALLBACK"),
        "error_code": "LLM_ERROR",
        "provider_error_code": safe_code,
        "message": safe_message,
        "material_review_required": materially_affects_decision,
        "redaction_applied": bool(getattr(llm_output, "redaction_applied", False)),
    }
    if materially_affects_decision and review_field and review_field in target_result:
        target_result[review_field] = True
    return [
        *state.get("errors", []),
        _llm_error_entry(agent, safe_code),
    ]


def _document_narrative_text(document_result: Mapping[str, Any]) -> str:
    ocr_result = document_result.get("ocr_result")
    if isinstance(ocr_result, Mapping):
        ocr_text = ocr_result.get("extracted_text")
        if isinstance(ocr_text, str) and ocr_text.strip():
            return ocr_text
    snippets: list[str] = []
    field_evidence = document_result.get("field_evidence")
    if isinstance(field_evidence, Mapping):
        for value in field_evidence.values():
            if isinstance(value, str) and value.strip():
                snippets.append(value.strip())
    source_references = document_result.get("source_references")
    if isinstance(source_references, list):
        for ref in source_references:
            if isinstance(ref, Mapping):
                snippet = ref.get("source_snippet")
                if isinstance(snippet, str) and snippet.strip():
                    snippets.append(snippet.strip())
    return "\n".join(dict.fromkeys(snippets))


def _py02_llm_material(document_result: Mapping[str, Any]) -> bool:
    if document_result.get("review_required") is True:
        return True
    if document_result.get("document_type") in (
        "MEDICAL_RECORD",
        "CLINICAL_NOTES",
        "APPEAL_LETTER",
        "UNKNOWN",
    ):
        return True
    quality = document_result.get("overall_quality")
    if isinstance(quality, (int, float)) and not isinstance(quality, bool) and quality < 0.75:
        return True
    return False


async def _enrich_py02_document(
    state: PreIDRWorkflowState,
    primary_document: dict[str, Any],
) -> list[dict[str, Any]] | None:
    existing_exec = primary_document.get("ai_execution")
    if isinstance(existing_exec, Mapping):
        if existing_exec.get("executed") is True:
            return None
        provider_code = (
            (primary_document.get("ai_enrichment") or {}).get("provider_error_code")
            or existing_exec.get("error_code")
            or "LLM_ERROR"
        )
        primary_document["review_required"] = True
        return [
            *state.get("errors", []),
            _llm_error_entry("PY-02", str(provider_code)),
        ]
    llm_service, config_error = _resolve_llm_service()
    material = _py02_llm_material(primary_document)
    if config_error is not None:
        return _record_llm_unavailable(
            state,
            "PY-02",
            primary_document,
            provider_error_code="LLM_CONFIGURATION_ERROR",
            message=config_error,
            materially_affects_decision=material,
        )
    if llm_service is None or not llm_service.is_enabled:
        return None
    try:
        narrative = await llm_service.analyze_document_narrative(
            filename=state["filename"],
            document_text=_document_narrative_text(primary_document),
            extracted_fields=primary_document.get("extracted_fields", {}),
            context_dispute=state.get("dispute"),
        )
        return _apply_llm_enrichment(
            state,
            "PY-02",
            primary_document,
            "narrative_analysis",
            narrative,
            materially_affects_decision=material,
        )
    except Exception as exc:
        logger.warning("PY-02 AI enrichment unavailable error_type=%s", type(exc).__name__)
        return _record_llm_unavailable(
            state,
            "PY-02",
            primary_document,
            provider_error_code="LLM_ERROR",
            message=f"Document narrative enrichment failed ({type(exc).__name__}).",
            materially_affects_decision=material,
        )


def run_py01(state: PreIDRWorkflowState) -> dict[str, Any]:
    payload = state["intake_payload"]
    validation_errors = validate_intake(payload)
    if validation_errors:
        return _failed(
            state,
            "PY-01",
            "INVALID_INTAKE",
            "Dispute intake validation failed.",
            failure_category="INVALID_INPUT",
        ) | {"validation_errors": validation_errors}

    try:
        existing_workflow_dispute = None
        if state.get("lease_token"):
            existing_workflow_dispute = dispute_repository.find_dispute_by_workflow_execution_id(
                state["workflow_id"],
                state["organization_id"],
            )
        if existing_workflow_dispute:
            if not isinstance(existing_workflow_dispute, Mapping):
                raise ClassifiedWorkflowFailure(
                    "PY-01 could not recover a valid dispute result.",
                    "PERMANENT_PROCESSING",
                )
            statuses = dict(state.get("agent_status", {}))
            statuses["PY-01"] = "COMPLETED"
            duplicate_status = get_duplicate_check_status(payload)
            return {
                "dispute": existing_workflow_dispute,
                "duplicate_check_status": duplicate_status,
                "duplicate_check_review_required": duplicate_status == "INDETERMINATE",
                "agent_status": statuses,
            }
        claim_record_id = payload.get("claimRecordId")
        if claim_record_id:
            if not isinstance(claim_record_id, str):
                return _failed(
                    state, "PY-01", "INVALID_CLAIM_LINK",
                    "Claim linkage is invalid.", failure_category="INVALID_INPUT",
                )
            linked_dispute = dispute_repository.find_dispute_by_claim_record_id(
                claim_record_id, state["organization_id"]
            )
            if not linked_dispute:
                return _failed(
                    state, "PY-01", "CLAIM_DISPUTE_NOT_INITIATED",
                    "A claim must be formally initiated as a dispute before Pre-IDR processing.",
                    failure_category="BUSINESS_RULE",
                )
            dispute_repository.link_claim_dispute_workflow(
                claim_record_id, state["organization_id"], state["workflow_id"]
            )
            statuses = dict(state.get("agent_status", {}))
            statuses["PY-01"] = "COMPLETED"
            return {
                "dispute": linked_dispute,
                "duplicate_check_status": "COMPLETED",
                "duplicate_check_review_required": False,
                "agent_status": statuses,
            }
        existing = _find_existing_with_retry(payload, state["organization_id"])
        result = DisputeIntakeAgent().register(
            payload,
            existing,
            audit_actor=state.get("audit_actor"),
        )
        if result.validation_errors:
            return _failed(
                state,
                "PY-01",
                "INVALID_INTAKE",
                "Dispute intake validation failed.",
                failure_category="INVALID_INPUT",
            )
        if result.duplicates:
            return _failed(
                state,
                "PY-01",
                "DUPLICATE_DISPUTE",
                "A matching dispute already exists.",
                failure_category="BUSINESS_RULE",
            )
        if result.dispute is None:
            return _failed(
                state,
                "PY-01",
                "INTAKE_FAILED",
                "Dispute intake did not produce a result.",
            )
        if not isinstance(result.dispute, Mapping):
            raise ClassifiedWorkflowFailure(
                "PY-01 returned an invalid dispute result.",
                "PERMANENT_PROCESSING",
            )
        dispute_repository.save_dispute(
            result.dispute,
            organization_id=state["organization_id"],
            workflow_execution_id=(
                state.get("workflow_id") if state.get("lease_token") else None
            ),
        )
        statuses = dict(state.get("agent_status", {}))
        statuses["PY-01"] = "COMPLETED"
        return {
            "dispute": result.dispute,
            "duplicate_check_status": result.duplicate_check_status,
            "duplicate_check_review_required": result.duplicate_check_review_required,
            "agent_status": statuses,
        }
    except dispute_repository.DuplicateDisputeError:
        return _failed(
            state,
            "PY-01",
            "DUPLICATE_DISPUTE",
            "A matching dispute already exists.",
            failure_category="BUSINESS_RULE",
        )
    except (PsycopgError, RuntimeError) as exc:
        category, retryable = _failure_category(exc)
        if category == "DATABASE_CONNECTION":
            return _failed(
                state,
                "PY-01",
                "DATABASE_UNAVAILABLE",
                "Dispute registration is temporarily unavailable.",
                retryable=retryable,
                failure_category=category,
            )
        return _failed(
            state,
            "PY-01",
            "INTAKE_FAILED",
            "Dispute intake could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    except (ValueError, TypeError):
        return _failed(
            state,
            "PY-01",
            "INVALID_INTAKE",
            "Dispute intake could not be validated.",
            failure_category="INVALID_INPUT",
        )
    except Exception:
        return _failed(state, "PY-01", "INTAKE_FAILED", "Dispute intake could not be completed.")


async def run_py02(state: PreIDRWorkflowState) -> dict[str, Any]:
    if not state.get("uploaded_documents"):
        if len(state["content"]) > MAX_FILE_SIZE:
            return _failed(
                state,
                "PY-02",
                "DOCUMENT_TOO_LARGE",
                "Document exceeds the 10 MB size limit.",
                failure_category="INVALID_INPUT",
            )
        try:
            result = await _analyze_document_isolated(
                state["filename"],
                state["content"],
            )
            result = _validate_agent_output(
                "PY-02",
                result,
                status_field="status",
                valid_statuses=("FIELDS_EXTRACTED", "NEEDS_MANUAL_REVIEW"),
                required_types={
                    "filename": str,
                    "extracted_fields": Mapping,
                    "review_required": bool,
                },
            )
            if result["filename"] != state["filename"].strip():
                raise ClassifiedWorkflowFailure(
                    "PY-02 returned a result for a different source document.",
                    "PERMANENT_PROCESSING",
                )
        except asyncio.TimeoutError:
            return _failed(
                state,
                "PY-02",
                "DOCUMENT_TIMEOUT",
                "Document analysis exceeded its time limit.",
                retryable=True,
                failure_category="TIMEOUT",
            )
        except DocumentWorkerError as exc:
            category, retryable = _failure_category(exc)
            return _failed(
                state,
                "PY-02",
                "DOCUMENT_WORKER_FAILED",
                "Document worker failed unexpectedly.",
                retryable=retryable,
                failure_category=category,
            )
        except (DocumentExtractionError, ValueError):
            return _failed(
                state,
                "PY-02",
                "DOCUMENT_ANALYSIS_FAILED",
                "Document could not be analyzed.",
                failure_category="INVALID_INPUT",
            )
        except Exception as exc:
            category, retryable = _failure_category(exc)
            return _failed(
                state,
                "PY-02",
                "DOCUMENT_ANALYSIS_FAILED",
                "Document analysis could not be completed.",
                retryable=retryable,
                failure_category=category,
            )
        if state.get("document_id") is not None:
            result["document_id"] = state["document_id"]
            if isinstance(result.get("ocr_result"), dict):
                result["ocr_result"]["document_id"] = state["document_id"]
        if state.get("upload_sha256") is not None:
            result["upload_sha256"] = state["upload_sha256"]
        if state.get("duplicate_of"):
            result["duplicate_of"] = state["duplicate_of"]
        statuses = dict(state.get("agent_status", {}))
        statuses["PY-02"] = "COMPLETED"
        llm_errors = await _enrich_py02_document(state, result)
        output: dict[str, Any] = {
            "document_result": result,
            "document_results": [result],
            "uploaded_documents": [],
            "agent_status": statuses,
        }
        if llm_errors is not None:
            output["errors"] = llm_errors
        return output

    uploads: list[dict[str, Any]] = [
        {
            "document_id": state.get("document_id", "document-1"),
            "filename": state["filename"],
            "content": state["content"],
            "upload_sha256": state.get("upload_sha256"),
            "duplicate_of": state.get("duplicate_of"),
        }
    ]
    malformed_uploads: list[dict[str, Any]] = []
    for index, stored in enumerate(state.get("uploaded_documents", []), start=2):
        if not isinstance(stored, Mapping):
            malformed_uploads.append(
                {
                    "document_index": index,
                    "reason": "Stored upload metadata is malformed.",
                }
            )
            continue
        filename = stored.get("filename")
        document_id = stored.get("document_id")
        encoded_content = stored.get("content_base64")
        if (
            not isinstance(filename, str)
            or not isinstance(document_id, str)
            or not isinstance(encoded_content, str)
        ):
            malformed_uploads.append(
                {
                    "document_id": document_id,
                    "filename": filename,
                    "document_index": index,
                    "reason": "Stored upload metadata is incomplete.",
                }
            )
            continue
        try:
            content = base64.b64decode(encoded_content, validate=True)
        except (binascii.Error, ValueError):
            malformed_uploads.append(
                {
                    "document_id": document_id,
                    "filename": filename,
                    "document_index": index,
                    "reason": "Stored upload content is invalid.",
                }
            )
            continue
        uploads.append(
            {
                "document_id": document_id,
                "filename": filename,
                "content": content,
                "upload_sha256": stored.get(
                    "upload_sha256",
                    hashlib.sha256(content).hexdigest(),
                ),
                "duplicate_of": stored.get("duplicate_of"),
            }
        )

    if len(uploads) + len(malformed_uploads) > MAX_WORKFLOW_DOCUMENTS:
        return _failed(
            state,
            "PY-02",
            "TOO_MANY_DOCUMENTS",
            "A workflow may contain at most 10 documents.",
            failure_category="INVALID_INPUT",
        )
    if sum(len(upload["content"]) for upload in uploads) > MAX_TOTAL_UPLOAD_SIZE:
        return _failed(
            state,
            "PY-02",
            "DOCUMENT_TOO_LARGE",
            "Combined documents exceed the 10 MB size limit.",
            failure_category="INVALID_INPUT",
        )

    document_results: list[dict[str, Any]] = []
    for upload in uploads:
        document_id = str(upload["document_id"])
        filename = str(upload["filename"])
        try:
            result = await _analyze_document_isolated(
                filename,
                upload["content"],
            )
            result = _validate_agent_output(
                "PY-02",
                result,
                status_field="status",
                valid_statuses=("FIELDS_EXTRACTED", "NEEDS_MANUAL_REVIEW"),
                required_types={
                    "filename": str,
                    "extracted_fields": Mapping,
                    "review_required": bool,
                },
            )
            if result["filename"] != filename.strip():
                raise ClassifiedWorkflowFailure(
                    "PY-02 returned a result for a different source document.",
                    "PERMANENT_PROCESSING",
                )
            result["document_id"] = document_id
            if isinstance(result.get("ocr_result"), dict):
                result["ocr_result"]["document_id"] = document_id
        except (asyncio.TimeoutError, DocumentWorkerError, DocumentExtractionError, ValueError) as exc:
            category, _ = _failure_category(exc)
            result = {
                "filename": filename,
                "document_type": "UNKNOWN",
                "status": "NEEDS_MANUAL_REVIEW",
                "review_required": True,
                "review_reasons": [
                    "Document analysis did not produce a usable result; manual review is required."
                ],
                "extracted_fields": {},
                "field_evidence": {},
                "field_candidates": {},
                "field_conflicts": [],
                "conflicts": [],
                "validation_errors": [],
                "recommended_actions": [
                    "Review this document manually or upload a readable copy."
                ],
                "analysis_failure_category": category,
            }
        except Exception as exc:
            category, _ = _failure_category(exc)
            result = {
                "filename": filename,
                "document_type": "UNKNOWN",
                "status": "NEEDS_MANUAL_REVIEW",
                "review_required": True,
                "review_reasons": [
                    "Document analysis did not produce a usable result; manual review is required."
                ],
                "extracted_fields": {},
                "field_evidence": {},
                "field_candidates": {},
                "field_conflicts": [],
                "conflicts": [],
                "validation_errors": [],
                "recommended_actions": [
                    "Review this document manually or upload a readable copy."
                ],
                "analysis_failure_category": category,
            }
        if upload.get("document_id") is not None:
            result["document_id"] = document_id
        if upload.get("upload_sha256") is not None:
            result["upload_sha256"] = upload["upload_sha256"]
        if upload.get("duplicate_of"):
            result["duplicate_of"] = upload["duplicate_of"]
        document_results.append(result)

    for malformed in malformed_uploads:
        document_results.append(
            {
                "document_id": malformed.get("document_id"),
                "filename": malformed.get("filename"),
                "document_type": "UNKNOWN",
                "status": "NEEDS_MANUAL_REVIEW",
                "review_required": True,
                "review_reasons": [malformed["reason"]],
                "extracted_fields": {},
                "field_evidence": {},
                "field_candidates": {},
                "field_conflicts": [],
                "conflicts": [],
                "validation_errors": [],
            }
        )

    statuses = dict(state.get("agent_status", {}))
    statuses["PY-02"] = "COMPLETED"

    llm_errors = (
        await _enrich_py02_document(state, document_results[0])
        if document_results
        else None
    )

    output: dict[str, Any] = {
        "document_result": document_results[0],
        "document_results": document_results,
        "uploaded_documents": [],
        "agent_status": statuses,
    }
    if llm_errors is not None:
        output["errors"] = llm_errors
    return output


def run_py03(state: PreIDRWorkflowState) -> dict[str, Any]:
    llm_errors: list[dict[str, Any]] | None = None
    try:
        result = claim_reconciliation_agent.run(
            dispute=state["dispute"],
            document_result=state["document_result"],
            document_results=state.get("document_results"),
        )
        result = _validate_agent_output(
            "PY-03",
            result,
            status_field="status",
            valid_statuses=(
                "DOCUMENT_REVIEW_REQUIRED",
                "INVALID_DATA",
                "DISCREPANCIES_FOUND",
                "INSUFFICIENT_DATA",
                "RECONCILED",
            ),
            required_types={
                "comparisons": Mapping,
                "review_required": bool,
                "summary": Mapping,
            },
        )
        if result.get("status") in (
            "DISCREPANCIES_FOUND",
            "DOCUMENT_REVIEW_REQUIRED",
        ):
            discrepancies = [
                {"field": f, **c}
                for f, c in result.get("comparisons", {}).items()
                if isinstance(c, Mapping) and c.get("status") not in ("MATCH", "AVAILABLE")
            ]
            if discrepancies:
                llm_service, config_error = _resolve_llm_service()
                if config_error is not None:
                    llm_errors = _record_llm_unavailable(
                        state,
                        "PY-03",
                        result,
                        provider_error_code="LLM_CONFIGURATION_ERROR",
                        message=config_error,
                        materially_affects_decision=True,
                    )
                elif llm_service is not None and llm_service.is_enabled:
                    try:
                        explanation = llm_service.explain_reconciliation_discrepancies_sync(
                            dispute_data=state.get("dispute", {}),
                            document_fields=state.get("document_result", {}).get(
                                "extracted_fields", {}
                            ),
                            discrepancies=discrepancies,
                        )
                        llm_errors = _apply_llm_enrichment(
                            state,
                            "PY-03",
                            result,
                            "discrepancy_explanation",
                            explanation,
                            materially_affects_decision=True,
                        )
                    except Exception as exc:
                        logger.warning(
                            "PY-03 AI enrichment unavailable error_type=%s",
                            type(exc).__name__,
                        )
                        llm_errors = _record_llm_unavailable(
                            state,
                            "PY-03",
                            result,
                            provider_error_code="LLM_ERROR",
                            message=f"Reconciliation explanation failed ({type(exc).__name__}).",
                            materially_affects_decision=True,
                        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-03",
            "RECONCILIATION_FAILED",
            "Claim reconciliation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-03"] = "COMPLETED"
    output: dict[str, Any] = {"reconciliation_result": result, "agent_status": statuses}
    if llm_errors is not None:
        output["errors"] = llm_errors
    return output


def run_py04(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        reconciled_document = state["reconciliation_result"].get(
            "aggregated_document_result"
        )
        document_result = (
            reconciled_document
            if isinstance(reconciled_document, Mapping)
            else state["document_result"]
        )
        result = data_validation_agent.validate(
            dispute=state["dispute"],
            document_result=document_result,
            reconciliation_result=state["reconciliation_result"],
        )
        result = _validate_agent_output(
            "PY-04",
            result,
            status_field="status",
            valid_statuses=(
                "VALID",
                "INVALID",
                "INCOMPLETE",
                "CONFLICTS_DETECTED",
                "REVIEW_REQUIRED",
            ),
            required_types={
                "is_valid": bool,
                "review_required": bool,
                "summary": Mapping,
                "issues": (list, tuple),
            },
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-04",
            "VALIDATION_FAILED",
            "Dispute package validation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-04"] = "COMPLETED"
    return {"validation_result": result, "agent_status": statuses}


def run_py05(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        reconciled_document = state["reconciliation_result"].get(
            "aggregated_document_result"
        )
        document_result = (
            reconciled_document
            if isinstance(reconciled_document, Mapping)
            else state["document_result"]
        )
        resolved_qpa = resolve_runtime_agent_config(
            "PY-05",
            explicit_override=state.get("qpa_rules"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        qpa_usable, qpa_gov = evaluate_policy_runtime_governance("PY-05", resolved_qpa)
        result = qpa_validation_agent.validate(
            dispute=state["dispute"],
            document_result=document_result,
            document_results=state.get("document_results"),
            reconciliation_result=state["reconciliation_result"],
            validation_result=state["validation_result"],
            payment_validation_result=state.get("payment_validation_result"),
            qpa_input=state.get("qpa_input"),
            qpa_rules=strip_governance_metadata(resolved_qpa) if (resolved_qpa and qpa_usable) else None,
        )
        result = _validate_agent_output(
            "PY-05",
            result,
            status_field="status",
            valid_statuses=("VALIDATED", "FLAGGED", "UNABLE_TO_VALIDATE", "NEEDS_REVIEW"),
            required_types={
                "review_required": bool,
                "validation_checks": (list, tuple),
                "discrepancies": (list, tuple),
                "missing_evidence": (list, tuple),
                "explanation": str,
            },
        )
        if resolved_qpa is not None or "metadata" in result:
            result["configuration_governance"] = qpa_gov
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-05",
            "QPA_VALIDATION_FAILED",
            "QPA validation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-05"] = "COMPLETED"
    return {
        "qpa_validation_result": result,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-05", resolved_qpa),
        "agent_status": statuses,
    }


def run_py06(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        reconciled_document = state["reconciliation_result"].get(
            "aggregated_document_result"
        )
        document_result = (
            reconciled_document
            if isinstance(reconciled_document, Mapping)
            else state["document_result"]
        )
        resolved_pay = resolve_runtime_agent_config(
            "PY-06",
            explicit_override=state.get("payment_rules"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        pay_usable, pay_gov = evaluate_policy_runtime_governance("PY-06", resolved_pay)
        invoke_pay: dict[str, Any] = {
            "dispute": state["dispute"],
            "document_result": document_result,
            "reconciliation_result": state["reconciliation_result"],
            "validation_result": state["validation_result"],
        }
        if resolved_pay and pay_usable:
            invoke_pay["payment_rules"] = strip_governance_metadata(resolved_pay)
        result = payment_validation_graph.invoke(invoke_pay)
        if result.get("error"):
            raise ClassifiedWorkflowFailure(
                "PY-06 returned an error result.",
                "PERMANENT_PROCESSING",
            )
        payment_result = _validate_agent_output(
            "PY-06",
            result.get("payment_validation_result"),
            status_field="status",
            valid_statuses=("PASSED", "INCOMPLETE", "FAILED", "REVIEW_REQUIRED"),
            required_types={
                "review_required": bool,
                "summary": Mapping,
                "comparisons": Mapping,
                "issues": (list, tuple),
            },
        )
        if resolved_pay is not None or "metadata" in payment_result:
            payment_result["configuration_governance"] = pay_gov
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-06",
            "PAYMENT_VALIDATION_FAILED",
            "Payment validation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-06"] = "COMPLETED"
    return {
        "payment_validation_result": payment_result,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-06", resolved_pay),
        "agent_status": statuses,
    }


def _pin_snapshot(
    state: PreIDRWorkflowState,
    agent_id: str,
    resolved_cfg: Mapping[str, Any] | None,
) -> dict[str, Any]:
    snap = dict(state.get("rule_configuration_snapshot") or {})
    if resolved_cfg is not None and agent_id not in snap:
        snap[agent_id] = dict(resolved_cfg)
    return snap


def run_py07(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        reconciled_document = state["reconciliation_result"].get(
            "aggregated_document_result"
        )
        document_result = (
            reconciled_document
            if isinstance(reconciled_document, Mapping)
            else state["document_result"]
        )
        resolved_elig_rules = resolve_runtime_agent_config(
            "PY-07",
            explicit_override=state.get("eligibility_rules"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = eligibility_pathway_agent.evaluate(
            dispute=state["dispute"],
            document_result=document_result,
            document_results=state.get("document_results"),
            reconciliation_result=state["reconciliation_result"],
            validation_result=state["validation_result"],
            qpa_validation_result=state.get("qpa_validation_result"),
            payment_validation_result=state["payment_validation_result"],
            eligibility_input=state.get("eligibility_input"),
            eligibility_rules=resolved_elig_rules,
        )
        result = _validate_agent_output(
            "PY-07",
            result,
            status_field="status",
            valid_statuses=(
                "ELIGIBLE",
                "INELIGIBLE",
                "ALTERNATIVE_PATHWAY",
                "UNABLE_TO_DETERMINE",
                "NEEDS_REVIEW",
            ),
            required_types={
                "review_required": bool,
                "dispute_type": str,
                "selected_pathway": str,
                "eligibility_conditions": (list, tuple),
                "failed_conditions": (list, tuple),
                "missing_information": (list, tuple),
                "explanation": str,
            },
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-07",
            "ELIGIBILITY_PATHWAY_FAILED",
            "Eligibility and pathway determination could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-07"] = "COMPLETED"
    return {
        "eligibility_pathway_result": result,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-07", resolved_elig_rules),
        "agent_status": statuses,
    }


def run_py08(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        reconciled_document = state["reconciliation_result"].get(
            "aggregated_document_result"
        )
        document_result = (
            reconciled_document
            if isinstance(reconciled_document, Mapping)
            else state["document_result"]
        )
        resolved_dl_rules = resolve_runtime_agent_config(
            "PY-08",
            explicit_override=state.get("deadline_rules"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = deadline_compliance_agent.evaluate(
            dispute=state["dispute"],
            document_result=document_result,
            document_results=state.get("document_results"),
            reconciliation_result=state["reconciliation_result"],
            validation_result=state["validation_result"],
            qpa_validation_result=state.get("qpa_validation_result"),
            payment_validation_result=state["payment_validation_result"],
            eligibility_pathway_result=state.get("eligibility_pathway_result"),
            deadline_input=state.get("deadline_input"),
            deadline_rules=resolved_dl_rules,
            crm_events=state.get("crm_events"),
        )
        result = _validate_agent_output(
            "PY-08",
            result,
            status_field="status",
            valid_statuses=(
                "COMPLETED",
                "NEEDS_ATTENTION",
                "OVERDUE",
                "UNABLE_TO_CALCULATE",
                "NEEDS_REVIEW",
            ),
            required_types={
                "review_required": bool,
                "deadlines": (list, tuple),
                "upcoming_deadlines": (list, tuple),
                "overdue_deadlines": (list, tuple),
                "completed_deadlines": (list, tuple),
                "compliance_findings": (list, tuple),
                "missing_information": (list, tuple),
                "explanation": str,
            },
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-08",
            "DEADLINE_COMPLIANCE_FAILED",
            "Deadline and compliance calculation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-08"] = "COMPLETED"
    return {
        "deadline_compliance_result": result,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-08", resolved_dl_rules),
        "agent_status": statuses,
    }


def run_py09(state: PreIDRWorkflowState) -> dict[str, Any]:
    llm_errors: list[dict[str, Any]] | None = None
    try:
        resolved_ev = resolve_runtime_agent_config(
            "PY-09",
            explicit_override=state.get("evidence_rules"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        ev_usable, ev_gov = evaluate_policy_runtime_governance("PY-09", resolved_ev)
        payload = {
            "dispute": state["dispute"],
            "document_result": state["document_result"],
            "reconciliation_result": state["reconciliation_result"],
            "validation_result": state["validation_result"],
            "payment_validation_result": state["payment_validation_result"],
        }
        if "document_results" in state:
            payload["document_results"] = state["document_results"]
        if resolved_ev and ev_usable:
            raw_ev = (
                resolved_ev.get("evidence_rules")
                if isinstance(resolved_ev.get("evidence_rules"), Mapping)
                else strip_governance_metadata(resolved_ev)
            )
            payload["evidence_rules"] = dict(raw_ev)
            payload["evidence_rule_source"] = (
                "SYNTHETIC_DEMO"
                if ev_gov.get("rule_origin") == "SYNTHETIC_DEMO"
                else "CONFIGURED"
            )
        result = evidence_readiness_agent.assess(payload)
        result = _validate_agent_output(
            "PY-09",
            result,
            status_field="readiness_status",
            valid_statuses=("READY", "INCOMPLETE", "REVIEW_REQUIRED", "NOT_ASSESSED"),
            required_types={
                "review_required": bool,
                "findings": (list, tuple),
                "missing_evidence": (list, tuple),
            },
        )
        if resolved_ev is not None or "evidence_rule_source" in result:
            result["configuration_governance"] = ev_gov
        material = bool(
            result.get("review_required")
            or result.get("readiness_status") != "READY"
            or result.get("findings")
            or result.get("missing_evidence")
        )
        llm_service, config_error = _resolve_llm_service()
        if config_error is not None:
            llm_errors = _record_llm_unavailable(
                state,
                "PY-09",
                result,
                provider_error_code="LLM_CONFIGURATION_ERROR",
                message=config_error,
                materially_affects_decision=material,
            )
        elif llm_service is not None and llm_service.is_enabled:
            try:
                interp = llm_service.interpret_narrative_evidence_sync(
                    dispute_data=state.get("dispute", {}),
                    available_evidence=result.get("available_evidence", []),
                    missing_evidence=result.get("missing_evidence", []),
                    findings=result.get("findings", []),
                )
                llm_errors = _apply_llm_enrichment(
                    state,
                    "PY-09",
                    result,
                    "narrative_interpretation",
                    interp,
                    materially_affects_decision=material,
                )
            except Exception as exc:
                logger.warning(
                    "PY-09 AI enrichment unavailable error_type=%s",
                    type(exc).__name__,
                )
                llm_errors = _record_llm_unavailable(
                    state,
                    "PY-09",
                    result,
                    provider_error_code="LLM_ERROR",
                    message=f"Evidence interpretation failed ({type(exc).__name__}).",
                    materially_affects_decision=material,
                )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-09",
            "EVIDENCE_READINESS_FAILED",
            "Evidence readiness could not be assessed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-09"] = "COMPLETED"
    output: dict[str, Any] = {
        "evidence_readiness_result": result,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-09", resolved_ev),
        "agent_status": statuses,
    }
    if llm_errors is not None:
        output["errors"] = llm_errors
    return output


def run_py10(state: PreIDRWorkflowState) -> dict[str, Any]:
    llm_errors: list[dict[str, Any]] | None = None
    try:
        result = communication_quality_agent.evaluate(
            {
                "dispute": state["dispute"],
                "reconciliation_result": state["reconciliation_result"],
                "validation_result": state["validation_result"],
                "payment_validation_result": state["payment_validation_result"],
                "evidence_readiness_result": state["evidence_readiness_result"],
                "communication_draft": state.get("communication_draft"),
                "generate_communication_draft": state.get(
                    "generate_communication_draft",
                    False,
                ),
                "communication_template": state.get(
                    "communication_template",
                    "GENERAL_REVIEW",
                ),
            }
        )
        result = _validate_agent_output(
            "PY-10",
            result,
            status_field="communication_status",
            valid_statuses=("NO_DRAFT", "REVIEW_REQUIRED"),
            required_types={
                "human_review_required": bool,
                "contradictions": (list, tuple),
                "unsupported_statements": (list, tuple),
                "ambiguous_statements": (list, tuple),
                "missing_information": (list, tuple),
            },
        )
        existing_py10_exec = result.get("ai_execution")
        if isinstance(existing_py10_exec, Mapping):
            if (
                existing_py10_exec.get("executed") is False
                and existing_py10_exec.get("status") != "SKIPPED_NO_DRAFT"
            ):
                provider_code = (
                    (result.get("ai_enrichment") or {}).get("provider_error_code")
                    or existing_py10_exec.get("error_code")
                    or "LLM_ERROR"
                )
                result["human_review_required"] = True
                llm_errors = [
                    *state.get("errors", []),
                    _llm_error_entry("PY-10", str(provider_code)),
                ]
        elif state.get("communication_draft"):
            llm_service, config_error = _resolve_llm_service()
            if config_error is not None:
                llm_errors = _record_llm_unavailable(
                    state,
                    "PY-10",
                    result,
                    provider_error_code="LLM_CONFIGURATION_ERROR",
                    message=config_error,
                    materially_affects_decision=True,
                    review_field="human_review_required",
                )
            elif llm_service is not None and llm_service.is_enabled:
                try:
                    comm_imp = llm_service.improve_communication_draft_sync(
                        draft_text=state["communication_draft"],
                        tone_findings=result.get("tone_findings", []),
                        grammar_findings=result.get("grammar_findings", []),
                        evidence_references=result.get("source_references", []),
                        context_dispute=state.get("dispute"),
                    )
                    if comm_imp.ai_enrichment_available and comm_imp.tone_improvements:
                        current_improvements = list(result.get("suggested_improvements", []))
                        result["suggested_improvements"] = list(
                            dict.fromkeys(current_improvements + comm_imp.tone_improvements)
                        )
                    llm_errors = _apply_llm_enrichment(
                        state,
                        "PY-10",
                        result,
                        "suggested_draft_improvement",
                        comm_imp,
                        materially_affects_decision=True,
                        review_field="human_review_required",
                    )
                except Exception as exc:
                    logger.warning(
                        "PY-10 AI enrichment unavailable error_type=%s",
                        type(exc).__name__,
                    )
                    llm_errors = _record_llm_unavailable(
                        state,
                        "PY-10",
                        result,
                        provider_error_code="LLM_ERROR",
                        message=f"Communication draft refinement failed ({type(exc).__name__}).",
                        materially_affects_decision=True,
                        review_field="human_review_required",
                    )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-10",
            "COMMUNICATION_QUALITY_FAILED",
            "Communication quality assessment could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-10"] = "COMPLETED"
    output: dict[str, Any] = {
        "communication_quality_result": result,
        "agent_status": statuses,
    }
    if llm_errors is not None:
        output["errors"] = llm_errors
    return output


def run_py14(state: PreIDRWorkflowState) -> dict[str, Any]:
    llm_errors: list[dict[str, Any]] | None = None
    try:
        result = similar_dispute_agent.analyze(
            {
                "dispute": state["dispute"],
                "reconciliation_result": state["reconciliation_result"],
                "validation_result": state.get("validation_result", {}),
                "payment_validation_result": state["payment_validation_result"],
                "evidence_readiness_result": state["evidence_readiness_result"],
                "communication_quality_result": state.get(
                    "communication_quality_result",
                    {},
                ),
            },
            organization_id=state["organization_id"],
        )
        result = _validate_agent_output(
            "PY-14",
            result,
            status_field="status",
            valid_statuses=("MATCHES_FOUND", "INSUFFICIENT_DATA"),
            required_types={
                "similar_disputes": (list, tuple),
                "similarity_scores": (list, tuple),
                "matching_attributes": (list, tuple),
            },
        )
        existing_py14_exec = result.get("ai_execution")
        if isinstance(existing_py14_exec, Mapping):
            if existing_py14_exec.get("executed") is False:
                provider_code = (
                    (result.get("ai_enrichment") or {}).get("provider_error_code")
                    or existing_py14_exec.get("error_code")
                    or "LLM_ERROR"
                )
                llm_errors = [
                    *state.get("errors", []),
                    _llm_error_entry("PY-14", str(provider_code)),
                ]
        elif result.get("similar_disputes"):
            llm_service, config_error = _resolve_llm_service()
            if config_error is not None:
                llm_errors = _record_llm_unavailable(
                    state,
                    "PY-14",
                    result,
                    provider_error_code="LLM_CONFIGURATION_ERROR",
                    message=config_error,
                    materially_affects_decision=True,
                    review_field=None,
                )
            elif llm_service is not None and llm_service.is_enabled:
                try:
                    explanation = llm_service.explain_dispute_similarity_sync(
                        current_dispute=state.get("dispute", {}),
                        similar_matches=result.get("similar_disputes", []),
                        matching_attributes=result.get("matching_attributes", []),
                    )
                    llm_errors = _apply_llm_enrichment(
                        state,
                        "PY-14",
                        result,
                        "similarity_explanation",
                        explanation,
                        materially_affects_decision=True,
                        review_field=None,
                    )
                    if explanation.ai_enrichment_available and not result.get(
                        "historical_resolution_summary"
                    ):
                        result["historical_resolution_summary"] = (
                            explanation.similarity_rationale
                        )
                except Exception as exc:
                    logger.warning(
                        "PY-14 AI enrichment unavailable error_type=%s",
                        type(exc).__name__,
                    )
                    llm_errors = _record_llm_unavailable(
                        state,
                        "PY-14",
                        result,
                        provider_error_code="LLM_ERROR",
                        message=f"Similarity explanation failed ({type(exc).__name__}).",
                        materially_affects_decision=True,
                        review_field=None,
                    )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-14",
            "SIMILAR_DISPUTE_FAILED",
            "Historical dispute comparison could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-14"] = "COMPLETED"
    output: dict[str, Any] = {
        "similar_dispute_result": result,
        "agent_status": statuses,
    }
    if llm_errors is not None:
        output["errors"] = llm_errors
    return output


def run_py11(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        resolved = resolve_runtime_agent_config(
            "PY-11",
            explicit_override=state.get("batching_config"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = run_py11_for_workflow(state)
        result = _validate_agent_output(
            "PY-11",
            result,
            status_field="overall_status",
            valid_statuses=("PASS", "FAIL", "UNKNOWN", "CONFLICT", "NEEDS_REVIEW"),
            required_types={"human_review_required": bool},
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-11",
            "BATCHING_FAILED",
            "Batching intelligence assessment could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-11"] = "COMPLETED"
    return {"batching_result": result, "rule_configuration_snapshot": _pin_snapshot(state, "PY-11", resolved), "agent_status": statuses}


def run_py12(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        resolved = resolve_runtime_agent_config(
            "PY-12",
            explicit_override=state.get("financial_config"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = run_py12_for_workflow(state)
        result = _validate_agent_output(
            "PY-12",
            result,
            status_field="status",
            valid_statuses=("PASS", "FAIL", "UNKNOWN", "CONFLICT", "NEEDS_REVIEW"),
            required_types={"human_review_required": bool},
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-12",
            "FINANCIAL_EXPOSURE_FAILED",
            "Financial exposure modeling could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-12"] = "COMPLETED"
    return {"financial_exposure_result": result, "rule_configuration_snapshot": _pin_snapshot(state, "PY-12", resolved), "agent_status": statuses}


def run_py13(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        resolved = resolve_runtime_agent_config(
            "PY-13",
            explicit_override=state.get("triage_config"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = run_py13_for_workflow(state)
        result = _validate_agent_output(
            "PY-13",
            result,
            status_field="priority_status",
            valid_statuses=("CONFIGURED", "UNCONFIGURED", "CONFLICT", "UNKNOWN"),
            required_types={"human_review_required": bool, "escalation_required": bool},
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-13",
            "DISPUTE_TRIAGE_FAILED",
            "Dispute triage and prioritization could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-13"] = "COMPLETED"
    return {"dispute_triage_result": result, "rule_configuration_snapshot": _pin_snapshot(state, "PY-13", resolved), "agent_status": statuses}


def run_py15(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        resolved = resolve_runtime_agent_config(
            "PY-15",
            explicit_override=state.get("negotiation_config"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        result = run_py15_for_workflow(state)
        result = _validate_agent_output(
            "PY-15",
            result,
            status_field="recommendation_status",
            valid_statuses=("RECOMMENDED", "NO_RECOMMENDATION", "REVIEW_REQUIRED", "VALIDATION_ERROR"),
            required_types={"human_review_required": bool, "escalation_required": bool},
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-15",
            "NEGOTIATION_STRATEGY_FAILED",
            "Negotiation strategy evaluation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-15"] = "COMPLETED"
    return {"negotiation_strategy_result": result, "rule_configuration_snapshot": _pin_snapshot(state, "PY-15", resolved), "agent_status": statuses}


def run_py16(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        resolved = resolve_runtime_agent_config(
            "PY-16",
            explicit_override=state.get("readiness_config"),
            checkpoint_snapshot=state.get("rule_configuration_snapshot"),
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
        existing_lifecycle = state.get("review_lifecycle")
        if isinstance(existing_lifecycle, Mapping) and existing_lifecycle:
            lifecycle_dict = dict(existing_lifecycle)
        else:
            lifecycle_dict = initialize_review_lifecycle(dict(state)).model_dump(mode="python")
        result = run_py16_for_workflow({**state, "review_lifecycle": lifecycle_dict})
        result = _validate_agent_output(
            "PY-16",
            result,
            status_field="overall_status",
            valid_statuses=(
                "READY_FOR_NEXT_STAGE",
                "READY_FOR_HUMAN_REVIEW",
                "NOT_READY",
                "BLOCKED",
                "UNKNOWN",
                "CONFLICT",
            ),
            required_types={"human_review_requirements": (list, tuple)},
        )
    except Exception as exc:
        category, retryable = _failure_category(exc)
        return _failed(
            state,
            "PY-16",
            "IDR_READINESS_FAILED",
            "IDR readiness evaluation could not be completed.",
            retryable=retryable,
            failure_category=category,
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-16"] = "COMPLETED"
    return {
        "idr_readiness_result": result,
        "review_lifecycle": lifecycle_dict,
        "rule_configuration_snapshot": _pin_snapshot(state, "PY-16", resolved),
        "agent_status": statuses,
    }


def finalize(state: PreIDRWorkflowState) -> dict[str, Any]:
    statuses = dict(state.get("agent_status", {}))
    for agent in _AGENTS:
        if statuses.get(agent) == "PENDING":
            statuses[agent] = "SKIPPED"
    if statuses.get("PY-01") != "COMPLETED":
        status = "FAILED"
    elif any(statuses.get(agent) == "FAILED" for agent in _AGENTS[1:]):
        status = "PARTIAL"
    else:
        status = "COMPLETED"
    logger.info(
        "Pre-IDR workflow finished workflow_id=%s trace_id=%s status=%s",
        state.get("workflow_id", "unknown"),
        state.get("trace_id", state.get("workflow_id", "unknown")),
        status,
    )
    completed_state = dict(state)
    completed_state["agent_status"] = statuses

    lifecycle_dict = state.get("review_lifecycle")
    if not lifecycle_dict and status in ("COMPLETED", "PARTIAL"):
        lifecycle = initialize_review_lifecycle(completed_state)
        lifecycle_dict = lifecycle.model_dump(mode="python")

    return {
        "agent_status": statuses,
        "workflow_status": status,
        "business_status": derive_business_status(completed_state),
        **({"review_lifecycle": lifecycle_dict} if lifecycle_dict else {}),
    }


def _next(state: PreIDRWorkflowState, agent: str, next_node: str) -> str:
    return next_node if state.get("agent_status", {}).get(agent) == "COMPLETED" else "finalize"


def _next_pending(
    state: PreIDRWorkflowState,
    candidates: tuple[tuple[str, str], ...],
) -> str:
    statuses = state.get("agent_status", {})
    return next(
        (node for agent, node in candidates if statuses.get(agent) != "COMPLETED"),
        "finalize",
    )


def build_preidr_workflow_graph():
    graph = StateGraph(PreIDRWorkflowState)
    graph.add_node("py01_intake", _checkpoint_node("PY-01", run_py01))
    graph.add_node("py02_document", _checkpoint_node("PY-02", run_py02))
    graph.add_node("py03_reconciliation", _checkpoint_node("PY-03", run_py03))
    graph.add_node("py04_validation", _checkpoint_node("PY-04", run_py04))
    graph.add_node("py05_qpa_validation", _checkpoint_node("PY-05", run_py05))
    graph.add_node("py06_payment_validation", _checkpoint_node("PY-06", run_py06))
    graph.add_node("py07_eligibility_pathway", _checkpoint_node("PY-07", run_py07))
    graph.add_node("py08_deadline_compliance", _checkpoint_node("PY-08", run_py08))
    graph.add_node("py09_evidence_readiness", _checkpoint_node("PY-09", run_py09))
    graph.add_node("py10_communication_quality", _checkpoint_node("PY-10", run_py10))
    graph.add_node("py11_batching", _checkpoint_node("PY-11", run_py11))
    graph.add_node("py12_financial_exposure", _checkpoint_node("PY-12", run_py12))
    graph.add_node("py13_dispute_triage", _checkpoint_node("PY-13", run_py13))
    graph.add_node("py14_similar_dispute", _checkpoint_node("PY-14", run_py14))
    graph.add_node("py15_negotiation_strategy", _checkpoint_node("PY-15", run_py15))
    graph.add_node("py16_idr_readiness", _checkpoint_node("PY-16", run_py16))
    graph.add_node("finalize", _checkpoint_node("FINALIZE", finalize))
    graph.add_conditional_edges(
        START,
        lambda state: next(
            (
                node
                for agent, node in PAYER_PREIDR_NODE_BY_AGENT.items()
                if state.get("agent_status", {}).get(agent) != "COMPLETED"
            ),
            "finalize",
        ),
        {
            "py01_intake": "py01_intake",
            "py02_document": "py02_document",
            "py03_reconciliation": "py03_reconciliation",
            "py04_validation": "py04_validation",
            "py05_qpa_validation": "py05_qpa_validation",
            "py06_payment_validation": "py06_payment_validation",
            "py07_eligibility_pathway": "py07_eligibility_pathway",
            "py08_deadline_compliance": "py08_deadline_compliance",
            "py09_evidence_readiness": "py09_evidence_readiness",
            "py10_communication_quality": "py10_communication_quality",
            "py11_batching": "py11_batching",
            "py12_financial_exposure": "py12_financial_exposure",
            "py13_dispute_triage": "py13_dispute_triage",
            "py14_similar_dispute": "py14_similar_dispute",
            "py15_negotiation_strategy": "py15_negotiation_strategy",
            "py16_idr_readiness": "py16_idr_readiness",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py01_intake", lambda state: _next(state, "PY-01", "py02_document"),
        {"py02_document": "py02_document", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "py02_document", lambda state: _next(state, "PY-02", "py03_reconciliation"),
        {"py03_reconciliation": "py03_reconciliation", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "py03_reconciliation", lambda state: _next(state, "PY-03", "py04_validation"),
        {"py04_validation": "py04_validation", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "py04_validation",
        lambda state: _next(
            state,
            "PY-04",
            "py05_qpa_validation",
        ),
        {
            "py05_qpa_validation": "py05_qpa_validation",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py05_qpa_validation",
        lambda state: _next(
            state,
            "PY-05",
            "py06_payment_validation",
        ),
        {
            "py06_payment_validation": "py06_payment_validation",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py06_payment_validation",
        lambda state: _next(
            state,
            "PY-06",
            "py07_eligibility_pathway",
        ),
        {
            "py07_eligibility_pathway": "py07_eligibility_pathway",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py07_eligibility_pathway",
        lambda state: _next(
            state,
            "PY-07",
            "py08_deadline_compliance",
        ),
        {
            "py08_deadline_compliance": "py08_deadline_compliance",
            "finalize": "finalize",
        },
    )
    _tail_candidates = (
        ("PY-11", "py11_batching"),
        ("PY-12", "py12_financial_exposure"),
        ("PY-13", "py13_dispute_triage"),
        ("PY-14", "py14_similar_dispute"),
        ("PY-15", "py15_negotiation_strategy"),
        ("PY-16", "py16_idr_readiness"),
    )
    _tail_map = {
        "py11_batching": "py11_batching",
        "py12_financial_exposure": "py12_financial_exposure",
        "py13_dispute_triage": "py13_dispute_triage",
        "py14_similar_dispute": "py14_similar_dispute",
        "py15_negotiation_strategy": "py15_negotiation_strategy",
        "py16_idr_readiness": "py16_idr_readiness",
        "finalize": "finalize",
    }
    graph.add_conditional_edges(
        "py08_deadline_compliance",
        lambda state: _next(
            state,
            "PY-08",
            _next_pending(
                state,
                (
                    ("PY-09", "py09_evidence_readiness"),
                    ("PY-10", "py10_communication_quality"),
                    *_tail_candidates,
                ),
            ),
        ),
        {
            "py09_evidence_readiness": "py09_evidence_readiness",
            "py10_communication_quality": "py10_communication_quality",
            **_tail_map,
        },
    )
    graph.add_conditional_edges(
        "py09_evidence_readiness",
        lambda state: _next(
            state,
            "PY-09",
            _next_pending(
                state,
                (
                    ("PY-10", "py10_communication_quality"),
                    *_tail_candidates,
                ),
            ),
        ),
        {
            "py10_communication_quality": "py10_communication_quality",
            **_tail_map,
        },
    )
    graph.add_conditional_edges(
        "py10_communication_quality",
        # PY-11..PY-14 do not require a PY-10 draft; continue pending stages even if PY-10 failed.
        lambda state: _next_pending(
            state,
            _tail_candidates,
        ),
        _tail_map,
    )
    graph.add_conditional_edges(
        "py11_batching",
        lambda state: _next(state, "PY-11", _next_pending(state, _tail_candidates[1:])),
        {k: v for k, v in _tail_map.items() if k != "py11_batching"},
    )
    graph.add_conditional_edges(
        "py12_financial_exposure",
        lambda state: _next(state, "PY-12", _next_pending(state, _tail_candidates[2:])),
        {k: v for k, v in _tail_map.items() if k not in ("py11_batching", "py12_financial_exposure")},
    )
    graph.add_conditional_edges(
        "py13_dispute_triage",
        lambda state: _next(state, "PY-13", _next_pending(state, _tail_candidates[3:])),
        {
            "py14_similar_dispute": "py14_similar_dispute",
            "py15_negotiation_strategy": "py15_negotiation_strategy",
            "py16_idr_readiness": "py16_idr_readiness",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py14_similar_dispute",
        lambda state: _next(state, "PY-14", _next_pending(state, _tail_candidates[4:])),
        {
            "py15_negotiation_strategy": "py15_negotiation_strategy",
            "py16_idr_readiness": "py16_idr_readiness",
            "finalize": "finalize",
        },
    )
    graph.add_conditional_edges(
        "py15_negotiation_strategy",
        lambda state: _next(state, "PY-15", _next_pending(state, _tail_candidates[5:])),
        {
            "py16_idr_readiness": "py16_idr_readiness",
            "finalize": "finalize",
        },
    )
    graph.add_edge("py16_idr_readiness", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


preidr_workflow_graph = build_preidr_workflow_graph()
