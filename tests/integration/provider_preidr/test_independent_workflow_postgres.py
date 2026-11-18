"""Synthetic real PostgreSQL flow. All writes belong to the A01 rollback scope."""
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.integration.provider_preidr.test_a01_postgres_acceptance import (
    a01_scope, workflow, import_and_register, pytestmark,
)
from tests.support.independent_workflow import add_synthetic_adjudication
from backend.app.modules.provider_preidr.models import CanonicalClaim
from backend.app.modules.provider_preidr.models.underpayment import ContractualBenchmarkRecord


def prepare(w, *, benchmark=True):
    _, claim, _ = import_and_register(w)
    with w.scope.session() as db:
        row = db.get(CanonicalClaim, UUID(claim["canonical_claim_id"]))
        record_id = add_synthetic_adjudication(db, row)
        if benchmark:
            db.add(ContractualBenchmarkRecord(benchmark_id=uuid4(), benchmark_version=1,
                source_type="PAYER_CONTRACT", verification_status="VERIFIED", source_document_id=uuid4(),
                source_document_hash="b"*64, payer_identifier=row.normalized_claim["payer_organization_id"],
                provider_identifier=None, service_code=row.normalized_claim["lines"][0]["service_code"],
                modifiers=[], effective_from=date(2026,1,1), currency="USD",
                expected_allowed_amount=Decimal("200.00"), expected_amount_basis="PER_SERVICE_LINE"))
        db.commit()
    associated = w.client.post(w.base+f"/canonical-claims/{claim['canonical_claim_id']}/remittance-associations",
        json={"adjudication_record_id": str(record_id)})
    assert associated.status_code == 200, associated.text
    analyzed = w.client.post(w.base+f"/canonical-claims/{claim['canonical_claim_id']}/analysis")
    assert analyzed.status_code == 200, analyzed.text
    return claim, analyzed.json(), record_id


def test_independent_exact_remittance_to_a03_without_dispute(workflow):
    w = workflow
    with w.scope.session() as db:
        disputes_before = db.execute(text("SELECT count(*) FROM public.dispute_claim")).scalar_one()
    claim, analysis, record_id = prepare(w)
    assert analysis["financial"]["allowed_amount_effective"] == "150.00"
    assert analysis["financial"]["paid_amount_effective"] == "100.00"
    path = f"/api/v1/provider-preidr/canonical-analysis/{analysis['analysis_id']}/underpayment"
    response = w.client.post(path, json={})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysis_kind"] == "CANONICAL_CLAIM"
    assert (result["analysis_id"], result["analysis_version"], result["source_snapshot_hash"]) == (
        analysis["analysis_id"], analysis["analysis_version"], analysis["source_snapshot_hash"])
    assert result["total_potential_underpayment"] == "50.00"
    assert result["findings"][0]["actual_allowed_amount"] == "150.00"
    assert result["assessment_details"]["service_line_source_references"]
    assert result["assessment_details"]["contractual_benchmark_sources"][0]["source_document_hash"] == "b"*64
    assert result["federal_idr_eligibility_assessed"] is False
    replay = w.client.post(path, json={})
    assert replay.status_code == 200, replay.text
    assert replay.json()["assessment_id"] == result["assessment_id"]
    assert w.client.get(path+"/latest").json()["assessment_id"] == result["assessment_id"]
    assert len(w.client.get(path+"/history").json()["items"]) == 1
    with w.scope.session() as db:
        binding = db.execute(text("SELECT analysis_kind,canonical_analysis_id,legacy_analysis_id FROM public.underpayment_assessment WHERE assessment_id=:id"), {"id": result["assessment_id"]}).one()
        assert binding[0] == "CANONICAL_CLAIM" and str(binding[1]) == analysis["analysis_id"] and binding[2] is None
        assert db.execute(text("SELECT count(*) FROM public.dispute_claim")).scalar_one() == disputes_before
        assert db.execute(text("SELECT count(*) FROM public.app_auth_audit_event WHERE resource_id=:id AND event_type='REMITTANCE_ASSOCIATED'"), {"id": claim["canonical_claim_id"]}).scalar_one() == 1


def test_missing_verified_contract_does_not_fabricate_underpayment(workflow):
    w = workflow; _, analysis, _ = prepare(w, benchmark=False)
    response = w.client.post(f"/api/v1/provider-preidr/canonical-analysis/{analysis['analysis_id']}/underpayment", json={})
    assert response.status_code == 200, response.text
    assert response.json()["assessment_status"] == "INSUFFICIENT_DATA"
    assert response.json()["findings"][0]["potential_underpayment_amount"] is None


def test_independent_calls_reject_caller_financials_and_other_tenants(workflow):
    w = workflow; claim, analysis, record_id = prepare(w)
    path = f"/api/v1/provider-preidr/canonical-analysis/{analysis['analysis_id']}/underpayment"
    assert w.client.post(path, json={"paid_amount": "0.00"}).status_code == 422
    assert w.client.post(f"/api/v1/provider-preidr/organizations/{uuid4()}/canonical-claims/{claim['canonical_claim_id']}/remittance-associations",
        json={"adjudication_record_id": str(record_id)}).status_code == 404
    # An independent analysis is never guessed by the legacy endpoint.
    assert w.client.post(f"/api/v1/provider-preidr/analysis/{analysis['analysis_id']}/underpayment").status_code == 404


