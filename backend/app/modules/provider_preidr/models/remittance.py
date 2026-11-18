"""Append-only storage for validated Contract v1.0 remittance evidence."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class RemittanceArtifactRecord(Base):
    __tablename__ = "provider_preidr_remittance_artifact"
    __table_args__ = (
        UniqueConstraint("content_sha256", name="uq_remittance_artifact_content_hash"),
        Index("idx_remittance_artifact_created", "created_at"),
        {"schema": "public"},
    )

    artifact_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(128), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    access_policy_id: Mapped[str] = mapped_column(String(100), nullable=False)
    retention_policy_id: Mapped[str] = mapped_column(String(100), nullable=False)
    uploaded_by_client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RemittanceBatchRecord(Base):
    __tablename__ = "provider_preidr_remittance_batch"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_remittance_batch_idempotency"),
        Index("idx_remittance_batch_received", "received_at"),
        {"schema": "public"},
    )

    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    artifact_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_artifact.artifact_id", ondelete="RESTRICT"), nullable=False)
    sender_id: Mapped[str] = mapped_column(String(255), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(512), nullable=False)
    source_file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_metadata: Mapped[dict] = mapped_column(JSONB, nullable=False)
    contract_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RemittanceTransactionRecord(Base):
    __tablename__ = "provider_preidr_remittance_transaction"
    __table_args__ = (
        UniqueConstraint("batch_id", "group_control_number", "transaction_control_number", name="uq_remittance_transaction_control"),
        Index("idx_remittance_transaction_batch", "batch_id"),
        {"schema": "public"},
    )

    transaction_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False)
    group_control_number: Mapped[str] = mapped_column(String(32), nullable=False)
    transaction_control_number: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class RemittanceAdjudicationRecord(Base):
    __tablename__ = "provider_preidr_remittance_adjudication"
    __table_args__ = (
        UniqueConstraint("transaction_id", "adjudication_id", name="uq_remittance_adjudication_identity"),
        Index("idx_remittance_adjudication_control", "payer_claim_control_number"),
        Index("idx_remittance_adjudication_provider_claim", "provider_claim_identifier"),
        {"schema": "public"},
    )

    record_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False)
    transaction_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_transaction.transaction_id", ondelete="RESTRICT"), nullable=False)
    adjudication_id: Mapped[str] = mapped_column(String(255), nullable=False)
    payer_identifier: Mapped[str | None] = mapped_column(String(255))
    payer_claim_control_number: Mapped[str | None] = mapped_column(String(255))
    provider_claim_identifier: Mapped[str | None] = mapped_column(String(255))
    evidence_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class RemittanceReconciliationRecord(Base):
    __tablename__ = "provider_preidr_remittance_reconciliation"
    __table_args__ = (
        UniqueConstraint("reconciliation_id", name="uq_remittance_reconciliation_identity"),
        Index("idx_remittance_reconciliation_transaction", "transaction_id"),
        {"schema": "public"},
    )

    reconciliation_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False)
    transaction_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_transaction.transaction_id", ondelete="RESTRICT"), nullable=False)
    evidence_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)


class RemittanceMatchDecisionRecord(Base):
    __tablename__ = "provider_preidr_remittance_match_decision"
    __table_args__ = (
        UniqueConstraint("adjudication_record_id", "decision_number", name="uq_remittance_match_decision_number"),
        Index("idx_remittance_match_latest", "adjudication_record_id", "decision_number"),
        {"schema": "public"},
    )

    decision_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    adjudication_record_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_adjudication.record_id", ondelete="RESTRICT"), nullable=False)
    decision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    decision_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RemittanceReviewerResolutionRecord(Base):
    __tablename__ = "provider_preidr_remittance_resolution"
    __table_args__ = (
        UniqueConstraint("resolution_id", name="uq_remittance_resolution_identity"),
        Index("idx_remittance_resolution_adjudication", "adjudication_record_id", "created_at"),
        {"schema": "public"},
    )

    resolution_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    adjudication_record_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_adjudication.record_id", ondelete="RESTRICT"), nullable=False)
    authenticated_client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    asserted_reviewer_id: Mapped[str] = mapped_column(String(255), nullable=False)
    resolution_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RemittanceBatchReviewRecord(Base):
    """Append-only, authenticated approval bound to a batch validation snapshot."""
    __tablename__ = "provider_preidr_remittance_batch_review"
    __table_args__ = (
        UniqueConstraint("batch_id", "validation_fingerprint", name="uq_remittance_batch_review_snapshot"),
        Index("idx_remittance_batch_review_latest", "batch_id", "created_at"),
        {"schema": "public"},
    )

    review_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False)
    authenticated_client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    validation_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _immutable_evidence(mapper, connection, target) -> None:
    raise ValueError("Remittance source evidence is immutable; append a new evidence version.")


from sqlalchemy import event

for _model in (
    RemittanceArtifactRecord,
    RemittanceBatchRecord,
    RemittanceTransactionRecord,
    RemittanceAdjudicationRecord,
    RemittanceReconciliationRecord,
    RemittanceMatchDecisionRecord,
    RemittanceReviewerResolutionRecord,
    RemittanceBatchReviewRecord,
):
    event.listen(_model, "before_update", _immutable_evidence)
    event.listen(_model, "before_delete", _immutable_evidence)
