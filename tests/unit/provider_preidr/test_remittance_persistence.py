from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from backend.app.modules.provider_preidr.schemas.remittance import (
    CorrectionLineage,
    CurrencyEvidence,
    IdempotencyIdentity,
    IngestionOutcome,
    MoneyEvidence,
    PaymentTransaction,
    ProtectedArtifactRef,
    RemittanceClaimAdjudication,
    RemittanceBatch,
    SourceSegmentRef,
    SourceProvenance,
    ValidationResult,
)
from backend.app.modules.provider_preidr.models.remittance import RemittanceAdjudicationRecord
from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceBatchRecord,
    RemittanceReconciliationRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import CorrectionLineageConflict
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import file_idempotency_key
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    DuplicateRemittanceError,
    persist_validated_batch,
    persist_transaction_reconciliation,
)


NOW = datetime(2026, 11, 11, tzinfo=timezone.utc)
SENDER = "payer-system-a"
DIGEST = "a" * 64


def batch_fixture(index=1):
    batch_id = UUID(int=index)
    artifact_id = UUID(int=index + 10)
    digest = DIGEST if index == 1 else f"{index:064x}"
    key = file_idempotency_key(SENDER, digest)
    return RemittanceBatch(
        batch_id=batch_id,
        contract_version="1.0",
        provenance=SourceProvenance(
            source_format="X12_835_5010",
            source_file_id=UUID(int=index + 20),
            artifact=ProtectedArtifactRef(
                artifact_id=artifact_id,
                storage_key="opaque/artifact",
                content_sha256=digest,
                access_policy_id="restricted",
                retention_policy_id="retention-v1",
            ),
            source_received_at=NOW,
            ingested_at=NOW,
            parser_name="contract-import",
            parser_version="1",
            implementation_guide="005010X221A1",
            ruleset_name="contract-validation",
            ruleset_version="1",
        ),
        ingestion=IngestionOutcome(
            disposition="ACCEPTED",
            idempotency=IdempotencyIdentity(
                idempotency_key=key,
                identity_algorithm="file-delivery-v1",
                source_file_hash=digest,
            ),
            recorded_at=NOW,
        ),
        validation=ValidationResult(
            status="VALID", ruleset_name="contract-validation", ruleset_version="1"
        ),
        transactions=(),
    )


class FakeSession:
    def __init__(self, existing=None, adjudications=()):
        self.existing = existing
        self.adjudications = list(adjudications)
        self.added = []
        self.flushed = False
        self.flush_calls = []
        self._flushed_added_count = 0
        self.executed = []

    def scalar(self, _query):
        return self.existing

    def begin_nested(self):
        return nullcontext()

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        return None

    def scalars(self, _query):
        class Result:
            def all(inner_self):
                return self.adjudications

        return Result()

    def add(self, value):
        self.added.append(value)

    def flush(self):
        self.flushed = True
        pending = tuple(self.added[self._flushed_added_count:])
        self.flush_calls.append(pending)
        self._flushed_added_count = len(self.added)


def test_contract_persistence_is_sender_scoped_and_preserves_immutable_payload():
    db = FakeSession()
    batch = batch_fixture()
    row = persist_validated_batch(
        db,
        batch=batch,
        sender_id=SENDER,
        artifact_metadata=batch.provenance.artifact.model_dump(mode="json"),
    )
    assert row.batch_id == batch.batch_id
    assert row.idempotency_key == file_idempotency_key(SENDER, DIGEST)
    assert row.contract_payload["contract_version"] == "1.0"
    assert len(db.added) == 1
    assert db.flushed


def test_persistence_flushes_batch_and_transaction_parents_before_adjudication_children():
    batch = correction_batch(
        7,
        [
            _event("ordered-original", "ORIGINAL", "ACTIVE"),
            _event("ordered-original-2", "ORIGINAL", "ACTIVE"),
        ],
    )
    db = FakeSession()

    persisted_batch = persist_validated_batch(
        db,
        batch=batch,
        sender_id=SENDER,
        artifact_metadata={},
    )

    assert [[type(row) for row in rows] for rows in db.flush_calls] == [
        [RemittanceBatchRecord],
        [RemittanceTransactionRecord],
        [RemittanceAdjudicationRecord, RemittanceAdjudicationRecord],
    ]
    transaction_row = next(
        row for row in db.added if isinstance(row, RemittanceTransactionRecord)
    )
    adjudication_rows = [
        row for row in db.added if isinstance(row, RemittanceAdjudicationRecord)
    ]
    assert persisted_batch.batch_id == batch.batch_id
    assert transaction_row.transaction_id == batch.transactions[0].transaction_id
    assert transaction_row.batch_id == persisted_batch.batch_id
    assert len(adjudication_rows) == 2
    assert all(row.record_id is not None for row in adjudication_rows)
    assert all(row.batch_id == persisted_batch.batch_id for row in adjudication_rows)
    assert all(row.transaction_id == transaction_row.transaction_id for row in adjudication_rows)


