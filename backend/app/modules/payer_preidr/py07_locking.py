"""Cooperative PY-07 write serialization without canonical row-write rights."""
from uuid import UUID

from sqlalchemy import text

def lock_dispute(session, dispute_id):
    """Serialize PY-07 writes and grant administration until commit/rollback.

    The prepared access-grant trigger uses the same namespace. Canonical source
    writers do not participate: assessments retain observed snapshots, not a
    guarantee that upstream business facts never change.
    """
    if session.get_bind().dialect.name != "postgresql":
        return  # SQLite tests retain unique constraints and review CAS.
    if session.execute(text("SHOW transaction_isolation")).scalar() != "read committed":
        from .py07_security import api_error
        raise api_error(503, "locking_unavailable", "PY-07 requires read-committed transaction isolation.")
    installed = session.execute(text("""
        SELECT EXISTS (
          SELECT 1 FROM pg_catalog.pg_trigger t
          JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
          JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
          JOIN pg_catalog.pg_namespace pn ON pn.oid=p.pronamespace
          WHERE n.nspname='pre_idr_payer' AND c.relname='py07_access_grants'
            AND t.tgname='py07_access_grants_lock' AND t.tgtype=31
            AND t.tgenabled='O' AND NOT t.tgisinternal
            AND pn.nspname='pre_idr_payer' AND p.proname='py07_lock_grant_change'
        ) AND current_setting('session_replication_role')='origin'
    """)).scalar()
    if not installed:
        from .py07_security import api_error
        raise api_error(503, "locking_unavailable", "Trusted grant locking is not installed.")
    session.execute(text("SET LOCAL lock_timeout='5s'"))
    session.execute(text(
        "SELECT pg_catalog.pg_advisory_xact_lock("
        "pg_catalog.hashtextextended(:key, 0))"
    ), {"key": f"py07/dispute/{UUID(str(dispute_id))}"})
