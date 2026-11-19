"""Transactional storage boundary for immutable Contract v1.0 batches."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReconciliationRecord,
    RemittanceReviewerResolutionRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.schemas.remittance import (
    PaymentTransaction,
    RemittanceClaimAdjudication,
    RemittanceBatch,
    TransactionPaymentReconciliation,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import file_idempotency_key
from backend.app.modules.provider_preidr.services.remittance.correction_chain import (
    lock_correction_lineage,
    resolve_cross_batch_chain,
    validate_appended_correction_events,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_processing import (
    derive_transaction_payment_reconciliation,
)


class DuplicateRemittanceError(ValueError):
    def __init__(self, batch_id):
        self.batch_id = batch_id
        super().__init__("Identical content from this sender was already ingested.")


class CorrectionLineageConflict(ValueError):
    def __init__(self, findings: list[dict[str, str]]):
        self.findings = findings
        super().__init__("Incoming adjudication conflicts with persisted correction lineage.")


class InvalidPersistedRemittanceEvidence(ValueError):
    pass


def persist_validated_batch(
    db: Session,
    *,
    batch: RemittanceBatch,
    sender_id: str,
    artifact_metadata: dict,
    reconciliations: tuple[TransactionPaymentReconciliation, ...] = (),
) -> RemittanceBatchRecord:
    """Persist the complete immutable contract; never commit caller's transaction."""
    # Serialize correction identity checks with all other writers through this
    # function. The transaction-scoped lock requires no schema change and closes
    # the check/insert race for the globally scoped adjudication identifier.
    lock_correction_lineage(db)

    digest = batch.provenance.artifact.content_sha256.lower()
    expected = file_idempotency_key(sender_id, digest)
    transaction_ids = {item.transaction_id for item in batch.transactions}
    if any(item.transaction_id not in transaction_ids for item in reconciliations):
        raise ValueError("Every reconciliation must reference a transaction in the batch.")
    for item in reconciliations:
        if (
            item.status != "INCOMPLETE"
            or item.bpr_amount is not None
            or item.aggregate_clp_paid_amount is not None
            or item.aggregate_plb_amount is not None
            or item.calculated_difference is not None
            or item.currency is not None
            or item.plb_aggregate_basis != "UNAVAILABLE"
        ):
            raise ValueError("Unverified 835 semantics permit only an INCOMPLETE/NOT_EVALUABLE reconciliation without amounts.")
    if batch.ingestion.idempotency.idempotency_key != expected:
        raise ValueError("Contract idempotency key does not match sender and artifact hash.")
    prior = db.scalar(select(RemittanceBatchRecord).where(RemittanceBatchRecord.idempotency_key == expected))
    if prior is not None:
        raise DuplicateRemittanceError(prior.batch_id)

    existing_events = [
        {
            "batch_id": str(row.batch_id),
            "adjudication_id": row.adjudication_id,
            "lineage": row.evidence_payload.get("lineage", {}),
            "evidence": row.evidence_payload,
        }
        for row in db.scalars(select(RemittanceAdjudicationRecord)).all()
    ]
    incoming_events = [
        {
            "batch_id": str(batch.batch_id),
            "adjudication_id": claim.adjudication_id,
            "lineage": claim.lineage.model_dump(mode="json"),
            "evidence": claim.model_dump(mode="json"),
        }
        for transaction in batch.transactions
        for claim in transaction.claims
    ]
    lineage_result = validate_appended_correction_events(existing_events, incoming_events)
    if lineage_result["status"] == "CONFLICT":
        raise CorrectionLineageConflict(lineage_result["findings"])

    batch_payload = batch.model_dump(mode="json")
    try:
        with db.begin_nested():
            record = RemittanceBatchRecord(
                batch_id=batch.batch_id,
                artifact_id=batch.provenance.artifact.artifact_id,
                sender_id=sender_id,
                idempotency_key=expected,
                source_file_sha256=digest,
                artifact_metadata=artifact_metadata,
                contract_payload=batch_payload,
            )
            db.add(record)
            if record.batch_id != batch.batch_id:
                raise ValueError("Persisted remittance batch identity does not match the contract.")
            # The ORM models intentionally have no relationship attributes, so
            # make the database FK dependency explicit instead of relying on
            # mapper flush ordering across these independent pending objects.
            db.flush()

            for transaction in batch.transactions:
                tx_payload = transaction.model_dump(mode="json")
                group_control = next(
                    (ref.group_control_number for ref in transaction.source_refs if ref.group_control_number),
                    None,
                )
                tx_row = RemittanceTransactionRecord(
                    transaction_id=transaction.transaction_id,
                    batch_id=batch.batch_id,
                    group_control_number=group_control or "",
                    transaction_control_number=transaction.transaction_control_number,
                    evidence_payload=tx_payload,
                )
                if (
                    tx_row.batch_id != record.batch_id
                    or tx_row.transaction_id != transaction.transaction_id
                ):
                    raise ValueError(
                        "Persisted remittance transaction identity or batch reference is invalid."
                    )
                db.add(tx_row)
                db.flush()

                adjudication_rows = []
                for claim in transaction.claims:
                    if claim.transaction_id != tx_row.transaction_id:
                        raise ValueError(
                            "Remittance adjudication references a different transaction."
                        )
                    payer = claim.payer_identifier
                    adjudication_rows.append(RemittanceAdjudicationRecord(
                        record_id=uuid4(),
                        batch_id=record.batch_id,
                        transaction_id=tx_row.transaction_id,
                        adjudication_id=claim.adjudication_id,
                        payer_identifier=(str(payer.resolved_organization_id) if payer and payer.resolved_organization_id else payer.identifier if payer else None),
                        payer_claim_control_number=claim.payer_claim_control_number,
                        provider_claim_identifier=claim.provider_claim_identifier,
                        evidence_payload=claim.model_dump(mode="json"),
                    ))
                for adjudication_row in adjudication_rows:
                    if (
                        adjudication_row.batch_id != record.batch_id
                        or adjudication_row.transaction_id != tx_row.transaction_id
                        or adjudication_row.record_id is None
                    ):
                        raise ValueError(
                            "Persisted remittance adjudication identity or foreign-key assignment is invalid."
                        )
                    db.add(adjudication_row)
                if adjudication_rows:
                    db.flush()
    except IntegrityError:
        prior = db.scalar(select(RemittanceBatchRecord).where(RemittanceBatchRecord.idempotency_key == expected))
        if prior is not None:
            raise DuplicateRemittanceError(prior.batch_id)
        raise
    # This is derived response metadata, not mutable evidence persisted to the
    # immutable batch contract. Future reads recompute lineage from all records.
    record.correction_lineage = lineage_result
    return record


