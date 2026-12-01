"""Immutable A15 draft versions and their reviewer sign-offs."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class IdrPackageRecord(Base):
    __tablename__ = "idr_packages"
    __table_args__ = (
        CheckConstraint("version >= 1", name="chk_a15_package_version"),
        CheckConstraint("manifest_sha256 ~ '^[a-f0-9]{64}$'", name="chk_a15_manifest_hash"),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), primary_key=True,
    )
    package_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    draft: Mapped[dict] = mapped_column(JSONB)


class IdrPackageSignOffRecord(Base):
    __tablename__ = "idr_package_signoffs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "package_id", "version"],
            ["public.idr_packages.organization_id", "public.idr_packages.package_id", "public.idr_packages.version"],
            ondelete="RESTRICT",
        ),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(primary_key=True)
    package_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    reviewer_id: Mapped[UUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdrPackageHandoffRecord(Base):
    __tablename__ = "idr_package_handoffs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "package_id", "version"],
            ["public.idr_package_signoffs.organization_id", "public.idr_package_signoffs.package_id", "public.idr_package_signoffs.version"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("bundle_sha256 ~ '^[a-f0-9]{64}$'", name="chk_a15_handoff_bundle_hash"),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(primary_key=True)
    package_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    released_by: Mapped[UUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    bundle_sha256: Mapped[str] = mapped_column(String(64))
