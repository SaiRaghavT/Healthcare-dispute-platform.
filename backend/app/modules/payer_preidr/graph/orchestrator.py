"""Internal LangGraph orchestration for the eight standalone payer agents."""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..agents.py05_qpa_validation import run_py05
from ..qpa_schemas import QPAValidationConfig, QPAValidationOutput
from .py05 import build_py05_graph
from ..agents.py07_eligibility_pathway import run_py07
from ..agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from ..agents.py08_deadline_compliance import run_py08
from ..agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from ..agents.py11_batching import run_py11
from ..agents.py11_batching.schemas import BatchAssessmentResponse
from ..agents.py12_financial_exposure import run_py12
from ..agents.py12_financial_exposure.schemas import FinancialAssessmentResponse
from ..agents.py13_dispute_triage import run_py13
from ..agents.py13_dispute_triage.schemas import TriageAssessmentResponse
from ..agents.py15_negotiation_strategy import run_py15
from ..agents.py15_negotiation_strategy.schemas import NegotiationAssessmentResponse
from ..agents.py16_idr_readiness import run_py16
from ..agents.py16_idr_readiness.schemas import PY16Response, ReadinessStatus
from .orchestrator_schemas import (AgentExecutionError, AgentExecutionMetadata,
                                   AgentName, AgentRunStatus, OrchestratorRequest,
                                   OrchestratorResponse, OverallExecutionStatus)
from .orchestrator_state import PayerOrchestratorState
from ..py07_execution_schemas import PY07ExecutionMode
from ..py07_execution_service import execute_controlled_py07


_INITIAL = (
    (AgentName.PY05, "py05_result", "py05_metadata", "py05_error", QPAValidationOutput, "run_py05", "py05_input", "py05_config"),
    (AgentName.PY07, "py07_result", "py07_metadata", "py07_error", EligibilityAssessmentResponse, "run_py07", "py07_input", "py07_config"),
    (AgentName.PY08, "py08_result", "py08_metadata", "py08_error", DeadlineAssessmentResponse, "run_py08", "py08_input", "py08_config"),
    (AgentName.PY11, "py11_result", "py11_metadata", "py11_error", BatchAssessmentResponse, "run_py11", "py11_input", "py11_config"),
    (AgentName.PY12, "py12_result", "py12_metadata", "py12_error", FinancialAssessmentResponse, "run_py12", "py12_input", "py12_config"),
)
_ALL_NAMES = (AgentName.PY05, AgentName.PY07, AgentName.PY08, AgentName.PY11,
              AgentName.PY12, AgentName.PY13, AgentName.PY15, AgentName.PY16)
_ERROR_STATUSES = {AgentRunStatus.VALIDATION_FAILURE, AgentRunStatus.EXECUTION_EXCEPTION,
                   AgentRunStatus.INVALID_RESPONSE, AgentRunStatus.IDENTITY_MISMATCH,
                   AgentRunStatus.MISSING_RESULT, AgentRunStatus.SKIPPED}


def _enum_value(value: Any) -> str:
    return str(value.value if hasattr(value, "value") else value)


def _result_status(agent: AgentName, result: Any) -> str:
    if agent == AgentName.PY05:
        return _enum_value(result.status)
    if agent == AgentName.PY07:
        return _enum_value(result.assessment_status)
    if agent == AgentName.PY08:
        return _enum_value(result.overall_assessment_status)
    if agent == AgentName.PY11:
        return _enum_value(result.overall_status)
    if agent == AgentName.PY12:
        return _enum_value(result.status)
    if agent == AgentName.PY13:
        return result.priority_status
    if agent == AgentName.PY15:
        return result.recommendation_status
    return _enum_value(result.overall_status)


