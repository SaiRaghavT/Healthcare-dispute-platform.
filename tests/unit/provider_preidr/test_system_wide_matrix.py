"""System-wide A01/A02 integration matrix.

PostgreSQL cases require a pre-provisioned disposable database approved by the
test isolation guard. Tests never create/drop databases.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from uuid import UUID, uuid4

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.remittance_reconciler import (
    reconcile_claim_remittance,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimAdjustmentItem,
    ClaimFinancialInput,
    LineFinancialInput,
)
from tests.unit.provider_preidr.test_a02_api import _bootstrap_isolated_a01_tables
from tests.support.a02_db_bootstrap import bootstrap_legacy_app_user
from tests.support.postgres_isolation import create_verified_test_engine


@pytest.fixture(scope="module")
def matrix_pg_engine() -> Generator[Engine, None, None]:
    """Use only a pre-provisioned, explicitly approved disposable database."""
    iso_engine = create_verified_test_engine("system_wide_matrix")
    try:
        with iso_engine.begin() as conn:
            _bootstrap_isolated_a01_tables(conn)
            bootstrap_legacy_app_user(conn)

        cfg_path = Path(__file__).resolve().parents[3] / "alembic.ini"
        with iso_engine.connect() as conn:
            cfg = AlembicConfig(str(cfg_path))
            cfg.attributes["connection"] = conn
            alembic_command.upgrade(cfg, "head")
            conn.commit()

        yield iso_engine
    finally:
        iso_engine.dispose()


@pytest.fixture()
def matrix_client(
    matrix_pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        db = Session(bind=matrix_pg_engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "isolated-matrix-test-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "isolated-matrix-test-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "claim-analysis:execute")
    try:
        with TestClient(app) as client:
            client.headers.update({"Authorization": "Bearer isolated-matrix-test-token"})
            yield client
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 1. Pure Financial & Remittance Matrix (Currency safety, Zeros, CARC/RARC)
# ---------------------------------------------------------------------------

def test_matrix_mixed_currencies_never_aggregated_while_lines_stay_intact() -> None:
    fin_in = ClaimFinancialInput(
        claim_id="CLM-MIXED-FX",
        billed_amount=None,
        currency=None,
        lines=[
            LineFinancialInput(
                line_number=1,
                billed_amount=Decimal("100.00"),
                allowed_amount=Decimal("80.00"),
                paid_amount=Decimal("60.00"),
                currency="USD",
                service_code="99284",
            ),
            LineFinancialInput(
                line_number=2,
                billed_amount=Decimal("200.00"),
                allowed_amount=Decimal("150.00"),
                paid_amount=Decimal("120.00"),
                currency="EUR",
                service_code="70450",
            ),
        ],
    )
    res = calculate_claim_financials(fin_in)
    assert res.currency is None
    assert res.total_billed_lines is None
    assert res.total_allowed_lines is None
    assert res.total_paid_lines is None
    assert res.line_billed_aggregate.status == "UNAVAILABLE"
    assert res.billed_amount_effective is None
    assert res.billed_amount_source == "UNAVAILABLE"
    assert res.allowed_amount_effective is None
    assert res.paid_amount_effective is None
    assert len(res.lines) == 2
    assert res.lines[0].currency == "USD"
    assert res.lines[0].billed_amount == Decimal("100.00")
    assert res.lines[1].currency == "EUR"
    assert res.lines[1].billed_amount == Decimal("200.00")
    assert any("CURRENCY_MISMATCH" in w for w in res.warnings)


def test_matrix_genuine_zero_amounts_and_remittance_cases() -> None:
    # Genuine zero billed/paid claim stays distinct from NULL
    fin_zero = calculate_claim_financials(
        ClaimFinancialInput(
            claim_id="CLM-ZERO-AMT",
            billed_amount=Decimal("0.00"),
            allowed_amount=Decimal("0.00"),
            paid_amount=Decimal("0.00"),
            currency="EUR",
            lines=[
                LineFinancialInput(
                    line_number=1,
                    billed_amount=Decimal("0.00"),
                    allowed_amount=Decimal("0.00"),
                    paid_amount=Decimal("0.00"),
                    currency="EUR",
                    service_code="99214",
                )
            ],
        )
    )
    assert fin_zero.billed_amount_effective == Decimal("0.00")
    assert fin_zero.paid_amount_effective == Decimal("0.00")
    assert fin_zero.total_disallowed_calculated == Decimal("0.00")
    assert fin_zero.total_disputed_calculated == Decimal("0.00")
    assert fin_zero.payment_ratio_billed is None  # 0/0 denominator undefined

    # Genuine remittance adjustment of $0.00 when billed == paid (BALANCED)
    rem_zero = reconcile_claim_remittance(
        "CLM-REM-ZERO",
        Decimal("200.00"),
        Decimal("200.00"),
        [ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("0.00"))],
    )
    assert rem_zero.status == "BALANCED"
    assert rem_zero.total_adjustments == Decimal("0.00")
    assert len(rem_zero.carc_group_breakdown) == 1

    # Multiple CARC/RARC groups reconciling net reduction
    rem_multi = reconcile_claim_remittance(
        "CLM-REM-MULTI",
        Decimal("1000.00"),
        Decimal("450.00"),
        [
            ClaimAdjustmentItem(group_code="CO", reason_code="45", adjustment_amount=Decimal("350.00")),
            ClaimAdjustmentItem(group_code="PR", reason_code="1", adjustment_amount=Decimal("100.00")),
            ClaimAdjustmentItem(group_code="PR", reason_code="2", adjustment_amount=Decimal("100.00")),
        ],
    )
    assert rem_multi.status == "BALANCED"
    assert rem_multi.total_adjustments == Decimal("550.00")
    assert len(rem_multi.carc_group_breakdown) == 2
    assert rem_multi.unreconciled_delta == Decimal("0.00")


# ---------------------------------------------------------------------------
# 2. System-Wide API & PostgreSQL Matrix (Staged + Canonical + PUF + Cohorts)
# ---------------------------------------------------------------------------

def test_system_wide_intake_analysis_and_retrieval_matrix(
    matrix_pg_engine: Engine,
    matrix_client: TestClient,
) -> None:
    with Session(bind=matrix_pg_engine) as db:
        prov_id = uuid4()
        payer_a_id = uuid4()
        payer_b_id = uuid4()
        pat_id = uuid4()
        dispute_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.organization (organization_id, organization_name, organization_type, is_active, address) "
                "VALUES "
                "(:prov, 'Metro Surgical Center', 'PROVIDER', true, '{\"source_record_id\": \"ORG-SYS-PROV\"}'::jsonb), "
                "(:pay_a, 'Alpha Commercial', 'PAYER', true, '{\"source_record_id\": \"ORG-SYS-PAYA\"}'::jsonb), "
                "(:pay_b, 'Beta Regional', 'PAYER', true, '{\"source_record_id\": \"ORG-SYS-PAYB\"}'::jsonb)"
            ),
            {"prov": prov_id, "pay_a": payer_a_id, "pay_b": payer_b_id},
        )
        db.execute(
            text("INSERT INTO public.patient (patient_id, external_patient_id, is_active) VALUES (:pat, 'PAT-SYS-1', true)"),
            {"pat": pat_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_case "
                "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
                "VALUES (:did, :oid, :poid, 'SYS-DISP-001', 'IDR', 'PROVIDER', 'System Matrix Dispute', 'PROVIDER')"
            ),
            {"did": dispute_id, "oid": prov_id, "poid": payer_a_id},
        )

        # Seed PUF benchmarks for TWO distinct service codes (99285 Emergency ER + 29827 Surgical)
        for idx in range(25):
            db.execute(
                text(
                    "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                    "VALUES ('QPA_OFFERS', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
                ),
                {
                    "dims": json.dumps({"Service Code": "99285", "Place of Service Code": "23", "Year of Service": "2025"}),
                    "mets": json.dumps({"QPA": "420.00", "Initial Payment Amount": f"{240 + idx}.00", "Prevailing Offer": "680.00"}),
                },
            )
            db.execute(
                text(
                    "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                    "VALUES ('QPA_OFFERS', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
                ),
                {
                    "dims": json.dumps({"Service Code": "29827", "Place of Service Code": "22", "Year of Service": "2024"}),
                    "mets": json.dumps({"QPA": "3100.00", "Initial Payment Amount": f"{1800 + idx * 10}.00", "Prevailing Offer": "4500.00"}),
                },
            )

        # Seed internal payer cohort (16 paid claims for CPT 70450 + Alpha Commercial; 0 for Beta)
        for idx in range(16):
            cid = uuid4()
            db.execute(
                text(
                    "INSERT INTO public.dispute_claim "
                    "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                    "VALUES (:dcid, :did, :cnum, 'PROFESSIONAL', 'ADJUDICATED', 1200.00, 700.00, 500.00, 'USD', 'EHR')"
                ),
                {"dcid": cid, "did": dispute_id, "cnum": f"SYS-COH-70450-{idx}"},
            )
            db.execute(
                text(
                    "INSERT INTO public.dispute_line_item "
                    "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                    "VALUES (:dcid, :did, 1, '70450', '22', 1200.00, 700.00, 500.00, 'USD')"
                ),
                {"dcid": cid, "did": dispute_id},
            )
        db.commit()

    # A. Invalid FHIR source values (negative net, zero units, bad currency) -> clean VALIDATION_FAILED (not 500!)
    invalid_intake = {
        "source_system": "SYS_EHR_X",
        "claim": {
            "resourceType": "Claim",
            "id": "SYS-INVALID-001",
            "status": "active",
            "type": {"coding": [{"code": "professional"}]},
            "total": {"value": -100.0, "currency": "US1"},
            "patient": {"reference": "Patient/PAT-SYS-1"},
            "provider": {"reference": "Organization/ORG-SYS-PROV"},
            "insurer": {"reference": "Organization/ORG-SYS-PAYA"},
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {"coding": [{"code": "29827"}]},
                    "quantity": {"value": 0},
                    "net": {"value": -50.0, "currency": "eur"},
                }
            ],
        },
    }
    res_invalid = matrix_client.post("/api/v1/provider-preidr/claims/intake", json=invalid_intake)
    assert res_invalid.status_code == 201
    inv_body = res_invalid.json()
    assert inv_body["intake"]["intake_status"] == "VALIDATION_FAILED"
    err_codes = {e["code"] for e in inv_body["business_validation"]["errors"]}
    assert {"INVALID_CURRENCY_FORMAT", "NEGATIVE_BILLED_AMOUNT", "INVALID_UNITS", "NEGATIVE_SOURCE_NET_AMOUNT"}.issubset(err_codes)

    # Canonical intake route also rejects invalid input with VALIDATION_FAILED instead of 500
    res_canon_inv = matrix_client.post(f"/api/v1/provider-preidr/disputes/{dispute_id}/claims", json=invalid_intake)
    assert res_canon_inv.status_code == 200
    assert res_canon_inv.json()["status"] == "VALIDATION_FAILED"

    # B. Canonical dispute FHIR intake (Option A): Multi-line diagnostic (70450 + 72148), POS 22, EUR
    canon_fhir = {
        "source_system": "SYS_HOSP_A",
        "claim": {
            "resourceType": "Claim",
            "id": "SYS-CANON-DIAG-001",
            "status": "active",
            "type": {"coding": [{"code": "institutional"}]},
            "created": "2026-10-15",
            "patient": {"reference": "Patient/PAT-SYS-1"},
            "provider": {"reference": "Organization/ORG-SYS-PROV"},
            "insurer": {"reference": "Organization/ORG-SYS-PAYA"},
            "total": {"value": 2400.0, "currency": "EUR"},
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {"coding": [{"code": "70450"}]},
                    "servicedDate": "2026-10-10",
                    "locationCodeableConcept": {"coding": [{"code": "22"}]},
                    "quantity": {"value": 1},
                    "net": {"value": 1200.0, "currency": "EUR"},
                },
                {
                    "sequence": 2,
                    "productOrService": {"coding": [{"code": "72148"}]},
                    "servicedDate": "2026-10-10",
                    "locationCodeableConcept": {"coding": [{"code": "22"}]},
                    "quantity": {"value": 1},
                    "net": {"value": 1200.0, "currency": "EUR"},
                },
            ],
        },
    }
    canon_in_res = matrix_client.post(f"/api/v1/provider-preidr/disputes/{dispute_id}/claims", json=canon_fhir)
    assert canon_in_res.status_code == 200
    canon_in = canon_in_res.json()
    assert canon_in["status"] == "PERSISTED"
    canon_claim_id = canon_in["dispute_claim_id"]

    # Verify dispute claim listing GET endpoint
    dispute_list = matrix_client.get(f"/api/v1/provider-preidr/disputes/{dispute_id}/claims").json()
    matched_canon = next(c for c in dispute_list["items"] if c["dispute_claim_id"] == canon_claim_id)
    assert matched_canon["currency"] == "EUR"
    assert len(matched_canon["lines"]) == 2
    assert all(ln["place_of_service"] == "22" for ln in matched_canon["lines"])

    # Run A02 on canonical claim without paid_amount -> NOT_EVALUATED, NULL score, MULTI_LINE_DIAGNOSTIC 95%
    canon_a02 = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{canon_claim_id}/analysis").json()
    assert canon_a02["financial"]["currency"] == "EUR"
    assert canon_a02["financial"]["billed_amount_effective"] == "2400.00"
    assert canon_a02["segmentation"]["assigned_segment"] == "MULTI_LINE_DIAGNOSTIC"
    assert canon_a02["segmentation"]["confidence"] == 0.95
    assert canon_a02["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert canon_a02["anomaly"]["anomaly_score"] is None

    # C. Staged multi-line surgical claim (29827 + 80053) with missing header & missing currency
    staged_surg = {
        "source_system": "SYS_ASC",
        "claim": {
            "resourceType": "Claim",
            "id": "SYS-SURG-NOCURR-002",
            "status": "active",
            "type": {"coding": [{"code": "professional"}]},
            "patient": {"reference": "Patient/PAT-SYS-1"},
            "provider": {"reference": "Organization/ORG-SYS-PROV"},
            "insurer": {"reference": "Organization/ORG-SYS-PAYB"},
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {"coding": [{"code": "29827"}]},
                    "servicedDate": "2026-10-12",
                    "quantity": {"value": 1},
                    "net": {"value": 6000.0},
                },
                {
                    "sequence": 2,
                    "productOrService": {"coding": [{"code": "99213"}]},
                    "servicedDate": "2026-10-12",
                    "quantity": {"value": 1},
                    "net": {"value": 500.0},
                },
            ],
        },
    }
    stg_in_res = matrix_client.post("/api/v1/provider-preidr/claims/intake", json=staged_surg)
    assert stg_in_res.status_code == 201
    stg_id = stg_in_res.json()["intake"]["intake_id"]
    assert stg_in_res.json()["normalized_claim"]["currency"] is None

    # Verify staged list and detail GET endpoints
    list_resp = matrix_client.get("/api/v1/provider-preidr/claim-intakes", params={"source_claim_id": "SYS-SURG-NOCURR-002"})
    assert list_resp.status_code == 200 and list_resp.json()["total"] == 1
    det_resp = matrix_client.get(f"/api/v1/provider-preidr/claim-intakes/{stg_id}").json()
    assert det_resp["billed_amount"] is None
    assert det_resp["currency"] is None

    # Run A02 -> DERIVED_FROM_LINES 6500.00, currency NULL, HIGH_DOLLAR_SURGICAL (missing POS 90%), PUF 29827 (25 rows)
    stg_a02 = matrix_client.post(f"/api/v1/provider-preidr/claim-intakes/{stg_id}/analysis").json()
    assert stg_a02["financial"]["currency"] is None
    assert stg_a02["financial"]["billed_amount_effective"] == "6500.00"
    assert stg_a02["financial"]["billed_amount_source"] == "DERIVED_FROM_LINES"
    assert stg_a02["consistency"]["currencies_found"] == []
    assert stg_a02["segmentation"]["assigned_segment"] == "HIGH_DOLLAR_SURGICAL"
    assert stg_a02["segmentation"]["pos_status"] == "MISSING"
    assert stg_a02["segmentation"]["confidence"] == 0.90
    assert stg_a02["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert stg_a02["anomaly"]["anomaly_score"] is None
    assert stg_a02["anomaly"]["external_benchmark_available"] is True
    assert stg_a02["anomaly"]["external_benchmark_sample_count"] == 25
    assert stg_a02["anomaly"]["puf_benchmark_comparison"]["service_code"] == "29827"
    assert stg_a02["anomaly"]["puf_benchmark_comparison"]["dataset_version"] == "CMS Federal IDR QPA_OFFERS"
    assert stg_a02["anomaly"]["puf_benchmark_comparison"]["service_years"] == ["2024"]

    # D. Emergency E&M (99285, POS 23), PUF fallback evaluated underpayment vs 252.00 median
    with Session(bind=matrix_pg_engine) as db:
        er_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'SYS-ER-99285', 'PROFESSIONAL', 'ADJUDICATED', 1800.00, 600.00, 50.00, 'USD', 'EHR')"
            ),
            {"dcid": er_cid, "did": dispute_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '99285', '23', 1800.00, 600.00, 50.00, 'USD')"
            ),
            {"dcid": er_cid, "did": dispute_id},
        )
        # Canonical claim matching internal CPT 70450 cohort (16 rows at $500 paid -> score 0.0)
        cohort_norm_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'SYS-70450-NORM', 'PROFESSIONAL', 'ADJUDICATED', 1200.00, 700.00, 500.00, 'USD', 'EHR')"
            ),
            {"dcid": cohort_norm_cid, "did": dispute_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '70450', '22', 1200.00, 700.00, 500.00, 'USD')"
            ),
            {"dcid": cohort_norm_cid, "did": dispute_id},
        )
        # Claim with NO internal cohort and NO PUF (J9999) + paid supplied -> NOT_EVALUATED + NULL score
        nbench_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'SYS-UNSEEN-J9999', 'PROFESSIONAL', 'ADJUDICATED', 400.00, 200.00, 100.00, 'USD', 'EHR')"
            ),
            {"dcid": nbench_cid, "did": dispute_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, 'J9999', '99', 400.00, 200.00, 100.00, 'USD')"
            ),
            {"dcid": nbench_cid, "did": dispute_id},
        )
        # Second dispute with Beta Regional (0 payer claims) for CPT 70450 -> ROBUST_MAD_SERVICE_CODE fallback
        dispute_b_id = uuid4()
        svc_fallback_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_case "
                "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
                "VALUES (:did, :oid, :poid, 'SYS-DISP-BETA', 'IDR', 'PROVIDER', 'Beta Regional Dispute', 'PROVIDER')"
            ),
            {"did": dispute_b_id, "oid": prov_id, "poid": payer_b_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'SYS-70450-SVC', 'PROFESSIONAL', 'ADJUDICATED', 1200.00, 700.00, 500.00, 'USD', 'EHR')"
            ),
            {"dcid": svc_fallback_cid, "did": dispute_b_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '70450', '22', 1200.00, 700.00, 500.00, 'USD')"
            ),
            {"dcid": svc_fallback_cid, "did": dispute_b_id},
        )
        db.commit()

    er_res = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{er_cid}/analysis").json()
    assert er_res["segmentation"]["assigned_segment"] == "EMERGENCY_E_AND_M"
    assert er_res["segmentation"]["confidence"] == 0.95
    assert er_res["anomaly"]["evaluation_status"] == "EVALUATED"
    assert er_res["anomaly"]["anomaly_decision"] == "ANOMALY_DETECTED"
    assert er_res["anomaly"]["detection_method"] == "CMS_PUF_BENCHMARK"
    assert er_res["anomaly"]["puf_benchmark_comparison"]["service_code"] == "99285"
    assert er_res["anomaly"]["anomaly_score"] > 0.5

    norm_res = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{cohort_norm_cid}/analysis").json()
    assert norm_res["anomaly"]["detection_method"] == "ROBUST_MAD_PAYER"
    assert norm_res["anomaly"]["internal_cohort_available"] is True
    assert norm_res["anomaly"]["internal_cohort_size"] >= 16
    assert norm_res["anomaly"]["evaluation_status"] == "EVALUATED"
    assert norm_res["anomaly"]["anomaly_decision"] == "NO_ANOMALY_DETECTED"
    assert norm_res["anomaly"]["anomaly_score"] == 0.0

    svc_res = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{svc_fallback_cid}/analysis").json()
    assert svc_res["anomaly"]["detection_method"] == "ROBUST_MAD_SERVICE_CODE"
    assert svc_res["anomaly"]["internal_cohort_available"] is True
    assert svc_res["anomaly"]["internal_cohort_size"] >= 16
    assert svc_res["anomaly"]["evaluation_status"] == "EVALUATED"
    assert svc_res["anomaly"]["anomaly_decision"] == "NO_ANOMALY_DETECTED"

    nobench_res = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{nbench_cid}/analysis").json()
    assert nobench_res["segmentation"]["assigned_segment"] == "OTHER"
    assert nobench_res["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert nobench_res["anomaly"]["anomaly_decision"] == "NOT_EVALUATED"
    assert nobench_res["anomaly"]["anomaly_score"] is None
    assert nobench_res["anomaly"]["external_benchmark_available"] is False
    assert nobench_res["anomaly"]["internal_cohort_available"] is False

    # Re-analyzing identical evidence and results is idempotent.
    stg_a02_v2 = matrix_client.post(f"/api/v1/provider-preidr/claim-intakes/{stg_id}/analysis").json()
    assert stg_a02_v2["analysis_version"] == 1
    assert stg_a02_v2["analysis_id"] == stg_a02["analysis_id"]
    latest = matrix_client.get(f"/api/v1/provider-preidr/claim-intakes/{stg_id}/analysis/latest").json()
    assert latest["analysis_id"] == stg_a02_v2["analysis_id"]
    hist = matrix_client.get(f"/api/v1/provider-preidr/claim-intakes/{stg_id}/analysis/history").json()
    assert hist["total"] == 1
    v1_read = matrix_client.get(f"/api/v1/provider-preidr/analysis/{stg_a02['analysis_id']}").json()
    assert v1_read["analysis_version"] == 1
    assert v1_read["anomaly"]["anomaly_score"] is None



def test_system_wide_phase4_multiline_puf_small_sample_and_reference_states(
    matrix_pg_engine: Engine,
    matrix_client: TestClient,
) -> None:
    """
    Verify Phase 1-5 cross-claim contracts end-to-end:
    - Reference validation distinguishes MISSING_REQUIRED_REFERENCES vs REFERENCE_NOT_FOUND
    - Homogeneous multi-line claim with claim-only paid normalizes per unit cleanly
    - Heterogeneous multi-line claim with claim-only paid refuses line-0 attribution (NOT_EVALUATED)
    - Small-N (N=3) POS PUF slice preserves low-sample reliability warning & broader code context
    - AIR_AMBULANCE ratio dataset selection disables dollar scoring safely
    """
    with Session(bind=matrix_pg_engine) as db:
        prov_id = db.execute(
            text("SELECT organization_id FROM public.organization WHERE organization_type = 'PROVIDER' LIMIT 1")
        ).scalar_one()
        payer_id = db.execute(
            text("SELECT organization_id FROM public.organization WHERE organization_type = 'PAYER' LIMIT 1")
        ).scalar_one()
        disp_id = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_case "
                "(dispute_id, organization_id, opposing_organization_id, dispute_reference, dispute_type, workflow_side, title, organization_type) "
                "VALUES (:did, :oid, :poid, 'PHASE4-DISP-01', 'IDR', 'PROVIDER', 'Phase 4 Test Dispute', 'PROVIDER')"
            ),
            {"did": disp_id, "oid": prov_id, "poid": payer_id},
        )

        # Seed N=3 PUF records for CPT 99214 POS 11 + 17 records for CPT 99214 POS 22 (total 20)
        for idx in range(3):
            db.execute(
                text(
                    "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                    "VALUES ('QPA_OFFERS', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
                ),
                {
                    "dims": json.dumps({"Service Code": "99214", "Place of Service Code": "11", "Year of Service": "2025"}),
                    "mets": json.dumps({"QPA": "90.00", "Initial Payment Amount": str(70 + idx * 5), "Prevailing Offer": "250.00"}),
                },
            )
        for idx in range(17):
            db.execute(
                text(
                    "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                    "VALUES ('QPA_OFFERS', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
                ),
                {
                    "dims": json.dumps({"Service Code": "99214", "Place of Service Code": "22", "Year of Service": "2025"}),
                    "mets": json.dumps({"QPA": "110.00", "Initial Payment Amount": str(95 + idx), "Prevailing Offer": "320.00"}),
                },
            )
        # Seed AIR_AMBULANCE ratio-only record for A0426 (0 rows in QPA_OFFERS)
        db.execute(
            text(
                "INSERT INTO public.puf_benchmark_record (dataset_type, dimensions, metrics) "
                "VALUES ('AIR_AMBULANCE', CAST(:dims AS jsonb), CAST(:mets AS jsonb))"
            ),
            {
                "dims": json.dumps({"Service Code": "A0426", "Place of Service Code": "42", "Payment Determination Outcome": "In Favor of Provider"}),
                "mets": json.dumps({"QPA as Percent of Median QPA": "0.55", "Prevailing Party Offer as % of QPA": "3.10"}),
            },
        )

        # 1. Homogeneous 2-line 99214 claim with claim-only paid ($150 / 2 = $75 vs N=3 median $75)
        hom_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'P4-HOM-99214', 'PROFESSIONAL', 'ADJUDICATED', 500.00, 200.00, 150.00, 'USD', 'PORTAL')"
            ),
            {"dcid": hom_cid, "did": disp_id},
        )
        for ln in (1, 2):
            db.execute(
                text(
                    "INSERT INTO public.dispute_line_item "
                    "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                    "VALUES (:dcid, :did, :ln, '99214', '11', 250.00, 100.00, NULL, 'USD')"
                ),
                {"dcid": hom_cid, "did": disp_id, "ln": ln},
            )

        # 2. Heterogeneous 2-line claim with claim-only paid -> UNATTRIBUTABLE_CLAIM_LEVEL
        het_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'P4-HET-MIXED', 'PROFESSIONAL', 'ADJUDICATED', 700.00, 300.00, 150.00, 'USD', 'EDI')"
            ),
            {"dcid": het_cid, "did": disp_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, '99214', '11', 250.00, 100.00, NULL, 'USD'), "
                "(:dcid, :did, 2, '99285', '23', 450.00, 200.00, NULL, 'USD')"
            ),
            {"dcid": het_cid, "did": disp_id},
        )

        # 3. Air Ambulance code A0426 (dataset fallback to AIR_AMBULANCE ratio-only)
        aa_cid = uuid4()
        db.execute(
            text(
                "INSERT INTO public.dispute_claim "
                "(dispute_claim_id, dispute_id, claim_number, claim_type, claim_status, billed_amount, allowed_amount, paid_amount, currency, source_system) "
                "VALUES (:dcid, :did, 'P4-AA-A0426', 'PROFESSIONAL', 'ADJUDICATED', 25000.00, 12000.00, 8000.00, 'USD', 'PORTAL')"
            ),
            {"dcid": aa_cid, "did": disp_id},
        )
        db.execute(
            text(
                "INSERT INTO public.dispute_line_item "
                "(dispute_claim_id, dispute_id, line_number, service_code, place_of_service, billed_amount, allowed_amount, paid_amount, currency) "
                "VALUES (:dcid, :did, 1, 'A0426', '42', 25000.00, 12000.00, 8000.00, 'USD')"
            ),
            {"dcid": aa_cid, "did": disp_id},
        )
        db.commit()

    # Check A01 missing vs not-found reference classification via API
    missing_intake = matrix_client.post(
        "/api/v1/provider-preidr/claims/intake",
        json={
            "source_system": "Provider Portal",
            "claim": {
                "resourceType": "Claim",
                "id": "P4-MISSING-REFS-01",
                "status": "active",
                "item": [{"sequence": 1, "productOrService": {"coding": [{"code": "99214"}]}, "net": {"value": 200, "currency": "USD"}}],
            },
        },
    ).json()
    assert missing_intake["intake"]["intake_status"] == "REFERENCE_FAILED"
    assert missing_intake["intake"]["reference_status"] == "MISSING_REQUIRED_REFERENCES"

    nf_intake = matrix_client.post(
        "/api/v1/provider-preidr/claims/intake",
        json={
            "source_system": "EHR",
            "claim": {
                "resourceType": "Claim",
                "id": "P4-NOTFOUND-REF-01",
                "status": "active",
                "patient": {"reference": "Patient/NO-SUCH-PAT"},
                "provider": {"reference": "Organization/ORG-SYS-PROV"},
                "insurer": {"reference": "Organization/ORG-SYS-PAYA"},
                "item": [{"sequence": 1, "productOrService": {"coding": [{"code": "99214"}]}, "net": {"value": 200, "currency": "USD"}}],
            },
        },
    ).json()
    assert nf_intake["intake"]["intake_status"] == "REFERENCE_FAILED"
    assert nf_intake["intake"]["reference_status"] == "REFERENCE_NOT_FOUND"

    # Homogeneous claim + neutral PUF coverage POS 11 PUF check
    hom_a02 = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{hom_cid}/analysis").json()
    assert hom_a02["anomaly"]["evaluation_scope"] == "CLAIM_LEVEL_HOMOGENEOUS"
    assert hom_a02["anomaly"]["line_attribution_status"] == "CLAIM_LEVEL_ONLY_HOMOGENEOUS"
    assert hom_a02["anomaly"]["external_benchmark_sample_count"] == 3
    assert hom_a02["anomaly"]["internal_comparison_used"] is False
    assert hom_a02["anomaly"]["actual_benchmark_source"] == "EXTERNAL_CMS_PUF"
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["reliability_status"] == "UNCLASSIFIED"
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["reliability_criteria_documented"] is False
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["min_recommended_sample_size"] is None
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["matching_record_count"] == 3
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["requested_place_of_service"] == "11"
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["actual_pos_scope"] == "EXACT_POS"
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["place_of_service"] == "11"
    assert hom_a02["anomaly"]["puf_benchmark_comparison"]["broader_scope_reference"]["total_puf_records"] == 20
    assert all(lr["evaluation_status"] == "NOT_EVALUATED" for lr in hom_a02["anomaly"]["line_results"])

    # Heterogeneous claim with claim-only paid refuses line-0 attribution
    het_a02 = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{het_cid}/analysis").json()
    assert het_a02["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert het_a02["anomaly"]["anomaly_score"] is None
    assert het_a02["anomaly"]["actual_benchmark_source"] == "NONE"
    assert het_a02["anomaly"]["evaluation_scope"] == "UNATTRIBUTABLE_CLAIM_LEVEL"
    assert het_a02["anomaly"]["line_attribution_status"] == "UNATTRIBUTABLE_MIXED_CLAIM_PAYMENT"

    # AIR_AMBULANCE ratio-only fallback check
    aa_a02 = matrix_client.post(f"/api/v1/provider-preidr/dispute-claims/{aa_cid}/analysis").json()
    assert aa_a02["anomaly"]["evaluation_status"] == "NOT_EVALUATED"
    assert aa_a02["anomaly"]["anomaly_score"] is None
    assert aa_a02["anomaly"]["puf_benchmark_comparison"]["dataset_type"] == "AIR_AMBULANCE"
    assert aa_a02["anomaly"]["puf_benchmark_comparison"]["supports_dollar_payment_scoring"] is False
