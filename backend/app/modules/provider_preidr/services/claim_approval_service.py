"""Transaction-safe A01 approval decisions and canonical claim creation."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence import (
    persist_dispute_claim,
    validate_provider_dispute,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import (
    detect_duplicate_candidates,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_reference_directory,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
    validate_claim_references,
)
from backend.app.modules.provider_preidr.models import ClaimApprovalDecision, ClaimIntake
from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)
from backend.app.modules.provider_preidr.repositories.claim_repository import (
    load_existing_claims,
)
from backend.app.modules.provider_preidr.services.business_audit_service import (
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
    record_business_audit_event,
)
from backend.app.modules.provider_preidr.schemas.approval import (
    ClaimApprovalDecisionRequest,
)


class ClaimApprovalNotFoundError(LookupError):
    pass


class ClaimApprovalConflictError(ValueError):
    pass


class ClaimApprovalValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ClaimApprovalResult:
    intake: ClaimIntake
    decision: ClaimApprovalDecision
    idempotent: bool = False


def list_pending_claim_approvals(
    db: Session, *, user_id: UUID, limit: int, offset: int
) -> tuple[list[ClaimIntake], int]:
    """List pending intakes only for provider organizations the user belongs to."""
    membership = user_organization.join(
        organization_role,
        (user_organization.c.role_id == organization_role.c.role_id)
        & (user_organization.c.organization_type == organization_role.c.organization_type),
    )
    filters = (
        user_organization.c.user_id == user_id,
        user_organization.c.is_active.is_(True),
        user_organization.c.organization_type == "PROVIDER",
        organization_role.c.organization_type == "PROVIDER",
        ClaimIntake.provider_organization_id == user_organization.c.organization_id,
        ClaimIntake.intake_status == "PENDING_REVIEW",
    )
    count = db.scalar(
        select(func.count(ClaimIntake.intake_id))
        .select_from(ClaimIntake)
        .join(membership, ClaimIntake.provider_organization_id == user_organization.c.organization_id)
        .where(*filters)
    ) or 0
    items = db.scalars(
        select(ClaimIntake)
        .options(selectinload(ClaimIntake.lines))
        .join(membership, ClaimIntake.provider_organization_id == user_organization.c.organization_id)
        .where(*filters)
        .order_by(ClaimIntake.claim_received_date.desc(), ClaimIntake.intake_id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return items, count


def get_approval_history(db: Session, intake_id: UUID) -> list[ClaimApprovalDecision]:
    return list(
        db.scalars(
            select(ClaimApprovalDecision)
            .where(ClaimApprovalDecision.intake_id == intake_id)
            .order_by(ClaimApprovalDecision.decision_at.desc(), ClaimApprovalDecision.approval_id.desc())
        ).all()
    )


def decide_claim_approval(
    db: Session,
    *,
    intake_id: UUID,
    actor_user_id: UUID,
    provider_organization_id: UUID,
    payload: ClaimApprovalDecisionRequest,
    request: Request,
    request_id: str | None,
) -> ClaimApprovalResult:
    """Record a decision and, only on approval, create canonical data atomically."""
    intake = db.scalar(
        select(ClaimIntake)
        .options(selectinload(ClaimIntake.lines))
        .where(ClaimIntake.intake_id == intake_id)
        .with_for_update()
    )
    if intake is None or intake.provider_organization_id != provider_organization_id:
        raise ClaimApprovalNotFoundError("Claim intake not found.")

    if intake.intake_status == "APPROVED":
        prior = db.scalar(
            select(ClaimApprovalDecision).where(
                ClaimApprovalDecision.intake_id == intake_id,
                ClaimApprovalDecision.decision == "APPROVED",
            )
        )
        if prior is not None:
            return ClaimApprovalResult(intake=intake, decision=prior, idempotent=True)
        raise ClaimApprovalConflictError("Approved intake is missing its approval record.")

    if intake.intake_status != "PENDING_REVIEW":
        raise ClaimApprovalConflictError(
            f"Claim must be PENDING_REVIEW before a decision; current status is {intake.intake_status}."
        )

    decision = payload.decision
    canonical_claim_id: UUID | None = None
    dispute_id: UUID | None = None

    if decision == "APPROVED":
        dispute_id = payload.dispute_id or intake.target_dispute_id
        if dispute_id is None:
            raise ClaimApprovalValidationError(
                "An existing provider-side dispute must be selected before approval."
            )
        try:
            claim = normalize_fhir_claim(intake.raw_source, intake.source_system)
        except (TypeError, ValueError) as exc:
            raise ClaimApprovalValidationError(
                "Stored claim source could not be normalized; return it for correction."
            ) from exc

        business_validation = validate_claim_business_rules(claim)
        if business_validation.errors:
            raise ClaimApprovalValidationError(
                "Claim business validation must pass before approval."
            )
        references = validate_claim_references(
            claim, build_reference_directory(db, claim)
        )
        if not references.is_valid:
            raise ClaimApprovalValidationError(
                "Claim entity references must resolve before approval."
            )
        if references.provider_organization_id != provider_organization_id:
            raise ClaimApprovalValidationError(
                "Claim provider does not match the intake's provider organization."
            )
        try:
            validate_provider_dispute(db, dispute_id, references)
        except ValueError as exc:
            raise ClaimApprovalValidationError(str(exc)) from exc

        duplicate_result = detect_duplicate_candidates(
            claim,
            load_existing_claims(db, exclude_staged_intake_id=str(intake_id)),
        )
        if duplicate_result.is_duplicate:
            raise ClaimApprovalConflictError(
                "Potential duplicate candidates must be resolved before approval."
            )

        canonical_claim_id = persist_dispute_claim(
            db=db,
            dispute_id=dispute_id,
            claim=claim,
            references=references,
        )
        intake.target_dispute_id = dispute_id
        intake.linked_dispute_id = dispute_id
        intake.linked_dispute_claim_id = canonical_claim_id
        intake.intake_status = "APPROVED"
    elif decision == "REJECTED":
        intake.intake_status = "REJECTED"
    else:
        intake.intake_status = "RETURNED_FOR_CORRECTION"

    approval = ClaimApprovalDecision(
        intake_id=intake_id,
        canonical_dispute_claim_id=canonical_claim_id,
        canonical_dispute_id=dispute_id,
        provider_organization_id=provider_organization_id,
        approver_user_id=actor_user_id,
        decision=decision,
        comments=(payload.comments.strip() or None) if payload.comments else None,
        audit_metadata={
            "request_id": request_id,
            "request_source": "A01_APPROVAL_API",
        },
    )
    db.add(approval)
    db.flush()
    record_business_audit_event(
        db,
        user_id=actor_user_id,
        organization_id=provider_organization_id,
        event_type=BusinessAuditEventType.A01_CLAIM_APPROVAL_DECIDED,
        resource_type=BusinessAuditResourceType.STAGED_CLAIM,
        resource_id=intake_id,
        request_id=request_id,
        outcome=BusinessAuditOutcome.SUCCESS,
        metadata={
            "approval_id": approval.approval_id,
            "decision": decision,
            **(
                {"canonical_claim_id": canonical_claim_id}
                if canonical_claim_id is not None
                else {}
            ),
        },
        request=request,
    )
    db.commit()
    db.refresh(intake)
    db.refresh(approval)
    return ClaimApprovalResult(intake=intake, decision=approval)
