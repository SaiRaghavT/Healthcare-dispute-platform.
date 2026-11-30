"""Tests for synthetic payer remittance artifact importer and MHC5-CLM-000009 API display."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, get_current_principal
from backend.app.modules.provider_preidr.api.a01_claim_intake import router as a01_router
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    DuplicateRemittanceError,
)
from backend.app.modules.provider_preidr.services.remittance.synthetic_remittance_importer import (
    import_synthetic_payer_artifacts,
    validate_synthetic_claim_amounts,
)


ARTIFACT_DIR = Path("artifacts/nov24_claim_matched_payer_responses")


def _sample_clm_000009_payload() -> dict:
    data = json.loads((ARTIFACT_DIR / "payer_BB353F4F_835_payload.json").read_text(encoding="utf-8"))
    return next(c for c in data["claims"] if c["provider_claim_identifier"] == "MHC5-CLM-000009")


def test_validate_synthetic_claim_amounts_accepts_valid_mhc5_clm_000009():
    clm = _sample_clm_000009_payload()
    validate_synthetic_claim_amounts(clm)
    assert Decimal(clm["claim_billed"]) == Decimal("4425.00")
    assert Decimal(clm["claim_allowed"]) == Decimal("3540.00")
    assert Decimal(clm["payer_paid"]) == Decimal("2832.00")
    assert Decimal(clm["claim_allowed"]) - Decimal(clm["payer_paid"]) == Decimal("708.00")


@pytest.mark.parametrize(
    "mutator",
    [
        lambda c: c.update({"claim_allowed": "2000.00", "payer_paid": "2832.00"}),  # allowed < paid
        lambda c: c.update({"patient_responsibility": "999.00"}),  # inconsistent PR
        lambda c: c.update({"claim_billed": "-10.00"}),  # negative
        lambda c: c["lines"][0].update({"paid": "1.00"}),  # line sum mismatch
    ],
)
def test_validate_synthetic_claim_amounts_rejects_invalid_amounts(mutator):
    clm = _sample_clm_000009_payload()
    mutator(clm)
    with pytest.raises(ValueError):
        validate_synthetic_claim_amounts(clm)


def test_protected_database_healthcare_dispute_db_is_blocked():
    mock_db = MagicMock()
    mock_db.get_bind.return_value.url.database = "healthcare_dispute_db"
    with pytest.raises(RuntimeError, match="protected database 'healthcare_dispute_db'"):
        import_synthetic_payer_artifacts(
            mock_db,
            artifact_dir=ARTIFACT_DIR,
            provider_id=uuid4(),
            user_id=uuid4(),
            claim_references=["MHC5-CLM-000009"],
        )


def test_import_mhc5_clm_000009_idempotency_provenance_and_api_display(monkeypatch):
    provider_id = UUID("cfaf21d0-b6cf-5646-ab0c-e10f92b57cdd")
    user_id = uuid4()
    intake_id = UUID("b24909e6-344b-433d-988f-1c62f4d35f0c")
    canonical_id = uuid4()  # Distinct from intake_id and source_claim_id
    payer_id = UUID("b28cdfdc-3c13-5c12-8ddf-96bbbb353f4f")

    canonical_obj = SimpleNamespace(
        canonical_claim_id=canonical_id,
        intake_id=intake_id,
        provider_organization_id=provider_id,
        source_claim_id="MHC5-CLM-000009",
        normalized_claim={
            "billed_amount": "4425.00",
            "currency": "USD",
            "date_of_service": "2026-11-24",
            "payer_organization_id": str(payer_id),
            "patient_reference": "PAT-009",
            "lines": [
                {"line_number": 1, "service_code": "99223", "units": 1, "source_net_amount": "650.00"},
                {"line_number": 2, "service_code": "71260", "units": 1, "source_net_amount": "1100.00"},
                {"line_number": 3, "service_code": "43239", "units": 1, "source_net_amount": "2675.00"},
            ],
        },
    )

    state = {
        "batches": {},
        "adjudications": {},
        "decisions": {},
        "analyses": {},
        "a03_called": False,
        "a05_called": False,
    }

    def fake_persist_validated_batch(db, *, batch, sender_id, artifact_metadata, reconciliations=()):
        key = batch.ingestion.idempotency.idempotency_key
        if key in state["batches"]:
            raise DuplicateRemittanceError(state["batches"][key].batch_id)
        assert artifact_metadata["synthetic"] is True
        assert artifact_metadata["import_identifier"] == "imp-001"
        assert "source_artifact" in artifact_metadata
        rec = SimpleNamespace(batch_id=batch.batch_id, contract_payload=batch.model_dump(mode="json"))
        state["batches"][key] = rec
        for tx in batch.transactions:
            for clm in tx.claims:
                state["adjudications"][(batch.batch_id, clm.adjudication_id)] = SimpleNamespace(
                    record_id=uuid4(),
                    batch_id=batch.batch_id,
                    adjudication_id=clm.adjudication_id,
                    evidence_payload=clm.model_dump(mode="json"),
                )
        return rec

    def fake_associate_adjudication(db, *, provider_id, canonical_claim_id, adjudication_record_id, user_id, request=None):
        state["decisions"][adjudication_record_id] = SimpleNamespace(
            decision_id=uuid4(),
            status="MATCHED",
            canonical_claim_id=canonical_claim_id,
        )
        return state["decisions"][adjudication_record_id]

    def fake_analyze_registered_claim(db, *, canonical_claim_id, provider_id, user_id, request=None):
        analysis_id = uuid4()
        state["analyses"][canonical_claim_id] = SimpleNamespace(
            analysis_id=analysis_id,
            analysis_version=1,
            created_at=datetime.now(timezone.utc),
            result={
                "analysis_status": "COMPLETED",
                "source_snapshot_hash": "sha256:synthetic-verified-hash",
                "consistency": {"currency_consistent": True},
                "financial": {
                    "billed_amount_effective": "4425.00",
                    "allowed_amount_effective": "3540.00",
                    "paid_amount_effective": "2832.00",
                },
            },
        )
        return state["analyses"][canonical_claim_id]

    import backend.app.modules.provider_preidr.services.remittance.synthetic_remittance_importer as imp_mod
    monkeypatch.setattr(imp_mod, "persist_validated_batch", fake_persist_validated_batch)
    monkeypatch.setattr(imp_mod, "associate_adjudication", fake_associate_adjudication)
    assert not hasattr(imp_mod, "analyze_registered_claim")

    class FakeDB:
        def get_bind(self):
            return SimpleNamespace(url=SimpleNamespace(database="provider_preidr_test_disposable"))

        def flush(self):
            pass

        def add(self, obj):
            pass

        def scalar(self, stmt):
            s = str(stmt)
            if "canonical_claim_analysis" in s:
                return state["analyses"].get(canonical_id)
            if "canonical_claim" in s:
                return canonical_obj
            if "remittance_adjudication" in s:
                return next(iter(state["adjudications"].values()), None)
            if "remittance_match_decision" in s:
                adj = next(iter(state["adjudications"].values()), None)
                return state["decisions"].get(adj.record_id) if adj else None
            return None

        def execute(self, stmt, params=None):
            res = MagicMock()
            s = str(stmt)
            if "FROM public.dispute_claim" in s:
                res.mappings.return_value.first.return_value = None
            elif "FROM public.canonical_claim" in s:
                res.mappings.return_value.first.return_value = {
                    "canonical_claim_id": canonical_id,
                    "intake_id": intake_id,
                    "provider_organization_id": provider_id,
                    "source_system": "FHIR_R4",
                    "source_claim_id": "MHC5-CLM-000009",
                    "normalized_claim": canonical_obj.normalized_claim,
                    "registration_version": 1,
                    "registered_at": datetime.now(timezone.utc),
                    "payer_name": "Apex Health Plan 27",
                }
            return res

    db = FakeDB()
    # 1. First import
    summary1 = import_synthetic_payer_artifacts(
        db,
        artifact_dir=ARTIFACT_DIR,
        provider_id=provider_id,
        user_id=user_id,
        claim_references=["MHC5-CLM-000009"],
        import_identifier="imp-001",
    )
    assert summary1.batches_persisted == 1
    assert summary1.duplicate_batches == 0
    assert summary1.claims_matched == 1
    assert summary1.associations_created == 1
    assert summary1.a02_analyses_completed == 0
    assert summary1.missing_canonical == ()
    assert state["analyses"] == {}

    # 2. Idempotent re-import
    summary2 = import_synthetic_payer_artifacts(
        db,
        artifact_dir=ARTIFACT_DIR,
        provider_id=provider_id,
        user_id=user_id,
        claim_references=["MHC5-CLM-000009"],
        import_identifier="imp-001",
    )
    assert summary2.batches_persisted == 0
    assert summary2.duplicate_batches == 1
    assert summary2.associations_created == 0
    assert summary2.a02_analyses_completed == 0
    assert state["analyses"] == {}

    # 3. Verify Claims API workspace-detail returns exact values for frontend display
    def fake_remittance_snapshot(db_arg, *, source_type, source_id, lock_for_share=False):
        adj = next(iter(state["adjudications"].values()))
        return {
            "active_adjudications": [
                {
                    "transaction": {"payment_date": "2026-11-25"},
                    "adjudication": {"evidence": adj.evidence_payload},
                }
            ]
        }

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot.accepted_remittance_snapshot",
        fake_remittance_snapshot,
    )

    app = FastAPI()
    app.include_router(a01_router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: AuthPrincipal(
        user_id=user_id,
        email="reviewer@metrohealth.org",
        display_name="Reviewer",
        roles=frozenset({"REVIEWER"}),
        permissions=frozenset({"claim:view", "analysis:view"}),
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_login_at=datetime.now(timezone.utc),
        token_family_id=uuid4(),
    )
    client = TestClient(app)
    res = client.get(f"/api/v1/provider-preidr/claims/{canonical_id}/workspace-detail")
    assert res.status_code == 200
    body = res.json()
    assert body["financials"]["billed_amount"] == 4425.0
    assert body["financials"]["allowed_amount"] == 3540.0
    assert body["financials"]["paid_amount"] == 2832.0
    assert body["financials"]["allowed_shortfall"] == 708.0
    assert body["financials"]["qpa_amount"] is None
    assert body["qpa_verification"]["applicability_status"] == "NO_QPA_CALCULATED"
    assert body["status_dimensions"]["remittance_status"] == "RECONCILED"
    assert body["a02_snapshot"]["analysis_id"] is None
    assert body["a02_snapshot"]["analysis_status"] == "NOT_ANALYZED"
    assert state["analyses"] == {}


def test_missing_canonical_mapping_is_reported_not_force_matched(monkeypatch):
    import backend.app.modules.provider_preidr.services.remittance.synthetic_remittance_importer as imp_mod
    monkeypatch.setattr(
        imp_mod,
        "persist_validated_batch",
        lambda db, *, batch, sender_id, artifact_metadata, reconciliations=(): SimpleNamespace(batch_id=batch.batch_id),
    )

    class EmptyDB:
        def get_bind(self):
            return SimpleNamespace(url=SimpleNamespace(database="provider_preidr_test_disposable"))

        def flush(self):
            pass

        def add(self, obj):
            pass

        def scalar(self, stmt):
            return None

    summary = import_synthetic_payer_artifacts(
        EmptyDB(),
        artifact_dir=ARTIFACT_DIR,
        provider_id=uuid4(),
        user_id=uuid4(),
        claim_references=["MHC5-CLM-000009"],
    )
    assert summary.claims_matched == 0
    assert summary.missing_canonical == ("MHC5-CLM-000009",)
    assert summary.a02_analyses_completed == 0
