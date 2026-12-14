"""Versioned provider-only strategy snapshots."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class NegotiationStrategyRecord(Base):
    __tablename__ = "negotiation_strategies"
    __table_args__ = (
        CheckConstraint("version >= 1", name="chk_a13_strategy_version"),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), primary_key=True
    )
    strategy_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    dispute_id: Mapped[UUID | None] = mapped_column(ForeignKey("public.dispute_case.dispute_id", ondelete="RESTRICT"), nullable=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    summary: Mapped[dict] = mapped_column(JSONB)
    confidential_terms: Mapped[dict] = mapped_column(JSONB, deferred=True)
