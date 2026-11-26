"""Persistence for A10 human review decisions."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceReadinessResponse,
)
from backend.app.modules.provider_preidr.models.evidence_readiness import (
    EvidenceReadinessReview,
)


class EvidenceReviewRepository:
    """Store append-only A10 review records using the caller's transaction."""

    def add_reviewed_findings(
        self,
        db: Session,
        *,
        response: EvidenceReadinessResponse,
        organization_id: UUID,
    ) -> list[EvidenceReadinessReview]:
        records: list[EvidenceReadinessReview] = []
        for finding in response.findings:
            if finding.reviewed_by is None or finding.reviewed_at is None:
                continue

            record = EvidenceReadinessReview(
                assessment_id=response.assessment_id,
                organization_id=organization_id,
                dispute_id=response.dispute_id,
                reviewer_user_id=finding.reviewed_by,
                stage=response.stage.value,
                checklist_version=response.checklist_version,
                requirement_code=finding.requirement_code,
                automated_status=(
                    finding.automated_status.value
                    if finding.automated_status is not None
                    else "REQUIRES_REVIEW"
                ),
                decision=finding.status.value,
                source_references=[
                    {
                        "document_id": str(reference.document_id),
                        "page_number": reference.page_number,
                        "chunk_id": reference.chunk_id,
                        "chunk_index": reference.chunk_index,
                    }
                    for reference in finding.reviewed_source_references
                ],
                review_notes=finding.review_notes,
                reviewed_at=finding.reviewed_at,
            )
            db.add(record)
            records.append(record)

        db.flush()
        return records

    def find_by_assessment(
        self,
        db: Session,
        *,
        assessment_id: UUID,
        organization_id: UUID,
    ) -> list[EvidenceReadinessReview]:
        statement = (
            select(EvidenceReadinessReview)
            .where(
                EvidenceReadinessReview.assessment_id == assessment_id,
                EvidenceReadinessReview.organization_id == organization_id,
            )
            .order_by(
                EvidenceReadinessReview.reviewed_at,
                EvidenceReadinessReview.requirement_code,
            )
        )
        return list(db.execute(statement).scalars().all())
