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
    node_a07_batching_intelligence,
)
from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState


def route_after_a01(state: ProviderPreIdrState) -> str:
    """Check if claim is validly registered before proceeding."""
    if not state.get("is_claim_registered"):
        return END
    return "a08_document_intake"


def route_after_remittance_bridge(state: ProviderPreIdrState) -> str:
    """A02 requires accepted active payer remittance evidence."""
    if state.get("has_active_remittance"):
        return "a02_claim_analysis"
    return END


def route_after_a02(state: ProviderPreIdrState) -> str:
    """If contractual benchmark is present, run A03; otherwise proceed directly to A04."""
    if state.get("snapshot_hash") and state.get("contractual_benchmark"):
        return "a03_underpayment_detection"
    return "a04_carc_rarc"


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
    workflow.add_node("a07_batching_intelligence", node_a07_batching_intelligence)

    # Entry point
    workflow.set_entry_point("a01_intake")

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
    # Independent assessment branches: A05 (Federal IDR Eligibility) & A10 (Evidence Readiness)
    workflow.add_edge("a04_carc_rarc", "a05_federal_idr_eligibility")
    workflow.add_edge("a05_federal_idr_eligibility", "a10_evidence_readiness")
    workflow.add_conditional_edges("a10_evidence_readiness", route_after_a10, {
        "a07_batching_intelligence": "a07_batching_intelligence",
        END: END,
    })
    workflow.add_edge("a07_batching_intelligence", END)

    return workflow.compile()
