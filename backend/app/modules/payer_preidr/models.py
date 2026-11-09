import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Dispute(Base):
    __tablename__ = "disputes"
    __table_args__ = {"schema": "pre_idr_payer"}
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    claim_number: Mapped[str] = mapped_column(String(50), index=True)
    provider: Mapped[str] = mapped_column(String(180), index=True)
    payer: Mapped[str] = mapped_column(String(180), default="Northstar Health Plan")
    service_date: Mapped[date] = mapped_column(Date, index=True)
    billed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    disputed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    qpa: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="Intake")
    eligibility_status: Mapped[str] = mapped_column(String(40), default="Pending review")
    priority: Mapped[str] = mapped_column(String(20), default="Medium")
    analyst: Mapped[str] = mapped_column(String(120), default="Unassigned")
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_system: Mapped[str] = mapped_column(String(60), default="pre-idr-payer")
    external_crm_case_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    demo_data: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
