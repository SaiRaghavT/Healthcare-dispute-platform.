from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import Mock

import pytest

from backend.app.modules.provider_preidr.schemas.api import (
    ClaimAnalysisHistoryResponse,
    ClaimAnalysisResponse,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
    record_business_audit_event,
)


USER_ID = UUID("31750989-5023-4d4c-ad58-7814820ab001")
ORG_ID = UUID("31750989-5023-4d4c-ad58-7814820ab002")
RESOURCE_ID = UUID("31750989-5023-4d4c-ad58-7814820ab003")


@pytest.mark.parametrize(
    "event_type,resource_type",
    [
        (BusinessAuditEventType.A02_ANALYSIS_EXECUTED, BusinessAuditResourceType.STAGED_CLAIM),
        (BusinessAuditEventType.A02_ANALYSIS_VIEWED, BusinessAuditResourceType.ANALYSIS),
        (BusinessAuditEventType.A02_ANALYSIS_HISTORY_VIEWED, BusinessAuditResourceType.DISPUTE_CLAIM),
    ],
)
@pytest.mark.parametrize("outcome", [BusinessAuditOutcome.SUCCESS, BusinessAuditOutcome.FAILURE])
def test_supported_events_are_attributed_and_added_to_supplied_session(event_type, resource_type, outcome):
    db = Mock()
    event = record_business_audit_event(
        db,
        user_id=USER_ID,
        organization_id=ORG_ID,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=RESOURCE_ID,
        request_id="req-abc-123",
        outcome=outcome,
        metadata={"source_type": "STAGED", "returned_count": 2},
    )

    assert event.user_id == USER_ID
    assert event.organization_id == ORG_ID
    assert event.event_type == event_type.value
    assert event.resource_type == resource_type.value
    assert event.resource_id == RESOURCE_ID
    assert event.request_id == "req-abc-123"
    assert event.outcome == outcome.value
    assert event.details == {"source_type": "STAGED", "returned_count": 2}
    db.add.assert_called_once_with(event)
    db.flush.assert_called_once_with()
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("user_id", "not-uuid"),
        ("organization_id", "not-uuid"),
        ("resource_id", "not-uuid"),
        ("event_type", "LOGIN_SUCCESS"),
        ("resource_type", "PATIENT"),
        ("outcome", "MAYBE"),
        ("request_id", "bad request id"),
    ],
)
def test_invalid_event_fields_are_rejected(field, value):
    args = {
        "user_id": USER_ID,
        "organization_id": ORG_ID,
        "event_type": BusinessAuditEventType.A02_ANALYSIS_VIEWED,
        "resource_type": BusinessAuditResourceType.ANALYSIS,
        "resource_id": RESOURCE_ID,
        "request_id": None,
        "outcome": BusinessAuditOutcome.SUCCESS,
    }
    args[field] = value
    with pytest.raises((TypeError, ValueError)):
        record_business_audit_event(Mock(), **args)


def test_event_and_resource_type_must_be_a_valid_pair():
    with pytest.raises(ValueError, match="not valid for this event_type"):
        record_business_audit_event(
            Mock(),
            user_id=USER_ID,
            organization_id=ORG_ID,
            event_type=BusinessAuditEventType.A02_ANALYSIS_VIEWED,
            resource_type=BusinessAuditResourceType.STAGED_CLAIM,
            resource_id=RESOURCE_ID,
            request_id=None,
            outcome=BusinessAuditOutcome.SUCCESS,
        )


@pytest.mark.parametrize(
    "metadata",
    [
        {"patient_id": str(uuid4())},
        {"patient_name": "redacted"},
        {"clinical_data": "redacted"},
        {"financial_line_details": "redacted"},
        {"access_token": "secret"},
        {"exception_message": "raw exception"},
        {"stack_trace": "trace"},
        {"unapproved_field": "value"},
    ],
)
def test_sensitive_or_unapproved_metadata_is_rejected(metadata):
    db = Mock()
    with pytest.raises(ValueError, match="unsupported fields"):
        record_business_audit_event(
            db,
            user_id=USER_ID,
            organization_id=ORG_ID,
            event_type=BusinessAuditEventType.A02_ANALYSIS_VIEWED,
            resource_type=BusinessAuditResourceType.ANALYSIS,
            resource_id=RESOURCE_ID,
            request_id=None,
            outcome=BusinessAuditOutcome.SUCCESS,
            metadata=metadata,
        )
    db.add.assert_not_called()


def test_safe_metadata_is_limited_to_validated_operational_fields():
    event = record_business_audit_event(
        Mock(),
        user_id=USER_ID,
        organization_id=ORG_ID,
        event_type="A02_ANALYSIS_EXECUTED",
        resource_type="ANALYSIS",
        resource_id=RESOURCE_ID,
        request_id=None,
        outcome="FAILURE",
        metadata={
            "failure_code": "ANALYSIS_TIMEOUT",
            "source_type": "CANONICAL",
            "analysis_id": RESOURCE_ID,
            "analysis_version": 3,
            "retry_count": 1,
            "idempotent": False,
        },
    )
    assert event.details == {
        "failure_code": "ANALYSIS_TIMEOUT",
        "source_type": "CANONICAL",
        "analysis_id": str(RESOURCE_ID),
        "analysis_version": 3,
        "retry_count": 1,
        "idempotent": False,
    }


def test_request_ip_and_safe_user_agent_are_captured_but_token_like_user_agent_is_dropped():
    safe_request = SimpleNamespace(
        client=SimpleNamespace(host="192.0.2.10"),
        headers={"user-agent": "Portal/1.2"},
    )
    event = record_business_audit_event(
        Mock(),
        user_id=USER_ID,
        organization_id=ORG_ID,
        event_type="A02_ANALYSIS_VIEWED",
        resource_type="ANALYSIS",
        resource_id=RESOURCE_ID,
        request_id="trace:001",
        outcome="SUCCESS",
        request=safe_request,
    )
    assert event.ip_address == "192.0.2.10"
    assert event.user_agent == "Portal/1.2"

    unsafe_request = SimpleNamespace(
        client=None,
        headers={"user-agent": "Portal Bearer do-not-log"},
    )
    event = record_business_audit_event(
        Mock(),
        user_id=USER_ID,
        organization_id=ORG_ID,
        event_type="A02_ANALYSIS_VIEWED",
        resource_type="ANALYSIS",
        resource_id=RESOURCE_ID,
        request_id=None,
        outcome="SUCCESS",
        request=unsafe_request,
    )
    assert event.user_agent is None


def test_flush_failure_propagates_without_commit_or_rollback():
    db = Mock()
    db.flush.side_effect = RuntimeError("database write failed")
    with pytest.raises(RuntimeError, match="database write failed"):
        record_business_audit_event(
            db,
            user_id=USER_ID,
            organization_id=ORG_ID,
            event_type="A02_ANALYSIS_VIEWED",
            resource_type="ANALYSIS",
            resource_id=RESOURCE_ID,
            request_id=None,
            outcome="SUCCESS",
        )
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_a02_response_schemas_do_not_expose_audit_event_fields():
    assert not {"event_type", "organization_id", "outcome", "request_id"} & set(
        ClaimAnalysisResponse.model_fields
    )
    assert not {"event_type", "organization_id", "outcome", "request_id"} & set(
        ClaimAnalysisHistoryResponse.model_fields
    )
