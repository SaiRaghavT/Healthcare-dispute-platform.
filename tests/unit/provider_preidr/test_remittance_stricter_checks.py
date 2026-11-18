"""Database-free regression tests for stricter remittance checks in independent remittance association.

Tests verify:
- Exact selected billing identifier; do not substitute the FHIR resource ID.
- Matching provider and payer identities at adjudication and transaction levels.
- Transaction/adjudication batch consistency.
- Validated, active correction lineage.
- Missing, unresolved, conflicting or cross-tenant evidence fails closed.
- Association and its audit succeed or roll back together.
"""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import pytest

from backend.app.modules.provider_preidr.models import CanonicalClaim
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceBatchRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.services.remittance.independent_remittance import (
    associate_adjudication,
)


@pytest.fixture
def remittance_context(monkeypatch):
    provider_id = uuid4()
    payer_id = uuid4()
    canonical_claim_id = uuid4()
    adjudication_record_id = uuid4()
    batch_id = uuid4()
    transaction_id = uuid4()
    user_id = uuid4()
    billing_claim_id = "BILL-CLAIM-7890"
    fhir_resource_id = "fhir-resource-claim-1234"

    claim = CanonicalClaim(
        canonical_claim_id=canonical_claim_id,
        provider_organization_id=provider_id,
        normalized_claim={
            "payer_organization_id": str(payer_id),
            "selected_business_identifier": {
                "system": "http://hospital.example.org/billing",
                "value": billing_claim_id,
                "use": "official",
            },
            "id": fhir_resource_id,
            "claim_number": billing_claim_id,
            "patient_id": str(uuid4()),
        },
    )

    batch = RemittanceBatchRecord(
        batch_id=batch_id,
        artifact_id=uuid4(),
        source_file_sha256="a" * 64,
        contract_payload={"version": "1.0", "status": "VALIDATED"},
    )

    transaction = RemittanceTransactionRecord(
        transaction_id=transaction_id,
        batch_id=batch_id,
        evidence_payload={
            "payee": {"resolved_organization_id": str(provider_id)},
            "payer": {"resolved_organization_id": str(payer_id)},
        },
    )

    record = RemittanceAdjudicationRecord(
        record_id=adjudication_record_id,
        batch_id=batch_id,
        transaction_id=transaction_id,
        adjudication_id="adj-001",
        evidence_payload={
            "provider_claim_identifier": billing_claim_id,
            "provider_identifier": {"resolved_organization_id": str(provider_id)},
            "payer_identifier": {"resolved_organization_id": str(payer_id)},
            "lineage": {"chain_state": "ACTIVE", "event_type": "ORIGINAL"},
        },
    )

    # Mock helper functions
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.lock_correction_lineage",
        lambda db, shared=True: None,
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.batch_eligibility",
        lambda payload: (True, "Eligible"),
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance._persisted_source_provenance_is_valid",
        lambda payload, persisted_sha256, persisted_artifact_id: True,
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.resolve_cross_batch_chain",
        lambda events, adj_id: {"status": "VALIDATED", "active_leaves": [adj_id]},
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.active_lineage_is_valid",
        lambda chain, adj_id, lineage: True,
    )

    db = MagicMock()
    # db.scalar handles queries
    db.scalar.side_effect = lambda query: (
        claim if "canonical_claim" in str(query) else record
    )
    db.get.side_effect = lambda model, ident: (
        batch if model is RemittanceBatchRecord else (
            transaction if model is RemittanceTransactionRecord else None
        )
    )
    db.scalars.return_value.all.return_value = [record]

    mock_decision = SimpleNamespace(
        decision_id=uuid4(),
        status="MATCHED",
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.append_match_decision",
        lambda db, **kwargs: mock_decision,
    )
    recorded_audits = []
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.record_business_audit_event",
        lambda db, **kwargs: recorded_audits.append(kwargs),
    )

    return SimpleNamespace(
        provider_id=provider_id,
        payer_id=payer_id,
        canonical_claim_id=canonical_claim_id,
        adjudication_record_id=adjudication_record_id,
        batch_id=batch_id,
        transaction_id=transaction_id,
        user_id=user_id,
        billing_claim_id=billing_claim_id,
        fhir_resource_id=fhir_resource_id,
        claim=claim,
        batch=batch,
        transaction=transaction,
        record=record,
        db=db,
        recorded_audits=recorded_audits,
        mock_decision=mock_decision,
    )


