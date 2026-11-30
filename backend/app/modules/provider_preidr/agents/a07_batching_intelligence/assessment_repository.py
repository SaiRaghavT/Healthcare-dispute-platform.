"""Persistence and repository layer for Agent A07 — Batching Intelligence.

Manages storage, retrieval, immutable history, and reviewer decisions
with strict tenant isolation, supporting both SQLAlchemy PostgreSQL persistence
and in-memory test caching.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchAssessmentResult,
    HumanReviewStatus,
)
from backend.app.modules.provider_preidr.models.batch_assessment import BatchAssessmentRecord

logger = logging.getLogger(__name__)


def compute_batch_input_hash(assessment: BatchAssessmentResult) -> str:
    """Compute deterministic SHA256 hash of claims and rule parameters for idempotency."""
    claims_digest = [
        {
            "batch_id": b.proposed_batch_id,
            "claims": sorted(b.claim_ids),
            "lines": sorted(b.line_item_ids),
            "pathway": b.similarity_pathway.value if hasattr(b.similarity_pathway, "value") else str(b.similarity_pathway),
        }
        for b in assessment.proposed_batches
    ]
    raw_payload = {
        "tenant_id": assessment.tenant_id,
        "run_id": assessment.generation_run_id,
        "framework": assessment.governing_framework.value if hasattr(assessment.governing_framework, "value") else str(assessment.governing_framework),
        "batches": claims_digest,
    }
    encoded = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class BatchAssessmentRepository:
    """Repository storing and querying batching assessments per tenant."""

    def __init__(self, db_session: Optional[Session] = None) -> None:
        self._db: Optional[Session] = db_session
        # In-memory tenant-isolated store (keyed by (tenant_id, assessment_id))
        self._memory_store: Dict[str, Dict[str, BatchAssessmentResult]] = {}

    def save_assessment(
        self, assessment: BatchAssessmentResult, db: Optional[Session] = None
    ) -> BatchAssessmentResult:
        """Persist a new batching assessment (to PostgreSQL if session provided, else in-memory)."""
        session = db or self._db
        input_hash = compute_batch_input_hash(assessment)

        # Always update memory store for fast lookups
        tenant_dict = self._memory_store.setdefault(assessment.tenant_id, {})
        tenant_dict[assessment.assessment_id] = assessment

        if session:
            try:
                try:
                    ass_uuid = UUID(assessment.assessment_id)
                except ValueError:
                    import uuid
                    ass_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, assessment.assessment_id)

                stmt = (
                    insert(BatchAssessmentRecord)
                    .values(
                        assessment_id=ass_uuid,
                        tenant_id=assessment.tenant_id,
                        generation_run_id=assessment.generation_run_id,
                        input_hash=input_hash,
                        governing_framework=(
                            assessment.governing_framework.value
                            if hasattr(assessment.governing_framework, "value")
                            else str(assessment.governing_framework)
                        ),
                        claims_evaluated=assessment.total_claims_evaluated,
                        lines_evaluated=assessment.total_lines_evaluated,
                        proposed_batches=[b.model_dump(mode="json") for b in assessment.proposed_batches],
                        incompatible_claims=[c.model_dump(mode="json") for c in assessment.incompatible_claims],
                        unassigned_line_items=assessment.unassigned_line_items,
                        llm_metadata=assessment.llm_metadata,
                        calculation_trace=assessment.calculation_trace,
                        human_review_status=(
                            assessment.human_review_status.value
                            if hasattr(assessment.human_review_status, "value")
                            else str(assessment.human_review_status)
                        ),
                        reviewer_decision=(
                            assessment.reviewer_decision.value
                            if assessment.reviewer_decision and hasattr(assessment.reviewer_decision, "value")
                            else assessment.reviewer_decision
                        ),
                        reviewer_notes=assessment.reviewer_notes,
                        reviewed_at=assessment.reviewed_at,
                        reviewed_by=assessment.reviewed_by,
                    )
                    .on_conflict_do_nothing(constraint="uq_a07_assessment_tenant_input")
                )
                session.execute(stmt)
                session.commit()
            except Exception as e:
                session.rollback()
                logger.warning(f"Could not persist batch assessment to PostgreSQL: {e}")

        logger.info(
            f"Saved A07 batch assessment {assessment.assessment_id} for tenant {assessment.tenant_id} "
            f"({len(assessment.proposed_batches)} proposed batches, input_hash={input_hash[:8]})."
        )
        return assessment

    def get_assessment(
        self, tenant_id: str, assessment_id: str, db: Optional[Session] = None
    ) -> Optional[BatchAssessmentResult]:
        """Retrieve an assessment by tenant and ID (enforces tenant isolation)."""
        session = db or self._db
        if session is None:
            return self._memory_store.get(tenant_id, {}).get(assessment_id)

        try:
            identifier = UUID(assessment_id)
        except ValueError:
            from uuid import NAMESPACE_DNS, uuid5

            identifier = uuid5(NAMESPACE_DNS, assessment_id)

        row = session.scalar(select(BatchAssessmentRecord).where(
            BatchAssessmentRecord.tenant_id == tenant_id,
            BatchAssessmentRecord.assessment_id == identifier,
        ))
        return self._from_row(row) if row else None

    @staticmethod
    def _from_row(row: BatchAssessmentRecord) -> BatchAssessmentResult:
        return BatchAssessmentResult.model_validate({
            "assessment_id": str(row.assessment_id),
            "tenant_id": row.tenant_id,
            "generation_run_id": row.generation_run_id,
            "created_at": row.created_at,
            "governing_framework": row.governing_framework,
            "total_claims_evaluated": row.claims_evaluated,
            "total_lines_evaluated": row.lines_evaluated,
            "proposed_batches": row.proposed_batches,
            "incompatible_claims": row.incompatible_claims,
            "unassigned_line_items": row.unassigned_line_items,
            "llm_metadata": row.llm_metadata,
            "calculation_trace": row.calculation_trace,
            "human_review_status": row.human_review_status,
            "reviewer_decision": row.reviewer_decision,
            "reviewer_notes": row.reviewer_notes,
            "reviewed_at": row.reviewed_at,
            "reviewed_by": row.reviewed_by,
        })

    def list_assessments(
        self, tenant_id: str, db: Optional[Session] = None
    ) -> List[BatchAssessmentResult]:
        """List tenant-scoped assessments from the configured store."""
        session = db or self._db
        if session is None:
            return list(self._memory_store.get(tenant_id, {}).values())
        rows = session.scalars(select(BatchAssessmentRecord).where(
            BatchAssessmentRecord.tenant_id == tenant_id,
        ).order_by(BatchAssessmentRecord.created_at.desc(), BatchAssessmentRecord.assessment_id))
        return [self._from_row(row) for row in rows]

    def record_human_review(
        self,
        tenant_id: str,
        assessment_id: str,
        decision: HumanReviewStatus,
        reviewer_notes: Optional[str] = None,
        reviewed_by: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> Optional[BatchAssessmentResult]:
        """Update reviewer confirmation/rejection on an assessment."""
        assessment = self.get_assessment(tenant_id, assessment_id, db=db)
        if not assessment:
            return None

        now = datetime.now(timezone.utc)
        assessment.human_review_status = decision
        assessment.reviewer_decision = decision
        assessment.reviewer_notes = reviewer_notes
        assessment.reviewed_at = now
        assessment.reviewed_by = reviewed_by
        for b in assessment.proposed_batches:
            b.human_review_status = decision
            b.reviewer_notes = reviewer_notes

        session = db or self._db
        if session:
            try:
                try:
                    ass_uuid = UUID(assessment_id)
                except ValueError:
                    import uuid
                    ass_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, assessment_id)

                row = session.execute(
                    select(BatchAssessmentRecord).where(
                        BatchAssessmentRecord.tenant_id == tenant_id,
                        BatchAssessmentRecord.assessment_id == ass_uuid,
                    )
                ).scalar_one_or_none()
                if row:
                    row.human_review_status = decision.value if hasattr(decision, "value") else str(decision)
                    row.reviewer_decision = decision.value if hasattr(decision, "value") else str(decision)
                    row.reviewer_notes = reviewer_notes
                    row.reviewed_at = now
                    row.reviewed_by = reviewed_by
                    session.commit()
            except Exception as e:
                session.rollback()
                logger.warning(f"Error updating reviewer decision in PostgreSQL: {e}")

        logger.info(
            f"Recorded review decision {decision.value} for assessment {assessment_id} (tenant {tenant_id})"
        )
        return assessment


# Global default instance
batch_assessment_repo = BatchAssessmentRepository()
batch_repository = batch_assessment_repo