def test_same_sender_and_content_returns_duplicate_reference():
    prior = SimpleNamespace(batch_id=UUID("00000000-0000-4000-8000-000000000099"))
    with pytest.raises(DuplicateRemittanceError) as error:
        persist_validated_batch(
            FakeSession(existing=prior),
            batch=batch_fixture(),
            sender_id=SENDER,
            artifact_metadata={},
        )
    assert error.value.batch_id == prior.batch_id


def _source_ref(transaction_id: UUID, ordinal: int) -> SourceSegmentRef:
    return SourceSegmentRef(
        artifact_id=UUID(int=900),
        transaction_control_number=str(transaction_id.int),
        scope="CLAIM",
        segment_id="CLP",
        segment_ordinal=ordinal,
        raw_value=f"claim-{ordinal}",
    )


def correction_batch(index: int, events: list[dict]) -> RemittanceBatch:
    transaction_id = UUID(int=1000 + index)
    claims = []
    for ordinal, event in enumerate(events, start=1):
        ref = _source_ref(transaction_id, ordinal)
        lineage = CorrectionLineage(
            event_type=event["event_type"],
            chain_state=event["chain_state"],
            raw_clp_status_code=f"raw-{event['id']}",
            source_refs=(ref,),
            predecessor_event_ids=tuple(event.get("predecessors", ())),
            reverses_adjudication_id=event.get("reverses"),
            replaces_adjudication_id=event.get("replaces"),
            link_ruleset_version="lineage-v1" if event.get("predecessors") or event["chain_state"] in {"REVERSED", "SUPERSEDED"} else None,
            link_evidence_refs=(ref,) if event.get("predecessors") or event["chain_state"] in {"REVERSED", "SUPERSEDED"} else (),
        )
        claims.append(RemittanceClaimAdjudication(
            adjudication_id=event["id"],
            transaction_id=transaction_id,
            claim_status_code=f"status-{event['id']}",
            lineage=lineage,
            source_refs=(ref,),
        ))
    transaction = PaymentTransaction(
        transaction_id=transaction_id,
        transaction_control_number=str(index),
        payment_amount=None,
        claims=tuple(claims),
        source_refs=(),
    )
    return batch_fixture(index).model_copy(update={"transactions": (transaction,)})


def _event(event_id, event_type, chain_state, *, predecessors=(), reverses=None, replaces=None):
    return {
        "id": event_id,
        "event_type": event_type,
        "chain_state": chain_state,
        "predecessors": predecessors,
        "reverses": reverses,
        "replaces": replaces,
    }


def test_persistence_accepts_same_batch_correction_fixture_append_only():
    batch = correction_batch(2, [
        _event("original", "ORIGINAL", "REVERSED"),
        _event("reversal", "REVERSAL", "SUPERSEDED", predecessors=("original",), reverses="original"),
        _event("replacement", "REPLACEMENT", "ACTIVE", predecessors=("reversal",), replaces="reversal"),
    ])
    db = FakeSession()

    persisted = persist_validated_batch(
        db,
        batch=batch,
        sender_id=SENDER,
        artifact_metadata={},
    )

    assert persisted.correction_lineage["status"] == "VALIDATED"
    assert len(db.executed) == 1
    assert "pg_advisory_xact_lock" in str(db.executed[0][0])
    adjudications = [row for row in db.added if isinstance(row, RemittanceAdjudicationRecord)]
    assert [row.adjudication_id for row in adjudications] == ["original", "reversal", "replacement"]
    assert adjudications[0].evidence_payload["lineage"]["chain_state"] == "REVERSED"
    assert adjudications[1].evidence_payload["lineage"]["chain_state"] == "SUPERSEDED"
    assert adjudications[2].evidence_payload["lineage"]["chain_state"] == "ACTIVE"
    assert not any(isinstance(row, RemittanceReconciliationRecord) for row in db.added)


def test_persistence_keeps_out_of_order_event_pending_then_resolves_across_batches():
    reversal_batch = correction_batch(2, [
        _event("cross-reversal", "REVERSAL", "ACTIVE", predecessors=("cross-original",), reverses="cross-original"),
    ])
    first_db = FakeSession()
    reversal_record = persist_validated_batch(
        first_db,
        batch=reversal_batch,
        sender_id=SENDER,
        artifact_metadata={},
    )
    saved_reversal = next(row for row in first_db.added if isinstance(row, RemittanceAdjudicationRecord))
    saved_payload = saved_reversal.evidence_payload.copy()
    assert reversal_record.correction_lineage["status"] == "PENDING"

    original_batch = correction_batch(3, [
        _event("cross-original", "ORIGINAL", "REVERSED"),
    ])
    later_db = FakeSession(adjudications=[saved_reversal])
    resolved = persist_validated_batch(
        later_db,
        batch=original_batch,
        sender_id=SENDER,
        artifact_metadata={},
    )

    assert resolved.correction_lineage["status"] == "VALIDATED"
    assert saved_reversal.evidence_payload == saved_payload
    assert next(row for row in later_db.added if isinstance(row, RemittanceAdjudicationRecord)).adjudication_id == "cross-original"


