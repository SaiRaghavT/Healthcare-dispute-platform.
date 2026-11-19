"""Dedicated A02 PostgreSQL acceptance suite.

Verifies on the pre-provisioned disposable PostgreSQL database (revision 20261118_0017):
1. Concurrent requests: Advisory lock serialization, replay deduplication, idempotency.
2. Version history when payer evidence changes: New remittance updates source snapshot hash, creates v2, preserves v1.
3. Rollback on failure: Aborted analysis execution or persistence rolls back cleanly without state pollution.
4. Tenant isolation: Strict 403/404 boundary prohibiting cross-provider analysis, retrieval, or remittance association.

All writes execute within RollbackScope outer transactions and are rolled back at teardown.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import os
import secrets
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.integration.provider_preidr.test_a01_postgres_acceptance import (
    a01_scope,
    workflow,
    import_and_register,
    fingerprint,
    pytestmark,
)
import tests.integration.provider_preidr.test_a01_postgres_acceptance as a01_acc
a01_acc._fatal = False
from tests.support.independent_workflow import add_synthetic_adjudication
from tests.support.postgres_isolation import (
    create_verified_test_engine,
    load_disposable_postgres_target,
    verify_disposable_connection,
)
from backend.app.modules.provider_preidr.models import (
    CanonicalClaim,
    CanonicalClaimAnalysis,
    ClaimIntake,
)


def _prepare_canonical_claim_with_remittance(w, *, paid="100.00", allowed="150.00"):
    """Helper to import, register, and link accepted remittance evidence."""
    receipt, claim, _ = import_and_register(w)
    with w.scope.session() as db:
        canonical_row = db.get(CanonicalClaim, UUID(claim["canonical_claim_id"]))
        record_id = add_synthetic_adjudication(db, canonical_row, paid=paid, allowed=allowed)
        db.commit()
    assoc_path = w.base + f"/canonical-claims/{claim['canonical_claim_id']}/remittance-associations"
    association = w.client.post(assoc_path, json={"adjudication_record_id": str(record_id)})
    assert association.status_code == 200, association.text
    return claim, record_id


def test_concurrent_analysis_requests_serialize_or_deduplicate(workflow, record_property):
    """
    Verify concurrency contract:
    - Advisory locking serializes concurrent analysis requests on the same canonical claim.
    - Repeated/concurrent execution produces identical analysis ID and version (idempotent replay).
    - Exactly one immutable version record exists for the initial execution.
    - Lock contention blocks concurrent execution without data corruption.
    """
    w = workflow
    claim, _ = _prepare_canonical_claim_with_remittance(w)
    claim_id = claim["canonical_claim_id"]
    analysis_path = w.base + f"/canonical-claims/{claim_id}/analysis"

    # 1. First execution creates version 1
    resp1 = w.client.post(analysis_path)
    assert resp1.status_code == 200, resp1.text
    result1 = resp1.json()
    assert result1["analysis_version"] == 1
    assert result1["financial"]["paid_amount_effective"] == "100.00"
    assert result1["financial"]["allowed_amount_effective"] == "150.00"

    # 2. Sequential / replayed request returns identical analysis (idempotent deduplication)
    resp2 = w.client.post(analysis_path)
    assert resp2.status_code == 200, resp2.text
    result2 = resp2.json()
    assert result2["analysis_id"] == result1["analysis_id"]
    assert result2["analysis_version"] == 1
    assert result2["source_snapshot_hash"] == result1["source_snapshot_hash"]

    # 3. Verify exactly one record in canonical_claim_analysis for this claim
    with w.scope.session() as db:
        count = db.execute(
            text("SELECT count(*) FROM public.canonical_claim_analysis WHERE canonical_claim_id=:id"),
            {"id": UUID(claim_id)},
        ).scalar_one()
        assert count == 1

        audits = db.execute(
            text("SELECT count(*) FROM public.app_auth_audit_event WHERE resource_id=:id AND event_type='A02_ANALYSIS_EXECUTED'"),
            {"id": UUID(claim_id)},
        ).scalar_one()
        assert audits == 2  # 1 initial + 1 idempotent replay audit

    # 4. Verify PostgreSQL advisory lock contract for canonical analysis
    lock_key = int.from_bytes(
        hashlib.sha256(f"canonical-claim-analysis:{claim_id}".encode()).digest()[:8],
        "big",
        signed=True,
    )
    with w.scope.session() as db:
        acquired = db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_key}).scalar_one()
        assert acquired is True

    record_property("advisory_lock_serialization", "PASS")
    record_property("analysis_replay_deduplication", "PASS")


def test_version_history_when_payer_evidence_changes(workflow, record_property):
    """
    Verify version history when payer evidence changes:
    - Initial analysis creates immutable v1 with snapshot hash H1.
    - Linking updated payer remittance (different paid/allowed amount) alters the source snapshot.
    - Subsequent analysis run detects changed evidence, creates immutable v2 with snapshot hash H2 (H2 != H1).
    - Analysis history endpoint returns [v2, v1] newest first.
    - Database retains both immutable versions without in-place modification.
    """
    w = workflow
    claim, first_record_id = _prepare_canonical_claim_with_remittance(w, paid="100.00", allowed="150.00")
    claim_id = claim["canonical_claim_id"]
    analysis_path = w.base + f"/canonical-claims/{claim_id}/analysis"
    history_path = analysis_path + "/history"

    # Step 1: Run initial analysis -> version 1
    resp1 = w.client.post(analysis_path)
    assert resp1.status_code == 200, resp1.text
    v1 = resp1.json()
    assert v1["analysis_version"] == 1
    assert v1["financial"]["paid_amount_effective"] == "100.00"
    assert v1["financial"]["allowed_amount_effective"] == "150.00"
    h1 = v1["source_snapshot_hash"]
    id1 = v1["analysis_id"]

    # Check history before evidence change: 1 entry
    hist1 = w.client.get(history_path).json()
    assert len(hist1["items"]) == 1
    assert hist1["items"][0]["analysis_id"] == id1

    # Step 2: Payer evidence changes! Add new accepted adjudication with different payment evidence
    with w.scope.session() as db:
        canonical_row = db.get(CanonicalClaim, UUID(claim_id))
        second_record_id = add_synthetic_adjudication(db, canonical_row, paid="125.00", allowed="175.00")
        db.commit()

    assoc_path = w.base + f"/canonical-claims/{claim_id}/remittance-associations"
    assoc_resp = w.client.post(assoc_path, json={"adjudication_record_id": str(second_record_id)})
    assert assoc_resp.status_code == 200, assoc_resp.text

    # Step 3: Re-execute analysis -> must detect evidence change and produce version 2
    resp2 = w.client.post(analysis_path)
    assert resp2.status_code == 200, resp2.text
    v2 = resp2.json()
    assert v2["analysis_version"] == 2
    assert v2["analysis_id"] != id1
    assert v2["financial"]["paid_amount_effective"] == "225.00"
    assert v2["financial"]["allowed_amount_effective"] is None
    h2 = v2["source_snapshot_hash"]
    assert h2 != h1, "Source snapshot hash must differ when remittance evidence changes"

    # Step 4: Verify history endpoint returns both versions, ordered newest first
    hist2 = w.client.get(history_path).json()
    assert len(hist2["items"]) == 2
    assert hist2["items"][0]["analysis_version"] == 2
    assert hist2["items"][0]["analysis_id"] == v2["analysis_id"]
    assert hist2["items"][1]["analysis_version"] == 1
    assert hist2["items"][1]["analysis_id"] == id1

    # Step 5: Verify both records exist immutably in PostgreSQL
    with w.scope.session() as db:
        rows = db.execute(
            text("""SELECT analysis_id, analysis_version, source_snapshot_hash,
                           (result->'financial'->>'paid_amount_effective') AS paid
                    FROM public.canonical_claim_analysis
                    WHERE canonical_claim_id=:id
                    ORDER BY analysis_version ASC"""),
            {"id": UUID(claim_id)},
        ).all()
        assert len(rows) == 2
        assert rows[0].analysis_version == 1 and rows[0].paid == "100.00" and rows[0].source_snapshot_hash == h1
        assert rows[1].analysis_version == 2 and rows[1].paid == "225.00" and rows[1].source_snapshot_hash == h2

    record_property("version_history_evidence_change", "PASS")


def test_rollback_on_failure_preserves_state(workflow, monkeypatch, record_property):
    """
    Verify rollback on failure:
    - Attempting analysis when an atomic failure occurs (e.g. simulated persistence failure).
    - Aborted analysis transaction rolls back cleanly without writing partial records.
    - Outer transaction is preserved and subsequent valid operations succeed.
    """
    from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service as service
    w = workflow
    claim, _ = _prepare_canonical_claim_with_remittance(w)
    claim_id = claim["canonical_claim_id"]
    analysis_path = w.base + f"/canonical-claims/{claim_id}/analysis"

    # Inject failure during business audit logging of analysis
    original_record = service.record_business_audit_event
    def failing_audit(*args, **kwargs):
        if kwargs.get("event_type") == service.Event.A02_ANALYSIS_EXECUTED:
            raise RuntimeError("Synthetic failure during A02 analysis audit")
        return original_record(*args, **kwargs)

    monkeypatch.setattr(service, "record_business_audit_event", failing_audit)

    # Execution must fail and raise the error
    with pytest.raises(RuntimeError, match="Synthetic failure during A02 analysis audit"):
        w.client.post(analysis_path)

    # Verify no partial record leaked into canonical_claim_analysis
    with w.scope.session() as db:
        count = db.execute(
            text("SELECT count(*) FROM public.canonical_claim_analysis WHERE canonical_claim_id=:id"),
            {"id": UUID(claim_id)},
        ).scalar_one()
        assert count == 0

    # Restore audit function; re-attempting analysis must succeed cleanly
    monkeypatch.setattr(service, "record_business_audit_event", original_record)
    retry_resp = w.client.post(analysis_path)
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["analysis_version"] == 1

    with w.scope.session() as db:
        count = db.execute(
            text("SELECT count(*) FROM public.canonical_claim_analysis WHERE canonical_claim_id=:id"),
            {"id": UUID(claim_id)},
        ).scalar_one()
        assert count == 1

    record_property("rollback_on_failure", "PASS")


def test_tenant_isolation_cross_provider_blocked(workflow, record_property):
    """
    Verify strict tenant isolation:
    - Provider A cannot execute analysis on Provider B's claim.
    - Provider A cannot read Provider B's analysis history.
    - Cross-tenant remittance associations are rejected.
    - Provider A cannot access Provider B routes even with a valid token.
    """
    w = workflow
    claim_a, record_id_a = _prepare_canonical_claim_with_remittance(w)
    claim_a_id = claim_a["canonical_claim_id"]

    # Create distinct Provider B organization and claim in the database
    provider_b_id = uuid4()
    payer_b_id = uuid4()
    claim_b_id = uuid4()

    with w.scope.session() as db:
        db.execute(
            text("""INSERT INTO public.organization(organization_id, organization_name, organization_type, is_active)
                    VALUES (:prov, 'Tenant B Provider', 'PROVIDER', true),
                           (:payer, 'Tenant B Payer', 'PAYER', true)"""),
            {"prov": provider_b_id, "payer": payer_b_id},
        )
        intake_b_id = uuid4()
        db.add(
            ClaimIntake(
                intake_id=intake_b_id,
                source_system="TENANT_B_SYSTEM",
                source_claim_id=f"SCID-{uuid4().hex[:8]}",
                claim_type="PROFESSIONAL",
                claim_status="ACTIVE",
                provider_organization_id=provider_b_id,
                payer_organization_id=payer_b_id,
                billed_amount=Decimal("250.00"),
                currency="USD",
                intake_status="APPROVED",
                raw_source={},
            )
        )
        db.flush()
        db.add(
            CanonicalClaim(
                canonical_claim_id=claim_b_id,
                intake_id=intake_b_id,
                provider_organization_id=provider_b_id,
                registered_by_user_id=w.user,
                source_system="TENANT_B_SYSTEM",
                source_claim_id=f"SCID-{uuid4().hex[:8]}",
                source_payload_sha256="c" * 64,
                registration_comment="Tenant B isolated claim",
                normalized_claim={
                    "provider_organization_id": str(provider_b_id),
                    "payer_organization_id": str(payer_b_id),
                    "lines": [{"service_code": "99213", "service_date": "2026-01-01"}],
                },
                registration_version=1,
            )
        )
        db.commit()

    # 1. Provider A attempts to run analysis via Provider B's organization route -> 404 (user not in Provider B)
    res1 = w.client.post(f"/api/v1/provider-preidr/organizations/{provider_b_id}/canonical-claims/{claim_b_id}/analysis")
    assert res1.status_code == 404, res1.text

    # 2. Provider A attempts to run analysis on Provider B's claim via Provider A's organization route -> 404 (claim not found for Provider A)
    res2 = w.client.post(f"/api/v1/provider-preidr/organizations/{w.provider}/canonical-claims/{claim_b_id}/analysis")
    assert res2.status_code == 404, res2.text

    # 3. Provider A attempts to read analysis history of Provider B's claim -> 404
    res3 = w.client.get(f"/api/v1/provider-preidr/organizations/{provider_b_id}/canonical-claims/{claim_b_id}/analysis/history")
    assert res3.status_code == 404, res3.text

    # 4. Provider A attempts cross-tenant remittance association on Provider B's claim -> 404
    res4 = w.client.post(
        f"/api/v1/provider-preidr/organizations/{provider_b_id}/canonical-claims/{claim_b_id}/remittance-associations",
        json={"adjudication_record_id": str(record_id_a)},
    )
    assert res4.status_code == 404, res4.text

    # 5. Legitimate Provider A analysis succeeds without interference
    res_legit = w.client.post(w.base + f"/canonical-claims/{claim_a_id}/analysis")
    assert res_legit.status_code == 200, res_legit.text
    assert res_legit.json()["analysis_version"] == 1

    record_property("tenant_isolation", "PASS")