def _review_reasons(agent: AgentName, result: Any, status: str) -> list[str]:
    reasons: list[str] = []
    if getattr(result, "human_review_required", False):
        reasons.append(f"{agent.value} requires human review")
    if status.lower() in {"unknown", "conflict"}:
        reasons.append(f"{agent.value} returned {status.upper()}")
    if agent == AgentName.PY08:
        deadline_statuses = {_enum_value(item.status).upper() for item in result.deadline_results}
        if deadline_statuses.intersection({"UNKNOWN", "CONFLICT"}):
            reasons.append(f"PY-08 contains deadline status {', '.join(sorted(deadline_statuses.intersection({'UNKNOWN', 'CONFLICT'})))}")
    if agent == AgentName.PY13:
        if result.escalation_required:
            reasons.extend(f"PY-13 escalation: {reason}" for reason in (result.escalation_reasons or ["escalation required"]))
        if result.priority_status != "CONFIGURED":
            reasons.append(f"PY-13 priority status is {result.priority_status}")
    if agent == AgentName.PY15:
        if result.escalation_required:
            reasons.extend(f"PY-15 escalation: {reason}" for reason in (result.escalation_reasons or ["escalation required"]))
        if result.recommendation_status != "RECOMMENDED":
            reasons.append(f"PY-15 recommendation status is {result.recommendation_status}")
    if agent == AgentName.PY16:
        if result.blockers:
            reasons.extend(f"PY-16 blocker: {item}" for item in result.blockers)
        if result.overall_status != ReadinessStatus.READY_FOR_NEXT_STAGE:
            reasons.append(f"PY-16 readiness status is {_enum_value(result.overall_status)}")
    return list(dict.fromkeys(reasons))


def _output_metadata(agent: AgentName, result: Any, status: AgentRunStatus,
                     message: str | None = None) -> AgentExecutionMetadata:
    assessment_id = getattr(result, "assessment_id", None) if result is not None else None
    return AgentExecutionMetadata(agent=agent, status=status,
        result_status=_result_status(agent, result) if result is not None else None,
        assessment_id=str(assessment_id) if assessment_id is not None else None,
        message=message)


def _expected_identity(agent: AgentName, result: Any, request: OrchestratorRequest) -> str | None:
    if agent == AgentName.PY05:
        expected = request.py05_input.claim.claim_number
        observed = result.claim_number
        return None if observed == expected else f"PY-05 claim_number {observed!r} does not match input claim_number {expected!r}."
    observed = getattr(result, "dispute_id", None)
    if observed != request.dispute_id:
        return f"{agent.value} dispute_id {observed!r} does not match orchestration dispute_id {request.dispute_id!r}."
    observed_correlation = getattr(result, "correlation_id", None)
    if observed_correlation != request.correlation_id:
        return (f"{agent.value} correlation_id {observed_correlation!r} does not match orchestration "
                f"correlation_id {request.correlation_id!r}.")
    return None


def _invoke_agent(state: PayerOrchestratorState, agent: AgentName, result_key: str,
                  metadata_key: str, error_key: str, response_model: type,
                  function, payload: Any, config: Any) -> dict[str, Any]:
    request: OrchestratorRequest = state["request"]
    prefix = {AgentName.PY05: "py05", AgentName.PY07: "py07", AgentName.PY08: "py08",
              AgentName.PY11: "py11", AgentName.PY12: "py12"}.get(agent)
    if prefix:
        input_request = getattr(request, f"{prefix}_input")
        if getattr(input_request, "dispute_id", request.dispute_id) != request.dispute_id:
            message = f"{agent.value} request dispute_id does not match orchestration dispute_id."
            status = AgentRunStatus.IDENTITY_MISMATCH
            error = AgentExecutionError(agent=agent, category=status, code="request_dispute_id_mismatch", message=message)
            return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}
    try:
        raw = function(payload, config)
    except ValidationError:
        status = AgentRunStatus.VALIDATION_FAILURE
        message = f"{agent.value} raised a request or configuration validation error."
        error = AgentExecutionError(agent=agent, category=status, code="agent_validation_failure", message=message)
        return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}
    except Exception:
        status = AgentRunStatus.EXECUTION_EXCEPTION
        message = f"{agent.value} invocation failed; exception details are not exposed."
        error = AgentExecutionError(agent=agent, category=status, code="agent_execution_exception", message=message)
        return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}

    if raw is None:
        status = AgentRunStatus.MISSING_RESULT
        message = f"{agent.value} returned no result."
        error = AgentExecutionError(agent=agent, category=status, code="missing_agent_result", message=message)
        return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}
    try:
        result = response_model.model_validate(raw)
    except (ValidationError, TypeError, ValueError):
        status = AgentRunStatus.INVALID_RESPONSE
        message = f"{agent.value} returned a value that does not match its declared response contract."
        error = AgentExecutionError(agent=agent, category=status, code="invalid_response_contract", message=message)
        return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}

    identity_error = _expected_identity(agent, result, request)
    if identity_error:
        status = AgentRunStatus.IDENTITY_MISMATCH
        error = AgentExecutionError(agent=agent, category=status, code="response_identity_mismatch", message=identity_error)
        return {result_key: None, metadata_key: _output_metadata(agent, result, status, identity_error), error_key: error}
    if getattr(result, "validation_errors", []):
        status = AgentRunStatus.VALIDATION_FAILURE
        message = f"{agent.value} returned its safe validation-error response."
        error = AgentExecutionError(agent=agent, category=status, code="agent_reported_validation_failure", message=message)
        return {result_key: result, metadata_key: _output_metadata(agent, result, status, message), error_key: error}

    result_status = _result_status(agent, result)
    normalized = result_status.upper()
    if normalized == "CONFLICT":
        run_status = AgentRunStatus.CONFLICT
    elif normalized == "UNKNOWN":
        run_status = AgentRunStatus.UNKNOWN
    else:
        run_status = AgentRunStatus.SUCCESS
    return {result_key: result, metadata_key: _output_metadata(agent, result, run_status), error_key: None}


