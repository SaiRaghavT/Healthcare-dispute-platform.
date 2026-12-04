"""Build typed, versioned Pre-IDR -> CRM handoffs from actual agent registry outputs."""

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
)
from backend.app.modules.payer_preidr.services.workflow_business_status import (
    derive_business_status,
)
from backend.app.modules.payer_crm.schemas import (
    ALL_PLANNED_PY_AGENTS,
    AgentCatalogEntry,
    HandoffAgentOutputs,
    HandoffProvenance,
    PreIdrCrmHandoff,
)


_OUTPUT_FIELD_BY_AGENT: dict[str, str] = {
    "PY-01": "dispute",
    "PY-02": "document_result",
    "PY-03": "reconciliation_result",
    "PY-04": "validation_result",
    "PY-05": "qpa_validation_result",
    "PY-06": "payment_validation_result",
    "PY-07": "eligibility_pathway_result",
    "PY-08": "deadline_compliance_result",
    "PY-09": "evidence_readiness_result",
    "PY-10": "communication_quality_result",
    "PY-11": "batching_result",
    "PY-12": "financial_exposure_result",
    "PY-13": "dispute_triage_result",
    "PY-14": "similar_dispute_result",
    "PY-15": "negotiation_strategy_result",
    "PY-16": "idr_readiness_result",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mapping_or_none(value: Any) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return decimal_safe_json_value(dict(value))
    return None


def _list_of_mappings_or_none(value: Any) -> list[dict[str, Any]] | None:
    if isinstance(value, (list, tuple)):
        items = [decimal_safe_json_value(dict(item)) for item in value if isinstance(item, Mapping)]
        return items if items else None
    return None


def build_agent_catalog(
    agent_status: Mapping[str, str],
    workflow_state: Mapping[str, Any],
) -> list[AgentCatalogEntry]:
    """Use PAYER_PREIDR_AGENT_IDS as source of truth; never fabricate missing agents."""
    registered = set(PAYER_PREIDR_AGENT_IDS)
    catalog: list[AgentCatalogEntry] = []
    for agent_id, name in ALL_PLANNED_PY_AGENTS:
        implemented = agent_id in registered
        if not implemented:
            catalog.append(
                AgentCatalogEntry(
                    agent_id=agent_id,
                    name=name,
                    implemented=False,
                    execution_status="NOT_IMPLEMENTED",
                    available=False,
                )
            )
            continue
        status = str(agent_status.get(agent_id, "PENDING"))
        output_key = _OUTPUT_FIELD_BY_AGENT.get(agent_id)
        has_output = bool(output_key and isinstance(workflow_state.get(output_key), Mapping))
        catalog.append(
            AgentCatalogEntry(
                agent_id=agent_id,
                name=name,
                implemented=True,
                execution_status=status,
                available=has_output,
            )
        )
    return catalog


def derive_handoff_status(
    *,
    workflow_execution_id: str | None,
    workflow_status: str,
    existing_handoff_status: str | None = None,
) -> str:
    """Determine CRM handoff status without regressing downstream CRM states."""
    if existing_handoff_status in {
        "OPEN_NEGOTIATION",
        "SETTLEMENT_PROPOSED",
        "SETTLED",
        "IDR_ASSESSMENT",
        "IDR_AUTHORIZED",
        "IDR_SUBMITTED",
        "IDR_DETERMINATION",
        "CLOSED",
    }:
        return existing_handoff_status
    if not workflow_execution_id:
        return "REGISTERED"
    if workflow_status == "COMPLETED":
        return "ASSESSMENT_COMPLETE"
    if workflow_status == "PARTIAL":
        return "PARTIAL_ASSESSMENT"
    if workflow_status == "FAILED":
        return "ASSESSMENT_FAILED"
    return "ASSESSMENT_RUNNING"


def build_handoff_payload(
    *,
    handoff_id: str,
    dispute: Mapping[str, Any],
    organization_id: str,
    payer_name: str,
    source_event: str,
    workflow_execution_id: str | None = None,
    claim_record_id: str | None = None,
    workflow_state: Mapping[str, Any] | None = None,
    agent_status: Mapping[str, str] | None = None,
    workflow_status: str | None = None,
    business_status: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    trace_id: str | None = None,
    actor_subject: str | None = None,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> PreIdrCrmHandoff:
    """Construct a typed, versioned PreIdrCrmHandoff strictly from implemented outputs."""
    state = dict(workflow_state or {})
    if "dispute" not in state:
        state["dispute"] = dict(dispute)

    normalized_agent_status: dict[str, str] = {}
    raw_status = dict(agent_status or state.get("agent_status") or {})
    for agent_id in PAYER_PREIDR_AGENT_IDS:
        default_status = "COMPLETED" if agent_id == "PY-01" else "PENDING"
        normalized_agent_status[agent_id] = str(raw_status.get(agent_id, default_status))

    state["agent_status"] = normalized_agent_status
    resolved_workflow_status = workflow_status or (
        "RUNNING" if workflow_execution_id else "REGISTERED"
    )
    resolved_business_status = business_status
    if resolved_business_status is None and workflow_execution_id:
        resolved_business_status = derive_business_status(state)

    registered = list(PAYER_PREIDR_AGENT_IDS)
    unimplemented = [
        agent_id
        for agent_id, _ in ALL_PLANNED_PY_AGENTS
        if agent_id not in PAYER_PREIDR_AGENT_IDS
    ]
    now = _now_iso()
    dispute_dict = decimal_safe_json_value(dict(dispute))
    claim_nested = dispute_dict.get("claim")
    inferred_claim_record_id = claim_record_id or (
        str(claim_nested.get("claimRecordId"))
        if isinstance(claim_nested, Mapping) and claim_nested.get("claimRecordId")
        else None
    )

    outputs = HandoffAgentOutputs(
        py01_dispute=dispute_dict,
        duplicate_check_status=state.get("duplicate_check_status"),
        duplicate_check_review_required=state.get("duplicate_check_review_required"),
        py02_document=_mapping_or_none(state.get("document_result")),
        py02_documents=_list_of_mappings_or_none(state.get("document_results")),
        py03_reconciliation=_mapping_or_none(state.get("reconciliation_result")),
        py04_validation=_mapping_or_none(state.get("validation_result")),
        py05_qpa_validation=_mapping_or_none(state.get("qpa_validation_result")),
        py06_payment_validation=_mapping_or_none(state.get("payment_validation_result")),
        py07_eligibility_pathway=_mapping_or_none(state.get("eligibility_pathway_result")),
        py08_deadline_compliance=_mapping_or_none(state.get("deadline_compliance_result")),
        py09_evidence_readiness=_mapping_or_none(state.get("evidence_readiness_result")),
        py10_communication_quality=_mapping_or_none(state.get("communication_quality_result")),
        py11_batching=_mapping_or_none(state.get("batching_result")),
        py12_financial_exposure=_mapping_or_none(state.get("financial_exposure_result")),
        py13_dispute_triage=_mapping_or_none(state.get("dispute_triage_result")),
        py14_similar_disputes=_mapping_or_none(state.get("similar_dispute_result")),
        py15_negotiation_strategy=_mapping_or_none(state.get("negotiation_strategy_result")),
        py16_idr_readiness=_mapping_or_none(state.get("idr_readiness_result")),
        review_lifecycle=_mapping_or_none(state.get("review_lifecycle")),
    )

    return PreIdrCrmHandoff(
        handoff_id=handoff_id,
        dispute_id=str(dispute_dict["id"]),
        workflow_execution_id=workflow_execution_id,
        claim_record_id=inferred_claim_record_id,
        claim_id=str(dispute_dict.get("claimId") or "") or None,
        provider=str(dispute_dict.get("provider") or "") or None,
        payer=payer_name,
        organization_id=organization_id,
        workflow_status=resolved_workflow_status,
        business_status=resolved_business_status,
        current_stage=str(dispute_dict.get("currentStage") or "Pre-IDR Review"),
        dispute_status=str(dispute_dict.get("status") or "Pending"),
        agent_status=normalized_agent_status,
        agent_catalog=build_agent_catalog(normalized_agent_status, state),
        outputs=outputs,
        errors=decimal_safe_json_value(list(errors or state.get("errors") or [])),
        provenance=HandoffProvenance(
            source_event=source_event,
            registered_agent_ids=registered,
            unimplemented_agent_ids=unimplemented,
            trace_id=trace_id,
            actor_subject=actor_subject,
        ),
        created_at=created_at or now,
        updated_at=updated_at or now,
    )
