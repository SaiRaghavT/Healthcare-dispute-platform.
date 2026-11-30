
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from .evidence_checklist import CHECKLIST_VERSION, get_evidence_checklist
from .evidence_evaluator import (
    build_document_processing_findings,
    evaluate_checklist,
)
from .evidence_matcher import (
    RetrievedEvidenceChunk,
    match_evidence,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceDocumentInput,
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceReadinessStatus,
    EvidenceRequirementReview,
    EvidenceRequirementStatus,
    EvidenceReviewDecisionStatus,
    EvidenceSourceReference,
)
from .evidence_retrieval import EvidenceRetrievalService


class EvidenceReadinessService:
    """
    Coordinates the A10 Evidence Readiness assessment.

    This service does not:
    - Extract document text.
    - Generate embeddings.
    - Perform Federal IDR eligibility decisions.
    - Recalculate claim financials.
    - Make underpayment determinations.

    Document retrieval is supplied by the A09 integration layer.
    """
    
    def assess_dispute(
        self,
        *,
        request: EvidenceReadinessRequest,
        organization_id: UUID,
    ) -> EvidenceReadinessResponse:
        """
        Retrieve dispute evidence and perform an A10 assessment.

        Organization scope is supplied by the authenticated
        application layer, not accepted from document contents.
        """

        retrieval_service = EvidenceRetrievalService()

        try:
            documents, chunks = retrieval_service.retrieve_evidence(
                dispute_id=request.dispute_id,
                organization_id=organization_id,
            )

            return self.assess(
                request=request,
                documents=documents,
                chunks=chunks,
            )

        finally:
            retrieval_service.close()

    def assess_claim(
        self,
        *,
        claim_id: UUID,
        organization_id: UUID,
        stage: Any,
        service_type: str | None = None,
        include_optional: bool = True,
        document_records: list[dict] | None = None,
    ) -> EvidenceReadinessResponse:
        """Retrieve claim-scoped A09 evidence and perform an A10 assessment."""
        retrieval_service = EvidenceRetrievalService()
        try:
            documents, chunks = retrieval_service.retrieve_claim_evidence(
                claim_id=claim_id,
                organization_id=organization_id,
                document_records=document_records,
            )
            request = EvidenceReadinessRequest(
                dispute_id=claim_id,
                stage=stage,
                service_type=service_type,
                include_optional_requirements=include_optional,
            )
            return self.assess(
                request=request,
                documents=documents,
                chunks=chunks,
            )
        finally:
            retrieval_service.close()


    def assess(
        self,
        *,
        request: EvidenceReadinessRequest,
        documents: list[EvidenceDocumentInput],
        chunks: list[RetrievedEvidenceChunk],
    ) -> EvidenceReadinessResponse:
        """
        Evaluate the available evidence for one dispute.

        The caller must provide documents and chunks scoped to the
        requested dispute and authorized organization.
        """

        self._validate_dispute_scope(
            dispute_id=request.dispute_id,
            documents=documents,
        )

        checklist = get_evidence_checklist(
            stage=request.stage,
            service_type=request.service_type,
            include_optional=request.include_optional_requirements,
        )

        processing_findings = build_document_processing_findings(
            documents
        )

        if not documents:
            findings = evaluate_checklist(
                requirements=checklist,
                matches=[],
            )
            missing = sum(
                finding.status == EvidenceRequirementStatus.MISSING
                for finding in findings
            )

            return EvidenceReadinessResponse(
                assessment_id=uuid4(),
                dispute_id=request.dispute_id,
                stage=request.stage,
                dispute_type=request.dispute_type,
                readiness_status=EvidenceReadinessStatus.INSUFFICIENT_DATA,
                total_requirements=len(findings),
                satisfied_requirements=0,
                missing_requirements=missing,
                incomplete_requirements=0,
                review_required_count=0,
                findings=findings,
                document_processing_findings=processing_findings,
                evaluated_document_ids=[],
                checklist_version=CHECKLIST_VERSION,
                assessed_at=datetime.now(timezone.utc),
                limitations=[
                    (
                        "No documents associated with this dispute "
                        "were supplied for assessment."
                    ),
                    (
                        "Readiness remains insufficient until document "
                        "content is available for assessment."
                    ),
                ],
            )

        processed_documents = [
            document
            for document in documents
            if document.processing_status
            in {
                DocumentProcessingStatus.PROCESSED,
                DocumentProcessingStatus.PARTIAL,
            }
        ]

        if not processed_documents:
            return self._insufficient_data_response(
                request=request,
                documents=documents,
                processing_findings=processing_findings,
                limitation=(
                    "No associated documents have completed "
                    "document intelligence processing."
                ),
            )

        matches = match_evidence(
            requirements=checklist,
            documents=documents,
            chunks=chunks,
        )

        findings = evaluate_checklist(
            requirements=checklist,
            matches=matches,
        )

        satisfied = sum(
            finding.status == EvidenceRequirementStatus.SATISFIED
            for finding in findings
        )

        missing = sum(
            finding.status == EvidenceRequirementStatus.MISSING
            for finding in findings
        )

        incomplete = sum(
            finding.status
            in {
                EvidenceRequirementStatus.INCOMPLETE,
                EvidenceRequirementStatus.UNREADABLE,
            }
            for finding in findings
        )

        review_required = sum(
            finding.status
            == EvidenceRequirementStatus.REQUIRES_REVIEW
            for finding in findings
        )

        readiness_status = self._calculate_readiness_status(
            findings=findings,
            documents=documents,
            chunks=chunks,
        )

        limitations = [
            (
                "Evidence matching currently uses deterministic "
                "keyword matching. Keyword matches are candidates "
                "and do not independently establish completeness."
            ),
            (
                "This assessment does not determine Federal IDR "
                "eligibility or calculate claim payment amounts."
            ),
        ]

        if not chunks:
            limitations.append(
                "No retrieved document text chunks were supplied. "
                "Evidence completeness could not be established."
            )

        if processing_findings:
            limitations.append(
                "One or more associated documents have not completed "
                "document intelligence processing."
            )

            limitations.append(
                "A10 reads A09 processing states from document_intelligence_runs "
                "metadata. If no valid state is present, A10 reports UNKNOWN "
                "because it cannot distinguish processing that never ran from "
                "a state that was not persisted. A persisted PROCESSING state "
                "may also be stale if a terminal result could not be recorded."
            )

        return EvidenceReadinessResponse(
            assessment_id=uuid4(),
            dispute_id=request.dispute_id,
            stage=request.stage,
            dispute_type=request.dispute_type,
            readiness_status=readiness_status,
            total_requirements=len(findings),
            satisfied_requirements=satisfied,
            missing_requirements=missing,
            incomplete_requirements=incomplete,
            review_required_count=review_required,
            findings=findings,
            document_processing_findings=processing_findings,
            evaluated_document_ids=[
                document.document_id for document in documents
            ],
            checklist_version=CHECKLIST_VERSION,
            assessed_at=datetime.now(timezone.utc),
            limitations=limitations,
        )

    @staticmethod
    def apply_human_review(
        *,
        response: EvidenceReadinessResponse,
        decisions: list[EvidenceRequirementReview],
        reviewer_id: UUID,
    ) -> EvidenceReadinessResponse:
        """Apply reviewer decisions to current candidate findings."""
        findings_by_code = {
            finding.requirement_code: finding
            for finding in response.findings
        }
        reviewed_at = datetime.now(timezone.utc)
        updated_findings = list(response.findings)

        def reference_key(reference: EvidenceSourceReference) -> tuple:
            return (
                reference.document_id,
                reference.page_number,
                reference.chunk_id,
                reference.chunk_index,
            )

        for decision in decisions:
            finding = findings_by_code.get(decision.requirement_code)
            if finding is None:
                raise ValueError(
                    f"Unknown evidence requirement: {decision.requirement_code}."
                )
            if finding.status != EvidenceRequirementStatus.REQUIRES_REVIEW:
                raise ValueError(
                    f"Requirement {decision.requirement_code} has no reviewable candidate."
                )

            trusted_references = {
                reference_key(reference): reference
                for reference in finding.matched_documents
            }
            selected_key_list = list(dict.fromkeys(
                reference_key(reference)
                for reference in decision.source_references
            ))
            selected_keys = set(selected_key_list)
            if not selected_keys.issubset(trusted_references):
                raise ValueError(
                    f"Review for {decision.requirement_code} contains a source "
                    "reference that was not returned by this assessment."
                )
            if (
                decision.decision == EvidenceReviewDecisionStatus.SATISFIED
                and not selected_keys
            ):
                raise ValueError(
                    "A requirement can be marked SATISFIED only with a "
                    "selected source reference."
                )

            updated = finding.model_copy(
                update={
                    "automated_status": finding.status,
                    "status": EvidenceRequirementStatus(decision.decision.value),
                    "reviewed_by": reviewer_id,
                    "reviewed_at": reviewed_at,
                    "review_notes": decision.review_notes,
                    "reviewed_source_references": [
                        trusted_references[key] for key in selected_key_list
                    ],
                    "matched_documents": (
                        [trusted_references[key] for key in selected_key_list]
                        if selected_keys
                        else finding.matched_documents
                    ),
                    "explanation": (
                        "Reviewer marked this evidence requirement "
                        f"{decision.decision.value.lower()}."
                    ),
                    "recommended_action": None,
                }
            )
            updated_findings[
                updated_findings.index(finding)
            ] = updated

        satisfied = sum(
            finding.status == EvidenceRequirementStatus.SATISFIED
            for finding in updated_findings
        )
        missing = sum(
            finding.status == EvidenceRequirementStatus.MISSING
            for finding in updated_findings
        )
        incomplete = sum(
            finding.status
            in {
                EvidenceRequirementStatus.INCOMPLETE,
                EvidenceRequirementStatus.UNREADABLE,
            }
            for finding in updated_findings
        )
        review_required = sum(
            finding.status == EvidenceRequirementStatus.REQUIRES_REVIEW
            for finding in updated_findings
        )

        blocking = [
            finding
            for finding in updated_findings
            if finding.blocks_readiness
            and finding.status != EvidenceRequirementStatus.NOT_APPLICABLE
        ]
        unresolved_statuses = {
            EvidenceRequirementStatus.MISSING,
            EvidenceRequirementStatus.INCOMPLETE,
            EvidenceRequirementStatus.UNREADABLE,
            EvidenceRequirementStatus.REQUIRES_REVIEW,
        }
        unresolved = [
            finding for finding in blocking
            if finding.status in unresolved_statuses
        ]

        if response.readiness_status == EvidenceReadinessStatus.INSUFFICIENT_DATA:
            readiness_status = EvidenceReadinessStatus.INSUFFICIENT_DATA
        elif not unresolved:
            readiness_status = EvidenceReadinessStatus.READY
        elif any(
            finding.status == EvidenceRequirementStatus.SATISFIED
            for finding in blocking
        ):
            readiness_status = EvidenceReadinessStatus.PARTIALLY_READY
        else:
            readiness_status = EvidenceReadinessStatus.NOT_READY

        return response.model_copy(
            update={
                "findings": updated_findings,
                "satisfied_requirements": satisfied,
                "missing_requirements": missing,
                "incomplete_requirements": incomplete,
                "review_required_count": review_required,
                "readiness_status": readiness_status,
            }
        )

    @staticmethod
    def _validate_dispute_scope(
        *,
        dispute_id: UUID,
        documents: list[EvidenceDocumentInput],
    ) -> None:
        """
        Reject documents associated with a different dispute.

        Unassociated documents are not accepted as evidence for
        a dispute-level assessment.
        """

        for document in documents:
            if document.dispute_id is None:
                raise ValueError(
                    f"Document {document.document_id} is not "
                    "associated with a dispute."
                )

            if document.dispute_id != dispute_id:
                raise ValueError(
                    f"Document {document.document_id} belongs to "
                    "a different dispute."
                )

    @staticmethod
    def _calculate_readiness_status(
        *,
        findings,
        documents: list[EvidenceDocumentInput],
        chunks: list[RetrievedEvidenceChunk],
    ) -> EvidenceReadinessStatus:
        """
        Determine readiness using mandatory blocking requirements.

        Optional requirements do not block readiness.

        READY:
            No mandatory blocking requirements remain unresolved.

        PARTIALLY_READY:
            Some blocking requirements are satisfied, but others
            remain unresolved.

        NOT_READY:
            Blocking requirements remain unresolved and none
            have been satisfied.

        INSUFFICIENT_DATA:
            No usable evidence content is available for assessment.
        """

        if not chunks:
            return EvidenceReadinessStatus.INSUFFICIENT_DATA

        blocking_findings = [
            finding
            for finding in findings
            if finding.blocks_readiness
            and finding.status
            != EvidenceRequirementStatus.NOT_APPLICABLE
        ]

        if not blocking_findings:
            return EvidenceReadinessStatus.READY

        unresolved_statuses = {
            EvidenceRequirementStatus.MISSING,
            EvidenceRequirementStatus.INCOMPLETE,
            EvidenceRequirementStatus.UNREADABLE,
            EvidenceRequirementStatus.REQUIRES_REVIEW,
        }

        unresolved = [
            finding
            for finding in blocking_findings
            if finding.status in unresolved_statuses
        ]

        if not unresolved:
            return EvidenceReadinessStatus.READY

        satisfied_count = sum(
            finding.status == EvidenceRequirementStatus.SATISFIED
            for finding in blocking_findings
        )

        if satisfied_count > 0:
            return EvidenceReadinessStatus.PARTIALLY_READY

        return EvidenceReadinessStatus.NOT_READY

    @staticmethod
    def _insufficient_data_response(
        *,
        request: EvidenceReadinessRequest,
        documents: list[EvidenceDocumentInput],
        processing_findings,
        limitation: str,
    ) -> EvidenceReadinessResponse:
        return EvidenceReadinessResponse(
            assessment_id=uuid4(),
            dispute_id=request.dispute_id,
            stage=request.stage,
            dispute_type=request.dispute_type,
            readiness_status=EvidenceReadinessStatus.INSUFFICIENT_DATA,
            total_requirements=0,
            satisfied_requirements=0,
            missing_requirements=0,
            incomplete_requirements=0,
            review_required_count=0,
            findings=[],
            document_processing_findings=processing_findings,
            evaluated_document_ids=[
                document.document_id for document in documents
            ],
            checklist_version=CHECKLIST_VERSION,
            assessed_at=datetime.now(timezone.utc),
            limitations=[
                limitation,
                (
                    "No readiness conclusion can be drawn until "
                    "sufficient document content is available."
                ),
            ],
        )


evidence_readiness_service = EvidenceReadinessService()