def _run_initial(state: PayerOrchestratorState, spec, py07_context=None) -> dict[str, Any]:
    agent, result_key, metadata_key, error_key, model, function_name, input_key, config_key = spec
    request = state["request"]
    if agent == AgentName.PY07 and request.py07_execution_mode == PY07ExecutionMode.GOVERNED:
        execution = None

        def controlled(payload, config):
            nonlocal execution
            execution = execute_controlled_py07(payload, mode=request.py07_execution_mode, config=config,
                submission=request.py07_submission, idempotency_key=request.py07_idempotency_key, context=py07_context)
            return execution.eligibility

        update = _invoke_agent(state, agent, result_key, metadata_key, error_key, model,
                               controlled, request.py07_input, request.py07_config)
        update["py07_execution"] = execution
        return update
    if agent == AgentName.PY07 and (request.py07_submission is not None or request.py07_idempotency_key is not None):
        return _invoke_agent_failure(agent, result_key, metadata_key, error_key,
            AgentRunStatus.VALIDATION_FAILURE, "legacy_execution_options", "Governed options require governed execution mode.")
    if agent == AgentName.PY05 and request.py05_document_input is not None:
        detailed_result = None

        def process_documents(payload, config):
            nonlocal detailed_result
            result = build_py05_graph().invoke({
                "qpa_validation_input": payload, "qpa_validation_config": config or QPAValidationConfig(),
                "qpa_document_input": request.py05_document_input,
            })
            detailed_result = result["qpa_document_result"]
            return result["qpa_validation_result"]

        update = _invoke_agent(state, agent, result_key, metadata_key, error_key, model,
                               process_documents, request.py05_input, request.py05_config)
        update["py05_document_result"] = detailed_result
        if detailed_result is not None and detailed_result.errors and update[error_key] is None:
            category = (AgentRunStatus.EXECUTION_EXCEPTION if any(error.category == "system_error" for error in detailed_result.errors)
                        else AgentRunStatus.VALIDATION_FAILURE)
            message = "PY-05 document processing could not complete; see the detailed result."
            update[error_key] = AgentExecutionError(agent=agent, category=category,
                                                   code="py05_document_processing_error", message=message)
            update[metadata_key] = _output_metadata(agent, update[result_key], category, message)
        return update
    function = globals()[function_name]
    return _invoke_agent(state, agent, result_key, metadata_key, error_key, model, function,
                         getattr(request, input_key), getattr(request, config_key))


def _record_downstream(state: PayerOrchestratorState, update: dict[str, Any], agent: AgentName) -> dict[str, Any]:
    metadata = dict(state.get("agent_execution", {}))
    errors = list(state.get("agent_errors", []))
    item = update[f"{agent.name.lower()}_metadata"]
    error = update.get(f"{agent.name.lower()}_error")
    metadata[agent.value] = item
    if error is not None:
        errors.append(error)
    update["agent_execution"] = metadata
    update["agent_errors"] = errors
    return update


def _all_initial_available(state: PayerOrchestratorState) -> bool:
    return all(state.get(f"{name.lower()}_result") is not None and
               state.get(f"{name.lower()}_metadata").status not in _ERROR_STATUSES
               for name in ("py05", "py07", "py08", "py11", "py12"))


