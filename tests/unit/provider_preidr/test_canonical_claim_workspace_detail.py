"""Regression tests for standalone canonical claim workspace-detail, A08/A09, remittance, and A02 persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import io
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, get_current_principal
from backend.app.modules.provider_preidr.api.a01_claim_intake import router as a01_router
from backend.app.modules.provider_preidr.services.document_intelligence.document_intelligence_service import (
    DocumentIntelligenceService,
)
from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentService,
)
from backend.app.modules.provider_preidr.services.document_processing.storage import (
    LocalDocumentStorage,
)


def _make_principal(user_id):
    return AuthPrincipal(
        user_id=user_id,
        email="reviewer@metrohealth.org",
        display_name="Reviewer",
        roles=frozenset({"REVIEWER"}),
        permissions=frozenset({"claim:view", "claim:import", "analysis:view", "analysis:execute"}),
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_login_at=datetime.now(timezone.utc),
        token_family_id=uuid4(),
    )


def test_canonical_claim_workspace_detail_reflects_lines_remittance_and_a02(tmp_path, monkeypatch):
    canonical_id = uuid4()
    provider_id = uuid4()
    payer_id = uuid4()
    user_id = uuid4()

    # 1. A08 intake + A09 ERA classification in isolated storage (no DB writes)
    storage = LocalDocumentStorage(storage_root=tmp_path)
    stored = {}
    mock_doc_repo = Mock()
    mock_doc_repo.validate_canonical_claim_ownership.return_value = {
        "canonical_claim_id": canonical_id,
        "provider_organization_id": provider_id,
    }
    mock_doc_repo.find_by_checksum.return_value = None
    mock_doc_repo.create_document_with_version.side_effect = lambda **kw: str(uuid4())
    mock_doc_repo.find_by_claim_id.side_effect = lambda claim_id, organization_id: list(stored.values())

    doc_service = DocumentService(repository=mock_doc_repo, storage=storage)
    era_res = doc_service.upload_document(
        organization_id=str(provider_id),
        document_type="EOB_REMITTANCE",
        filename="payer_era.pdf",
        file_bytes=b"%PDF-1.4 Payer Remittance Advice",
        claim_id=str(canonical_id),
    )
    assert era_res["duplicate"] is False

    intel = DocumentIntelligenceService()
    cls = intel.classify_document([
        Document(
            page_content="Payer Remittance Advice\nClaim-level service adjudication\nPayer control PCLM-284",
            metadata={"page": 1},
        )
    ])
    assert cls["document_type"] == "ERA"

    # 2. Mock DB for workspace-detail (dispute_claim empty -> canonical_claim fallback)
    norm_claim = {
        "billed_amount": "530.00",
        "currency": "USD",
        "date_of_service": "2026-11-22",
        "payer_organization_id": str(payer_id),
        "patient_reference": "PAT-284",
        "lines": [
            {"line_number": 1, "service_code": "99213", "units": 1, "source_net_amount": "225.00"},
            {"line_number": 2, "service_code": "85025", "units": 1, "source_net_amount": "95.00"},
            {"line_number": 3, "service_code": "71046", "units": 1, "source_net_amount": "210.00"},
        ],
    }
    canonical_row_mapping = {
        "canonical_claim_id": canonical_id,
        "intake_id": uuid4(),
        "provider_organization_id": provider_id,
        "source_system": "FHIR_R4",
        "source_claim_id": "MHC5-CLM-000284",
        "normalized_claim": norm_claim,
        "registration_version": 1,
        "registered_at": datetime.now(timezone.utc),
        "payer_name": "Meridian Health Plan 11",
    }

    state = {"has_remittance": False, "analysis": None}

    def fake_remittance_snapshot(db, *, source_type, source_id, lock_for_share=False):
        if not state["has_remittance"]:
            return {"active_adjudications": []}
        return {
            "active_adjudications": [
                {
                    "payer_claim_control_number": "PCLM-7AD07EEAEABD4F1F8E57CE039FEEEA1E",
                    "adjudication_date": "2026-11-25",
                    "allowed_amount": "424.00",
                    "paid_amount": "339.20",
                    "service_lines": [
                        {"line_number": 1, "allowed_amount": "180.00", "paid_amount": "144.00"},
                        {"line_number": 2, "allowed_amount": "76.00", "paid_amount": "60.80"},
                        {"line_number": 3, "allowed_amount": "168.00", "paid_amount": "134.40"},
                    ],
                }
            ]
        }

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot.accepted_remittance_snapshot",
        fake_remittance_snapshot,
    )

    class FakeDB:
        def __init__(self):
            self._calls = 0

        def execute(self, stmt, params=None):
            res = MagicMock()
            sql_str = str(stmt)
            if "FROM public.dispute_claim" in sql_str:
                res.mappings.return_value.first.return_value = None
            elif "FROM public.canonical_claim" in sql_str:
                res.mappings.return_value.first.return_value = canonical_row_mapping
            return res

        def scalar(self, stmt):
            return state["analysis"]

    app = FastAPI()
    app.include_router(a01_router)
    app.dependency_overrides[get_db] = lambda: FakeDB()
    app.dependency_overrides[get_current_principal] = lambda: _make_principal(user_id)
    client = TestClient(app)

    # Phase A: Before remittance & A02 -> 3 service lines present, remittance UNVERIFIED, A02 NOT_ANALYZED
    res_before = client.get(f"/api/v1/provider-preidr/claims/{canonical_id}/workspace-detail")
    assert res_before.status_code == 200
    body_before = res_before.json()
    assert body_before["claim"]["claim_number"] == "MHC5-CLM-000284"
    assert body_before["claim"]["payer_name"] == "Meridian Health Plan 11"
    assert len(body_before["lines"]) == 3
    assert body_before["financials"]["billed_amount"] == 530.0
    assert body_before["financials"]["allowed_amount"] is None
    assert body_before["financials"]["paid_amount"] is None
    assert body_before["status_dimensions"]["remittance_status"] == "UNVERIFIED"
    assert body_before["a02_snapshot"]["analysis_id"] is None
    assert body_before["a02_snapshot"]["analysis_status"] == "NOT_ANALYZED"

    # Phase B: After accepted remittance & A02 snapshot persistence
    analysis_uuid = uuid4()
    state["has_remittance"] = True
    state["analysis"] = SimpleNamespace(
        analysis_id=analysis_uuid,
        analysis_version=1,
        created_at=datetime.now(timezone.utc),
        result={
            "analysis_status": "COMPLETED",
            "source_snapshot_hash": "sha256:abc123verified",
            "consistency": {"currency_consistent": True},
            "financial": {
                "billed_amount_effective": "530.00",
                "allowed_amount_effective": "424.00",
                "paid_amount_effective": "339.20",
            },
        },
    )

    res_after = client.get(f"/api/v1/provider-preidr/claims/{canonical_id}/workspace-detail")
    assert res_after.status_code == 200
    body_after = res_after.json()
    assert body_after["status_dimensions"]["remittance_status"] == "RECONCILED"
    assert body_after["financials"]["billed_amount"] == 530.0
    assert body_after["financials"]["allowed_amount"] == 424.0
    assert body_after["financials"]["paid_amount"] == 339.20
    assert body_after["lines"][0]["allowed_amount"] == 180.0
    assert body_after["lines"][0]["paid_amount"] == 144.0
    assert body_after["a02_snapshot"]["analysis_id"] == str(analysis_uuid)
    assert body_after["a02_snapshot"]["analysis_version"] == 1
    assert body_after["a02_snapshot"]["source_snapshot_hash"] == "sha256:abc123verified"
    assert body_after["adjudication_provenance"]["reconciliation_status"] == "RECONCILED"
    assert body_after["adjudication_provenance"]["claim_control_number"] == "PCLM-7AD07EEAEABD4F1F8E57CE039FEEEA1E"


def test_workspace_detail_matches_remittance_lines_by_cpt_modifiers_and_attributes_not_array_position(monkeypatch):
    provider_id = uuid4()
    payer_id = uuid4()
    user_id = uuid4()
    canonical_id = uuid4()

    norm_claim = {
        "billed_amount": "525.00",
        "currency": "USD",
        "date_of_service": "2026-11-22",
        "payer_organization_id": str(payer_id),
        "patient_reference": "PAT-80053",
        "lines": [
            {"line_number": 1, "service_code": "85025", "units": 1, "source_net_amount": "95.00"},
            {"line_number": 2, "service_code": "80053", "units": 1, "modifiers": ["26"], "source_net_amount": "145.00"},
            {"line_number": 3, "service_code": "80053", "units": 2, "modifiers": ["59"], "source_net_amount": "285.00"},
        ],
    }
    canonical_row_mapping = {
        "canonical_claim_id": canonical_id,
        "intake_id": uuid4(),
        "provider_organization_id": provider_id,
        "source_system": "FHIR_R4",
        "source_claim_id": "MHC5-CLM-80053",
        "normalized_claim": norm_claim,
        "registration_version": 1,
        "registered_at": datetime.now(timezone.utc),
        "payer_name": "Meridian Health Plan 11",
    }

    # Remittance service_lines in scrambled order with NO line_number, using ERA service_identifier shape
    def fake_remittance_snapshot(db, *, source_type, source_id, lock_for_share=False):
        return {
            "active_adjudications": [
                {
                    "adjudication": {
                        "evidence": {
                            "payer_claim_control_number": "PCLM-ORDER-TEST",
                            "payer_reported_allowed_amount": {"amount": "424.00"},
                            "payer_paid_amount": {"amount": "339.20"},
                            "service_lines": [
                                {
                                    "service_line_adjudication_id": "ADJ:SVC:1",
                                    "service_identifier": {"procedure_code": "80053", "modifiers": ["59"]},
                                    "line_charge_amount": {"amount": "285.00"},
                                    "service_units": "2",
                                    "payer_reported_allowed_amount": {"amount": "232.00"},
                                    "payer_paid_amount": {"amount": "185.60"},
                                },
                                {
                                    "service_line_adjudication_id": "ADJ:SVC:2",
                                    "service_identifier": {"procedure_code": "85025", "modifiers": []},
                                    "line_charge_amount": {"amount": "95.00"},
                                    "service_units": "1",
                                    "payer_reported_allowed_amount": {"amount": "76.00"},
                                    "payer_paid_amount": {"amount": "60.80"},
                                },
                                {
                                    "service_line_adjudication_id": "ADJ:SVC:3",
                                    "service_identifier": {"procedure_code": "80053", "modifiers": ["26"]},
                                    "line_charge_amount": {"amount": "145.00"},
                                    "service_units": "1",
                                    "payer_reported_allowed_amount": {"amount": "116.00"},
                                    "payer_paid_amount": {"amount": "92.80"},
                                },
                            ],
                        }
                    },
                    "transaction": {"payment_date": "2026-11-25"},
                }
            ]
        }

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot.accepted_remittance_snapshot",
        fake_remittance_snapshot,
    )

    class FakeDB:
        def execute(self, stmt, params=None):
            res = MagicMock()
            sql_str = str(stmt)
            if "FROM public.dispute_claim" in sql_str:
                res.mappings.return_value.first.return_value = None
            elif "FROM public.canonical_claim" in sql_str:
                res.mappings.return_value.first.return_value = canonical_row_mapping
            return res

        def scalar(self, stmt):
            return None

    app = FastAPI()
    app.include_router(a01_router)
    app.dependency_overrides[get_db] = lambda: FakeDB()
    app.dependency_overrides[get_current_principal] = lambda: _make_principal(user_id)
    client = TestClient(app)

    res = client.get(f"/api/v1/provider-preidr/claims/{canonical_id}/workspace-detail")
    assert res.status_code == 200
    lines = res.json()["lines"]
    assert lines[0]["service_code"] == "85025"
    assert lines[0]["allowed_amount"] == 76.00
    assert lines[0]["paid_amount"] == 60.80

    assert lines[1]["service_code"] == "80053"
    assert lines[1]["allowed_amount"] == 116.00
    assert lines[1]["paid_amount"] == 92.80

    assert lines[2]["service_code"] == "80053"
    assert lines[2]["allowed_amount"] == 232.00
    assert lines[2]["paid_amount"] == 185.60


def test_explicit_run_analysis_endpoint_invokes_a02(monkeypatch):
    from backend.app.modules.provider_preidr.api import a02_claim_analysis as a02_api

    provider_id = uuid4()
    claim_id = uuid4()
    user_id = uuid4()
    analysis_id = uuid4()
    now = datetime.now(timezone.utc)
    calls = []

    monkeypatch.setattr(a02_api, "organization_membership_allows_a02", lambda *args, **kwargs: True)
    monkeypatch.setattr(a02_api, "require_storage", lambda db: None)

    def fake_analyze(db, *, canonical_claim_id, provider_id, user_id, request=None):
        calls.append((canonical_claim_id, provider_id, user_id))
        return SimpleNamespace(
            analysis_id=analysis_id,
            analysis_version=1,
            created_at=now,
            result={
                "analysis_status": "COMPLETED",
                "source_snapshot_hash": "sha256:explicit-run",
                "financial": {"billed_amount_effective": "525.00", "allowed_amount_effective": "424.00", "paid_amount_effective": "339.20"},
            },
        )

    monkeypatch.setattr(a02_api.canonical_analysis_service, "analyze_registered_claim", fake_analyze)

    app = FastAPI()
    app.include_router(a02_api.router)
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_principal] = lambda: AuthPrincipal(
        user_id=user_id,
        email="reviewer@metrohealth.org",
        display_name="Reviewer",
        roles=frozenset({"REVIEWER"}),
        permissions=frozenset({"analysis:execute", "analysis:view"}),
        is_active=True,
        created_at=now,
        last_login_at=now,
        token_family_id=uuid4(),
    )
    client = TestClient(app)

    res = client.post(f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis")
    assert res.status_code == 200
    body = res.json()
    assert calls == [(claim_id, provider_id, user_id)]
    assert body["analysis_id"] == str(analysis_id)
    assert body["analysis_version"] == 1
    assert body["created_at"] == now.isoformat()
    assert body["source_snapshot_hash"] == "sha256:explicit-run"

    # Clicking Run Analysis again increments A02 execution count
    res2 = client.post(f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis")
    assert res2.status_code == 200
    assert len(calls) == 2
