from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.claim_lifecycle.agents.cl01_claim_intake import claim_intake_agent
from backend.app.modules.claim_lifecycle.agents.cl02_adjudication import claim_adjudication_agent
from backend.app.modules.claim_lifecycle.agents.cl03_payment_remittance import payment_remittance_agent
from backend.app.modules.claim_lifecycle import repository


class ClaimWorkflowState(TypedDict, total=False):
    claim_id: str
    workflow_id: str
    organization_id: str
    claim: dict[str, Any]
    claim_status: str
    claim_intake_result: dict[str, Any]
    agent_status: dict[str, str]
    current_stage: str
    errors: list[dict[str, Any]]
    actor: str
    adjudication_input: dict[str, Any]
    adjudication_result: dict[str, Any]
    payment_result: dict[str, Any]
    run_adjudication: bool
    simulate_payment: bool
    start_stage: str
    last_agent: str
    workflow_status: str


def _persist(state: ClaimWorkflowState, updates: dict[str, Any], agent: str, status: str = "RUNNING"):
    merged = {**state, **updates, "last_agent": agent}
    repository.persist_step(merged, state.get("actor", "system"), overall_status=status)
    return updates


def run_cl01(state: ClaimWorkflowState) -> dict[str, Any]:
    result = claim_intake_agent.run(state["claim"])
    statuses = dict(state["agent_status"])
    statuses["CL-01"] = "COMPLETED" if result["status"] == "VALIDATED" else "FAILED"
    updates = {"claim_intake_result": result, "agent_status": statuses, "current_stage": "CL-02"}
    if result["status"] != "VALIDATED":
        updates["errors"] = [{"agent": "CL-01", "code": "CLAIM_VALIDATION_FAILED", "details": result["validation_errors"]}]
    return _persist(state, updates, "CL-01", "RUNNING" if not updates.get("errors") else "FAILED")


def run_cl02(state: ClaimWorkflowState) -> dict[str, Any]:
    result = claim_adjudication_agent.run(state["claim"], state["adjudication_input"])
    statuses = dict(state["agent_status"])
    statuses["CL-02"] = "COMPLETED" if result["status"] == "ADJUDICATED" else "FAILED"
    updates = {"adjudication_result": result, "agent_status": statuses, "current_stage": "CL-03"}
    if result["status"] != "ADJUDICATED":
        updates["errors"] = [{"agent": "CL-02", "code": "ADJUDICATION_VALIDATION_FAILED", "details": result["validation_errors"]}]
    return _persist(state, updates, "CL-02", "RUNNING" if not updates.get("errors") else "FAILED")


def run_cl03(state: ClaimWorkflowState) -> dict[str, Any]:
    result = payment_remittance_agent.run(state["claim"], state["adjudication_result"])
    statuses = dict(state["agent_status"])
    statuses["CL-03"] = "COMPLETED"
    updates = {"payment_result": result, "agent_status": statuses, "current_stage": "FINALIZE"}
    return _persist(state, updates, "CL-03", "COMPLETED")


def finalize(state: ClaimWorkflowState) -> dict[str, Any]:
    statuses = state["agent_status"]
    overall = "FAILED" if any(value == "FAILED" for value in statuses.values()) else (
        "COMPLETED" if all(statuses.get(agent) == "COMPLETED" for agent in ("CL-01", "CL-02", "CL-03")) else "PARTIAL"
    )
    updates = {"workflow_status": overall, "current_stage": "FINALIZE"}
    repository.save_workflow_state({**state, **updates}, overall)
    return updates


def _route_from_start(state: ClaimWorkflowState) -> str:
    return state.get("start_stage", "CL-01")


def _after_cl01(state: ClaimWorkflowState) -> str:
    if state["agent_status"].get("CL-01") != "COMPLETED":
        return "finalize"
    return "cl02" if state.get("run_adjudication") else "finalize"


def _after_cl02(state: ClaimWorkflowState) -> str:
    if state["agent_status"].get("CL-02") != "COMPLETED":
        return "finalize"
    return "cl03" if state.get("simulate_payment") else "finalize"


def build_claim_workflow():
    graph = StateGraph(ClaimWorkflowState)
    graph.add_node("cl01", run_cl01)
    graph.add_node("cl02", run_cl02)
    graph.add_node("cl03", run_cl03)
    graph.add_node("finalize", finalize)
    graph.add_conditional_edges(START, _route_from_start, {"CL-01": "cl01", "CL-02": "cl02", "CL-03": "cl03"})
    graph.add_conditional_edges("cl01", _after_cl01, {"cl02": "cl02", "finalize": "finalize"})
    graph.add_conditional_edges("cl02", _after_cl02, {"cl03": "cl03", "finalize": "finalize"})
    graph.add_edge("cl03", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


claim_workflow = build_claim_workflow()