def _downstream_context_error(agent: AgentName, context: Any, request: OrchestratorRequest,
                              qpa: QPAValidationOutput | None = None) -> str | None:
    if context.dispute_id != request.dispute_id:
        return f"{agent.value} context dispute_id {context.dispute_id!r} does not match orchestration dispute_id {request.dispute_id!r}."
    claim_number = getattr(context, "claim_number", None)
    if qpa is not None and claim_number is not None and claim_number != qpa.claim_number:
        return f"{agent.value} context claim_number {claim_number!r} does not match PY-05 claim_number {qpa.claim_number!r}."
    return None


def _inject_context(template: Any, **updates):
    data = template.model_dump(mode="python")
    data.update(updates)
    return type(template).model_validate(data)


def _skip_update(state: PayerOrchestratorState, agent: AgentName, result_key: str,
                 metadata_key: str, error_key: str, reason: str) -> dict[str, Any]:
    message = f"{agent.value} was not run because a required upstream result is unavailable: {reason}"
    status = AgentRunStatus.SKIPPED
    error = AgentExecutionError(agent=agent, category=status, code="required_upstream_unavailable", message=message)
    metadata = _output_metadata(agent, None, status, message)
    update = {result_key: None, metadata_key: metadata, error_key: error}
    return _record_downstream(state, update, agent)


def _route_initial(state: PayerOrchestratorState) -> str:
    return "run_py13" if _all_initial_available(state) else "skip_after_initial"


def _route_py13(state: PayerOrchestratorState) -> str:
    meta = state.get("agent_execution", {}).get(AgentName.PY13.value)
    return "run_py15" if state.get("py13_result") is not None and meta and meta.status not in _ERROR_STATUSES else "skip_after_py13"


def _route_py15(state: PayerOrchestratorState) -> str:
    meta = state.get("agent_execution", {}).get(AgentName.PY15.value)
    return "run_py16" if state.get("py15_result") is not None and meta and meta.status not in _ERROR_STATUSES else "skip_after_py15"


def _final_response(state: PayerOrchestratorState) -> OrchestratorResponse:
    request = state["request"]
    metadata = state.get("agent_execution", {})
    ordered_metadata = [metadata[name.value] for name in _ALL_NAMES if name.value in metadata]
    errors = state.get("agent_errors", [])
    results = {name: state.get(f"{name.lower()}_result") for name in
               ("py05", "py07", "py08", "py11", "py12", "py13", "py15", "py16")}
    reasons: list[str] = []
    for item in ordered_metadata:
        if item.status in _ERROR_STATUSES:
            reasons.append(item.message or f"{item.agent.value} did not provide an available result")
        result = results[item.agent.value.lower().replace("-", "")]
        if result is not None:
            reasons.extend(_review_reasons(item.agent, result, item.result_status or ""))
    reasons.extend(f"{error.agent.value}: {error.message}" for error in errors)
    execution = state.get("py07_execution")
    if execution is not None and execution.persisted is not None:
        reasons.append(f"PY-07 review is {execution.persisted.review.package.state.value}")
        if execution.candidate_pathways.human_review_required:
            reasons.append("PY-07 candidate pathways require human review")
    reasons = list(dict.fromkeys(reasons))
    terminal = [item.status for item in ordered_metadata]
    if len(terminal) == len(_ALL_NAMES) and all(status not in _ERROR_STATUSES for status in terminal):
        overall = OverallExecutionStatus.COMPLETED
    elif any(result is not None for result in results.values()):
        overall = OverallExecutionStatus.PARTIAL
    else:
        overall = OverallExecutionStatus.FAILED
    return OrchestratorResponse(correlation_id=request.correlation_id, dispute_id=request.dispute_id,
        overall_execution_status=overall,
        py05_result=results["py05"], py05_document_result=state.get("py05_document_result"),
        py07_result=results["py07"], py07_execution=state.get("py07_execution"), py08_result=results["py08"],
        py11_result=results["py11"], py12_result=results["py12"], py13_result=results["py13"],
        py15_result=results["py15"], py16_result=results["py16"],
        agent_execution=ordered_metadata, agent_errors=errors,
        human_review_required=bool(reasons), human_review_reasons=reasons,
        is_legal_determination=False, is_submission_authorization=False)


