"""Agent A07 — Batching Intelligence implementation.

Coordinates candidate prefiltering, Ollama AI batch proposal, deterministic
CMS FY2026 compliance evaluation, and repository persistence.
"""

from __future__ import annotations

import logging
from typing import List, Optional

from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.assessment_repository import (
    BatchAssessmentRepository,
    batch_repository,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.ollama_grouper import (
    OllamaBatchGrouper,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
    BatchAssessmentResult,
    BatchCandidateClaim,
    BatchGenerationRequest,
    BatchReviewRequest,
    HumanReviewStatus,
)
from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.service import (
    BatchingIntelligenceService,
)

logger = logging.getLogger(__name__)


class BatchingIntelligenceAgent:
    """Agent A07: AI-assisted Batching Intelligence under CMS FY2026 regulations."""

    def __init__(
        self,
        service: Optional[BatchingIntelligenceService] = None,
        repository: Optional[BatchAssessmentRepository] = None,
    ) -> None:
        self.service = service or BatchingIntelligenceService()
        self.repository = repository or batch_repository

    def generate_batches(
        self, request: BatchGenerationRequest
    ) -> BatchAssessmentResult:
        """Execute full batch generation and persist the resulting assessment."""
        assessment = self.service.generate_and_validate_batches(request)
        self.repository.save_assessment(assessment)
        return assessment

    def get_assessment(
        self, tenant_id: str, assessment_id: str
    ) -> Optional[BatchAssessmentResult]:
        """Retrieve assessment with tenant isolation."""
        return self.repository.get_assessment(tenant_id, assessment_id)

    def list_assessments(self, tenant_id: str) -> List[BatchAssessmentResult]:
        """List assessments for a tenant."""
        return self.repository.list_assessments(tenant_id)

    def review_assessment(
        self,
        tenant_id: str,
        assessment_id: str,
        review: BatchReviewRequest,
    ) -> Optional[BatchAssessmentResult]:
        """Record human reviewer confirmation or rejection."""
        return self.repository.record_human_review(
            tenant_id=tenant_id,
            assessment_id=assessment_id,
            decision=review.reviewer_decision,
            reviewer_notes=review.reviewer_notes,
        )


# Global agent instance
a07_agent = BatchingIntelligenceAgent()
