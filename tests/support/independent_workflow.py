"""Synthetic ERA evidence for the strictly isolated rollback acceptance harness."""
import hashlib
from datetime import datetime, timezone
from uuid import uuid4
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceArtifactRecord, RemittanceBatchRecord, RemittanceTransactionRecord,
    RemittanceAdjudicationRecord, RemittanceMatchDecisionRecord,
)


def add_synthetic_adjudication(db, claim, *, paid="100.00", allowed="150.00"):
    """Synthetic evidence only; caller must own a verified rollback transaction."""
    with_payment_evidence = True
    artifact_id, batch_id, transaction_id = uuid4(), uuid4(), uuid4()
    record_id, decision_id = uuid4(), uuid4()
    digest = hashlib.sha256(f"test-835-{uuid4()}".encode()).hexdigest()
    received_at = datetime.now(timezone.utc).isoformat()
    ingested_at = datetime.now(timezone.utc).isoformat()
    control = f"T-{transaction_id.hex[:12]}"

    def money(amount, scope, segment):
        return {"amount": amount, "currency": "USD", "basis": "REPORTED",
                "source_ref": {"artifact_id": str(artifact_id), "scope": scope,
                               "segment_id": segment, "segment_ordinal": 10,
                               "transaction_control_number": control, "raw_value": amount}}

    financial_evidence = {}
    if with_payment_evidence:
        financial_evidence = {
            "payer_paid_amount": money(paid, "CLAIM", "CLP"),
            "payer_reported_allowed_amount": money(allowed, "CLAIM", "AMT"),
            "service_lines": [{
                "service_line_adjudication_id": str(uuid4()),
                "service_identifier": {"procedure_code": claim.normalized_claim["lines"][0]["service_code"], "qualifier": "HC", "modifiers": []},
                "dates": [{"qualifier": "472", "value": claim.normalized_claim["lines"][0]["service_date"],
                           "source_ref": {"artifact_id": str(artifact_id), "scope": "SERVICE_LINE",
                                          "segment_id": "DTM", "segment_ordinal": 9,
                                          "transaction_control_number": control}}],
                "payer_reported_allowed_amount": money(allowed, "SERVICE_LINE", "AMT"),
                "payer_paid_amount": money(paid, "SERVICE_LINE", "SVC"),
                "source_refs": [],
            }],
        }
    contract = {
        "contract_version": "1.0",
        "provenance": {
            "source_format": "X12_835_5010",
            "source_file_id": str(uuid4()),
            "artifact": {
                "artifact_id": str(artifact_id),
                "storage_key": f"protected/{artifact_id}",
                "content_sha256": digest,
                "access_policy_id": "test-access",
                "retention_policy_id": "test-retention",
            },
            "source_received_at": received_at,
            "ingested_at": ingested_at,
            "parser_name": "a02-test-parser",
            "parser_version": "1",
            "implementation_guide": "005010X221A1",
            "ruleset_name": "a02-test-rules",
            "ruleset_version": "1",
        },
        "ingestion": {"disposition": "ACCEPTED"},
        "validation": {"status": "VALID", "issues": []},
    }
    db.add(
        RemittanceArtifactRecord(
            artifact_id=artifact_id,
            storage_key=f"protected/{artifact_id}",
            content_sha256=digest,
            access_policy_id="test-access",
            retention_policy_id="test-retention",
            uploaded_by_client_id="a02-test-client",
        )
    )
    db.flush()
    db.add(
        RemittanceBatchRecord(
            batch_id=batch_id,
            artifact_id=artifact_id,
            sender_id="a02-test-payer",
            idempotency_key=f"a02-test-{uuid4()}",
            source_file_sha256=digest,
            artifact_metadata={"test_fixture": True},
            contract_payload=contract,
        )
    )
    db.flush()
    db.add(
        RemittanceTransactionRecord(
            transaction_id=transaction_id,
            batch_id=batch_id,
            group_control_number="1",
            transaction_control_number=f"T-{transaction_id.hex[:12]}",
            evidence_payload={
                "transaction_control_number": f"T-{transaction_id.hex[:12]}",
                "payment_amount": paid if with_payment_evidence else None,
                "provider_adjustments": [],
            "payer": {"resolved_organization_id": claim.normalized_claim["payer_organization_id"]},
            "payee": {"resolved_organization_id": str(claim.provider_organization_id)},
            },
        )
    )
    db.flush()
    db.add(
        RemittanceAdjudicationRecord(
            record_id=record_id,
            batch_id=batch_id,
            transaction_id=transaction_id,
            adjudication_id=f"A-{record_id.hex}",
            evidence_payload={
                **financial_evidence,
            "provider_claim_identifier": claim.normalized_claim["selected_business_identifier"]["value"],
            "payer_identifier": {"resolved_organization_id": claim.normalized_claim["payer_organization_id"]},
            "provider_identifier": {"resolved_organization_id": str(claim.provider_organization_id)},
                "lineage": {
                    "event_type": "ORIGINAL",
                    "chain_state": "ACTIVE",
                    "predecessor_event_ids": [],
                }
            },
        )
    )
    db.flush()
    db.add(
        RemittanceMatchDecisionRecord(
            decision_id=decision_id,
            adjudication_record_id=record_id,
            decision_number=1,
            status="UNMATCHED",
            ruleset_version="a02-test-v1",
            actor_client_id="a02-test-client",
            decision_payload={"accepted_target": None},
        )
    )
    db.flush()

    return record_id
