
"""Append structured A02 and A03 business audit events.

The service validates fields and flushes the new event, but never commits or
rolls back. The caller owns the transaction and must not suppress persistence
errors.

Identifiers passed here must come from authenticated principal data and
verified claim-owner resolution. UUID validation checks shape, not provenance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping
from uuid import UUID

from fastapi import Request
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent


class BusinessAuditEventType(str, Enum):
    CANONICAL_CLAIM_DISPUTE_LINKED = "CANONICAL_CLAIM_DISPUTE_LINKED"
    REMITTANCE_ASSOCIATED = "REMITTANCE_ASSOCIATED"
    A01_CLAIM_IMPORTED = "A01_CLAIM_IMPORTED"
    A01_CLAIM_REGISTERED = "A01_CLAIM_REGISTERED"
    A01_CLAIM_APPROVAL_DECIDED = "A01_CLAIM_APPROVAL_DECIDED"
    # A02 events
    A02_ANALYSIS_EXECUTED = "A02_ANALYSIS_EXECUTED"
    A02_ANALYSIS_VIEWED = "A02_ANALYSIS_VIEWED"
    A02_ANALYSIS_HISTORY_VIEWED = "A02_ANALYSIS_HISTORY_VIEWED"

    # A03 events
    A03_UNDERPAYMENT_ASSESSMENT_EXECUTED = (
        "A03_UNDERPAYMENT_ASSESSMENT_EXECUTED"
    )
    A03_UNDERPAYMENT_ASSESSMENT_VIEWED = (
        "A03_UNDERPAYMENT_ASSESSMENT_VIEWED"
    )
    A03_UNDERPAYMENT_HISTORY_VIEWED = (
        "A03_UNDERPAYMENT_HISTORY_VIEWED"
    )


class BusinessAuditResourceType(str, Enum):
    CANONICAL_CLAIM = "CANONICAL_CLAIM"
    STAGED_CLAIM = "STAGED_CLAIM"
    DISPUTE_CLAIM = "DISPUTE_CLAIM"
    ANALYSIS = "ANALYSIS"
    UNDERPAYMENT_ASSESSMENT = "UNDERPAYMENT_ASSESSMENT"


class BusinessAuditOutcome(str, Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


@dataclass
class BusinessAuditContext:
    """Trusted actor/source context passed from an authorized route."""

    user_id: UUID
    organization_id: UUID
    resource_type: BusinessAuditResourceType
    resource_id: UUID
    request_id: str | None = None
    request: Request | None = None
    audit_committed: bool = False


_SAFE_METADATA_FIELDS = {
    "dispute_id",
    "dispute_claim_id",
    "adjudication_record_id",
    "decision_id",
    "approval_id",
    "canonical_claim_id",
    "decision",
    "failure_code",
    "source_type",
    "analysis_id",
    "analysis_version",
    "assessment_id",
    "assessment_version",
    "finding_count",
    "returned_count",
    "retry_count",
    "idempotent",
    "automatic_registration",
}

_SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

_RESOURCE_TYPES_BY_EVENT = {
    BusinessAuditEventType.CANONICAL_CLAIM_DISPUTE_LINKED: frozenset({BusinessAuditResourceType.CANONICAL_CLAIM}),
    BusinessAuditEventType.REMITTANCE_ASSOCIATED: frozenset({BusinessAuditResourceType.CANONICAL_CLAIM}),
    BusinessAuditEventType.A01_CLAIM_IMPORTED: frozenset({BusinessAuditResourceType.STAGED_CLAIM}),
    BusinessAuditEventType.A01_CLAIM_REGISTERED: frozenset({BusinessAuditResourceType.CANONICAL_CLAIM}),
    BusinessAuditEventType.A01_CLAIM_APPROVAL_DECIDED: frozenset(
        {BusinessAuditResourceType.STAGED_CLAIM}
    ),
    # A02
    BusinessAuditEventType.A02_ANALYSIS_EXECUTED: frozenset(
        BusinessAuditResourceType
    ),
    BusinessAuditEventType.A02_ANALYSIS_VIEWED: frozenset(
        {BusinessAuditResourceType.ANALYSIS}
    ),
    BusinessAuditEventType.A02_ANALYSIS_HISTORY_VIEWED: frozenset(
        {
            BusinessAuditResourceType.STAGED_CLAIM,
            BusinessAuditResourceType.DISPUTE_CLAIM,
        }
    ),

    # A03 execution is associated with the source A02 analysis.
    BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_EXECUTED: frozenset(
        {BusinessAuditResourceType.ANALYSIS}
    ),

    # Viewing a specific persisted A03 result is associated with its assessment.
    BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_VIEWED: frozenset(
        {BusinessAuditResourceType.UNDERPAYMENT_ASSESSMENT}
    ),

    # History is associated with the source A02 analysis.
    BusinessAuditEventType.A03_UNDERPAYMENT_HISTORY_VIEWED: frozenset(
        {BusinessAuditResourceType.ANALYSIS}
    ),
}


def _required_uuid(value: UUID, field_name: str) -> UUID:
    if not isinstance(value, UUID):
        raise TypeError(f"{field_name} must be a UUID.")
    return value


def _enum_value(value: Any, enum_type: type[Enum], field_name: str) -> str:
    try:
        return enum_type(value).value
    except (ValueError, TypeError) as exc:
        allowed = ", ".join(member.value for member in enum_type)
        raise ValueError(
            f"Unsupported {field_name}; allowed values: {allowed}."
        ) from exc


def _safe_metadata(
    metadata: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if metadata is None:
        return {}

    if not isinstance(metadata, Mapping):
        raise TypeError(
            "metadata must be a mapping of approved safe fields."
        )

    unknown = set(metadata) - _SAFE_METADATA_FIELDS
    if unknown:
        raise ValueError(
            "metadata contains unsupported fields: "
            + ", ".join(sorted(map(str, unknown)))
        )

    result: dict[str, Any] = {}

    uuid_fields = {
        "dispute_id",
        "dispute_claim_id",
        "adjudication_record_id",
        "decision_id",
        "analysis_id",
        "assessment_id",
        "approval_id",
        "canonical_claim_id",
    }

    positive_integer_fields = {
        "analysis_version",
        "assessment_version",
    }

    nonnegative_integer_fields = {
        "finding_count",
        "returned_count",
        "retry_count",
    }

    for key, value in metadata.items():
        if key in {"failure_code", "source_type", "decision"}:
            if not isinstance(value, str) or not _SAFE_CODE.fullmatch(value):
                raise ValueError(
                    f"metadata.{key} must be a safe uppercase code."
                )

            if key == "source_type" and value not in {
                "STAGED",
                "CANONICAL",
                "CANONICAL_CLAIM",
            }:
                raise ValueError(
                    "metadata.source_type must be STAGED or CANONICAL."
                )
            if key == "decision" and value not in {
                "APPROVE",
                "APPROVED",
                "REJECT",
                "REJECTED",
                "RETURNED_FOR_CORRECTION",
            }:
                raise ValueError("metadata.decision is not a claim approval decision.")

        elif key in uuid_fields:
            result[key] = str(
                _required_uuid(value, f"metadata.{key}")
            )
            continue

        elif key in positive_integer_fields:
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value < 1
            ):
                raise ValueError(
                    f"metadata.{key} must be an integer >= 1."
                )

        elif key in nonnegative_integer_fields:
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                raise ValueError(
                    f"metadata.{key} must be an integer >= 0."
                )

        elif key in {"idempotent", "automatic_registration"}:
            if not isinstance(value, bool):
                raise ValueError(
                    f"metadata.{key} must be a boolean."
                )

        result[key] = value

    return result


def _request_context(
    request: Request | None,
) -> tuple[str | None, str | None]:
    if request is None:
        return None, None

    ip_address = request.client.host[:64] if request.client else None
    user_agent = request.headers.get("user-agent")

    if user_agent and re.search(
        r"(?i)(bearer\s+\S+|(?:access[_-]?token|refresh[_-]?token|password|secret)=\S+)",
        user_agent,
    ):
        user_agent = None

    return ip_address, user_agent[:512] if user_agent else None


def record_business_audit_event(
    db: Session,
    *,
    user_id: UUID,
    organization_id: UUID,
    event_type: BusinessAuditEventType | str,
    resource_type: BusinessAuditResourceType | str,
    resource_id: UUID,
    request_id: str | None,
    outcome: BusinessAuditOutcome | str,
    metadata: Mapping[str, Any] | None = None,
    request: Request | None = None,
) -> AppAuthAuditEvent:
    """Stage and flush one A02/A03 business event without closing its transaction."""

    actor_id = _required_uuid(user_id, "user_id")
    provider_id = _required_uuid(organization_id, "organization_id")

    event_value = _enum_value(
        event_type,
        BusinessAuditEventType,
        "event_type",
    )
    resource_value = _enum_value(
        resource_type,
        BusinessAuditResourceType,
        "resource_type",
    )
    outcome_value = _enum_value(
        outcome,
        BusinessAuditOutcome,
        "outcome",
    )

    event_enum = BusinessAuditEventType(event_value)
    resource_enum = BusinessAuditResourceType(resource_value)

    if resource_enum not in _RESOURCE_TYPES_BY_EVENT[event_enum]:
        raise ValueError(
            "resource_type is not valid for this event_type."
        )

    if not isinstance(resource_id, UUID):
        raise TypeError("resource_id must be a UUID.")

    if request_id is not None:
        if (
            not isinstance(request_id, str)
            or not _SAFE_REQUEST_ID.fullmatch(request_id)
        ):
            raise ValueError(
                "request_id must be 1-128 safe ASCII identifier characters."
            )

    details = _safe_metadata(metadata)
    ip_address, user_agent = _request_context(request)

    event = AppAuthAuditEvent(
        user_id=actor_id,
        organization_id=provider_id,
        event_type=event_value,
        resource_type=resource_value,
        resource_id=resource_id,
        request_id=request_id,
        outcome=outcome_value,
        ip_address=ip_address,
        user_agent=user_agent,
        details=details,
    )

    db.add(event)
    db.flush()

    return event
