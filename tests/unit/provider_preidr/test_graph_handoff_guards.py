from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from backend.app.modules.provider_preidr.api.application import app
from backend.app.modules.provider_preidr.graph.nodes import (
    node_a03_underpayment_detection,
    node_a07_batching_intelligence,
)
from backend.app.modules.provider_preidr.graph.preparation import PreparationRequest, node_a15_package
from backend.app.modules.provider_preidr.graph.workflow import build_provider_preidr_graph


def test_a03_requires_explicit_invocation_and_a_pinned_snapshot():
    assert node_a03_underpayment_detection({})["underpayment_status"] == "SKIPPED"
    result = node_a03_underpayment_detection({"run_underpayment_detection": True})
    assert result["halt_reason"] == "A02_SNAPSHOT_REQUIRED_FOR_A03"


def test_a07_returns_no_assessment_when_claim_evidence_is_unavailable():
    claim_id = uuid4()
    result = node_a07_batching_intelligence({
        "run_batching_intelligence": True,
        "claim_id": claim_id,
    })
    assert result["batching_status"] == "UNRESOLVED"
    assert result["batching_assessment_id"] is None
    assert not result["batched_groups"]
    assert result["unresolved_batch_claims"][0]["claim_id"] == str(claim_id)


def test_a07_tenant_header_cannot_replace_authentication():
    with TestClient(app) as client:
        for method, suffix in [("GET", ""), ("POST", "/assess"), ("POST", f"/{uuid4()}/review")]:
            response = client.request(
                method, "/api/v1/provider-preidr/batching" + suffix,
                headers={"X-Tenant-ID": str(uuid4())},
            )
            assert response.status_code == 401


def test_shared_graph_registers_all_preparation_stages():
    graph = build_provider_preidr_graph()
    assert {"a11", "a12", "a13", "a14", "a15"}.issubset(graph.get_graph().nodes)
    with TestClient(app) as client:
        denied = client.post(
            f"/api/v1/provider-preidr/workflow/claims/{uuid4()}/preparation/run",
            json={"stage": "a11", "inputs": {"dispute_id": str(uuid4())}},
        )
    assert denied.status_code == 401


def test_graph_draft_waits_for_recorded_negotiation_close(monkeypatch):
    from backend.app.modules.provider_preidr.graph import preparation

    save = Mock()
    monkeypatch.setattr(preparation, "save_idr_draft", save)
    inputs = {key: str(uuid4()) for key in (
        "dispute_id", "consolidation_id", "eligibility_determination_id", "deadline_assessment_id",
    )}
    request = TypeAdapter(PreparationRequest).validate_python({
        "stage": "a15", "inputs": inputs | {"consolidation_version": 1},
    })
    db = Mock()
    db.scalar.return_value = None
    with pytest.raises(ValueError, match="negotiation close"):
        node_a15_package({"preparation_request": request, "db_session": db, "claim_id": uuid4()})
    save.assert_not_called()


def test_preparation_graph_executes_only_the_selected_stage(monkeypatch):
    from backend.app.modules.provider_preidr.graph.preparation import PREPARATION_NODES

    operations = {stage: Mock(return_value={"preparation_result": {"stage": stage}}) for stage in PREPARATION_NODES}
    for stage, operation in operations.items():
        monkeypatch.setitem(PREPARATION_NODES, stage, operation)
    graph = build_provider_preidr_graph()
    result = graph.invoke({"preparation_request": SimpleNamespace(stage="a14")})
    assert result["preparation_result"] == {"stage": "a14"}
    assert {stage: operation.call_count for stage, operation in operations.items()} == {
        "a11": 0, "a12": 0, "a13": 0, "a14": 1, "a15": 0,
    }


def test_preparation_api_requires_financial_permission_and_linked_dispute(monkeypatch):
    from backend.app.core.database import get_db
    from backend.app.core.human_auth import get_current_principal
    from backend.app.modules.provider_preidr.api import workflow
    from backend.app.modules.provider_preidr.graph.preparation import PREPARATION_NODES
    from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

    claim, dispute, organization, user = (uuid4() for _ in range(4))
    permissions = {"claim:view"}
    db = Mock()
    db.execute.return_value.one_or_none.return_value = SimpleNamespace(
        linked_dispute_id=dispute, normalized_claim={},
    )
    operation = Mock(return_value={"preparation_result": {"strategy_id": str(uuid4())}})
    monkeypatch.setitem(PREPARATION_NODES, "a13", operation)
    monkeypatch.setattr(workflow, "require_active_dispute_party", lambda **kwargs: None)
    for dependency, replacement in (
        (get_db, lambda: db),
        (get_provider_context, lambda: ProviderContext(organization, user)),
        (get_current_principal, lambda: SimpleNamespace(permissions=permissions)),
    ):
        monkeypatch.setitem(app.dependency_overrides, dependency, replacement)
    inputs = {field: str(uuid4()) for field in (
        "consolidation_id", "eligibility_determination_id", "deadline_assessment_id",
    )}
    inputs.update(
        dispute_id=str(dispute), consolidation_version=1, currency="USD",
        alternative_scenario="base", alternative_success_probability="0.4",
        proposed_settlement="10.00", alternative_outcome_costs={"if_successful": "0", "if_unsuccessful": "0"},
        opening_fraction="1", target_fraction="0.75",
    )
    path = f"/api/v1/provider-preidr/workflow/claims/{claim}/preparation/run"
    with TestClient(app) as client:
        assert client.post(path, json={"stage": "a13", "inputs": inputs}).status_code == 403
        permissions.add("underpayment:execute")
        assert client.post(path, json={"stage": "a13", "inputs": inputs}).status_code == 403
        permissions.add("negotiation:floor")
        assert client.post(path, json={
            "stage": "a13", "inputs": inputs | {"dispute_id": str(uuid4())},
        }).status_code == 409
        operation.assert_not_called()
        result = client.post(path, json={"stage": "a13", "inputs": inputs})
    assert result.status_code == 200, result.text
    assert result.json()["stage"] == "a13"
    assert operation.call_args.args[0]["organization_id"] == organization
    db.commit.assert_called_once()