def build_payer_orchestrator_graph(*, py07_context=None):
    """Build a parallel initial fan-out followed by ordered downstream assessments."""
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PayerOrchestratorState)

    def prepare(state):
        request = OrchestratorRequest.model_validate(state.get("payload", state.get("request"))).model_copy(deep=True)
        # A single orchestration correlation ID is propagated as metadata to each request.
        for field in ("py07_input", "py08_input", "py11_input", "py12_input", "py13_context", "py15_context", "py16_context"):
            current = getattr(request, field)
            object.__setattr__(request, field, current.model_copy(update={"correlation_id": request.correlation_id}))
        agent_inputs = {field: getattr(request, field).model_dump(mode="json") for field in
                        ("py05_input", "py07_input", "py08_input", "py11_input", "py12_input")}
        return {"request": request, "dispute_id": request.dispute_id,
                "correlation_id": request.correlation_id, "initial_agent_inputs": agent_inputs}

    for spec in _INITIAL:
        agent, result_key, metadata_key, error_key, model, function, input_key, config_key = spec
        graph.add_node(f"invoke_{agent.value.lower().replace('-', '')}",
                       lambda state, spec=spec: _run_initial(state, spec, py07_context))

    def join_initial(state):
        execution = {}
        errors = []
        for agent, _, metadata_key, error_key, *_ in _INITIAL:
            item = state[metadata_key]
            execution[agent.value] = item
            if state.get(error_key) is not None:
                errors.append(state[error_key])
        return {"agent_execution": execution, "agent_errors": errors}

    def invoke_py13(state):
        request = state["request"]
        mismatch = _downstream_context_error(AgentName.PY13, request.py13_context, request, state.get("py05_result"))
        if mismatch:
            update = _invoke_agent_identity_failure(AgentName.PY13, "py13_result", "py13_metadata", "py13_error", mismatch)
        else:
            try:
                payload = _inject_context(request.py13_context,
                    py05_qpa_context=state["py05_result"], py07_eligibility_context=state["py07_result"],
                    py08_deadline_context=state["py08_result"], py11_batching_context=state["py11_result"],
                    py12_financial_context=state["py12_result"])
            except ValidationError:
                return _record_downstream(state, _invoke_agent_failure(AgentName.PY13, "py13_result", "py13_metadata", "py13_error",
                    AgentRunStatus.VALIDATION_FAILURE, "downstream_request_validation_failure",
                    "PY-13 request context failed validation after typed upstream results were applied."), AgentName.PY13)
            update = _invoke_agent(state, AgentName.PY13, "py13_result", "py13_metadata", "py13_error",
                                   TriageAssessmentResponse, run_py13, payload, request.py13_config)
        return _record_downstream(state, update, AgentName.PY13)

    def invoke_py15(state):
        request = state["request"]
        mismatch = _downstream_context_error(AgentName.PY15, request.py15_context, request, state.get("py05_result"))
        if mismatch:
            update = _invoke_agent_identity_failure(AgentName.PY15, "py15_result", "py15_metadata", "py15_error", mismatch)
        else:
            try:
                payload = _inject_context(request.py15_context,
                    py05_qpa_context=state["py05_result"], py07_eligibility_context=state["py07_result"],
                    py08_deadline_context=state["py08_result"], py11_batching_context=state["py11_result"],
                    py12_financial_context=state["py12_result"], py13_triage_context=state["py13_result"])
            except ValidationError:
                return _record_downstream(state, _invoke_agent_failure(AgentName.PY15, "py15_result", "py15_metadata", "py15_error",
                    AgentRunStatus.VALIDATION_FAILURE, "downstream_request_validation_failure",
                    "PY-15 request context failed validation after typed upstream results were applied."), AgentName.PY15)
            update = _invoke_agent(state, AgentName.PY15, "py15_result", "py15_metadata", "py15_error",
                                   NegotiationAssessmentResponse, run_py15, payload, request.py15_config)
        return _record_downstream(state, update, AgentName.PY15)

    def invoke_py16(state):
        request = state["request"]
        mismatch = _downstream_context_error(AgentName.PY16, request.py16_context, request)
        if mismatch:
            update = _invoke_agent_identity_failure(AgentName.PY16, "py16_result", "py16_metadata", "py16_error", mismatch)
        else:
            try:
                payload = _inject_context(request.py16_context,
                    py05_qpa_result=state["py05_result"], py07_eligibility_result=state["py07_result"],
                    py08_deadline_result=state["py08_result"], py11_batching_result=state["py11_result"],
                    py12_financial_result=state["py12_result"], py13_triage_result=state["py13_result"],
                    py15_negotiation_result=state["py15_result"])
            except ValidationError:
                return _record_downstream(state, _invoke_agent_failure(AgentName.PY16, "py16_result", "py16_metadata", "py16_error",
                    AgentRunStatus.VALIDATION_FAILURE, "downstream_request_validation_failure",
                    "PY-16 request context failed validation after typed upstream results were applied."), AgentName.PY16)
            update = _invoke_agent(state, AgentName.PY16, "py16_result", "py16_metadata", "py16_error",
                                   PY16Response, run_py16, payload, request.py16_config)
        return _record_downstream(state, update, AgentName.PY16)

    def skip_initial_downstream(state):
        reason = ", ".join(f"{name} unavailable" for name in ("PY-05", "PY-07", "PY-08", "PY-11", "PY-12")
                            if state.get(f"{name.lower().replace('-', '')}_result") is None)
        update = state
        for agent, result_key, metadata_key, error_key in (
            (AgentName.PY13, "py13_result", "py13_metadata", "py13_error"),
            (AgentName.PY15, "py15_result", "py15_metadata", "py15_error"),
            (AgentName.PY16, "py16_result", "py16_metadata", "py16_error")):
            update = {**update, **_skip_update(update, agent, result_key, metadata_key, error_key, reason)}
        return update

    def skip_py15_py16(state):
        reason = "PY-13 result unavailable"
        update = state
        for agent, result_key, metadata_key, error_key in (
            (AgentName.PY15, "py15_result", "py15_metadata", "py15_error"),
            (AgentName.PY16, "py16_result", "py16_metadata", "py16_error")):
            update = {**update, **_skip_update(update, agent, result_key, metadata_key, error_key, reason)}
        return update

    def skip_py16(state):
        return _skip_update(state, AgentName.PY16, "py16_result", "py16_metadata", "py16_error", "PY-15 result unavailable")

    def finalize(state):
        return {"response": _final_response(state)}

    graph.add_node("prepare_request", prepare)
    graph.add_node("join_initial_results", join_initial)
    graph.add_node("run_py13", invoke_py13)
    graph.add_node("run_py15", invoke_py15)
    graph.add_node("run_py16", invoke_py16)
    graph.add_node("skip_after_initial", skip_initial_downstream)
    graph.add_node("skip_after_py13", skip_py15_py16)
    graph.add_node("skip_after_py15", skip_py16)
    graph.add_node("finalize_response", finalize)

    graph.add_edge(START, "prepare_request")
    initial_nodes = [f"invoke_{agent.value.lower().replace('-', '')}" for agent, *_ in _INITIAL]
    for node in initial_nodes:
        graph.add_edge("prepare_request", node)
    graph.add_edge(initial_nodes, "join_initial_results")
    graph.add_conditional_edges("join_initial_results", _route_initial,
                                {"run_py13": "run_py13", "skip_after_initial": "skip_after_initial"})
    graph.add_conditional_edges("run_py13", _route_py13,
                                {"run_py15": "run_py15", "skip_after_py13": "skip_after_py13"})
    graph.add_conditional_edges("run_py15", _route_py15,
                                {"run_py16": "run_py16", "skip_after_py15": "skip_after_py15"})
    for node in ("skip_after_initial", "skip_after_py13", "skip_after_py15", "run_py16"):
        graph.add_edge(node, "finalize_response")
    graph.add_edge("finalize_response", END)
    return graph.compile()


def _invoke_agent_identity_failure(agent: AgentName, result_key: str, metadata_key: str,
                                   error_key: str, message: str) -> dict[str, Any]:
    return _invoke_agent_failure(agent, result_key, metadata_key, error_key,
                                 AgentRunStatus.IDENTITY_MISMATCH, "request_identity_mismatch", message)


def _invoke_agent_failure(agent: AgentName, result_key: str, metadata_key: str, error_key: str,
                          status: AgentRunStatus, code: str, message: str) -> dict[str, Any]:
    error = AgentExecutionError(agent=agent, category=status, code=code, message=message)
    return {result_key: None, metadata_key: _output_metadata(agent, None, status, message), error_key: error}


def run_payer_orchestrator(payload: OrchestratorRequest | dict[str, Any], *, py07_context=None) -> OrchestratorResponse:
    """Run the eight agents as typed, auditable decision support; authorize no action."""
    request = OrchestratorRequest.model_validate(payload)
    result = build_payer_orchestrator_graph(py07_context=py07_context).invoke({"payload": request})
    return OrchestratorResponse.model_validate(result["response"])
