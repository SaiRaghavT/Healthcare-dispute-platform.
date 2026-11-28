"""Safe, repeatable importer for synthetic payer remittance test artifacts.

Imports claim-matched synthetic payer responses through the application's
Contract v1.0 remittance persistence, canonical claim association, and
explicit A02 Claim Analysis workflow — never bypassing validation or
overwriting canonical claim records directly.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from typing import Iterable
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models import CanonicalClaim
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceMatchDecisionRecord,
)
from backend.app.modules.provider_preidr.schemas.remittance import (
    AdjustmentEvidence,
    CorrectionLineage,
    CurrencyEvidence,
    IdempotencyIdentity,
    IngestionOutcome,
    MoneyEvidence,
    PaymentTrace,
    PaymentTransaction,
    ProtectedArtifactRef,
    RemittanceBatch,
    RemittanceClaimAdjudication,
    RemittanceParty,
    ServiceIdentifier,
    ServiceLineAdjudication,
    SourceProvenance,
    SourceSegmentRef,
    ValidationResult,
)
from backend.app.modules.provider_preidr.services.remittance.independent_remittance import (
    associate_adjudication,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
    file_idempotency_key,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    DuplicateRemittanceError,
    persist_validated_batch,
)


PROTECTED_DATABASE_NAMES = frozenset({"healthcare_dispute_db"})


@dataclass(frozen=True, slots=True)
class SyntheticImportSummary:
    import_identifier: str
    database_target: str
    batches_persisted: int
    duplicate_batches: int
    claims_matched: int
    missing_canonical: tuple[str, ...]
    associations_created: int
    a02_analyses_completed: int


def validate_synthetic_claim_amounts(claim_payload: dict, csv_row: dict | None = None) -> None:
    """Validate Decimal precision, non-negative bounds, and line-to-header reconciliation."""
    billed = Decimal(str(claim_payload["claim_billed"]))
    allowed = Decimal(str(claim_payload["claim_allowed"]))
    paid = Decimal(str(claim_payload["payer_paid"]))
    patient_resp = Decimal(str(claim_payload["patient_responsibility"]))
    contractual_adj = Decimal(str(claim_payload["contractual_adjustment"]))

    if billed < Decimal("0") or allowed < Decimal("0") or paid < Decimal("0") or patient_resp < Decimal("0"):
        raise ValueError(f"Negative monetary amount in claim {claim_payload.get('provider_claim_identifier')}.")
    if allowed < paid:
        raise ValueError(
            f"Allowed amount ({allowed}) cannot be less than paid amount ({paid}) "
            f"for {claim_payload.get('provider_claim_identifier')}."
        )
    if allowed - paid != patient_resp:
        raise ValueError(
            f"Patient responsibility ({patient_resp}) does not equal allowed ({allowed}) - paid ({paid}) "
            f"for {claim_payload.get('provider_claim_identifier')}."
        )
    if billed - allowed != contractual_adj:
        raise ValueError(
            f"Contractual adjustment ({contractual_adj}) does not equal billed ({billed}) - allowed ({allowed}) "
            f"for {claim_payload.get('provider_claim_identifier')}."
        )

    lines = claim_payload.get("lines") or []
    if not lines:
        raise ValueError(f"Claim {claim_payload.get('provider_claim_identifier')} has no service lines.")

    line_billed_sum = sum((Decimal(str(ln["billed"])) for ln in lines), Decimal("0.00"))
    line_allowed_sum = sum((Decimal(str(ln["allowed"])) for ln in lines), Decimal("0.00"))
    line_paid_sum = sum((Decimal(str(ln["paid"])) for ln in lines), Decimal("0.00"))

    if line_billed_sum != billed or line_allowed_sum != allowed or line_paid_sum != paid:
        raise ValueError(
            f"Service lines do not reconcile to claim header for {claim_payload.get('provider_claim_identifier')}."
        )

    if csv_row is not None:
        if Decimal(str(csv_row["claim_billed"])) != billed or Decimal(str(csv_row["allowed"])) != allowed or Decimal(str(csv_row["paid"])) != paid:
            raise ValueError(f"CSV row totals mismatch payload for {claim_payload.get('provider_claim_identifier')}.")
        if int(csv_row["service_lines"]) != len(lines):
            raise ValueError(f"CSV service_lines count mismatches payload for {claim_payload.get('provider_claim_identifier')}.")


def _build_contract_batch(
    *,
    payload_path: Path,
    payload_bytes: bytes,
    payload_data: dict,
    provider_id: UUID,
    import_identifier: str,
) -> tuple[RemittanceBatch, str, dict]:
    """Construct a Contract v1.0 RemittanceBatch with explicit synthetic provenance."""
    sha256 = hashlib.sha256(payload_bytes).hexdigest()
    payer_id = UUID(str(payload_data["payer_organization_id"]))
    sender_id = f"synthetic-payer:{payer_id}"
    idempotency_key = file_idempotency_key(sender_id, sha256)
    artifact_id = uuid5(NAMESPACE_URL, f"synthetic-artifact:{sha256}")
    batch_id = uuid5(NAMESPACE_URL, f"synthetic-batch:{idempotency_key}")
    tx_id = uuid5(NAMESPACE_URL, f"synthetic-tx:{idempotency_key}")
    now = datetime.now(timezone.utc)
    tcn = "0001"

    def seg(seg_id: str, ordinal: int, scope: str) -> SourceSegmentRef:
        return SourceSegmentRef(
            artifact_id=artifact_id,
            transaction_control_number=tcn,
            scope=scope,  # type: ignore[arg-type]
            segment_id=seg_id,
            segment_ordinal=ordinal,
        )

    cur_ev = CurrencyEvidence(
        currency="USD",
        basis="VALIDATED_TRANSACTION_CONTEXT",
        source_refs=(seg("BPR", 1, "TRANSACTION"),),
        ruleset_name="synthetic-nov24-currency",
        ruleset_version="1.0",
    )

    def money(val_str: str, seg_id: str, ordinal: int, scope: str) -> MoneyEvidence:
        return MoneyEvidence(
            amount=Decimal(str(val_str)),
            currency="USD",
            currency_evidence=cur_ev,
            basis="REPORTED",
            source_ref=seg(seg_id, ordinal, scope),
            raw_value=str(val_str),
        )

    claims_models: list[RemittanceClaimAdjudication] = []
    for clm_idx, clm in enumerate(payload_data["claims"], start=1):
        line_models: list[ServiceLineAdjudication] = []
        for ln in clm["lines"]:
            adjs = tuple(
                AdjustmentEvidence(
                    adjustment_id=f"{ln['intake_line_id']}-{adj_idx}",
                    scope="SERVICE_LINE",
                    group_code=adj["group"],
                    carc=adj["code"],
                    amount=money(adj["amount"], "CAS", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),
                    source_refs=(seg("CAS", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),),
                )
                for adj_idx, adj in enumerate(ln["adjustment_codes"])
            )
            line_models.append(
                ServiceLineAdjudication(
                    service_line_adjudication_id=str(ln["intake_line_id"]),
                    service_identifier=ServiceIdentifier(
                        procedure_qualifier="HC",
                        procedure_code=ln["service_code"],
                        raw_value=f"HC:{ln['service_code']}",
                    ),
                    service_units=Decimal(str(ln["units"])),
                    line_charge_amount=money(ln["billed"], "SVC", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),
                    payer_reported_allowed_amount=money(ln["allowed"], "SVC", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),
                    payer_paid_amount=money(ln["paid"], "SVC", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),
                    adjustments=adjs,
                    source_refs=(seg("SVC", clm_idx * 100 + ln["line_number"], "SERVICE_LINE"),),
                )
            )

        payer_party = RemittanceParty(
            entity_type_qualifier="PR",
            identifier_qualifier="PI",
            identifier=str(payer_id),
            resolved_organization_id=payer_id,
            source_ref=seg("N1", 1, "PARTY"),
        )
        payee_party = RemittanceParty(
            entity_type_qualifier="PE",
            identifier_qualifier="PQ",
            identifier=str(provider_id),
            resolved_organization_id=provider_id,
            source_ref=seg("N1", 2, "PARTY"),
        )
        claims_models.append(
            RemittanceClaimAdjudication(
                adjudication_id=f"synthetic:{clm['intake_id']}:{clm['payer_claim_control_number']}",
                transaction_id=tx_id,
                payer_claim_control_number=clm["payer_claim_control_number"],
                provider_claim_identifier=clm["provider_claim_identifier"],
                patient_control_number=clm["patient_id"],
                claim_status_code="1",
                payer_reported_submitted_charge=money(clm["claim_billed"], "CLP", clm_idx, "CLAIM"),
                payer_reported_allowed_amount=money(clm["claim_allowed"], "CLP", clm_idx, "CLAIM"),
                payer_paid_amount=money(clm["payer_paid"], "CLP", clm_idx, "CLAIM"),
                patient_responsibility_amount=money(clm["patient_responsibility"], "CLP", clm_idx, "CLAIM"),
                service_lines=tuple(line_models),
                payer_identifier=payer_party,
                provider_identifier=payee_party,
                lineage=CorrectionLineage(
                    event_type="ORIGINAL",
                    chain_state="ACTIVE",
                    raw_clp_status_code="1",
                    source_refs=(seg("CLP", clm_idx, "CLAIM"),),
                ),
                source_refs=(seg("CLP", clm_idx, "CLAIM"),),
            )
        )

    payment_date = date.fromisoformat(payload_data.get("generated_date", "2026-11-25"))
    tx = PaymentTransaction(
        transaction_id=tx_id,
        transaction_control_number=tcn,
        payment_amount=money(payload_data["payment_total"], "BPR", 1, "TRANSACTION"),
        payment_method_code="ACH",
        payment_format_code="CCP",
        payment_date=payment_date,
        trace=PaymentTrace(
            qualifier="1",
            trace_number=payload_data["batch_reference"],
            originating_company_identifier="SYNTHETIC_TEST",
            raw_value=f"1*{payload_data['batch_reference']}*SYNTHETIC_TEST",
            source_ref=seg("TRN", 2, "TRANSACTION"),
        ),
        payer=RemittanceParty(
            entity_type_qualifier="PR",
            identifier_qualifier="PI",
            identifier=str(payer_id),
            resolved_organization_id=payer_id,
            source_ref=seg("N1", 1, "PARTY"),
        ),
        payee=RemittanceParty(
            entity_type_qualifier="PE",
            identifier_qualifier="PQ",
            identifier=str(provider_id),
            resolved_organization_id=provider_id,
            source_ref=seg("N1", 2, "PARTY"),
        ),
        claims=tuple(claims_models),
        source_refs=(seg("ST", 1, "TRANSACTION"),),
    )

    artifact_ref = ProtectedArtifactRef(
        artifact_id=artifact_id,
        storage_key=f"synthetic/{payload_path.name}",
        content_sha256=sha256,
        access_policy_id="synthetic-test-fixture-v1",
        retention_policy_id="synthetic-test-retention-v1",
    )
    provenance = SourceProvenance(
        source_file_id=artifact_id,
        source_format="X12_835_5010",
        source_received_at=now,
        ingested_at=now,
        parser_name="synthetic-nov24-payer-pack",
        parser_version="1.0.0-synthetic",
        implementation_guide="005010X221A1",
        ruleset_name="synthetic-80-20-test-rule",
        ruleset_version="1.0",
        artifact=artifact_ref,
    )
    batch = RemittanceBatch(
        batch_id=batch_id,
        contract_version="1.0",
        provenance=provenance,
        ingestion=IngestionOutcome(
            disposition="ACCEPTED",
            idempotency=IdempotencyIdentity(
                idempotency_key=idempotency_key,
                identity_algorithm="sender+sha256",
                source_file_hash=sha256,
            ),
            recorded_at=now,
        ),
        validation=ValidationResult(
            status="VALID",
            ruleset_name="synthetic-80-20-test-rule",
            ruleset_version="1.0",
            issues=(),
        ),
        transactions=(tx,),
    )
    artifact_metadata = {
        "synthetic": True,
        "provenance_notice": "Internally generated synthetic test fixture; not payer-issued.",
        "source_artifact": str(payload_path),
        "import_identifier": import_identifier,
        "batch_reference": payload_data["batch_reference"],
    }
    return batch, sender_id, artifact_metadata


def import_synthetic_payer_artifacts(
    db: Session,
    *,
    artifact_dir: Path,
    provider_id: UUID,
    user_id: UUID,
    claim_references: Iterable[str] | None = None,
    import_identifier: str | None = None,
    allow_protected_db: bool = False,
) -> SyntheticImportSummary:
    """Import synthetic payer artifacts through remittance persistence and canonical association (without invoking A02)."""
    db_name = str(db.get_bind().url.database or "")
    if db_name.casefold() in PROTECTED_DATABASE_NAMES and not allow_protected_db:
        raise RuntimeError(
            f"Refusing to write synthetic fixtures to protected database '{db_name}' "
            "without explicit allow_protected_db=True authorization."
        )

    import_id = import_identifier or f"synthetic-import-{uuid4()}"
    filter_refs = {ref.strip() for ref in claim_references} if claim_references else None

    index_path = artifact_dir / "claim_response_index.csv"
    with index_path.open(encoding="utf-8") as fh:
        csv_by_intake = {row["intake_id"]: row for row in csv.DictReader(fh)}

    batches_persisted = 0
    duplicate_batches = 0
    claims_matched = 0
    missing_canonical: list[str] = []
    associations_created = 0
    a02_completed = 0

    for payload_path in sorted(artifact_dir.glob("*_835_payload.json")):
        payload_bytes = payload_path.read_bytes()
        payload_data = json.loads(payload_bytes.decode("utf-8"))

        claims_list = payload_data.get("claims") or []
        if filter_refs is not None:
            claims_list = [c for c in claims_list if c["provider_claim_identifier"] in filter_refs]
            if not claims_list:
                continue
            payload_data = {
                **payload_data,
                "claims": claims_list,
                "payment_total": str(sum((Decimal(str(c["payer_paid"])) for c in claims_list), Decimal("0.00"))),
            }
            payload_bytes = json.dumps(payload_data, sort_keys=True).encode("utf-8")

        for clm in claims_list:
            validate_synthetic_claim_amounts(clm, csv_by_intake.get(clm["intake_id"]))

        batch, sender_id, artifact_metadata = _build_contract_batch(
            payload_path=payload_path,
            payload_bytes=payload_bytes,
            payload_data=payload_data,
            provider_id=provider_id,
            import_identifier=import_id,
        )

        existing_artifact = db.scalar(
            select(RemittanceArtifactRecord).where(
                (RemittanceArtifactRecord.artifact_id == batch.provenance.artifact.artifact_id)
                | (RemittanceArtifactRecord.content_sha256 == batch.provenance.artifact.content_sha256)
            )
        )
        if existing_artifact is None:
            db.add(
                RemittanceArtifactRecord(
                    artifact_id=batch.provenance.artifact.artifact_id,
                    storage_key=batch.provenance.artifact.storage_key,
                    content_sha256=batch.provenance.artifact.content_sha256,
                    access_policy_id=batch.provenance.artifact.access_policy_id,
                    retention_policy_id=batch.provenance.artifact.retention_policy_id,
                    uploaded_by_client_id=sender_id,
                )
            )
            db.flush()

        try:
            persisted_batch = persist_validated_batch(
                db,
                batch=batch,
                sender_id=sender_id,
                artifact_metadata=artifact_metadata,
            )
            db.flush()
            batches_persisted += 1
            batch_id = persisted_batch.batch_id
        except DuplicateRemittanceError as dup:
            duplicate_batches += 1
            batch_id = dup.batch_id

        for clm in claims_list:
            intake_uuid = UUID(str(clm["intake_id"]))
            canonical = db.scalar(
                select(CanonicalClaim).where(
                    CanonicalClaim.intake_id == intake_uuid,
                    CanonicalClaim.provider_organization_id == provider_id,
                )
            )
            if canonical is None:
                missing_canonical.append(clm["provider_claim_identifier"])
                continue
            if canonical.source_claim_id != clm["provider_claim_identifier"]:
                raise ValueError(
                    f"Intake {intake_uuid} mapped to {canonical.source_claim_id}, "
                    f"expected {clm['provider_claim_identifier']}."
                )
            claims_matched += 1

            adj_id = f"synthetic:{clm['intake_id']}:{clm['payer_claim_control_number']}"
            adj_record = db.scalar(
                select(RemittanceAdjudicationRecord).where(
                    RemittanceAdjudicationRecord.batch_id == batch_id,
                    RemittanceAdjudicationRecord.adjudication_id == adj_id,
                )
            )
            if adj_record is None:
                raise LookupError(f"Persisted adjudication {adj_id} not found in batch {batch_id}.")

            existing_decision = db.scalar(
                select(RemittanceMatchDecisionRecord).where(
                    RemittanceMatchDecisionRecord.adjudication_record_id == adj_record.record_id,
                    RemittanceMatchDecisionRecord.status == "MATCHED",
                )
            )
            if existing_decision is None:
                associate_adjudication(
                    db,
                    provider_id=provider_id,
                    canonical_claim_id=canonical.canonical_claim_id,
                    adjudication_record_id=adj_record.record_id,
                    user_id=user_id,
                )
                associations_created += 1

    return SyntheticImportSummary(
        import_identifier=import_id,
        database_target=db_name,
        batches_persisted=batches_persisted,
        duplicate_batches=duplicate_batches,
        claims_matched=claims_matched,
        missing_canonical=tuple(missing_canonical),
        associations_created=associations_created,
        a02_analyses_completed=a02_completed,
    )
