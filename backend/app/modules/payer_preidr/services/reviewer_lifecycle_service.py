"""Reviewer and approval lifecycle management for Pre-IDR workflows."""

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.authorization import AuthenticatedActor, Role
from backend.app.core.database import get_db_connection
from backend.app.modules.payer_preidr.repositories import workflow_repository


class ReviewStatus(str, Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    RESUBMITTED = "RESUBMITTED"
    RESOLVED = "RESOLVED"


ReviewActionType = Literal["APPROVE", "REJECT", "REQUEST_CHANGES", "RESUBMIT", "RESOLVE"]


class ReviewHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    from_status: str | None
    to_status: str
    actor: str
    role: str
    timestamp: str
    reason: str
    reviewer_notes: str | None = None


class ReviewLifecycleState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ReviewStatus = ReviewStatus.PENDING_REVIEW
    current_reviewer: str | None = None
    last_action: str | None = None
    last_action_timestamp: str | None = None
    last_decision_reason: str | None = None
    human_approved: bool = False
    approval_timestamp: str | None = None
    history: list[ReviewHistoryEntry] = Field(default_factory=list)


class InvalidReviewTransitionError(Exception):
    """Raised when an illegal review state transition is attempted."""


class UnauthorizedReviewActionError(Exception):
    """Raised when an actor lacks permission to perform a review action."""


# Transition map: current_status -> { action: target_status }
ALLOWED_TRANSITIONS: dict[ReviewStatus, dict[str, ReviewStatus]] = {
    ReviewStatus.PENDING_REVIEW: {
        "APPROVE": ReviewStatus.APPROVED,
        "REJECT": ReviewStatus.REJECTED,
        "REQUEST_CHANGES": ReviewStatus.CHANGES_REQUESTED,
    },
    ReviewStatus.CHANGES_REQUESTED: {
        "RESUBMIT": ReviewStatus.RESUBMITTED,
    },
    ReviewStatus.RESUBMITTED: {
        "APPROVE": ReviewStatus.APPROVED,
        "REJECT": ReviewStatus.REJECTED,
        "REQUEST_CHANGES": ReviewStatus.CHANGES_REQUESTED,
    },
    ReviewStatus.APPROVED: {
        "RESOLVE": ReviewStatus.RESOLVED,
    },
    ReviewStatus.REJECTED: {
        "RESUBMIT": ReviewStatus.RESUBMITTED,
    },
    ReviewStatus.RESOLVED: {},
}

# Role permissions per action
ALLOWED_ACTION_ROLES: dict[str, set[Role]] = {
    "APPROVE": {Role.REVIEWER, Role.PAYER_ADMINISTRATOR},
    "REJECT": {Role.REVIEWER, Role.PAYER_ADMINISTRATOR},
    "REQUEST_CHANGES": {Role.REVIEWER, Role.PAYER_ADMINISTRATOR},
    "RESOLVE": {Role.REVIEWER, Role.PAYER_ADMINISTRATOR},
    "RESUBMIT": {Role.DISPUTE_ANALYST, Role.REVIEWER, Role.PAYER_ADMINISTRATOR},
}


def initialize_review_lifecycle(
    workflow_state: dict[str, Any],
    initial_reason: str = "Dispute processing complete; pending reviewer assessment.",
) -> ReviewLifecycleState:
    """Initialize review lifecycle in workflow state if not already present."""
    existing = workflow_state.get("review_lifecycle")
    if existing and isinstance(existing, dict):
        return ReviewLifecycleState.model_validate(existing)

    now = datetime.now(timezone.utc).isoformat()
    initial_entry = ReviewHistoryEntry(
        action="INITIALIZE_REVIEW",
        from_status=None,
        to_status=ReviewStatus.PENDING_REVIEW.value,
        actor="SYSTEM",
        role="SYSTEM",
        timestamp=now,
        reason=initial_reason,
    )
    return ReviewLifecycleState(
        status=ReviewStatus.PENDING_REVIEW,
        current_reviewer=None,
        last_action="INITIALIZE_REVIEW",
        last_action_timestamp=now,
        last_decision_reason=initial_reason,
        human_approved=False,
        history=[initial_entry],
    )


def apply_review_action(
    workflow_id: str,
    organization_id: str,
    actor: AuthenticatedActor,
    action: ReviewActionType,
    reason: str,
    reviewer_notes: str | None = None,
) -> ReviewLifecycleState:
    """Validate and execute a review lifecycle action for a workflow execution."""
    # 1. Validate role authorization
    allowed_roles = ALLOWED_ACTION_ROLES.get(action, set())
    if actor.role not in allowed_roles:
        raise UnauthorizedReviewActionError(
            f"Actor with role '{actor.role.value}' is not authorized to perform review action '{action}'."
        )

    # 2. Load execution from repository with tenant scoping
    record = workflow_repository.get_execution(workflow_id, organization_id)
    if record is None:
        raise ValueError("Workflow execution was not found.")

    saved_state = dict(record["workflow_state"])
    current_lifecycle = initialize_review_lifecycle(saved_state)
    current_status = current_lifecycle.status

    # 3. Validate state transition
    valid_transitions = ALLOWED_TRANSITIONS.get(current_status, {})
    if action not in valid_transitions:
        allowed = list(valid_transitions.keys())
        raise InvalidReviewTransitionError(
            f"Cannot perform action '{action}' from status '{current_status.value}'. "
            f"Allowed actions: {allowed or 'None (terminal status)'}."
        )

    new_status = valid_transitions[action]
    now = datetime.now(timezone.utc).isoformat()

    # 4. Create history record
    history_entry = ReviewHistoryEntry(
        action=action,
        from_status=current_status.value,
        to_status=new_status.value,
        actor=actor.subject,
        role=actor.role.value,
        timestamp=now,
        reason=reason.strip(),
        reviewer_notes=reviewer_notes.strip() if reviewer_notes else None,
    )

    new_history = [*current_lifecycle.history, history_entry]
    is_approved = new_status in (ReviewStatus.APPROVED, ReviewStatus.RESOLVED)
    approval_time = now if is_approved and not current_lifecycle.approval_timestamp else current_lifecycle.approval_timestamp

    updated_lifecycle = ReviewLifecycleState(
        status=new_status,
        current_reviewer=actor.subject,
        last_action=action,
        last_action_timestamp=now,
        last_decision_reason=reason.strip(),
        human_approved=is_approved,
        approval_timestamp=approval_time,
        history=new_history,
    )

    # 5. Persist updated lifecycle inside encrypted workflow_state
    saved_state["review_lifecycle"] = updated_lifecycle.model_dump(mode="python")

    # Update workflow execution state directly in database
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE workflow_executions
                    SET workflow_state = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        workflow_repository._seal_json(saved_state),
                        UUID(workflow_id),
                        UUID(organization_id),
                    ),
                )

                # Record event in workflow_execution_events
                cursor.execute(
                    """
                    INSERT INTO workflow_execution_events
                        (workflow_id, stage, status, error_code, retry_count)
                    VALUES (%s, %s, %s, NULL, 0)
                    """,
                    (UUID(workflow_id), f"REVIEW_{action}", new_status.value),
                )

                # 6. If dispute is registered, update dispute audit history and status
                dispute_id = record.get("dispute_id")
                if dispute_id:
                    cursor.execute(
                        """
                        UPDATE disputes
                        SET status = %s,
                            current_stage = %s,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s AND organization_id = %s
                        """,
                        (
                            f"Review: {new_status.value}",
                            "Reviewer Approval",
                            dispute_id,
                            UUID(organization_id),
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO dispute_audit_history
                            (dispute_id, event_date, event_timestamp, action, user_name)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            dispute_id,
                            date.today(),
                            now,
                            f"Reviewer action: {action} ({new_status.value}) - {reason.strip()}",
                            actor.subject,
                        ),
                    )
    finally:
        connection.close()

    return updated_lifecycle
