"""SQLAlchemy Core metadata for the existing organization membership tables."""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from backend.app.core.base import Base


user_organization = Table(
    "user_organization",
    Base.metadata,
    Column(
        "user_organization_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("role_id", UUID(as_uuid=True), nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("joined_at", DateTime(timezone=True), nullable=True, server_default=func.now()),
    Column("organization_type", String(30), nullable=False),
    PrimaryKeyConstraint("user_organization_id", name="user_organization_pkey"),
    UniqueConstraint(
        "user_id",
        "organization_id",
        name="user_organization_user_id_organization_id_key",
    ),
    ForeignKeyConstraint(
        ["user_id"],
        ["public.app_user.user_id"],
        name="user_organization_user_id_fkey",
    ),
    ForeignKeyConstraint(
        ["organization_id"],
        ["public.organization.organization_id"],
        name="user_organization_organization_id_fkey",
    ),
    ForeignKeyConstraint(
        ["role_id"],
        ["public.role.role_id"],
        name="user_organization_role_id_fkey",
    ),
    ForeignKeyConstraint(
        ["organization_id", "organization_type"],
        ["public.organization.organization_id", "public.organization.organization_type"],
        name="fk_user_org_type",
    ),
    ForeignKeyConstraint(
        ["role_id", "organization_type"],
        ["public.role.role_id", "public.role.organization_type"],
        name="fk_user_org_role_type",
    ),
    CheckConstraint(
        "organization_type IN ('PROVIDER', 'PAYER')",
        name="chk_user_org_type",
    ),
    Index(
        "idx_user_organization_org_user",
        "organization_id",
        "user_id",
    ),
    schema="public",
    extend_existing=True,
)

organization_role = Table(
    "role",
    Base.metadata,
    Column(
        "role_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("role_name", String(50), nullable=False),
    Column("description", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=True, server_default=func.now()),
    Column("organization_type", String(30), nullable=False),
    PrimaryKeyConstraint("role_id", name="role_pkey"),
    UniqueConstraint("role_name", name="role_role_name_key"),
    UniqueConstraint(
        "role_id",
        "organization_type",
        name="uq_role_id_organization_type",
    ),
    CheckConstraint(
        "organization_type IN ('PROVIDER', 'PAYER')",
        name="chk_role_organization_type",
    ),
    schema="public",
    extend_existing=True,
)


__all__ = ["organization_role", "user_organization"]
