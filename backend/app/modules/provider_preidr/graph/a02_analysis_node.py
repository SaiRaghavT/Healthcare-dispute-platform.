"""LangGraph-compatible node and standalone subgraph interface for Agent A02 Phase 4."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from typing import Any, Literal, TypedDict
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.modules.provider_preidr.schemas.orchestration import (
    A02PipelineResult,
    SourceType,
)
from backend.app.modules.provider_preidr.services.analysis_orchestrator import (
    run_a02_analysis_pipeline,
)


class A02GraphState(TypedDict, total=False):
    """Typed LangGraph state slice consumed and produced by the A02 analysis node."""

    source_type: SourceType | str
    source_id: UUID | str
    intake_id: UUID | str
    dispute_claim_id: UUID | str
    max_stale_retries: int
    max_deadlock_retries: int
    lock_timeout_ms: int
    extra_details: dict[str, Any]

    # Outputs populated by run_a02_analysis_node
    a02_result: A02PipelineResult
    analysis_id: UUID
    dispute_id: UUID | None
    analysis_version: int
    is_latest: bool
    analysis_status: Literal["COMPLETED", "FAILED"]
    assigned_segment: str
    is_anomaly: bool
    anomaly_severity: str
    warnings: list[str]


def _coerce_optional_uuid(value: UUID | str | None, field_name: str) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise ValueError(f"Invalid UUID for '{field_name}': {value!r}") from exc


def run_a02_analysis_node(
    state: A02GraphState,
    config: RunnableConfig | None = None,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
) -> dict[str, Any]:
    """
    Deterministic LangGraph node executing the Agent A02 Phase 4 analysis pipeline.

    Reads an optional SQLAlchemy Session from `config['configurable']['db_session']`
    (falling back to `session_factory()`) so callers or a shared parent orchestration graph
    can supply a managed Session cleanly without LLM involvement.
    """
    configurable = (config or {}).get("configurable", {}) if config else {}
    injected_session: Session | None = configurable.get("db_session")
    active_factory = configurable.get("session_factory", session_factory)

    source_type_raw = state.get("source_type")
    source_type: SourceType | None = (
        str(source_type_raw).strip().upper()  # type: ignore[assignment]
        if source_type_raw is not None
        else None
    )
    source_id = _coerce_optional_uuid(state.get("source_id"), "source_id")
    intake_id = _coerce_optional_uuid(state.get("intake_id"), "intake_id")
    dispute_claim_id = _coerce_optional_uuid(
        state.get("dispute_claim_id"), "dispute_claim_id"
    )

    session_ctx = (
        nullcontext(injected_session) if injected_session is not None else active_factory()
    )
    with session_ctx as db:
        assert db is not None
        result = run_a02_analysis_pipeline(
            db,
            source_type=source_type,
            source_id=source_id,
            intake_id=intake_id,
            dispute_claim_id=dispute_claim_id,
            max_stale_retries=int(state.get("max_stale_retries", 3)),
            max_deadlock_retries=int(state.get("max_deadlock_retries", 3)),
            lock_timeout_ms=int(state.get("lock_timeout_ms", 2000)),
            extra_details=state.get("extra_details"),
        )

    return {
        "a02_result": result,
        "analysis_id": result.analysis_id,
        "dispute_id": result.dispute_id,
        "analysis_version": result.analysis_version,
        "is_latest": result.is_latest,
        "analysis_status": result.analysis_status,
        "assigned_segment": result.segmentation.assigned_segment,
        "is_anomaly": result.anomaly.is_anomaly,
        "anomaly_severity": result.anomaly.severity,
        "warnings": list(result.warnings),
    }


def build_a02_subgraph(
    *,
    session_factory: Callable[[], Session] = SessionLocal,
):
    """
    Compile a reusable LangGraph StateGraph containing the deterministic A02 node.

    Shared orchestration graphs may either mount `run_a02_analysis_node` directly or invoke
    this compiled subgraph as a node.
    """
    graph = StateGraph(A02GraphState)

    def _node(state: A02GraphState, config: RunnableConfig) -> dict[str, Any]:
        return run_a02_analysis_node(
            state,
            config,
            session_factory=session_factory,
        )

    graph.add_node("a02_analysis", _node)
    graph.add_edge(START, "a02_analysis")
    graph.add_edge("a02_analysis", END)
    return graph.compile()

