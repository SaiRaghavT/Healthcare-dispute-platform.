
from __future__ import annotations

from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    DocumentProcessingFinding,
    DocumentProcessingStatus,
    EvidenceChecklistRequirement,
    EvidenceDocumentInput,
    EvidenceRequirementFinding,
    EvidenceRequirementStatus,
    EvidenceSeverity,
    EvidenceSourceReference,
)


class EvidenceMatch(BaseModel):
    """
    A candidate match produced by the evidence-matching component.

    A match must be linked to an exact checklist requirement and
    contain a traceable source reference before it can satisfy it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    requirement_code: str = Field(min_length=1, max_length=100)

    source_reference: EvidenceSourceReference | None = None

    evidence_text: str | None = None

    is_relevant: bool = False

    is_complete: bool = False

    is_readable: bool = True

    conflict_detected: bool = False

    requires_review: bool = False

    relevance_score: float | None = Field(
        default=None,
        ge=0,
        le=1,
    )


def _get_severity(
    requirement: EvidenceChecklistRequirement,
) -> EvidenceSeverity:
    if requirement.is_mandatory and requirement.blocks_readiness:
        return EvidenceSeverity.CRITICAL

    if requirement.is_mandatory:
        return EvidenceSeverity.HIGH

    return EvidenceSeverity.MEDIUM


def _get_recommendation(
    status: EvidenceRequirementStatus,
    requirement: EvidenceChecklistRequirement,
) -> str | None:
    recommendations = {
        EvidenceRequirementStatus.MISSING: (
            "Provide the required information or supporting evidence."
        ),
        EvidenceRequirementStatus.INCOMPLETE: (
            "Provide the missing information needed to complete "
            "this evidence requirement."
        ),
        EvidenceRequirementStatus.UNREADABLE: (
            "Provide a readable copy of the relevant document."
        ),
        EvidenceRequirementStatus.REQUIRES_REVIEW: (
            "Review the source evidence and resolve any ambiguity "
            "or conflicting information."
        ),
    }

    if status == EvidenceRequirementStatus.NOT_APPLICABLE:
        return None

    return recommendations.get(status)


def _unique_references(
    matches: Sequence[EvidenceMatch],
) -> list[EvidenceSourceReference]:
    references: list[EvidenceSourceReference] = []
    seen: set[tuple] = set()

    for match in matches:
        reference = match.source_reference

        if reference is None:
            continue

        key = (
            reference.document_id,
            reference.page_number,
            reference.chunk_id,
            reference.chunk_index,
        )

        if key not in seen:
            seen.add(key)
            references.append(reference)

    return references


def evaluate_requirement(
    requirement: EvidenceChecklistRequirement,
    matches: Sequence[EvidenceMatch],
) -> EvidenceRequirementFinding:
    """
    Evaluate one checklist requirement using supplied evidence matches.

    This function does not perform semantic document retrieval.
    It evaluates candidate matches supplied by the matching component.

    Evidence is not considered satisfied solely because a document
    exists or because its category matches the requirement.
    """

    if not requirement.applicable:
        return EvidenceRequirementFinding(
            requirement_code=requirement.requirement_code,
            title=requirement.title,
            category=requirement.category,
            status=EvidenceRequirementStatus.NOT_APPLICABLE,
            severity=EvidenceSeverity.LOW,
            is_mandatory=requirement.is_mandatory,
            blocks_readiness=False,
            explanation=(
                requirement.applicability_reason
                or "This requirement does not apply to the dispute."
            ),
            source_document=requirement.source_document,
            source_section=requirement.source_section,
            source_page=requirement.source_page,
            cms_source_title=requirement.cms_source_title,
            cms_source_version=requirement.cms_source_version,
            cms_source_url=requirement.cms_source_url,
            cms_source_section=requirement.cms_source_section,
            cms_source_page=requirement.cms_source_page,
        )

    relevant_matches = [
        match
        for match in matches
        if match.requirement_code == requirement.requirement_code
        and match.is_relevant
    ]

    references = _unique_references(relevant_matches)

    if not relevant_matches:
        status = EvidenceRequirementStatus.MISSING
        explanation = (
            "No relevant evidence was identified for this requirement."
        )

    elif any(match.conflict_detected for match in relevant_matches):
        status = EvidenceRequirementStatus.REQUIRES_REVIEW
        explanation = (
            "Conflicting evidence was identified. Manual review is "
            "required before this requirement can be considered satisfied."
        )

    elif any(match.requires_review for match in relevant_matches):
        status = EvidenceRequirementStatus.REQUIRES_REVIEW
        explanation = (
            "Potentially relevant evidence was identified, but its "
            "completeness has not been established by an approved rule. "
            "Manual review is required."
        )

    elif any(not match.is_readable for match in relevant_matches):
        readable_matches = [
            match for match in relevant_matches if match.is_readable
        ]

        complete_readable_matches = [
            match
            for match in readable_matches
            if match.is_complete
            and match.source_reference is not None
            and bool((match.evidence_text or "").strip())
        ]

        if complete_readable_matches:
            status = EvidenceRequirementStatus.SATISFIED
            explanation = (
                "Relevant, complete and readable evidence was identified."
            )
        elif not readable_matches:
            status = EvidenceRequirementStatus.UNREADABLE
            explanation = (
                "The identified evidence could not be read. "
                "A readable copy is required."
            )
        else:
            status = EvidenceRequirementStatus.INCOMPLETE
            explanation = (
                "Some evidence is readable, but it does not contain "
                "enough information to satisfy the requirement."
            )

    else:
        complete_matches = [
            match
            for match in relevant_matches
            if match.is_complete
            and match.source_reference is not None
            and bool((match.evidence_text or "").strip())
        ]

        if complete_matches:
            status = EvidenceRequirementStatus.SATISFIED
            explanation = (
                "Relevant, complete and traceable evidence was identified."
            )

        elif any(
            match.source_reference is None
            or not (match.evidence_text or "").strip()
            for match in relevant_matches
        ):
            status = EvidenceRequirementStatus.REQUIRES_REVIEW
            explanation = (
                "Potentially relevant evidence was identified, but "
                "a traceable source reference or supporting text "
                "is missing."
            )

        else:
            status = EvidenceRequirementStatus.INCOMPLETE
            explanation = (
                "Relevant evidence was identified, but it does not "
                "contain all information required by this checklist item."
            )

    return EvidenceRequirementFinding(
        requirement_code=requirement.requirement_code,
        title=requirement.title,
        category=requirement.category,
        status=status,
        severity=_get_severity(requirement),
        is_mandatory=requirement.is_mandatory,
        blocks_readiness=(
            requirement.blocks_readiness
            and status != EvidenceRequirementStatus.NOT_APPLICABLE
        ),
        explanation=explanation,
        matched_documents=references,
        recommended_action=_get_recommendation(status, requirement),
        source_document=requirement.source_document,
        source_section=requirement.source_section,
        source_page=requirement.source_page,
        cms_source_title=requirement.cms_source_title,
        cms_source_version=requirement.cms_source_version,
        cms_source_url=requirement.cms_source_url,
        cms_source_section=requirement.cms_source_section,
        cms_source_page=requirement.cms_source_page,
    )


def build_document_processing_findings(
    documents: Sequence[EvidenceDocumentInput],
) -> list[DocumentProcessingFinding]:
    """
    Convert document processing states into actionable findings.

    Processing state is kept separate from evidence completeness.
    A processed document is not automatically proof of any requirement.
    """

    findings: list[DocumentProcessingFinding] = []

    for document in documents:
        status = document.processing_status

        if status == DocumentProcessingStatus.PROCESSED:
            continue

        if status == DocumentProcessingStatus.NOT_PROCESSED:
            explanation = (
                "Document has not been processed by the document "
                "intelligence pipeline."
            )
        elif status == DocumentProcessingStatus.PARTIAL:
            explanation = (
                "Document processing completed with warnings. Review the "
                "A09 results before relying on this document."
            )
        elif status == DocumentProcessingStatus.PROCESSING:
            explanation = (
                "Document processing is still in progress."
            )
        elif status == DocumentProcessingStatus.FAILED:
            explanation = (
                "Document processing failed. Review the document "
                "and retry processing if appropriate."
            )
        else:
            explanation = (
                "Document processing status is unknown. Verify "
                "its processing state before relying on its contents."
            )

        findings.append(
            DocumentProcessingFinding(
                document_id=document.document_id,
                file_name=document.file_name,
                processing_status=status,
            processing_warnings=list(
                document.extracted_metadata.get("processing_warnings", [])
            ),
                explanation=explanation,
                requires_action=True,
            )
        )

    return findings


def evaluate_checklist(
    *,
    requirements: Sequence[EvidenceChecklistRequirement],
    matches: Sequence[EvidenceMatch],
) -> list[EvidenceRequirementFinding]:
    """
    Evaluate all supplied checklist requirements.

    Each requirement is evaluated independently. Evidence matches
    are associated only through exact requirement-code matching.
    """

    return [
        evaluate_requirement(
            requirement=requirement,
            matches=matches,
        )
        for requirement in requirements
    ]
