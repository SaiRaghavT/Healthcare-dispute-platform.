"""Unit tests for the reviewer and approval lifecycle and API endpoints."""

from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role
from backend.app.main import app
from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import (
    InvalidReviewTransitionError,
    ReviewLifecycleState,
    ReviewStatus,
    UnauthorizedReviewActionError,
    apply_review_action,
    initialize_review_lifecycle,
)


def _mock_actor(role: Role, subject: str = "test-user", org_id: UUID | None = None) -> AuthenticatedActor:
    return AuthenticatedActor(
        issuer="https://auth.example.com",
        subject=subject,
        organization_id=org_id or uuid4(),
        role=role,
    )


def test_initialize_review_lifecycle():
    state = {}
    lifecycle = initialize_review_lifecycle(state)
    assert lifecycle.status == ReviewStatus.PENDING_REVIEW
    assert lifecycle.human_approved is False
    assert len(lifecycle.history) == 1
    assert lifecycle.history[0].action == "INITIALIZE_REVIEW"


def test_invalid_state_transition_raises_error():
    org_id = uuid4()
    workflow_id = str(uuid4())
    reviewer = _mock_actor(Role.REVIEWER, org_id=org_id)

    mock_record = {
        "id": workflow_id,
        "dispute_id": "test-disp-1",
        "workflow_state": {
            "review_lifecycle": {
                "status": "PENDING_REVIEW",
                "human_approved": False,
                "history": [],
            }
        },
    }

    with patch("backend.app.modules.payer_preidr.repositories.workflow_repository.get_execution", return_value=mock_record):
        # PENDING_REVIEW cannot directly transition to RESOLVED
        with pytest.raises(InvalidReviewTransitionError) as exc_info:
            apply_review_action(
                workflow_id=workflow_id,
                organization_id=str(org_id),
                actor=reviewer,
                action="RESOLVE",
                reason="Premature resolution",
            )
        assert "Cannot perform action 'RESOLVE' from status 'PENDING_REVIEW'" in str(exc_info.value)


def test_unauthorized_analyst_cannot_approve():
    org_id = uuid4()
    workflow_id = str(uuid4())
    analyst = _mock_actor(Role.DISPUTE_ANALYST, org_id=org_id)

    with pytest.raises(UnauthorizedReviewActionError) as exc_info:
        apply_review_action(
            workflow_id=workflow_id,
            organization_id=str(org_id),
            actor=analyst,
            action="APPROVE",
            reason="Analyst trying to approve",
        )
    assert "Actor with role 'DISPUTE_ANALYST' is not authorized" in str(exc_info.value)


def test_reviewer_approval_lifecycle_happy_path():
    org_id = uuid4()
    workflow_id = str(uuid4())
    reviewer = _mock_actor(Role.REVIEWER, subject="dr_reviewer_1", org_id=org_id)

    mock_state = {
        "review_lifecycle": {
            "status": "PENDING_REVIEW",
            "human_approved": False,
            "history": [],
        }
    }
    mock_record = {
        "id": workflow_id,
        "dispute_id": "test-disp-1",
        "workflow_state": mock_state,
    }

    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with patch("backend.app.modules.payer_preidr.repositories.workflow_repository.get_execution", return_value=mock_record), \
         patch("backend.app.modules.payer_preidr.services.reviewer_lifecycle_service.get_db_connection", return_value=mock_conn):

        # 1. Reviewer approves
        res = apply_review_action(
            workflow_id=workflow_id,
            organization_id=str(org_id),
            actor=reviewer,
            action="APPROVE",
            reason="QPA calculation matches fee schedule.",
            reviewer_notes="Verified itemized EOB lines.",
        )

        assert res.status == ReviewStatus.APPROVED
        assert res.human_approved is True
        assert res.current_reviewer == "dr_reviewer_1"
        assert res.last_decision_reason == "QPA calculation matches fee schedule."
        assert len(res.history) == 1
        assert res.history[0].action == "APPROVE"
        assert res.history[0].reviewer_notes == "Verified itemized EOB lines."


def test_changes_requested_and_resubmission_cycle():
    org_id = uuid4()
    workflow_id = str(uuid4())
    reviewer = _mock_actor(Role.REVIEWER, subject="reviewer_bob", org_id=org_id)
    analyst = _mock_actor(Role.DISPUTE_ANALYST, subject="analyst_alice", org_id=org_id)

    # State: CHANGES_REQUESTED
    mock_state = {
        "review_lifecycle": {
            "status": "CHANGES_REQUESTED",
            "human_approved": False,
            "history": [],
        }
    }
    mock_record = {
        "id": workflow_id,
        "dispute_id": "disp-101",
        "workflow_state": mock_state,
    }

    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with patch("backend.app.modules.payer_preidr.repositories.workflow_repository.get_execution", return_value=mock_record), \
         patch("backend.app.modules.payer_preidr.services.reviewer_lifecycle_service.get_db_connection", return_value=mock_conn):

        # Analyst can resubmit
        res = apply_review_action(
            workflow_id=workflow_id,
            organization_id=str(org_id),
            actor=analyst,
            action="RESUBMIT",
            reason="Added missing provider contracted rate documentation.",
        )

        assert res.status == ReviewStatus.RESUBMITTED
        assert res.human_approved is False
        assert res.current_reviewer == "analyst_alice"
        assert res.history[0].action == "RESUBMIT"
