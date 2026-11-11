"""LangGraph orchestration for the four payer Pre-IDR agents."""

import asyncio
import inspect
import logging
import multiprocessing
import time
from multiprocessing.connection import Connection
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from psycopg2 import Error as PsycopgError

from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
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
from backend.app.modules.payer_preidr.graph.payment_validation_graph import (
    payment_validation_graph,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    MAX_FILE_SIZE,
    DocumentExtractionError,
)
from backend.app.modules.payer_preidr.services.intake_service import validate_intake


logger = logging.getLogger(__name__)


class PreIDRWorkflowState(TypedDict, total=False):
    workflow_id: str
    organization_id: str
    lease_token: str
    trace_id: str
    intake_payload: dict[str, Any]
    filename: str
    content: bytes
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    agent_status: dict[str, str]
    errors: list[dict[str, Any]]
    workflow_status: str


_AGENTS = ("PY-01", "PY-02", "PY-03", "PY-04", "PY-06")
DOCUMENT_TIMEOUT_SECONDS = 30
_DOCUMENT_WORKER_LIMIT = asyncio.Semaphore(2)


class IsolatedWorkerError(Exception):
    pass


class DocumentWorkerError(RuntimeError):
    pass


def _process_entry(connection: Connection, target, args: tuple[Any, ...]) -> None:
    try:
        connection.send((True, target(*args)))
    except Exception as exc:
        connection.send((False, type(exc).__name__))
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
                    raise IsolatedWorkerError("Worker exited without a result.") from exc
                await asyncio.to_thread(process.join, 1)
                if process.is_alive():
                    _stop_process(process)
                if not succeeded:
                    raise IsolatedWorkerError(str(value))
                return value
            if not process.is_alive():
                raise IsolatedWorkerError("Worker exited without a result.")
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
        if any(name in str(exc) for name in ("DocumentExtractionError", "ValueError", "TypeError")):
            raise DocumentExtractionError("Document could not be analyzed.") from None
        raise DocumentWorkerError("Document worker failed.") from None
    except (OSError, multiprocessing.ProcessError, RuntimeError):
        raise DocumentWorkerError("Document worker could not start.") from None


def _find_existing_with_retry(payload: dict[str, Any], organization_id: str):
    """Retry the read-only database lookup once after a transient connection error."""
    for attempt in range(2):
        try:
            return dispute_repository.find_existing_disputes(payload, organization_id)
        except (PsycopgError, RuntimeError):
            if attempt:
                raise
            time.sleep(0.1)


def _failed(
    state: PreIDRWorkflowState,
    agent: str,
    code: str,
    message: str,
    retryable: bool = False,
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
            },
        ],
    }