def test_persistence_rejects_duplicate_identifier_but_retry_is_idempotent():
    duplicate_row = SimpleNamespace(
        batch_id=UUID(int=88),
        adjudication_id="duplicate-id",
        evidence_payload={"lineage": {"event_type": "ORIGINAL", "chain_state": "ACTIVE", "predecessor_event_ids": []}},
    )
    duplicate_batch = correction_batch(4, [_event("duplicate-id", "ORIGINAL", "ACTIVE")])
    with pytest.raises(CorrectionLineageConflict):
        persist_validated_batch(
            FakeSession(adjudications=[duplicate_row]),
            batch=duplicate_batch,
            sender_id=SENDER,
            artifact_metadata={},
        )

    prior_batch = SimpleNamespace(batch_id=UUID(int=99))
    retry_db = FakeSession(existing=prior_batch)
    with pytest.raises(DuplicateRemittanceError) as error:
        persist_validated_batch(
            retry_db,
            batch=duplicate_batch,
            sender_id=SENDER,
            artifact_metadata={},
        )
    assert error.value.batch_id == prior_batch.batch_id
    assert retry_db.added == []


def test_invalid_cross_batch_transition_rejects_only_related_incoming_chain():
    active_parent = SimpleNamespace(
        batch_id=UUID(int=90),
        adjudication_id="active-parent",
        evidence_payload={"lineage": {
            "event_type": "ORIGINAL", "chain_state": "ACTIVE",
            "predecessor_event_ids": [],
        }},
    )
    unrelated_pending = SimpleNamespace(
        batch_id=UUID(int=91),
        adjudication_id="unrelated-pending",
        evidence_payload={"lineage": {
            "event_type": "ORIGINAL", "chain_state": "REVERSED",
            "predecessor_event_ids": [], "link_ruleset_version": "lineage-v1",
            "link_evidence_refs": [{"segment_id": "CLP", "segment_ordinal": 1}],
        }},
    )
    incoming = correction_batch(5, [
        _event("bad-reversal", "REVERSAL", "ACTIVE", predecessors=("active-parent",), reverses="active-parent"),
    ])
    db = FakeSession(adjudications=[active_parent, unrelated_pending])

    with pytest.raises(CorrectionLineageConflict) as error:
        persist_validated_batch(
            db,
            batch=incoming,
            sender_id=SENDER,
            artifact_metadata={},
        )

    assert any(item["code"] == "INVALID_REVERSAL_TRANSITION" for item in error.value.findings)
    assert len(db.adjudications) == 2
    assert [row.adjudication_id for row in db.adjudications] == ["active-parent", "unrelated-pending"]


def test_explicit_reconciliation_appends_new_version_without_mutating_prior_snapshot():
    from backend.app.modules.provider_preidr.schemas.remittance import (
        PaymentTransaction,
    )

    transaction_id = UUID(int=7001)
    batch_id = UUID(int=7002)
    artifact_id = UUID(int=7003)
    ref = SourceSegmentRef(
        artifact_id=artifact_id,
        transaction_control_number="0001",
        scope="TRANSACTION",
        segment_id="BPR",
        segment_ordinal=1,
        raw_value="10.00",
    )
    currency = CurrencyEvidence(
        currency="USD", basis="EXPLICIT_SOURCE", source_refs=(ref,),
        ruleset_name="test", ruleset_version="v1",
    )
    payment = MoneyEvidence(
        amount=Decimal("10.00"), currency="USD", currency_evidence=currency,
        basis="REPORTED", source_ref=ref, raw_value="10.00",
    )
    tx = PaymentTransaction(
        transaction_id=transaction_id, transaction_control_number="0001",
        payment_amount=payment, claims=(), provider_adjustments=(), source_refs=(ref,),
    )
    transaction_row = SimpleNamespace(
        transaction_id=transaction_id, batch_id=batch_id,
        evidence_payload=tx.model_dump(mode="json"),
    )
    batch_row = SimpleNamespace(
        batch_id=batch_id, contract_payload={"validation": {"status": "VALID"}},
    )
    prior_payload = {"status": "INCOMPLETE", "input_evidence_sha256": "prior"}
    prior = SimpleNamespace(evidence_payload=prior_payload)

    class ReconciliationSession(FakeSession):
        def __init__(self):
            super().__init__()
            self.rows = {UUID(int=7004): prior}

        def get(self, model, key):
            if model is RemittanceTransactionRecord:
                return transaction_row if key == transaction_id else None
            if model is RemittanceBatchRecord:
                return batch_row if key == batch_id else None
            if model is RemittanceReconciliationRecord:
                return self.rows.get(key)
            return None

    db = ReconciliationSession()
    first = persist_transaction_reconciliation(db, transaction_id=transaction_id)
    assert first is not prior
    assert first.evidence_payload["input_evidence_sha256"] != "prior"
    assert prior.evidence_payload == prior_payload
    assert first in db.added

    # An identical explicit retry returns the same immutable result instead of
    # adding a duplicate record.
    db.rows[first.reconciliation_id] = first
    second = persist_transaction_reconciliation(db, transaction_id=transaction_id)
    assert second is first
    assert prior.evidence_payload == prior_payload
