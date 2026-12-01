"""Verified JWT identity, payer/dispute-scoped access grants, and locking for PY-12."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from .py07_canonical_models import CanonicalDispute
from .py07_security import api_error, require_py07_subject, utc
from .py12_persistence_models import PY12AccessGrant

require_py12_subject = require_py07_subject

READ = frozenset({"assessment.read", "review.read"})
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "GRANT_ADMIN": frozenset({"grant.provision", "grant.revoke", "grant.list"}),
    "ASSESSOR": READ | frozenset({"assessment.execute", "review.create"}),
    "REVIEWER": READ
    | frozenset({"review.create", "review.start", "review.observe", "review.request_information", "review.complete"}),
    "SUPERVISOR": READ
    | frozenset(
        {
            "assessment.execute",
            "review.create",
            "review.start",
            "review.observe",
            "review.request_information",
            "review.complete",
            "review.reject",
        }
    ),
}


def scope_members(scope) -> tuple[tuple[UUID, UUID | None, str | None], ...]:
    members: list[tuple[UUID, UUID | None, str | None]] = []
    for claim in sorted(scope.claims, key=lambda item: str(item.claim_id)):
        if claim.line_ids:
            for line_id in sorted(claim.line_ids, key=str):
                members.append((claim.claim_id, line_id, scope.negotiation_cycle_id))
        else:
            members.append((claim.claim_id, None, scope.negotiation_cycle_id))
    return tuple(members)


def member_key(claim_id: UUID, line_id: UUID | None, cycle_id: str | None) -> str:
    return snapshot_digest((str(claim_id), str(line_id) if line_id is not None else None, cycle_id))


def scope_key(scope) -> str:
    return snapshot_digest(
        (str(scope.dispute_id), sorted(member_key(c, l, cyc) for c, l, cyc in scope_members(scope)))
    )


def lock_dispute(session, dispute_id: UUID) -> None:
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))
        return
    if dialect != "postgresql":
        raise api_error(503, "locking_unavailable", "Unsupported PY-12 database.")
    if session.execute(text("SHOW transaction_isolation")).scalar() != "read committed":
        raise api_error(503, "locking_unavailable", "PY-12 requires read committed isolation.")
    installed = session.execute(
        text(
            """SELECT EXISTS (
                SELECT FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_proc p ON p.oid = t.tgfoid
                JOIN pg_namespace pn ON pn.oid = p.pronamespace
                WHERE n.nspname = 'pre_idr_payer'
                  AND c.relname = 'py12_access_grants'
                  AND t.tgname = 'py12_access_grants_lock'
                  AND t.tgtype = 31
                  AND t.tgenabled = 'O'
                  AND pn.nspname = 'pre_idr_payer'
                  AND p.proname = 'py12_lock_grant_change'
                  AND NOT t.tgisinternal
            ) AND current_setting('session_replication_role') = 'origin'"""
        )
    ).scalar()
    if not installed:
        raise api_error(503, "locking_unavailable", "Trusted PY-12 grant locking is unavailable.")
    session.execute(text("SET LOCAL lock_timeout = '5s'"))
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"py12/dispute/{UUID(str(dispute_id))}"},
    )


def authorize(
    session,
    subject: str,
    scope,
    permission: str,
    now,
    *,
    conceal: bool = False,
    provider=None,
) -> UUID:
    dispute = session.get(CanonicalDispute, scope.dispute_id, populate_existing=True)
    if (
        dispute is None
        or dispute.workflow_side != "PAYER"
        or dispute.organization_type != "PAYER"
        or (scope.caller_organization_id is not None and dispute.organization_id != scope.caller_organization_id)
    ):
        raise api_error(
            404 if conceal else 403,
            "not_found" if conceal else "permission_denied",
            "Financial exposure dispute scope is unavailable or unauthorized.",
        )

    payer_org_id = dispute.organization_id
    for claim_id, line_id, cycle_id in scope_members(scope):
        mkey = member_key(claim_id, line_id, cycle_id)
        row = session.scalar(
            select(PY12AccessGrant)
            .where(
                PY12AccessGrant.subject_reference == subject,
                PY12AccessGrant.dispute_id == scope.dispute_id,
                PY12AccessGrant.payer_organization_id == payer_org_id,
                PY12AccessGrant.member_key == mkey,
                PY12AccessGrant.permission == permission,
            )
            .execution_options(populate_existing=True)
        )
        if (
            row is None
            or not row.active
            or utc(row.valid_until) <= now
            or not row.policy_reference.strip()
            or permission not in ROLE_PERMISSIONS.get(row.role, frozenset())
            or (row.claim_id, row.line_id, row.cycle_id) != (claim_id, line_id, cycle_id)
        ):
            raise api_error(
                404 if conceal else 403,
                "not_found" if conceal else "permission_denied",
                "Financial exposure scope is unavailable or unauthorized.",
            )

    if provider is not None:
        try:
            allowed = provider(session, subject, scope, permission, now)
        except Exception:
            raise api_error(503, "authorization_unavailable", "Trusted PY-12 authorization is unavailable.") from None
        if allowed is not True:
            raise api_error(
                404 if conceal else 403,
                "not_found" if conceal else "permission_denied",
                "Trusted policy denied this operation.",
            )
    return payer_org_id
