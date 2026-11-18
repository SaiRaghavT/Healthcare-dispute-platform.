"""Database-free regression for the normalized remittance evidence lifecycle."""

from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid5
import hashlib

from backend.app.modules.provider_preidr.models.remittance import (
    RemittanceAdjudicationRecord,
    RemittanceBatchRecord,
    RemittanceReconciliationRecord,
    RemittanceTransactionRecord,
)
from backend.app.modules.provider_preidr.schemas.remittance import (
    CorrectionLineage,
    CurrencyEvidence,
    IdempotencyIdentity,
    MoneyEvidence,
    PaymentTransaction,
    ProviderLevelAdjustment,
    ProtectedArtifactRef,
    RemittanceClaimAdjudication,
    SourceSegmentRef,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_identity import (
    file_idempotency_key,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    persist_transaction_reconciliation,
    persist_validated_batch,
)
from tests.unit.provider_preidr.test_remittance_persistence import (
    SENDER,
    batch_fixture,
)


X12 = b"ISA*00*          *00*          *ZZ*SENDER          *ZZ*RECEIVER        *260101*1200*^*00501*000000001*0*T*:~"
SOURCE_ID = UUID(int=9400)
ARTIFACT_NAMESPACE = UUID("7a5bbd29-3e12-5d23-9242-7d8a8c23af41")


class _MemoryArtifactStore:
    """Isolated artifact fixture; filesystem permissions are tested separately."""

    def __init__(self):
        self.contents = {}

    def store(self, content, *, filename):
        digest = hashlib.sha256(content).hexdigest()
        artifact = ProtectedArtifactRef(
            artifact_id=uuid5(ARTIFACT_NAMESPACE, digest),
            storage_key=f"{digest[:2]}/{digest}.x12",
            content_sha256=digest,
            access_policy_id="test-only",
            retention_policy_id="test-only",
        )
        self.contents[artifact.artifact_id] = bytes(content)
        return artifact

    def read(self, artifact):
        return self.contents[artifact.artifact_id]


def _money(value, artifact_id, transaction_control, segment, ordinal, scope):
    ref = SourceSegmentRef(
        artifact_id=artifact_id,
        transaction_control_number=transaction_control,
        scope=scope,
        segment_id=segment,
        segment_ordinal=ordinal,
        raw_value=str(value),
    )
    currency = CurrencyEvidence(
        currency="USD", basis="EXPLICIT_SOURCE", source_refs=(ref,),
        ruleset_name="lifecycle-test", ruleset_version="v1",
    )
    return MoneyEvidence(
        amount=Decimal(str(value)), currency="USD", currency_evidence=currency,
        basis="REPORTED", source_ref=ref, raw_value=str(value),
    ), ref


def _claim(event_id, event_type, state, transaction_id, artifact_id, paid, ordinal,
           *, predecessors=(), reverses=None, replaces=None):
    amount, ref = _money(paid, artifact_id, "0001", "CLP", ordinal, "CLAIM")
    lineage = CorrectionLineage(
        event_type=event_type,
        chain_state=state,
        raw_clp_status_code=f"status-{event_id}",
        source_refs=(ref,),
        predecessor_event_ids=tuple(predecessors),
        reverses_adjudication_id=reverses,
        replaces_adjudication_id=replaces,
        link_ruleset_version="lineage-v1" if predecessors or state in {"REVERSED", "SUPERSEDED"} else None,
        link_evidence_refs=(ref,) if predecessors or state in {"REVERSED", "SUPERSEDED"} else (),
    )
    return RemittanceClaimAdjudication(
        adjudication_id=event_id,
        transaction_id=transaction_id,
        claim_status_code="1",
        payer_paid_amount=amount,
        lineage=lineage,
        source_refs=(ref,),
    )


def _batch(index, artifact, transaction):
    base = batch_fixture(index)
    provenance = base.provenance.model_copy(update={
        "source_file_id": artifact.artifact_id,
        "artifact": artifact,
    })
    identity = IdempotencyIdentity(
        idempotency_key=file_idempotency_key(SENDER, artifact.content_sha256),
        identity_algorithm="file-delivery-v1",
        source_file_hash=artifact.content_sha256,
    )
    ingestion = base.ingestion.model_copy(update={"idempotency": identity})
    return base.model_copy(update={
        "provenance": provenance,
        "ingestion": ingestion,
        "transactions": (transaction,),
    })


class _BatchSession:
    def __init__(self, prior_adjudications=()):
        self.adjudications = list(prior_adjudications)
        self.added = []

    def execute(self, _statement, _params=None):
        return None

    def scalar(self, _statement):
        return None

    def scalars(self, _statement):
        return SimpleNamespace(all=lambda: self.adjudications)

    def begin_nested(self):
        return nullcontext()

    def add(self, row):
        self.added.append(row)

    def flush(self):
        pass


def _exercise_normalized_lifecycle(tmp_path):
    store = tmp_path
    artifact_original = store.store(X12, filename="original.835")
    artifact_correction = store.store(X12 + b"CORRECTION", filename="correction.x12")

    original_tx_id = UUID(int=9401)
    correction_tx_id = UUID(int=9402)
    original = _claim(
        "original", "ORIGINAL", "REVERSED", original_tx_id,
        artifact_original.artifact_id, "90.00", 1,
    )
    original_bpr, original_ref = _money(
        "90.00", artifact_original.artifact_id, "0001", "BPR", 1, "TRANSACTION"
    )
    original_tx = PaymentTransaction(
        transaction_id=original_tx_id,
        transaction_control_number="0001",
        payment_amount=original_bpr,
        claims=(original,), provider_adjustments=(), source_refs=(original_ref,),
    )
    original_batch = _batch(9403, artifact_original, original_tx)
    first_session = _BatchSession()
    persisted_original_batch = persist_validated_batch(
        first_session, batch=original_batch, sender_id=SENDER,
        artifact_metadata=artifact_original.model_dump(mode="json"),
    )
    original_row = next(row for row in first_session.added if isinstance(row, RemittanceAdjudicationRecord))
    transaction_original_row = next(row for row in first_session.added if isinstance(row, RemittanceTransactionRecord))
    assert persisted_original_batch.correction_lineage["status"] == "PENDING"
    assert not any(isinstance(row, RemittanceReconciliationRecord) for row in first_session.added)
    assert store.read(artifact_original) == X12

    reversal = _claim(
        "reversal", "REVERSAL", "SUPERSEDED", correction_tx_id,
        artifact_correction.artifact_id, "110.00", 2,
        predecessors=("original",), reverses="original",
    )
    replacement = _claim(
        "replacement", "REPLACEMENT", "ACTIVE", correction_tx_id,
        artifact_correction.artifact_id, "100.00", 3,
        predecessors=("reversal",), replaces="reversal",
    )
    correction_bpr, correction_bpr_ref = _money(
        "75.00", artifact_correction.artifact_id, "0001", "BPR", 1, "TRANSACTION"
    )
    plb, plb_ref = _money(
        "-25.00", artifact_correction.artifact_id, "0001", "PLB", 4, "PROVIDER"
    )
    adjustment = ProviderLevelAdjustment(
        provider_adjustment_id="plb-1", reason_code="WO", reference_id="ref-1",
        amount=plb, source_refs=(plb_ref,),
    )
    correction_tx = PaymentTransaction(
        transaction_id=correction_tx_id,
        transaction_control_number="0001",
        payment_amount=correction_bpr,
        claims=(reversal, replacement),
        provider_adjustments=(adjustment,),
        source_refs=(correction_bpr_ref,),
    )
    correction_batch = _batch(9404, artifact_correction, correction_tx)
    second_session = _BatchSession([original_row])
    persisted_correction_batch = persist_validated_batch(
        second_session, batch=correction_batch, sender_id=SENDER,
        artifact_metadata=artifact_correction.model_dump(mode="json"),
    )
    correction_rows = [row for row in second_session.added if isinstance(row, RemittanceAdjudicationRecord)]
    assert persisted_correction_batch.correction_lineage["status"] == "VALIDATED"
    assert [row.adjudication_id for row in correction_rows] == ["reversal", "replacement"]
    assert original_row.evidence_payload["lineage"]["chain_state"] == "REVERSED"

    all_adjudications = [original_row, *correction_rows]
    batch_records = {
        original_batch.batch_id: SimpleNamespace(
            batch_id=original_batch.batch_id,
            artifact_id=artifact_original.artifact_id,
            source_file_sha256=artifact_original.content_sha256,
            contract_payload=original_batch.model_dump(mode="json"),
        ),
        correction_batch.batch_id: SimpleNamespace(
            batch_id=correction_batch.batch_id,
            artifact_id=artifact_correction.artifact_id,
            source_file_sha256=artifact_correction.content_sha256,
            contract_payload=correction_batch.model_dump(mode="json"),
        ),
    }
    transactions = {original_tx_id: transaction_original_row}
    transactions.update({row.transaction_id: row for row in second_session.added if isinstance(row, RemittanceTransactionRecord)})
    reconciliation_rows = {}

    class _ReconciliationSession:
        def execute(self, _statement, _params=None):
            return None

        def get(self, model, key):
            if model is RemittanceTransactionRecord:
                return transactions.get(key)
            if model is RemittanceBatchRecord:
                return batch_records.get(key)
            if model is RemittanceReconciliationRecord:
                return reconciliation_rows.get(key)
            return None

        def scalars(self, _statement):
            return SimpleNamespace(all=lambda: all_adjudications)

        def add(self, row):
            reconciliation_rows[row.reconciliation_id] = row

        def flush(self):
            pass

    reconciliation_db = _ReconciliationSession()
    reconciliation = persist_transaction_reconciliation(
        reconciliation_db, transaction_id=correction_tx_id
    )
    assert reconciliation.evidence_payload["status"] == "BALANCED"
    assert reconciliation.evidence_payload["bpr_amount"] == "75.00"
    assert reconciliation.evidence_payload["aggregate_clp_paid_amount"] == "100.00"
    assert reconciliation.evidence_payload["aggregate_plb_amount"] == "-25.00"
    assert persist_transaction_reconciliation(
        reconciliation_db, transaction_id=correction_tx_id
    ) is reconciliation

    decisions = []
    for record in all_adjudications:
        decisions.append(SimpleNamespace(
            status="MATCHED",
            ruleset_version="match-v1",
            decision_payload={"result": {
                "target": {"source_type": "STAGED", "claim_intake_id": str(SOURCE_ID)},
                "evidence": [],
            }},
        ))

    class _A02Session:
        def scalar(self, _statement):
            return None

        def execute(self, _statement):
            return SimpleNamespace(all=lambda: list(zip(all_adjudications, decisions)))

        def scalars(self, statement):
            entity = statement.column_descriptions[0]["entity"]
            if entity is RemittanceAdjudicationRecord:
                rows = all_adjudications
            elif entity is RemittanceReconciliationRecord:
                rows = [reconciliation]
            else:
                rows = []
            return SimpleNamespace(all=lambda: rows)

        def get(self, model, key):
            if model is RemittanceBatchRecord:
                return batch_records.get(key)
            if model is RemittanceTransactionRecord:
                return transactions.get(key)
            return None

    section = accepted_remittance_snapshot(
        _A02Session(), source_type="STAGED", source_id=SOURCE_ID
    )
    assert [item["adjudication"]["adjudication_id"] for item in section["adjudications"]] == [
        "original", "replacement", "reversal",
    ]
    assert [item["adjudication"]["adjudication_id"] for item in section["active_adjudications"]] == [
        "replacement",
    ]
    assert {item["adjudication_id"] for item in section["excluded_evidence"]} == {"original", "reversal"}


def test_normalized_lifecycle_uploads_persists_corrects_reconciles_and_projects_a02():
    _exercise_normalized_lifecycle(_MemoryArtifactStore())
