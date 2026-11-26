"""Immutable versions of persisted A12 consolidations."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class FinancialConsolidationRecord(Base):
    __tablename__ = "consolidated_financial_analyses"
    __table_args__ = (
        CheckConstraint("version >= 1", name="chk_a12_consolidation_version"),
        {"schema": "public"},
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), primary_key=True
    )
    consolidation_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    created_by: Mapped[UUID] = mapped_column(
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    result: Mapped[dict] = mapped_column(JSONB, nullable=False)
