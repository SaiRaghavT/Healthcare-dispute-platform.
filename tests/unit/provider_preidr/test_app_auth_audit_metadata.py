from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from backend.app.modules.provider_preidr.models.auth import AppAuthAuditEvent


AUDIT_TABLE = AppAuthAuditEvent.__table__
MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "backend"
    / "migrations"
    / "versions"
    / "20261114_0008_structured_audit_fields.py"
)


def _load_migration():
    spec = spec_from_file_location("structured_audit_fields_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_new_audit_columns_have_expected_types_and_remain_nullable():
    columns = AUDIT_TABLE.c
    assert isinstance(columns.organization_id.type, PG_UUID)
    assert columns.organization_id.nullable is True
    assert isinstance(columns.resource_type.type, type(columns.event_type.type))
    assert columns.resource_type.type.length == 32
    assert columns.resource_type.nullable is True
    assert isinstance(columns.resource_id.type, PG_UUID)
    assert columns.resource_id.nullable is True
    assert columns.request_id.type.length == 128
    assert columns.request_id.nullable is True
    assert columns.outcome.type.length == 16
    assert columns.outcome.nullable is True


def test_resource_type_and_outcome_constraints_allow_null_or_documented_values():
    constraints = {
        constraint.name: str(constraint.sqltext)
        for constraint in AUDIT_TABLE.constraints
        if constraint.name in {
            "chk_app_auth_audit_resource_type",
            "chk_app_auth_audit_outcome",
        }
    }
    assert "STAGED_CLAIM" in constraints["chk_app_auth_audit_resource_type"]
    assert "DISPUTE_CLAIM" in constraints["chk_app_auth_audit_resource_type"]
    assert "ANALYSIS" in constraints["chk_app_auth_audit_resource_type"]
    assert "resource_type IS NULL" in constraints["chk_app_auth_audit_resource_type"]
    assert "SUCCESS" in constraints["chk_app_auth_audit_outcome"]
    assert "FAILURE" in constraints["chk_app_auth_audit_outcome"]
    assert "outcome IS NULL" in constraints["chk_app_auth_audit_outcome"]


def test_audit_indexes_preserve_existing_indexes_and_add_context_indexes():
    indexes = {index.name: tuple(column.name for column in index.columns) for index in AUDIT_TABLE.indexes}
    assert indexes["idx_app_auth_audit_user_time"] == ("user_id", "occurred_at")
    assert indexes["idx_app_auth_audit_session_time"] == ("session_id", "occurred_at")
    assert indexes["idx_app_auth_audit_org_time"] == ("organization_id", "occurred_at")
    assert indexes["idx_app_auth_audit_resource"] == ("resource_type", "resource_id")
    assert indexes["idx_app_auth_audit_request"] == ("request_id",)


def test_organization_foreign_key_restricts_deletion_and_does_not_cascade():
    foreign_key = next(
        fk
        for fk in AUDIT_TABLE.foreign_keys
        if fk.parent.name == "organization_id"
    )
    assert foreign_key.target_fullname == "public.organization.organization_id"
    assert foreign_key.ondelete == "RESTRICT"


def test_existing_auth_event_construction_omitting_business_fields_remains_valid():
    event = AppAuthAuditEvent(event_type="LOGIN_SUCCESS")
    assert event.organization_id is None
    assert event.resource_type is None
    assert event.resource_id is None
    assert event.request_id is None
    assert event.outcome is None


def test_migration_upgrade_and_downgrade_are_forward_only_and_scoped():
    migration = _load_migration()
    assert migration.revision == "20261114_0008"
    assert migration.down_revision == "20261114_0007"

    calls = []

    class OperationRecorder:
        def __getattr__(self, operation_name):
            def record(*args, **kwargs):
                calls.append((operation_name, args, kwargs))
            return record

    migration.op = OperationRecorder()
    migration.upgrade()
    upgrade_calls = list(calls)
    calls.clear()
    migration.downgrade()
    downgrade_calls = list(calls)

    added_columns = {
        call[1][1].name
        for call in upgrade_calls
        if call[0] == "add_column"
    }
    assert added_columns == {
        "organization_id", "resource_type", "resource_id", "request_id", "outcome"
    }
    assert {call[0] for call in upgrade_calls} == {
        "add_column", "create_foreign_key", "create_check_constraint", "create_index"
    }
    assert any(
        call[0] == "create_foreign_key" and call[2].get("ondelete") == "RESTRICT"
        for call in upgrade_calls
    )
    assert {call[0] for call in downgrade_calls} == {
        "drop_index", "drop_constraint", "drop_column"
    }