def persist_transaction_reconciliation(
    db: Session, *, transaction_id: UUID
) -> RemittanceReconciliationRecord:
    """Recalculate from persisted evidence and append an idempotent result."""
    lock_correction_lineage(db)
    transaction_record = db.get(RemittanceTransactionRecord, transaction_id)
    if transaction_record is None:
        raise LookupError("Remittance transaction not found.")
    batch_record = db.get(RemittanceBatchRecord, transaction_record.batch_id)
    if batch_record is None:
        raise InvalidPersistedRemittanceEvidence("Transaction batch evidence is missing.")

    try:
        transaction = PaymentTransaction.model_validate(transaction_record.evidence_payload)
        persisted_adjudications = db.scalars(
            select(RemittanceAdjudicationRecord)
        ).all()
        transaction_rows = [
            row for row in persisted_adjudications if row.transaction_id == transaction_id
        ]
        claims = tuple(
            RemittanceClaimAdjudication.model_validate(row.evidence_payload)
            for row in transaction_rows
        )
        all_events = [
            {
                "batch_id": str(row.batch_id),
                "adjudication_id": row.adjudication_id,
                "lineage": row.evidence_payload.get("lineage", {}),
                "evidence": row.evidence_payload,
            }
            for row in persisted_adjudications
        ]
    except Exception as exc:
        raise InvalidPersistedRemittanceEvidence(
            "Persisted transaction evidence failed contract validation."
        ) from exc

    lineage_status, active_ids, lineage_findings, lineage_evidence = (
        _transaction_lineage_context(all_events, claims)
    )
    transaction_claim_ids = {claim.adjudication_id for claim in transaction.claims}
    persisted_claim_ids = {claim.adjudication_id for claim in claims}
    if transaction_claim_ids != persisted_claim_ids:
        lineage_status = "UNRESOLVED"
        lineage_findings = [
            *lineage_findings,
            {"code": "TRANSACTION_CLAIM_INDEX_MISMATCH", "message": "Transaction and adjudication evidence rows do not agree."},
        ]

    batch_validation_status = (
        batch_record.contract_payload.get("validation", {}).get("status", "INVALID")
    )
    reconciliation, input_sha256, validation_findings = (
        derive_transaction_payment_reconciliation(
            batch_id=transaction_record.batch_id,
            transaction=transaction,
            adjudications=claims,
            active_adjudication_ids=active_ids,
            lineage_status=lineage_status,
            lineage_findings=lineage_findings,
            batch_validation_status=batch_validation_status,
            lineage_evidence=lineage_evidence,
        )
    )
    prior = db.get(RemittanceReconciliationRecord, reconciliation.reconciliation_id)
    if prior is not None:
        if prior.evidence_payload.get("input_evidence_sha256") != input_sha256:
            raise InvalidPersistedRemittanceEvidence(
                "Reconciliation identity collision with different evidence."
            )
        return prior

    payload = reconciliation.model_dump(mode="json")
    payload["input_evidence_sha256"] = input_sha256
    payload["validation_findings"] = validation_findings
    row = RemittanceReconciliationRecord(
        reconciliation_id=reconciliation.reconciliation_id,
        batch_id=transaction_record.batch_id,
        transaction_id=transaction_id,
        evidence_payload=payload,
    )
    db.add(row)
    db.flush()
    return row


