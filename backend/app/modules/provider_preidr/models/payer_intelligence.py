"""Immutable organization-scoped A14 cohort profiles."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class PayerIntelligenceProfileRecord(Base):
    __tablename__ = "payer_intelligence_profiles"
    __table_args__ = (
        CheckConstraint("version >= 1", name="chk_a14_profile_version"),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), primary_key=True
    )
    profile_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT")
    )
    created_by: Mapped[UUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    snapshot: Mapped[dict] = mapped_column(JSONB)
