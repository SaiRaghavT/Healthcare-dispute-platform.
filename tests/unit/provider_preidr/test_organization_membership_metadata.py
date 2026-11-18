"""Database-free parity checks for existing organization membership metadata."""

from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.sqltypes import Boolean, DateTime, String, Text

from backend.app.modules.provider_preidr.models.auth import AppUser
from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)
from backend.app.modules.provider_preidr.models.referenced_tables import metadata


def _columns(table):
    return {column.name: column for column in table.columns}


def _unique_columns(table):
    return {
        tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }


def _foreign_key_pairs(table):
    return {
        (
            tuple(element.parent.name for element in constraint.elements),
            tuple(element.target_fullname for element in constraint.elements),
        )
        for constraint in table.foreign_key_constraints
    }


def test_user_organization_columns_match_live_postgresql_types_defaults_and_nullability():
    columns = _columns(user_organization)
    assert list(columns) == [
        "user_organization_id", "user_id", "organization_id", "role_id",
        "is_active", "joined_at", "organization_type",
    ]
    for name in ("user_organization_id", "user_id", "organization_id", "role_id"):
        assert isinstance(columns[name].type, PG_UUID)
    assert columns["user_organization_id"].nullable is False
    assert str(columns["user_organization_id"].server_default.arg) == "gen_random_uuid()"
    for name in ("user_id", "organization_id", "role_id"):
        assert columns[name].nullable is False
        assert columns[name].server_default is None

    assert isinstance(columns["is_active"].type, Boolean)
    assert columns["is_active"].nullable is False
    assert str(columns["is_active"].server_default.arg) == "true"
    assert isinstance(columns["joined_at"].type, DateTime)
    assert columns["joined_at"].type.timezone is True
    assert columns["joined_at"].nullable is True
    assert str(columns["joined_at"].server_default.arg) == "now()"
    assert isinstance(columns["organization_type"].type, String)
    assert columns["organization_type"].type.length == 30
    assert columns["organization_type"].nullable is False


def test_user_organization_keys_foreign_keys_checks_and_index_match_live_schema():
    assert user_organization.primary_key.name == "user_organization_pkey"
    assert user_organization.primary_key.columns.keys() == ["user_organization_id"]
    assert _unique_columns(user_organization) == {("user_id", "organization_id")}

    assert _foreign_key_pairs(user_organization) == {
        (("user_id",), ("public.app_user.user_id",)),
        (("organization_id",), ("public.organization.organization_id",)),
        (("role_id",), ("public.role.role_id",)),
        (
            ("organization_id", "organization_type"),
            ("public.organization.organization_id", "public.organization.organization_type"),
        ),
        (
            ("role_id", "organization_type"),
            ("public.role.role_id", "public.role.organization_type"),
        ),
    }
    assert next(iter(user_organization.foreign_keys)).column.table is not None
    assert AppUser.__table__.fullname == "public.app_user"

    checks = {constraint.name: str(constraint.sqltext) for constraint in user_organization.constraints if constraint.__class__.__name__ == "CheckConstraint"}
    assert checks == {"chk_user_org_type": "organization_type IN ('PROVIDER', 'PAYER')"}
    indexes = {
        index.name: tuple(column.name for column in index.columns)
        for index in user_organization.indexes
    }
    assert indexes == {"idx_user_organization_org_user": ("organization_id", "user_id")}


def test_role_columns_match_live_postgresql_types_defaults_and_nullability():
    columns = _columns(organization_role)
    assert list(columns) == ["role_id", "role_name", "description", "created_at", "organization_type"]
    assert isinstance(columns["role_id"].type, PG_UUID)
    assert columns["role_id"].nullable is False
    assert str(columns["role_id"].server_default.arg) == "gen_random_uuid()"

    assert isinstance(columns["role_name"].type, String)
    assert columns["role_name"].type.length == 50
    assert columns["role_name"].nullable is False
    assert columns["role_name"].server_default is None
    assert isinstance(columns["description"].type, Text)
    assert columns["description"].nullable is True
    assert columns["description"].server_default is None
    assert isinstance(columns["created_at"].type, DateTime)
    assert columns["created_at"].type.timezone is True
    assert columns["created_at"].nullable is True
    assert str(columns["created_at"].server_default.arg) == "now()"
    assert isinstance(columns["organization_type"].type, String)
    assert columns["organization_type"].type.length == 30
    assert columns["organization_type"].nullable is False


def test_role_keys_checks_and_organization_composite_target_match_live_schema():
    assert organization_role.primary_key.name == "role_pkey"
    assert organization_role.primary_key.columns.keys() == ["role_id"]
    assert _unique_columns(organization_role) == {
        ("role_name",),
        ("role_id", "organization_type"),
    }
    checks = {constraint.name: str(constraint.sqltext) for constraint in organization_role.constraints if constraint.__class__.__name__ == "CheckConstraint"}
    assert checks == {"chk_role_organization_type": "organization_type IN ('PROVIDER', 'PAYER')"}

    organization = metadata.tables["public.organization"]
    assert isinstance(organization.c.organization_id.type, PG_UUID)
    assert organization.c.organization_id.nullable is False
    assert str(organization.c.organization_id.server_default.arg) == "gen_random_uuid()"
    assert organization.c.organization_type.type.length == 20
    assert organization.c.organization_type.nullable is False
    assert ("organization_id", "organization_type") in _unique_columns(organization)