def _transaction_lineage_context(events, claims):
    active_ids: set[str] = set()
    statuses: list[str] = []
    findings: list[dict[str, str]] = []
    evidence_by_key = {}
    for claim in claims:
        chain = resolve_cross_batch_chain(events, claim.adjudication_id)
        statuses.append(chain["status"])
        findings.extend(chain["findings"])
        if chain["status"] == "VALIDATED":
            active_ids.update(chain["active_leaves"])
        for event in chain["events"]:
            key = (str(event.get("batch_id", "")), str(event.get("adjudication_id", "")))
            evidence_by_key[key] = event
    if "CONFLICT" in statuses:
        status = "CONFLICT"
    elif any(value != "VALIDATED" for value in statuses):
        status = "UNRESOLVED"
    else:
        status = "VALIDATED"
    unique_findings = {
        (item.get("code", ""), item.get("event_id", ""), item.get("related_event_id", ""), item.get("message", "")): item
        for item in findings
    }
    return (
        status,
        active_ids,
        [unique_findings[key] for key in sorted(unique_findings)],
        [evidence_by_key[key] for key in sorted(evidence_by_key)],
    )


def append_match_decision(db: Session, *, adjudication_record_id, status: str, ruleset_version: str, actor_client_id: str, payload: dict):
    """Serialize concurrent decision numbering with a row lock; prior decisions remain."""
    adjudication = db.scalar(
        select(RemittanceAdjudicationRecord)
        .where(RemittanceAdjudicationRecord.record_id == adjudication_record_id)
        .with_for_update()
    )
    if adjudication is None:
        raise LookupError("Remittance adjudication not found.")
    current = db.scalar(
        select(func.max(RemittanceMatchDecisionRecord.decision_number)).where(
            RemittanceMatchDecisionRecord.adjudication_record_id == adjudication_record_id
        )
    ) or 0
    row = RemittanceMatchDecisionRecord(
        decision_id=uuid4(), adjudication_record_id=adjudication_record_id,
        decision_number=current + 1, status=status, ruleset_version=ruleset_version,
        actor_client_id=actor_client_id, decision_payload=payload,
    )
    db.add(row)
    db.flush()
    return row


def append_reviewer_resolution(db: Session, *, adjudication_record_id, resolution_id, authenticated_client_id: str, asserted_reviewer_id: str, payload: dict):
    row = RemittanceReviewerResolutionRecord(
        resolution_id=resolution_id,
        adjudication_record_id=adjudication_record_id,
        authenticated_client_id=authenticated_client_id,
        asserted_reviewer_id=asserted_reviewer_id,
        resolution_payload=payload,
    )
    db.add(row)
    db.flush()
    return row
