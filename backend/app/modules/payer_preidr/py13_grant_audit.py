"""Grant audit integrity and isolated SQLite test-function installation for PY-13."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import event

from .agents.py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest
from .py07_security import utc


def _install_sqlite(dbapi_connection, _record=None):
    dbapi_connection.create_function("py13_audit_uuid", 0, lambda: uuid4().hex)
    dbapi_connection.create_function("py13_audit_now", 0, lambda: datetime.now(timezone.utc).isoformat())
    dbapi_connection.create_function(
        "py13_sha256",
        1,
        lambda value: sha256(value.encode("utf-8")).hexdigest(),
        deterministic=True,
    )


def register_sqlite_grant_audit(connection):
    """Install deterministic hashing/UUID SQLite helpers for explicit isolated test runs only."""
    if not getattr(connection.engine, "_py13_audit_functions", False):
        event.listen(connection.engine, "connect", _install_sqlite)
        connection.engine._py13_audit_functions = True
    _install_sqlite(connection.connection.driver_connection)


def verify_grant_audit_event(row):
    """Validate immutable database grant-change evidence or application service grant intent."""
    if (
        not row.operation.startswith("grant.")
        or row.assessment_id is not None
        or row.review_id is not None
        or row.queue_entry_id is not None
        or row.revision is not None
    ):
        raise ValueError("invalid grant audit binding")
    if row.operation.startswith("grant.database_"):
        payload = json.loads(row.payload_snapshot)
        if (
            payload.get("format") != "py13-grant-db-v1"
            or sha256(row.payload_snapshot.encode("utf-8")).hexdigest() != row.payload_digest
        ):
            raise ValueError("database grant audit digest mismatch")
        target = payload.get("after") or payload.get("before")
        if not target or str(target["dispute_id"]).replace("-", "") != str(row.dispute_id).replace("-", ""):
            raise ValueError("database grant audit scope mismatch")
        if payload.get("database_actor") != row.actor_reference or row.operation != "grant.database_" + payload.get(
            "action", ""
        ):
            raise ValueError("database grant audit actor/action mismatch")
        if datetime.fromisoformat(payload["occurred_at"]) != utc(row.occurred_at):
            raise ValueError("database grant audit timestamp mismatch")
    else:
        payload = restore_snapshot(row.payload_snapshot)
        if (
            snapshot_digest(payload) != row.payload_digest
            or payload["actor_reference"] != row.actor_reference
            or row.operation != "grant." + payload.get("action", "")
        ):
            raise ValueError("application grant audit digest/actor mismatch")
        scope = payload["scope"]
        scope_id = scope.dispute_id if hasattr(scope, "dispute_id") else scope["dispute_id"]
        if scope_id != row.dispute_id or payload["occurred_at"] != utc(row.occurred_at):
            raise ValueError("application grant audit scope mismatch")
    return payload