def test_exact_selected_billing_identifier_required_and_fhir_id_rejected(remittance_context):
    ctx = remittance_context

    # 1. Successful association with exact billing identifier
    decision = associate_adjudication(
        ctx.db,
        provider_id=ctx.provider_id,
        canonical_claim_id=ctx.canonical_claim_id,
        adjudication_record_id=ctx.adjudication_record_id,
        user_id=ctx.user_id,
    )
    assert decision.status == "MATCHED"
    ctx.db.commit.assert_called_once()

    # 2. Rejection when remittance uses the FHIR resource ID instead of selected billing identifier
    ctx.db.reset_mock()
    ctx.record.evidence_payload["provider_claim_identifier"] = ctx.fhir_resource_id
    with pytest.raises(ValueError, match="Stored remittance claim identifier does not match"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # 3. Rejection when selected_business_identifier has no value
    ctx.db.reset_mock()
    ctx.claim.normalized_claim["selected_business_identifier"] = {"value": None}
    with pytest.raises(ValueError, match="Stored remittance claim identifier does not match"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()


def test_matching_provider_and_payer_identities_at_adjudication_and_transaction_levels(remittance_context):
    ctx = remittance_context
    other_provider_id = uuid4()
    other_payer_id = uuid4()

    # Provider mismatch at adjudication level
    ctx.record.evidence_payload["provider_identifier"] = {"resolved_organization_id": str(other_provider_id)}
    with pytest.raises(ValueError, match="Verified remittance parties do not match the claim owner and payer"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # Provider mismatch at transaction level
    ctx.db.reset_mock()
    ctx.record.evidence_payload["provider_identifier"] = {"resolved_organization_id": str(ctx.provider_id)}
    ctx.transaction.evidence_payload["payee"] = {"resolved_organization_id": str(other_provider_id)}
    with pytest.raises(ValueError, match="Verified remittance parties do not match the claim owner and payer"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # Payer mismatch at adjudication level
    ctx.db.reset_mock()
    ctx.transaction.evidence_payload["payee"] = {"resolved_organization_id": str(ctx.provider_id)}
    ctx.record.evidence_payload["payer_identifier"] = {"resolved_organization_id": str(other_payer_id)}
    with pytest.raises(ValueError, match="Verified remittance parties do not match the claim owner and payer"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # Payer mismatch at transaction level
    ctx.db.reset_mock()
    ctx.record.evidence_payload["payer_identifier"] = {"resolved_organization_id": str(ctx.payer_id)}
    ctx.transaction.evidence_payload["payer"] = {"resolved_organization_id": str(other_payer_id)}
    with pytest.raises(ValueError, match="Verified remittance parties do not match the claim owner and payer"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()


def test_transaction_adjudication_batch_consistency(remittance_context):
    ctx = remittance_context
    different_batch_id = uuid4()
    ctx.transaction.batch_id = different_batch_id

    with pytest.raises(ValueError, match="Remittance transaction and adjudication batch mismatch"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()


def test_validated_active_correction_lineage_required(remittance_context, monkeypatch):
    ctx = remittance_context

    # Simulate invalid correction lineage (e.g. reversed predecessor or broken chain)
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.active_lineage_is_valid",
        lambda chain, adj_id, lineage: False,
    )

    with pytest.raises(ValueError, match="Only validated active adjudication lineage can be associated"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()


def test_missing_unresolved_conflicting_or_cross_tenant_evidence_fails_closed(remittance_context, monkeypatch):
    ctx = remittance_context

    # 1. Claim not found or cross-tenant query
    ctx.db.scalar.side_effect = lambda query: None if "canonical_claim" in str(query) else ctx.record
    with pytest.raises(LookupError, match="Claim or adjudication not found"):
        associate_adjudication(
            ctx.db,
            provider_id=uuid4(),  # cross-tenant
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # 2. Adjudication record not found
    ctx.db.reset_mock()
    ctx.db.scalar.side_effect = lambda query: ctx.claim if "canonical_claim" in str(query) else None
    with pytest.raises(LookupError, match="Claim or adjudication not found"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # Restore scalar lookup
    ctx.db.scalar.side_effect = lambda query: ctx.claim if "canonical_claim" in str(query) else ctx.record

    # 3. Missing batch record
    ctx.db.reset_mock()
    ctx.db.get.side_effect = lambda model, ident: None if model is RemittanceBatchRecord else ctx.transaction
    with pytest.raises(ValueError, match="Only accepted, validated remittance evidence can be associated"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # 4. Ineligible batch
    ctx.db.reset_mock()
    ctx.db.get.side_effect = lambda model, ident: (
        ctx.batch if model is RemittanceBatchRecord else ctx.transaction
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.batch_eligibility",
        lambda payload: (False, "Batch rejected due to schema error"),
    )
    with pytest.raises(ValueError, match="Only accepted, validated remittance evidence can be associated"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()

    # 5. Invalid source provenance
    ctx.db.reset_mock()
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.batch_eligibility",
        lambda payload: (True, "Eligible"),
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance._persisted_source_provenance_is_valid",
        lambda payload, persisted_sha256, persisted_artifact_id: False,
    )
    with pytest.raises(ValueError, match="Stored remittance provenance is invalid"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()


def test_association_and_audit_succeed_or_roll_back_together(remittance_context, monkeypatch):
    ctx = remittance_context

    # 1. Success case: both append_match_decision and audit event write and commit together
    decision = associate_adjudication(
        ctx.db,
        provider_id=ctx.provider_id,
        canonical_claim_id=ctx.canonical_claim_id,
        adjudication_record_id=ctx.adjudication_record_id,
        user_id=ctx.user_id,
    )
    assert decision.status == "MATCHED"
    ctx.db.commit.assert_called_once()
    assert len(ctx.recorded_audits) == 1
    assert ctx.recorded_audits[0]["event_type"] == "REMITTANCE_ASSOCIATED"
    assert ctx.recorded_audits[0]["resource_id"] == ctx.canonical_claim_id

    # 2. Failure case: audit event raises an exception; transaction rolls back completely
    ctx.db.reset_mock()
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.remittance.independent_remittance.record_business_audit_event",
        MagicMock(side_effect=RuntimeError("Audit write failed")),
    )
    with pytest.raises(RuntimeError, match="Audit write failed"):
        associate_adjudication(
            ctx.db,
            provider_id=ctx.provider_id,
            canonical_claim_id=ctx.canonical_claim_id,
            adjudication_record_id=ctx.adjudication_record_id,
            user_id=ctx.user_id,
        )
    ctx.db.rollback.assert_called_once()
    ctx.db.commit.assert_not_called()
