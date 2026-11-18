"""Application human identities and authentication audit records."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class AppUser(Base):
    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("email_normalized", name="uq_app_user_email_normalized"),
        CheckConstraint("email_normalized = lower(btrim(email_normalized))", name="chk_app_user_email_normalized"),
        Index("idx_app_user_active", "is_active"),
        {"schema": "public"},
    )

    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    # Legacy directory fields remain required by the existing deployed table.
    email: Mapped[str] = mapped_column(String, nullable=False)
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppRole(Base):
    __tablename__ = "app_role"
    __table_args__ = ({"schema": "public"},)

    role_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)


class AppPermission(Base):
    __tablename__ = "app_permission"
    __table_args__ = ({"schema": "public"},)

    permission_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)


class AppRolePermission(Base):
    __tablename__ = "app_role_permission"
    __table_args__ = (
        CheckConstraint("(revoked_at IS NULL AND revoked_by_user_id IS NULL) OR revoked_at IS NOT NULL", name="chk_app_role_permission_revocation"),
        Index("uq_app_role_permission_active", "role_id", "permission_id", unique=True, postgresql_where=text("revoked_at IS NULL")),
        Index("idx_app_role_permission_role", "role_id"),
        {"schema": "public"},
    )

    role_permission_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    role_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_role.role_id", ondelete="RESTRICT"), nullable=False)
    permission_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_permission.permission_id", ondelete="RESTRICT"), nullable=False)
    granted_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppUserRole(Base):
    __tablename__ = "app_user_role"
    __table_args__ = (
        CheckConstraint("(revoked_at IS NULL AND revoked_by_user_id IS NULL) OR (revoked_at IS NOT NULL)", name="chk_app_user_role_revocation"),
        Index("uq_app_user_role_active", "user_id", "role_id", unique=True, postgresql_where=text("revoked_at IS NULL")),
        Index("idx_app_user_role_role", "role_id"),
        {"schema": "public"},
    )

    assignment_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False)
    role_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_role.role_id", ondelete="RESTRICT"), nullable=False)
    granted_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    revoked_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppUserSession(Base):
    """One row per refresh-token generation; rows share a revocation family."""

    __tablename__ = "app_user_session"
    __table_args__ = (
        UniqueConstraint("refresh_token_hash", name="uq_app_session_refresh_hash"),
        Index("idx_app_session_family", "token_family_id"),
        Index("idx_app_session_user_expiry", "user_id", "expires_at"),
        {"schema": "public"},
    )

    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    token_family_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    csrf_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_session_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user_session.session_id", ondelete="RESTRICT"))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    ip_address: Mapped[str | None] = mapped_column(String(64))


class AppAuthAuditEvent(Base):
    __tablename__ = "app_auth_audit_event"
    __table_args__ = (
        CheckConstraint(
            "resource_type IS NULL OR resource_type IN "
            "('STAGED_CLAIM', 'DISPUTE_CLAIM', 'ANALYSIS', 'UNDERPAYMENT_ASSESSMENT', 'CANONICAL_CLAIM')",
            name="chk_app_auth_audit_resource_type",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('SUCCESS', 'FAILURE')",
            name="chk_app_auth_audit_outcome",
        ),
        Index("idx_app_auth_audit_user_time", "user_id", "occurred_at"),
        Index("idx_app_auth_audit_session_time", "session_id", "occurred_at"),
        Index("idx_app_auth_audit_org_time", "organization_id", "occurred_at"),
        Index(
            "idx_app_auth_audit_resource",
            "resource_type",
            "resource_id",
        ),
        Index("idx_app_auth_audit_request", "request_id"),
        {"schema": "public"},
    )

    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    session_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("public.app_user_session.session_id", ondelete="RESTRICT"))
    organization_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"),
        nullable=True,
    )
    resource_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resource_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
