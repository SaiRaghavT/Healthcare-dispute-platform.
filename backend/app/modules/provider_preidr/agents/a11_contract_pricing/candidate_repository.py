"""Tenant-scoped persistence for A11 candidate review records."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Iterable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.contract_pricing import (
    ContractPricingCandidateRecord,
)
from backend.app.modules.provider_preidr.agents.a11_contract_pricing.schemas import (
    PricingCandidateReviewStatus,
    PricingTermCandidate,
)


class ContractPricingCandidateRepository:
    """Uses the caller's transaction; it never commits or rolls it back."""

    def __init__(self, db: Session, organization_id: UUID):
        self.db = db
        self.organization_id = organization_id

    @staticmethod
    def _fingerprint(candidate: PricingTermCandidate, source_hash: str) -> str:
        identity = {
            "candidate": candidate.model_dump(
                mode="json",
                exclude={
                    "candidate_id",
                    "review_status",
                    "extraction_method",
                    "extraction_confidence",
                    "extraction_provider",
                    "extraction_model",
                    "extraction_prompt_version",
                },
            ),
            "source_document_hash": source_hash.lower(),
        }
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def persist_candidates(
        self,
        *,
        dispute_id: UUID,
        candidates: Iterable[PricingTermCandidate],
        source_hashes: dict[UUID, str],
    ) -> list[PricingTermCandidate]:
        persisted: list[PricingTermCandidate] = []
        for candidate in candidates:
            source_hash = source_hashes.get(candidate.document_id)
            if not source_hash:
                raise ValueError(
                    f"Candidate source document {candidate.document_id} has no SHA-256 checksum."
                )
            fingerprint = self._fingerprint(candidate, source_hash)
            insert_values = {
                "candidate_id": uuid4(),
                "organization_id": self.organization_id,
                "dispute_id": dispute_id,
                "document_id": candidate.document_id,
                "source_document_hash": source_hash,
                "candidate_fingerprint": fingerprint,
                "candidate_data": candidate.model_dump(mode="json", exclude={"candidate_id", "review_status"}),
                "review_status": "PENDING_REVIEW",
            }
            stmt = (
                insert(ContractPricingCandidateRecord)
                .values(**insert_values)
                .on_conflict_do_nothing(
                    constraint="uq_a11_candidate_scope_fingerprint"
                )
            )
            self.db.execute(stmt)
            record = self.db.execute(
                select(ContractPricingCandidateRecord).where(
                    ContractPricingCandidateRecord.organization_id == self.organization_id,
                    ContractPricingCandidateRecord.dispute_id == dispute_id,
                    ContractPricingCandidateRecord.candidate_fingerprint == fingerprint,
                )
            ).scalar_one()
            persisted.append(
                PricingTermCandidate.model_validate(record.candidate_data).model_copy(
                    update={
                        "candidate_id": record.candidate_id,
                        "review_status": PricingCandidateReviewStatus(record.review_status),
                    }
                )
            )
        return persisted

    def mark_stale_candidates(
        self,
        *,
        dispute_id: UUID,
        current_source_hashes: dict[UUID, str],
    ) -> int:
        """Stale pending candidates whose source is no longer current/in scope."""
        records = self.db.execute(
            select(ContractPricingCandidateRecord)
            .where(
                ContractPricingCandidateRecord.organization_id == self.organization_id,
                ContractPricingCandidateRecord.dispute_id == dispute_id,
                ContractPricingCandidateRecord.review_status == "PENDING_REVIEW",
            )
            .with_for_update()
        ).scalars().all()

        now = datetime.now(timezone.utc)
        stale_count = 0
        for record in records:
            current_hash = current_source_hashes.get(record.document_id)
            if (
                current_hash is None
                or current_hash.lower() != record.source_document_hash.lower()
            ):
                record.review_status = "STALE"
                record.updated_at = now
                stale_count += 1

        if stale_count:
            self.db.flush()
        return stale_count

    def list_candidates(
        self, *, dispute_id: UUID, review_status: str | None = None
    ) -> list[ContractPricingCandidateRecord]:
        stmt = select(ContractPricingCandidateRecord).where(
            ContractPricingCandidateRecord.organization_id == self.organization_id,
            ContractPricingCandidateRecord.dispute_id == dispute_id,
        )
        if review_status is not None:
            stmt = stmt.where(
                ContractPricingCandidateRecord.review_status == review_status
            )
        return list(
            self.db.execute(
                stmt.order_by(ContractPricingCandidateRecord.created_at.desc())
            ).scalars().all()
        )

    def get_candidate_for_update(
        self, *, dispute_id: UUID, candidate_id: UUID
    ) -> ContractPricingCandidateRecord | None:
        return self.db.execute(
            select(ContractPricingCandidateRecord)
            .where(
                ContractPricingCandidateRecord.candidate_id == candidate_id,
                ContractPricingCandidateRecord.organization_id == self.organization_id,
                ContractPricingCandidateRecord.dispute_id == dispute_id,
            )
            .with_for_update()
        ).scalar_one_or_none()

    def mark_verified(
        self,
        record: ContractPricingCandidateRecord,
        *,
        reviewer_id: UUID,
        benchmark_id: UUID,
        benchmark_version: int,
    ) -> None:
        if record.review_status != "PENDING_REVIEW":
            raise ValueError("Only pending candidates can be verified.")
        record.review_status = "VERIFIED"
        record.reviewed_by = reviewer_id
        record.reviewed_at = datetime.now(timezone.utc)
        record.benchmark_id = benchmark_id
        record.benchmark_version = benchmark_version
        record.updated_at = record.reviewed_at
        self.db.flush()

    def mark_rejected(
        self, record: ContractPricingCandidateRecord, *, reviewer_id: UUID
    ) -> None:
        if record.review_status != "PENDING_REVIEW":
            raise ValueError("Only pending candidates can be rejected.")
        record.review_status = "REJECTED"
        record.reviewed_by = reviewer_id
        record.reviewed_at = datetime.now(timezone.utc)
        record.updated_at = record.reviewed_at
        self.db.flush()
