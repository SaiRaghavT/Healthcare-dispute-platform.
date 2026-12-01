"""Workflow definition and compilation for Provider Pre-IDR StateGraph."""

from __future__ import annotations

from langgraph.graph import StateGraph, END

from backend.app.modules.provider_preidr.graph.nodes import (
    node_a01_intake,
    node_a08_document_intake,
    node_a09_document_intelligence,
    node_a10_evidence_readiness,
    node_bridge_remittance,
    node_a02_claim_analysis,
    node_a03_underpayment_detection,
    node_a04_carc_rarc,
    node_a05_federal_idr_eligibility,
    node_a06_deadline_intelligence,
    node_a07_batching_intelligence,
)
from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState
from backend.app.modules.provider_preidr.graph.preparation import PREPARATION_NODES


def preparation_entry(state: ProviderPreIdrState) -> str:
    request = state.get("preparation_request")
    return request.stage if request is not None else "a01_intake"


def route_after_a01(state: ProviderPreIdrState) -> str:
    """Check if claim is validly registered before proceeding."""
    if not state.get("is_claim_registered"):
        return END
    return "a08_document_intake"


def route_after_remittance_bridge(state: ProviderPreIdrState) -> str:
    """A02 requires explicit invocation (run_claim_analysis=True) and accepted active payer remittance evidence."""
    if state.get("has_active_remittance") and state.get("run_claim_analysis", False):
        return "a02_claim_analysis"
    if state.get("run_deadline_intelligence") and state.get("verified_payment_receipt_date"):
        return "a05_federal_idr_eligibility"
    if state.get("run_batching_intelligence") and state.get("batching_claim_ids"):
        return "a07_batching_intelligence"
    return END


def route_after_a02(state: ProviderPreIdrState) -> str:
    """A03 is an explicitly invoked specialist agent. Only route to A03 when run_underpayment_detection is True."""
    if state.get("run_underpayment_detection", False):
        return "a03_underpayment_detection"
    return "a04_carc_rarc"


def route_after_a05(state: ProviderPreIdrState) -> str:
    if state.get("run_deadline_intelligence"):
        return "a06_deadline_intelligence"
    return "a10_evidence_readiness"


def route_after_a10(state: ProviderPreIdrState) -> str:
    if state.get("run_batching_intelligence"):
        return "a07_batching_intelligence"
    return END


def build_provider_preidr_graph() -> StateGraph:
    """Build and compile the decoupled Provider Pre-IDR agent workflow."""
    workflow = StateGraph(ProviderPreIdrState)

    # Register Nodes
    workflow.add_node("a01_intake", node_a01_intake)
    workflow.add_node("a08_document_intake", node_a08_document_intake)
    workflow.add_node("a09_document_intelligence", node_a09_document_intelligence)
    workflow.add_node("a10_evidence_readiness", node_a10_evidence_readiness)
    workflow.add_node("bridge_remittance", node_bridge_remittance)
    workflow.add_node("a02_claim_analysis", node_a02_claim_analysis)
    workflow.add_node("a03_underpayment_detection", node_a03_underpayment_detection)
    workflow.add_node("a04_carc_rarc", node_a04_carc_rarc)
    workflow.add_node("a05_federal_idr_eligibility", node_a05_federal_idr_eligibility)
    workflow.add_node("a06_deadline_intelligence", node_a06_deadline_intelligence)
    workflow.add_node("a07_batching_intelligence", node_a07_batching_intelligence)

    # Entry point
    for stage, operation in PREPARATION_NODES.items():
        workflow.add_node(stage, operation)
        workflow.add_edge(stage, END)
    workflow.set_conditional_entry_point(
        preparation_entry, {"a01_intake": "a01_intake", **{stage: stage for stage in PREPARATION_NODES}},
    )

    # A01 -> A08
    workflow.add_conditional_edges(
        "a01_intake",
        route_after_a01,
        {
            "a08_document_intake": "a08_document_intake",
            END: END,
        },
    )

    # Phase 1: Claim Intake and Document Processing
    # A01 -> A08 -> A09 -> Remittance Bridge
    workflow.add_edge("a08_document_intake", "a09_document_intelligence")
    workflow.add_edge("a09_document_intelligence", "bridge_remittance")

    # Phase 2: Claim Financial and CARC/RARC Analysis
    # Conditional checkpoint for A02: requires active remittance evidence
    workflow.add_conditional_edges(
        "bridge_remittance",
        route_after_remittance_bridge,
        {
            "a02_claim_analysis": "a02_claim_analysis",
            "a05_federal_idr_eligibility": "a05_federal_idr_eligibility",
            "a07_batching_intelligence": "a07_batching_intelligence",
            END: END,
        },
    )

    # Conditional checkpoint for A03 or A04
    workflow.add_conditional_edges(
        "a02_claim_analysis",
        route_after_a02,
        {
            "a03_underpayment_detection": "a03_underpayment_detection",
            "a04_carc_rarc": "a04_carc_rarc",
        },
    )

    workflow.add_edge("a03_underpayment_detection", "a04_carc_rarc")

    # Phase 3: Regulatory and Evidence Assessment
    # Assessment branches: A05 (Federal IDR Eligibility), A06 (Deadline Intelligence) & A10 (Evidence Readiness)
    workflow.add_edge("a04_carc_rarc", "a05_federal_idr_eligibility")
    workflow.add_conditional_edges("a05_federal_idr_eligibility", route_after_a05, {
        "a06_deadline_intelligence": "a06_deadline_intelligence",
        "a10_evidence_readiness": "a10_evidence_readiness",
    })
    workflow.add_edge("a06_deadline_intelligence", "a10_evidence_readiness")
    workflow.add_conditional_edges("a10_evidence_readiness", route_after_a10, {
        "a07_batching_intelligence": "a07_batching_intelligence",
        END: END,
    })
    workflow.add_edge("a07_batching_intelligence", END)

    return workflow.compile()
