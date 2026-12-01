"""Internal trusted PY-13 grant administration; actor comes from verified JWT, never request body.

Bootstrap admin grants require an approved operational procedure. Database triggers audit
every raw grant mutation independently; this service adds authenticated intent, CAS, and retry control.
"""
from __future__ import annotations

from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, StrictBool, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .py07_canonical_models import CanonicalClaim, CanonicalLine
from .py07_security import api_error, utc
from .py13_api_schemas import Digest, Identifier, PY13APIModel
from .py13_persistence_models import PY13AccessGrant, PY13AuditEvent
from .py13_persistence_service import _clean, _key, _record_idempotency, _replay
from .py13_security import ROLE_PERMISSIONS, authorize, lock_dispute, member_key, scope_members


class TriageGrantChange(PY13APIModel):
    action: Literal["create", "modify", "revoke", "expire"]
    subject_reference: Identifier
    permission: Identifier
    role: Literal["ASSESSOR", "REVIEWER", "SUPERVISOR", "GRANT_ADMIN"] | None = None
    policy_reference: Identifier | None = None
    valid_until: AwareDatetime | None = None
    active: StrictBool = True
    expected_digest: Digest | None = None

    @model_validator(mode="after")
    def complete(self):
        if self.action in {"create", "modify"}:
            if (
                not self.role
                or self.permission not in ROLE_PERMISSIONS[self.role]
                or not self.policy_reference
                or self.valid_until is None
            ):
                raise ValueError("explicit valid role, capability, policy, and expiry are required")
        if (self.action == "create") != (self.expected_digest is None):
            raise ValueError("existing grant mutations require expected_digest")
        return self


def grant_snapshot(row: PY13AccessGrant) -> dict:
    return {
        name: (utc(getattr(row, name)) if name == "valid_until" else getattr(row, name))
        for name in (
            "subject_reference",
            "dispute_id",
            "payer_organization_id",
            "member_key",
            "permission",
            "claim_id",
            "line_id",
            "cycle_id",
            "role",
            "policy_reference",
            "valid_until",
            "active",
        )
    }


def change_access_grant(session, actor: str, scope, change, key: str, clock, *, grants=None) -> dict:
    """Apply atomic member-scoped grant change with self-administration denial, CAS, and idempotency."""
    _key(key)
    parsed = (
        TriageGrantChange.model_validate(change.model_dump(mode="python"))
        if isinstance(change, TriageGrantChange)
        else TriageGrantChange.model_validate(change)
    )
    _clean(session)
    if actor == parsed.subject_reference:
        raise api_error(403, "grant_self_administration_denied", "Grant administrators cannot change their own grants.")
    members = scope_members(scope)
    if len(members) != 1:
        raise api_error(422, "invalid_grant_scope", "Grant operations require one explicit canonical member.")
    capability = "grant.provision" if parsed.action in {"create", "modify"} else "grant.revoke"
    operation = "grant." + parsed.action
    digest = snapshot_digest((scope, parsed))
    try:
        lock_dispute(session, scope.dispute_id)
        now = clock()
        org = authorize(session, actor, scope, capability, now, provider=grants)
        cid, lid, cycle = members[0]
        claim = session.get(CanonicalClaim, cid, populate_existing=True)
        line = (
            session.execute(
                select(CanonicalLine.dispute_claim_id, CanonicalLine.dispute_id).where(CanonicalLine.line_item_id == lid)
            ).one_or_none()
            if lid
            else None
        )
        if (
            claim is None
            or claim.dispute_id != scope.dispute_id
            or claim.claim_number != scope.claims[0].claim_number
            or (lid is not None and (line is None or (line.dispute_claim_id, line.dispute_id) != (cid, scope.dispute_id)))
        ):
            raise api_error(422, "canonical_scope_mismatch", "Grant target must match canonical ownership.")

        replay = _replay(session, actor, operation, key, digest)
        if replay is not None:
            session.commit()
            return replay

        mkey = member_key(cid, lid, cycle)
        row = session.scalar(
            select(PY13AccessGrant)
            .where(
                PY13AccessGrant.subject_reference == parsed.subject_reference,
                PY13AccessGrant.dispute_id == scope.dispute_id,
                PY13AccessGrant.member_key == mkey,
                PY13AccessGrant.permission == parsed.permission,
            )
            .execution_options(populate_existing=True)
        )
        before = grant_snapshot(row) if row else None
        if parsed.action == "create" and row is not None:
            raise api_error(409, "grant_exists", "Grant already exists.")
        if parsed.action != "create" and (before is None or snapshot_digest(before) != parsed.expected_digest):
            raise api_error(409, "stale_grant", "Grant state changed.")
        if parsed.action in {"create", "modify"} and parsed.valid_until <= now:
            raise api_error(422, "invalid_grant_expiry", "A future expiry is required.")
        if parsed.action == "expire" and utc(row.valid_until) > now:
            raise api_error(409, "grant_not_expired", "Grant has not expired.")

        checked = clock()
        authorize(session, actor, scope, capability, checked, provider=grants)
        if parsed.action in {"create", "modify"} and parsed.valid_until <= checked:
            raise api_error(422, "invalid_grant_expiry", "Grant expired during authorization.")

        if row is None:
            row = PY13AccessGrant(
                subject_reference=parsed.subject_reference,
                dispute_id=scope.dispute_id,
                payer_organization_id=org,
                member_key=mkey,
                permission=parsed.permission,
                claim_id=cid,
                line_id=lid,
                cycle_id=cycle,
            )
            session.add(row)
        if parsed.action in {"create", "modify"}:
            row.role, row.policy_reference, row.valid_until, row.active = (
                parsed.role,
                parsed.policy_reference,
                utc(parsed.valid_until),
                parsed.active,
            )
        else:
            row.active = False

        after = grant_snapshot(row)
        payload = dict(
            actor_reference=actor,
            occurred_at=checked,
            action=parsed.action,
            scope=scope,
            target_subject=parsed.subject_reference,
            permission=parsed.permission,
            before=before,
            after=after,
            before_digest=snapshot_digest(before),
            after_digest=snapshot_digest(after),
        )
        identifier = uuid4()
        session.add(
            PY13AuditEvent(
                id=identifier,
                dispute_id=scope.dispute_id,
                assessment_id=None,
                review_id=None,
                queue_entry_id=None,
                revision=None,
                actor_reference=actor,
                operation=operation,
                occurred_at=checked,
                payload_snapshot=snapshot_json(payload),
                payload_digest=snapshot_digest(payload),
            )
        )
        response = dict(audit_id=identifier, operation=operation, grant_digest=snapshot_digest(after), grant=after)
        _record_idempotency(session, actor, operation, key, scope.dispute_id, digest, response, checked)
        session.commit()
        return response
    except IntegrityError:
        session.rollback()
        raise api_error(409, "concurrent_grant_change", "Concurrent grant request changed this target.") from None
    except Exception:
        session.rollback()
        raise