def _persistable_state(state: PreIDRWorkflowState, duration_ms: int) -> dict[str, Any]:
    keys = (
        "dispute",
        "document_result",
        "reconciliation_result",
        "validation_result",
        "payment_validation_result",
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


def run_py01(state: PreIDRWorkflowState) -> dict[str, Any]:
    payload = state["intake_payload"]
    validation_errors = validate_intake(payload)
    if validation_errors:
        return _failed(
            state,
            "PY-01",
            "INVALID_INTAKE",
            "Dispute intake validation failed.",
        ) | {"validation_errors": validation_errors}

    try:
        existing_workflow_dispute = None
        if state.get("lease_token"):
            existing_workflow_dispute = dispute_repository.find_dispute_by_workflow_execution_id(
                state["workflow_id"],
                state["organization_id"],
            )
        if existing_workflow_dispute:
            statuses = dict(state.get("agent_status", {}))
            statuses["PY-01"] = "COMPLETED"
            return {"dispute": existing_workflow_dispute, "agent_status": statuses}
        existing = _find_existing_with_retry(payload, state["organization_id"])
        result = DisputeIntakeAgent().register(payload, existing)
        if result.validation_errors:
            return _failed(state, "PY-01", "INVALID_INTAKE", "Dispute intake validation failed.")
        if result.duplicates:
            return _failed(state, "PY-01", "DUPLICATE_DISPUTE", "A matching dispute already exists.")
        if result.dispute is None:
            return _failed(state, "PY-01", "INTAKE_FAILED", "Dispute intake did not produce a result.")
        dispute_repository.save_dispute(
            result.dispute,
            organization_id=state["organization_id"],
            workflow_execution_id=(
                state.get("workflow_id") if state.get("lease_token") else None
            ),
        )
        statuses = dict(state.get("agent_status", {}))
        statuses["PY-01"] = "COMPLETED"
        return {"dispute": result.dispute, "agent_status": statuses}
    except dispute_repository.DuplicateDisputeError:
        return _failed(state, "PY-01", "DUPLICATE_DISPUTE", "A matching dispute already exists.")
    except (PsycopgError, RuntimeError):
        return _failed(state, "PY-01", "DATABASE_UNAVAILABLE", "Dispute registration is temporarily unavailable.", retryable=True)
    except (ValueError, TypeError):
        return _failed(state, "PY-01", "INVALID_INTAKE", "Dispute intake could not be validated.")
    except Exception:
        return _failed(state, "PY-01", "INTAKE_FAILED", "Dispute intake could not be completed.")


async def run_py02(state: PreIDRWorkflowState) -> dict[str, Any]:
    if len(state["content"]) > MAX_FILE_SIZE:
        return _failed(state, "PY-02", "DOCUMENT_TOO_LARGE", "Document exceeds the 10 MB size limit.")
    try:
        result = await _analyze_document_isolated(
            state["filename"],
            state["content"],
        )
    except asyncio.TimeoutError:
        return _failed(state, "PY-02", "DOCUMENT_TIMEOUT", "Document analysis exceeded its time limit.", retryable=True)
    except DocumentWorkerError:
        return _failed(state, "PY-02", "DOCUMENT_WORKER_FAILED", "Document worker failed unexpectedly.", retryable=True)
    except (DocumentExtractionError, ValueError):
        return _failed(state, "PY-02", "DOCUMENT_ANALYSIS_FAILED", "Document could not be analyzed.")
    except Exception:
        return _failed(state, "PY-02", "DOCUMENT_ANALYSIS_FAILED", "Document analysis could not be completed.")
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-02"] = "COMPLETED"
    return {"document_result": result, "agent_status": statuses}


def run_py03(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        result = claim_reconciliation_agent.run(
            dispute=state["dispute"],
            document_result=state["document_result"],
        )
    except (ValueError, TypeError):
        return _failed(state, "PY-03", "RECONCILIATION_FAILED", "Claim reconciliation could not be completed.")
    except Exception:
        return _failed(state, "PY-03", "RECONCILIATION_FAILED", "Claim reconciliation could not be completed.")
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-03"] = "COMPLETED"
    return {"reconciliation_result": result, "agent_status": statuses}


def run_py04(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        result = data_validation_agent.validate(
            dispute=state["dispute"],
            document_result=state["document_result"],
            reconciliation_result=state["reconciliation_result"],
        )
    except (ValueError, TypeError):
        return _failed(state, "PY-04", "VALIDATION_FAILED", "Dispute package validation could not be completed.")
    except Exception:
        return _failed(state, "PY-04", "VALIDATION_FAILED", "Dispute package validation could not be completed.")
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-04"] = "COMPLETED"
    return {"validation_result": result, "agent_status": statuses}


def run_py06(state: PreIDRWorkflowState) -> dict[str, Any]:
    try:
        result = payment_validation_graph.invoke(
            {
                "dispute": state["dispute"],
                "document_result": state["document_result"],
                "reconciliation_result": state["reconciliation_result"],
                "validation_result": state["validation_result"],
            }
        )
        if result.get("error") or not isinstance(
            result.get("payment_validation_result"), dict
        ):
            raise ValueError("Payment validation graph returned no result.")
    except (ValueError, TypeError):
        return _failed(
            state,
            "PY-06",
            "PAYMENT_VALIDATION_FAILED",
            "Payment validation could not be completed.",
        )
    except Exception:
        return _failed(
            state,
            "PY-06",
            "PAYMENT_VALIDATION_FAILED",
            "Payment validation could not be completed.",
        )
    statuses = dict(state.get("agent_status", {}))
    statuses["PY-06"] = "COMPLETED"
    return {
        "payment_validation_result": result["payment_validation_result"],
        "agent_status": statuses,
    }


def finalize(state: PreIDRWorkflowState) -> dict[str, str]:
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
    return {"agent_status": statuses, "workflow_status": status}


def _next(state: PreIDRWorkflowState, agent: str, next_node: str) -> str:
    return next_node if state.get("agent_status", {}).get(agent) == "COMPLETED" else "finalize"


def build_preidr_workflow_graph():
    graph = StateGraph(PreIDRWorkflowState)
    graph.add_node("py01_intake", _checkpoint_node("PY-01", run_py01))
    graph.add_node("py02_document", _checkpoint_node("PY-02", run_py02))
    graph.add_node("py03_reconciliation", _checkpoint_node("PY-03", run_py03))
    graph.add_node("py04_validation", _checkpoint_node("PY-04", run_py04))
    graph.add_node("py06_payment_validation", _checkpoint_node("PY-06", run_py06))
    graph.add_node("finalize", _checkpoint_node("FINALIZE", finalize))
    graph.add_conditional_edges(
        START,
        lambda state: next(
            (
                node
                for agent, node in (
                    ("PY-01", "py01_intake"),
                    ("PY-02", "py02_document"),
                    ("PY-03", "py03_reconciliation"),
                    ("PY-04", "py04_validation"),
                    ("PY-06", "py06_payment_validation"),
                )
                if state.get("agent_status", {}).get(agent) != "COMPLETED"
            ),
            "finalize",
        ),
        {
            "py01_intake": "py01_intake",
            "py02_document": "py02_document",
            "py03_reconciliation": "py03_reconciliation",
            "py04_validation": "py04_validation",
            "py06_payment_validation": "py06_payment_validation",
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
            "py06_payment_validation",
        ),
        {
            "py06_payment_validation": "py06_payment_validation",
            "finalize": "finalize",
        },
    )
    graph.add_edge("py06_payment_validation", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


preidr_workflow_graph = build_preidr_workflow_graph()
