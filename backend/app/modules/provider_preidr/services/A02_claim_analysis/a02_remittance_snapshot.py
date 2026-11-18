"""Deterministic projection of accepted remittance evidence for A02 snapshots."""

from __future__ import annotations

import json
import re
from datetime import datetime
from uuid import UUID
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReconciliationRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.services.remittance.correction_chain import (
    lock_correction_lineage,
    resolve_cross_batch_chain,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_eligibility import (
    active_lineage_is_valid,
    evidence_acceptance_status,
)
from backend.app.modules.provider_preidr.models.remittance import RemittanceBatchReviewRecord


_SHA256_PATTERN = re.compile(r"^[a-fA-F0-9]{64}$")


def _persisted_source_provenance_is_valid(
    contract_payload: dict,
    *,
    persisted_sha256: str | None,
    persisted_artifact_id: UUID | str | None,
) -> bool:
    """Bind persisted evidence to the exact protected source artifact."""
    provenance = contract_payload.get("provenance")
    artifact = provenance.get("artifact") if isinstance(provenance, dict) else None
    if not isinstance(artifact, dict) or not isinstance(provenance, dict):
        return False
    artifact_hash = artifact.get("content_sha256")
    if (
        contract_payload.get("contract_version") != "1.0"
        or provenance.get("source_format") != "X12_835_5010"
        or not artifact.get("artifact_id")
        or str(artifact.get("artifact_id")) != str(persisted_artifact_id)
        or not isinstance(artifact_hash, str)
        or not _SHA256_PATTERN.fullmatch(artifact_hash)
        or not isinstance(persisted_sha256, str)
        or not _SHA256_PATTERN.fullmatch(persisted_sha256)
        or artifact_hash.casefold() != persisted_sha256.casefold()
    ):
        return False
    required = (
        "source_file_id",
        "source_received_at",
        "ingested_at",
        "parser_name",
        "parser_version",
        "implementation_guide",
        "ruleset_name",
        "ruleset_version",
    )
    if any(not provenance.get(field) for field in required):
        return False
    artifact_required = ("storage_key", "access_policy_id", "retention_policy_id")
    if not all(artifact.get(field) for field in artifact_required):
        return False
    try:
        UUID(str(provenance["source_file_id"]))
        received = datetime.fromisoformat(
            str(provenance["source_received_at"]).replace("Z", "+00:00")
        )
        ingested = datetime.fromisoformat(
            str(provenance["ingested_at"]).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return False
    return all(value.tzinfo is not None and value.utcoffset() is not None for value in (received, ingested))


def accepted_canonical_remittance_claim_ids(
    db: Session,
    dispute_claim_ids: list[UUID] | tuple[UUID, ...],
    *,
    source_type: str = "CANONICAL",
) -> set[UUID]:
    """Return canonical claims with an accepted, active, provenance-bound match.

    The function reads matching and lineage data in batches so claim-list
    readiness does not issue one remittance query per canonical claim.
    """
    claim_ids = set(dispute_claim_ids)
    if not claim_ids:
        return set()
    target_key = {"CANONICAL": "dispute_claim_id", "CANONICAL_CLAIM": "canonical_claim_id"}[source_type]

    latest = (
        select(
            RemittanceMatchDecisionRecord.adjudication_record_id.label("adjudication_record_id"),
            func.max(RemittanceMatchDecisionRecord.decision_number).label("decision_number"),
        )
        .group_by(RemittanceMatchDecisionRecord.adjudication_record_id)
        .subquery()
    )
    statement = (
        select(
            RemittanceAdjudicationRecord,
            RemittanceMatchDecisionRecord,
            RemittanceBatchRecord,
        )
        .join(latest, latest.c.adjudication_record_id == RemittanceAdjudicationRecord.record_id)
        .join(
            RemittanceMatchDecisionRecord,
            (RemittanceMatchDecisionRecord.adjudication_record_id == latest.c.adjudication_record_id)
            & (RemittanceMatchDecisionRecord.decision_number == latest.c.decision_number),
        )
        .join(RemittanceBatchRecord, RemittanceBatchRecord.batch_id == RemittanceAdjudicationRecord.batch_id)
        .where(RemittanceMatchDecisionRecord.status == "MATCHED")
    )
    adjudications = db.scalars(select(RemittanceAdjudicationRecord)).all()
    lineage_events = [
        {
            "batch_id": str(item.batch_id),
            "adjudication_id": item.adjudication_id,
            "lineage": item.evidence_payload.get("lineage", {}),
        }
        for item in adjudications
    ]
    rows = db.execute(statement).all()
    batch_ids = {batch.batch_id for _record, _decision, batch in rows}
    reviews: dict[UUID, dict] = {}
    if batch_ids:
        for review in db.scalars(
            select(RemittanceBatchReviewRecord)
            .where(RemittanceBatchReviewRecord.batch_id.in_(batch_ids))
            .order_by(RemittanceBatchReviewRecord.created_at)
        ).all():
            reviews[review.batch_id] = {
                "decision": review.decision,
                "validation_fingerprint": review.validation_fingerprint,
            }

    accepted: set[UUID] = set()
    for record, decision, batch in rows:
        target = accepted_target_for_claim(
            status=decision.status,
            decision_payload=decision.decision_payload,
            source_type=source_type,
            source_id=(decision.decision_payload.get("accepted_target") or {}).get(target_key)
            or (decision.decision_payload.get("result", {}).get("target") or {}).get(target_key, ""),
        )
        if target is None:
            continue
        try:
            target_id = UUID(str(target.get(target_key)))
        except (TypeError, ValueError):
            continue
        if target_id not in claim_ids:
            continue
        if not _persisted_source_provenance_is_valid(
            batch.contract_payload,
            persisted_sha256=batch.source_file_sha256,
            persisted_artifact_id=batch.artifact_id,
        ):
            continue
        lineage = record.evidence_payload.get("lineage", {})
        chain = resolve_cross_batch_chain(lineage_events, record.adjudication_id)
        acceptance, _reason = evidence_acceptance_status(
            batch.contract_payload,
            match_status=decision.status,
            target=target,
            lineage_chain=chain,
            adjudication_id=record.adjudication_id,
            lineage=lineage,
            approval=reviews.get(batch.batch_id),
        )
        if acceptance == "ACCEPTED" and active_lineage_is_valid(
            chain, record.adjudication_id, lineage
        ):
            accepted.add(target_id)
    return accepted


def accepted_remittance_snapshot(
    db: Session,
    *,
    source_type: str,
    source_id: UUID,
    lock_for_share: bool = False,
) -> dict:
    """Return only evidence with a latest MATCHED decision targeting this A01 claim.

    Presentation-only reviewer metadata and unmatched adjudications are excluded.
    Nested values are later normalized and RFC 8785 serialized with the A01 source.
    """
    if lock_for_share:
        lock_correction_lineage(db, shared=True)

    contract_target = source_type if source_type in {"STAGED", "CANONICAL_CLAIM"} else "CANONICAL"
    latest = (
        select(
            RemittanceMatchDecisionRecord.adjudication_record_id.label("adjudication_record_id"),
            func.max(RemittanceMatchDecisionRecord.decision_number).label("decision_number"),
        )
        .group_by(RemittanceMatchDecisionRecord.adjudication_record_id)
        .subquery()
    )
    statement = (
        select(RemittanceAdjudicationRecord, RemittanceMatchDecisionRecord)
        .join(latest, latest.c.adjudication_record_id == RemittanceAdjudicationRecord.record_id)
        .join(
            RemittanceMatchDecisionRecord,
            (RemittanceMatchDecisionRecord.adjudication_record_id == latest.c.adjudication_record_id)
            & (RemittanceMatchDecisionRecord.decision_number == latest.c.decision_number),
        )
        .where(RemittanceMatchDecisionRecord.status == "MATCHED")
        .order_by(RemittanceAdjudicationRecord.batch_id, RemittanceAdjudicationRecord.transaction_id, RemittanceAdjudicationRecord.adjudication_id)
    )
    if lock_for_share:
        statement = statement.with_for_update(read=True, of=RemittanceAdjudicationRecord)

    all_adjudications = db.scalars(select(RemittanceAdjudicationRecord)).all()
    lineage_events = [
        {
            "batch_id": str(item.batch_id),
            "adjudication_id": item.adjudication_id,
            "lineage": item.evidence_payload.get("lineage", {}),
        }
        for item in all_adjudications
    ]
    accepted: list[dict] = []
    excluded: list[dict] = []
    lifecycle: list[dict] = []
    for record, decision in db.execute(statement).all():
        decision_payload = decision.decision_payload
        target = accepted_target_for_claim(
            status=decision.status,
            decision_payload=decision_payload,
            source_type=contract_target,
            source_id=source_id,
        )
        if target is None:
            continue

        lineage = record.evidence_payload.get("lineage", {})
        chain = resolve_cross_batch_chain(lineage_events, record.adjudication_id)
        active_for_payment = active_lineage_is_valid(chain, record.adjudication_id, lineage)

        batch = db.get(RemittanceBatchRecord, record.batch_id)
        transaction = db.get(RemittanceTransactionRecord, record.transaction_id)
        if batch is None or transaction is None:
            raise ValueError("Accepted remittance evidence has a missing batch or transaction.")

        review_row = db.scalar(
            select(RemittanceBatchReviewRecord)
            .where(RemittanceBatchReviewRecord.batch_id == record.batch_id)
            .order_by(RemittanceBatchReviewRecord.created_at.desc())
            .limit(1)
        )
        review = ({"decision": review_row.decision,
                   "validation_fingerprint": review_row.validation_fingerprint}
                  if review_row else None)
        if not _persisted_source_provenance_is_valid(
            batch.contract_payload,
            persisted_sha256=batch.source_file_sha256,
            persisted_artifact_id=batch.artifact_id,
        ):
            acceptance_status, eligibility_reason = "EXCLUDED", "SOURCE_PROVENANCE_INVALID"
        else:
            acceptance_status, eligibility_reason = evidence_acceptance_status(
                batch.contract_payload,
                match_status=decision.status,
                target=decision_payload.get("accepted_target") or decision_payload.get("result", {}).get("target"),
                lineage_chain=chain,
                adjudication_id=record.adjudication_id,
                lineage=lineage,
                approval=review,
            )
        lifecycle_entry = {
            "batch_id": str(batch.batch_id),
            "adjudication_id": record.adjudication_id,
            "ingestion_disposition": batch.contract_payload.get("ingestion", {}).get("disposition"),
            "validation_status": batch.contract_payload.get("validation", {}).get("status"),
            "validation_issues": batch.contract_payload.get("validation", {}).get("issues", []),
            "match_status": "MATCHED",
            "review_status": (
                "NOT_REQUIRED"
                if batch.contract_payload.get("validation", {}).get("status") == "VALID"
                else "UNAVAILABLE_HUMAN_REVIEW_AUTH"
            ),
            "acceptance_status": acceptance_status,
            "exclusion_reason": eligibility_reason,
        }
        if acceptance_status != "ACCEPTED":
            excluded.append({**lifecycle_entry, "reason": eligibility_reason,
                             "lineage_validation": {"status": chain["status"], "findings": chain["findings"]}})
            lifecycle.append(lifecycle_entry)
            # Preserve validated correction history in the immutable A02 source
            # snapshot, while keeping non-active events out of payment inputs.
            if eligibility_reason != "CORRECTION_LINEAGE_NOT_ACTIVE" or chain["status"] != "VALIDATED":
                continue
        else:
            lifecycle.append(lifecycle_entry)

        tx = transaction.evidence_payload
        payment_amount_evidence = tx.get("payment_amount")
        payment_amount = (
            payment_amount_evidence.get("amount")
            if isinstance(payment_amount_evidence, dict)
            else payment_amount_evidence
        )
        reconciliation_rows = db.scalars(
            select(RemittanceReconciliationRecord)
            .where(RemittanceReconciliationRecord.transaction_id == record.transaction_id)
            .order_by(RemittanceReconciliationRecord.reconciliation_id)
        ).all()
        # Keep provider-level adjustments distinct; never assign them to a claim.
        provider_adjustments = tx.get("provider_adjustments", [])
        matched = {
            "batch": {
                "batch_id": str(batch.batch_id),
                "content_sha256": batch.source_file_sha256,
                "contract_version": batch.contract_payload.get("contract_version"),
            },
            "transaction": {
                "transaction_id": str(transaction.transaction_id),
                "transaction_control_number": transaction.transaction_control_number,
                "payment_amount": payment_amount,
                "payment_amount_evidence": payment_amount_evidence,
                "payment_method_code": tx.get("payment_method_code"),
                "payment_date": tx.get("payment_date"),
                "trace": tx.get("trace"),
                "payer": _party_snapshot(tx.get("payer")),
                "payee": _party_snapshot(tx.get("payee")),
                "provider_adjustments": provider_adjustments,
            },
            "adjudication": {
                "adjudication_id": record.adjudication_id,
                "adjudication_version": batch.contract_payload.get("contract_version"),
                "evidence": record.evidence_payload,
                "correction_state": lineage,
                "lineage_validation": {
                    "status": chain["status"],
                    "findings": chain["findings"],
                },
                "active_for_payment": active_for_payment,
            },
            "matching": {
                "status": "MATCHED",
                "acceptance_status": acceptance_status,
                "exclusion_reason": eligibility_reason,
                "ruleset_version": decision.ruleset_version,
                "accepted_target": target,
                "evidence": decision_payload.get("result", {}).get("evidence", []),
                "confidence": decision_payload.get("result", {}).get("confidence"),
                "service_line_matches": decision_payload.get(
                    "service_line_matches", []
                ),
                "reviewer_provenance": decision_payload.get(
                    "reviewer_provenance"
                ),
            },
            "reconciliations": [row.evidence_payload for row in reconciliation_rows],
        }
        accepted.append(_sort_nested_collections(matched))

    section = build_accepted_remittance_section(accepted)
    section["active_adjudications"] = [
        item
        for item in section["adjudications"]
        if item["adjudication"].get("active_for_payment") is True
    ]
    section["excluded_evidence"] = excluded
    section["evidence_statuses"] = sorted(
        lifecycle, key=lambda item: (item["batch_id"], item["adjudication_id"])
    )
    return section


def accepted_target_for_claim(*, status: str, decision_payload: dict, source_type: str, source_id: UUID | str) -> dict | None:
    if status != "MATCHED":
        return None
    target = decision_payload.get("accepted_target") or decision_payload.get("result", {}).get("target")
    if not target or target.get("source_type") != source_type:
        return None
    target_key = {"STAGED": "claim_intake_id", "CANONICAL": "dispute_claim_id", "CANONICAL_CLAIM": "canonical_claim_id"}.get(source_type)
    if target_key is None:
        return None
    if str(target.get(target_key)) != str(source_id):
        return None
    return target


def build_accepted_remittance_section(items: list[dict]) -> dict:
    """Stable evidence-only section; excludes status/UI/reviewer presentation fields."""
    accepted = []
    for item in items:
        accepted.append(_sort_nested_collections(item))
    accepted.sort(key=lambda item: (
        item["batch"]["batch_id"],
        item["transaction"]["transaction_id"],
        item["adjudication"]["adjudication_id"],
    ))
    return {"version": 1, "adjudications": accepted}


def _party_snapshot(party: dict | None) -> dict | None:
    if not party:
        return None
    return {
        "entity_type_qualifier": party.get("entity_type_qualifier"),
        "identifier_qualifier": party.get("identifier_qualifier"),
        "identifier": party.get("identifier"),
        "resolved_organization_id": party.get("resolved_organization_id"),
        "source_ref": party.get("source_ref"),
    }


def _sort_nested_collections(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _sort_nested_collections(item) for key, item in value.items()}
    if isinstance(value, list):
        items = [_sort_nested_collections(item) for item in value]

        def stable_key(item: Any) -> tuple:
            if not isinstance(item, dict):
                return (str(item),)
            for field in (
                "service_line_adjudication_id",
                "adjustment_id",
                "provider_adjustment_id",
                "reconciliation_id",
                "segment_ordinal",
            ):
                if item.get(field) is not None:
                    return (field, str(item[field]))
            source_ref = item.get("source_ref")
            if isinstance(source_ref, dict):
                return (
                    "source_ref",
                    str(source_ref.get("segment_ordinal", "")),
                    str(source_ref.get("element_position", "")),
                    str(item.get("qualifier", "")),
                    str(item.get("code", "")),
                )
            if item.get("segment_id") is not None:
                return (
                    "segment",
                    str(item.get("transaction_control_number", "")),
                    str(item.get("segment_ordinal", "")),
                    str(item.get("segment_id", "")),
                    str(item.get("scope", "")),
                    str(item.get("element_position", "")),
                    str(item.get("component_position", "")),
                    str(item.get("repetition_position", "")),
                )
            return ("json", json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":")))

        return sorted(items, key=stable_key)
    return value
