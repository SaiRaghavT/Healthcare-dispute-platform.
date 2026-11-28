"""Explicit human association of persisted adjudication to an approved claim.

The request supplies record identities, never trusted payment amounts. Existing
ERA ingestion, source validation and correction-lineage policies remain in force.
"""
from sqlalchemy import select
from backend.app.modules.provider_preidr.models import CanonicalClaim
from backend.app.modules.provider_preidr.models.remittance import RemittanceAdjudicationRecord, RemittanceTransactionRecord, RemittanceBatchRecord
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import append_match_decision
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import _persisted_source_provenance_is_valid
from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import batch_eligibility
from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import active_lineage_is_valid
from backend.app.modules.provider_preidr.services.remittance.correction_chain import lock_correction_lineage, resolve_cross_batch_chain
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import record_business_audit_event, BusinessAuditEventType as Event, BusinessAuditResourceType as Resource, BusinessAuditOutcome as Outcome


def associate_adjudication(db, *, provider_id, canonical_claim_id, adjudication_record_id, user_id, request=None):
    try:
        lock_correction_lineage(db, shared=True)
        claim = db.scalar(select(CanonicalClaim).where(CanonicalClaim.canonical_claim_id == canonical_claim_id,
            CanonicalClaim.provider_organization_id == provider_id))
        record = db.scalar(select(RemittanceAdjudicationRecord).where(RemittanceAdjudicationRecord.record_id == adjudication_record_id).with_for_update())
        if claim is None or record is None:
            raise LookupError("Claim or adjudication not found")
        batch = db.get(RemittanceBatchRecord, record.batch_id)
        transaction = db.get(RemittanceTransactionRecord, record.transaction_id)
        if batch is None or transaction is None or not batch_eligibility(batch.contract_payload)[0]:
            raise ValueError("Only accepted, validated remittance evidence can be associated")
        if transaction.batch_id != record.batch_id:
            raise ValueError("Remittance transaction and adjudication batch mismatch")
        if not _persisted_source_provenance_is_valid(batch.contract_payload,
            persisted_sha256=batch.source_file_sha256, persisted_artifact_id=batch.artifact_id):
            raise ValueError("Stored remittance provenance is invalid")
        evidence = record.evidence_payload
        tx = transaction.evidence_payload
        for parties, expected in (
            ((evidence.get("provider_identifier"), tx.get("payee")), provider_id),
            ((evidence.get("payer_identifier"), tx.get("payer")), claim.normalized_claim.get("payer_organization_id")),
        ):
            available = [party for party in parties if party is not None]
            if not expected or not available or any(not isinstance(party, dict) or
                str(party.get("resolved_organization_id")) != str(expected) for party in available):
                raise ValueError("Verified remittance parties do not match the claim owner and payer")
        selected = claim.normalized_claim.get("selected_business_identifier") or {}
        expected_claim_identifier = selected.get("value") or claim.source_claim_id
        # CLP01 is a billing claim identifier, never a guessed FHIR resource ID.
        if not expected_claim_identifier or evidence.get("provider_claim_identifier") != expected_claim_identifier:
            raise ValueError("Stored remittance claim identifier does not match")
        events = [{"batch_id": str(item.batch_id), "adjudication_id": item.adjudication_id,
            "lineage": item.evidence_payload.get("lineage", {})}
            for item in db.scalars(select(RemittanceAdjudicationRecord)).all()]
        chain = resolve_cross_batch_chain(events, record.adjudication_id)
        if not active_lineage_is_valid(chain, record.adjudication_id, evidence.get("lineage", {})):
            raise ValueError("Only validated active adjudication lineage can be associated")
        target = {"source_type": "CANONICAL_CLAIM", "canonical_claim_id": str(canonical_claim_id)}
        decision = append_match_decision(db, adjudication_record_id=record.record_id, status="MATCHED",
            ruleset_version="independent-canonical-v1", actor_client_id=str(user_id),
            payload={"accepted_target": target, "result": {"target": target, "confidence": "EXACT", "evidence": []},
                "reviewer_provenance": {"user_id": str(user_id), "provider_organization_id": str(provider_id)}})
        record_business_audit_event(db, user_id=user_id, organization_id=provider_id,
            event_type=Event.REMITTANCE_ASSOCIATED, resource_type=Resource.CANONICAL_CLAIM,
            resource_id=canonical_claim_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"adjudication_record_id": record.record_id, "decision_id": decision.decision_id,
                      "source_type": "CANONICAL_CLAIM"}, request=request)
        db.commit()
        return decision
    except Exception:
        db.rollback()
        raise
