"""Validate the upstream inputs and assemble a single-claim IDR draft."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.agent import EvidenceReadinessAgent
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceRequirementStatus, EvidenceStage,
)
from backend.app.modules.provider_preidr.agents.a15_idr_preparation.schemas import (
    EvidenceReviewReference, IdrPackageDraft, IdrPackageManifest, PrepareIdrPackageRequest, SavedIdrPackage,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_checklist import (
    CHECKLIST_VERSION, get_evidence_checklist,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_review_repository import (
    EvidenceReviewRepository,
)
from backend.app.modules.provider_preidr.services.A12_financial_analysis.repository import get_consolidation
from backend.app.modules.provider_preidr.services.A12_financial_analysis.service import check_consolidation_freshness
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.federal_idr import verify_federal_idr_window
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.service import NegotiationStrategyBlocked

from .exhibits import verify_exhibits
from .repository import append_package


class IdrPreparationBlocked(ValueError):
    """The supplied financial or regulatory inputs cannot support a draft."""


def save_idr_draft(
    db: Session, *, request: PrepareIdrPackageRequest, organization_id: UUID,
    created_by: UUID, package_id: UUID, version: int, expected_claim_id: UUID | None = None,
) -> SavedIdrPackage:
    """Prepare and persist a draft in the caller's transaction."""
    draft = prepare_idr_draft(db, request=request, authorized_organization_id=organization_id)
    if expected_claim_id is not None and draft.manifest.claim_id != expected_claim_id:
        raise IdrPreparationBlocked("A revision must retain the original claim.")
    return append_package(db, package_id=package_id, version=version, created_by=created_by, draft=draft)


def prepare_idr_draft(
    db: Session, *, request: PrepareIdrPackageRequest, authorized_organization_id: UUID,
) -> IdrPackageDraft:
    saved = get_consolidation(
        db, organization_id=authorized_organization_id, consolidation_id=request.consolidation_id,
    )
    if saved is None or saved.result.organization_id != authorized_organization_id:
        raise IdrPreparationBlocked("The requested A12 result version is unavailable for this organization.")
    if saved.version != request.consolidation_version:
        raise IdrPreparationBlocked("Select the latest A12 result version for this consolidation.")
    if not saved.result.claims:
        raise IdrPreparationBlocked("The selected A12 consolidation contains no claims.")
    freshness = check_consolidation_freshness(db, saved=saved, authorized_organization_id=authorized_organization_id)
    if freshness.status != "CURRENT":
        reasons = ". ".join(dict.fromkeys(issue.detail.rstrip(".") for issue in freshness.issues))
        raise IdrPreparationBlocked(f"The stored A12 result is stale. {reasons}.")
    financials = saved.result.claims[0]
    claim_id = financials.reference.claim_id
    claim_ids = tuple(item.reference.claim_id for item in saved.result.claims)
    try:
        window = verify_federal_idr_window(
            db, request=request, organization_id=authorized_organization_id, claim_id=claim_id,
        )
    except NegotiationStrategyBlocked as exc:
        raise IdrPreparationBlocked(str(exc)) from exc

    reviews = ()
    review_dates: dict[UUID, datetime] = {}
    deficiencies = []
    if request.evidence_assessment_id is None:
        deficiencies.append("Select a saved A10 evidence assessment for the dispute.")
    else:
        rows = EvidenceReviewRepository().find_by_assessment(
            db, organization_id=authorized_organization_id, assessment_id=request.evidence_assessment_id,
        )
        if not rows and request.dispute_id is None:
            assessment = EvidenceReadinessAgent().assess_claim(
                claim_id=claim_id,
                organization_id=authorized_organization_id,
                stage=EvidenceStage.INITIATION,
            )
            checklist = {
                requirement.requirement_code: requirement
                for requirement in get_evidence_checklist(stage=EvidenceStage.INITIATION)
            }
            for finding in assessment.findings:
                req = checklist.get(finding.requirement_code)
                if not req or not req.blocks_readiness:
                    continue
                if finding.status == EvidenceRequirementStatus.SATISFIED:
                    continue
                if finding.status == EvidenceRequirementStatus.REQUIRES_REVIEW and finding.matched_documents:
                    continue
                deficiencies.append(
                    f"Resolve the {finding.requirement_code} evidence requirement ({finding.status.value})."
                )
        elif not rows or any(row.dispute_id != request.dispute_id for row in rows):
            raise IdrPreparationBlocked("The selected A10 reviews are unavailable for this dispute and organization.")
        else:
            if any(row.stage != EvidenceStage.INITIATION.value or row.checklist_version != CHECKLIST_VERSION for row in rows):
                raise IdrPreparationBlocked("Select an A10 initiation assessment using the current checklist.")
            checklist = {
                requirement.requirement_code: requirement
                for requirement in get_evidence_checklist(stage=EvidenceStage.INITIATION)
            }
            reviewed_codes = {row.requirement_code for row in rows}
            if len(reviewed_codes) != len(rows) or reviewed_codes - checklist.keys():
                raise IdrPreparationBlocked("The A10 assessment contains conflicting or unknown review entries.")
            required_codes = {code for code, requirement in checklist.items() if requirement.blocks_readiness}
            deficiencies.extend(
                f"Obtain an A10 review for {code}." for code in sorted(required_codes - reviewed_codes)
            )
            reviews = tuple(
                EvidenceReviewReference(
                    review_id=row.review_id, requirement_code=row.requirement_code, decision=row.decision,
                    reviewed_by=row.reviewer_user_id, reviewed_at=row.reviewed_at,
                )
                for row in rows
            )
            deficiencies.extend(
                f"Resolve the {review.requirement_code} evidence requirement ({review.decision})."
                for review in reviews
                if review.requirement_code in required_codes and review.decision != "SATISFIED"
            )
            for row in rows:
                if row.decision != "SATISFIED":
                    continue
                try:
                    document_ids = {UUID(source["document_id"]) for source in row.source_references}
                except (KeyError, TypeError, ValueError):
                    document_ids = set()
                if not document_ids:
                    deficiencies.append(f"Review {row.review_id} has no usable document references.")
                for document_id in document_ids:
                    review_dates[document_id] = min(review_dates.get(document_id, row.reviewed_at), row.reviewed_at)
    verified_exhibits, exhibit_deficiencies = verify_exhibits(
        db, references=request.exhibits, organization_id=authorized_organization_id,
        claim_id=claim_id, dispute_id=request.dispute_id,
        review_dates=review_dates, claim_ids=claim_ids,
    )
    deficiencies.extend(exhibit_deficiencies)
    included = {item.reference.document_id for item in verified_exhibits}
    for document_id in sorted(review_dates.keys() - included):
        deficiencies.append(f"Include a verified exhibit for reviewed document {document_id}.")
    return IdrPackageDraft(
        manifest=IdrPackageManifest(
            organization_id=authorized_organization_id, claim_id=claim_id, dispute_id=request.dispute_id,
            inputs=request, currency=saved.result.currency, claim_financials=financials,
            batch_claims=tuple(saved.result.claims),
            eligibility_rule_version=window["eligibility_rule_version"],
            deadline_rule_version=window["deadline_rule_version"],
            filing_window_start=window["filing_window_start"], filing_window_end=window["filing_window_end"],
            filing_window_checked_on=window["checked_on"], evidence_reviews=reviews,
            verified_exhibits=verified_exhibits,
        ),
        unresolved_deficiencies=tuple(deficiencies),
    )
