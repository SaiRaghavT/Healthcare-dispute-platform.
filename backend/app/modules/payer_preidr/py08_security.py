"""Reuse trusted JWT verification; PY-07 grants never imply PY-08 access."""
from uuid import UUID

from sqlalchemy import select, text

from .py07_security import api_error, require_py07_subject, utc
from .py08_persistence_models import PY08AccessGrant

require_py08_subject = require_py07_subject
ROLE_PERMISSIONS = {
    "ASSESSOR": {"deadline.assess", "deadline.read", "deadline.monitor"},
    "REVIEWER": {"deadline.read", "deadline.monitor"},
    "SUPERVISOR": {"deadline.assess", "deadline.read", "deadline.monitor"},
}


def lock_py08_dispute(session, dispute_id):
    if session.get_bind().dialect.name == "sqlite":
        # Reserve SQLite's single writer before reads; PostgreSQL uses scoped locks.
        session.execute(text("BEGIN IMMEDIATE"))
        return
    if session.get_bind().dialect.name != "postgresql":
        return
    if session.execute(text("SHOW transaction_isolation")).scalar() != "read committed":
        raise api_error(503, "locking_unavailable", "PY-08 requires read committed isolation.")
    installed = session.execute(text("""SELECT EXISTS (
        SELECT FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE n.nspname='pre_idr_payer' AND c.relname='py08_access_grants'
          AND t.tgname='py08_access_grants_lock' AND t.tgtype=31 AND t.tgenabled='O'
          AND pn.nspname='pre_idr_payer' AND p.proname='py08_lock_grant_change'
          AND NOT t.tgisinternal) AND current_setting('session_replication_role')='origin'""")).scalar()
    if not installed:
        raise api_error(503, "locking_unavailable", "Trusted PY-08 grant locking is unavailable.")
    session.execute(text("SET LOCAL lock_timeout='5s'"))
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": f"py08/dispute/{UUID(str(dispute_id))}"})


def require_deadline_permission(session, actor, dispute_id, scope_key, claim_id, line_id, cycle_id,
                                permission, now, *, conceal=False):
    grant = session.scalar(select(PY08AccessGrant).where(
        PY08AccessGrant.subject_reference == actor, PY08AccessGrant.dispute_id == dispute_id,
        PY08AccessGrant.scope_key == scope_key, PY08AccessGrant.permission == permission
    ).execution_options(populate_existing=True))
    if (grant is None or not grant.active or utc(grant.valid_until) <= now or not grant.policy_reference.strip()
            or permission not in ROLE_PERMISSIONS.get(grant.role, set())
            or (grant.claim_id, grant.line_id, grant.cycle_id) != (claim_id, line_id, cycle_id)):
        raise api_error(404 if conceal else 403, "not_found" if conceal else "permission_denied",
                        "Requested deadline scope is unavailable or unauthorized.")
    return grant