def test_postgres_rejects_rebinding_independent_a03_provenance(workflow):
    w = workflow; _, analysis, _ = prepare(w)
    response = w.client.post(f"/api/v1/provider-preidr/canonical-analysis/{analysis['analysis_id']}/underpayment", json={})
    assert response.status_code == 200, response.text
    with w.scope.session() as db:
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(text("UPDATE public.underpayment_assessment SET source_snapshot_hash=:hash WHERE assessment_id=:id"),
                    {"hash": "0"*64, "id": response.json()["assessment_id"]})


def test_a02_creates_its_first_snapshot_after_remittance_arrives(workflow):
    w = workflow
    _, claim, _ = import_and_register(w)
    analysis_path = w.base+f"/canonical-claims/{claim['canonical_claim_id']}/analysis"
    assert w.client.post(analysis_path).status_code == 409
    assert w.client.get(analysis_path+"/history").json()["items"] == []
    with w.scope.session() as db:
        row = db.get(CanonicalClaim, UUID(claim["canonical_claim_id"]))
        record_id = add_synthetic_adjudication(db, row)
        db.commit()
    associated = w.client.post(w.base+f"/canonical-claims/{claim['canonical_claim_id']}/remittance-associations",
        json={"adjudication_record_id": str(record_id)})
    assert associated.status_code == 200
    response = w.client.post(analysis_path)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["analysis_version"] == 1
    assert first["financial"]["paid_amount_effective"] == "100.00"
    history = w.client.get(analysis_path+"/history").json()["items"]
    assert history == [first]


def test_old_incomplete_independent_snapshot_fails_with_contained_audit(workflow):
    from backend.app.modules.provider_preidr.models import CanonicalClaimAnalysis
    w = workflow; _, claim, _ = import_and_register(w)
    analysis_id = uuid4()
    with w.scope.session() as db:
        db.add(CanonicalClaimAnalysis(analysis_id=analysis_id,
            canonical_claim_id=UUID(claim["canonical_claim_id"]), analysis_version=1,
            source_snapshot_hash="a"*64, result={"source_snapshot_hash": "a"*64}))
        db.commit()
    response = w.client.post(f"/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment", json={})
    assert response.status_code == 400
    with w.scope.session() as db:
        audit = db.execute(text("SELECT outcome,details FROM public.app_auth_audit_event WHERE resource_id=:id AND event_type='A03_UNDERPAYMENT_ASSESSMENT_EXECUTED'"), {"id": analysis_id}).one()
        assert audit[0] == "FAILURE" and audit[1]["failure_code"] == "SNAPSHOT_INVALID"
        assert db.execute(text("SELECT count(*) FROM public.underpayment_assessment WHERE analysis_id=:id"), {"id": analysis_id}).scalar_one() == 0


def test_explicit_dispute_link_is_audited_idempotent_and_preserves_canonical(workflow):
    w = workflow; _, claim, _ = import_and_register(w)
    dispute, other = uuid4(), uuid4()
    with w.scope.session() as db:
        for identity in (dispute, other):
            db.execute(text("INSERT INTO public.dispute_case(dispute_id,organization_id,opposing_organization_id,dispute_reference,dispute_type,workflow_side,title,organization_type) VALUES (:id,:provider,:payer,:ref,'IDR','PROVIDER','SYNTHETIC EXPLICIT LINK','PROVIDER')"),
                {"id": identity, "provider": w.provider, "payer": claim["claim"]["payer_organization_id"], "ref": "SYNTH-"+identity.hex})
        db.commit()
    path = w.base+f"/canonical-claims/{claim['canonical_claim_id']}/dispute-link"
    response = w.client.post(path, json={"dispute_id": str(dispute), "reason": "Synthetic explicit human dispute review"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["idempotent"] is False
    replay = w.client.post(path, json={"dispute_id": str(dispute), "reason": "Synthetic repeat"})
    assert replay.status_code == 200 and replay.json()["idempotent"] is True
    assert replay.json()["dispute_claim_id"] == result["dispute_claim_id"]
    assert w.client.post(path, json={"dispute_id": str(other), "reason": "Synthetic invalid relink"}).status_code == 409
    with w.scope.session() as db:
        canonical = db.get(CanonicalClaim, UUID(claim["canonical_claim_id"]))
        assert canonical.normalized_claim == claim["claim"]
        assert db.execute(text("SELECT count(*) FROM public.dispute_claim WHERE dispute_id=:id"), {"id": dispute}).scalar_one() == 1
        assert db.execute(text("SELECT count(*) FROM public.app_auth_audit_event WHERE resource_id=:id AND event_type='CANONICAL_CLAIM_DISPUTE_LINKED'"), {"id": claim["canonical_claim_id"]}).scalar_one() == 1
