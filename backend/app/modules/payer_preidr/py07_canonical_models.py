"""Read mappings for existing public objects; migrations must never create these."""
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, Date, ForeignKey, ForeignKeyConstraint, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, synonym


class CanonicalBase(DeclarativeBase):
    pass


class CanonicalOrganization(CanonicalBase):
    __tablename__ = "organization"
    __table_args__ = {"schema": "public"}
    organization_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_name: Mapped[str] = mapped_column(String(255))
    organization_type: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool | None] = mapped_column(Boolean)


class CanonicalDispute(CanonicalBase):
    __tablename__ = "dispute_case"
    __table_args__ = {"schema": "public"}
    dispute_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    id = synonym("dispute_id")
    organization_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalOrganization.organization_id))
    opposing_organization_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(CanonicalOrganization.organization_id))
    organization_type: Mapped[str] = mapped_column(String(30))
    opposing_organization_type: Mapped[str | None] = mapped_column(String(30))
    workflow_side: Mapped[str] = mapped_column(String(10))
    source_system: Mapped[str | None] = mapped_column(String(80))


class CanonicalClaim(CanonicalBase):
    __tablename__ = "dispute_claim"
    __table_args__ = (UniqueConstraint("dispute_claim_id", "dispute_id"), {"schema": "public"})
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id))
    claim_number: Mapped[str] = mapped_column(String(100))
    source_system: Mapped[str | None] = mapped_column(String(80))


class CanonicalLine(CanonicalBase):
    __tablename__ = "dispute_line_item"
    __table_args__ = (
        UniqueConstraint("line_item_id", "dispute_id"),
        ForeignKeyConstraint(["dispute_claim_id", "dispute_id"],
                             [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id]),
        {"schema": "public"},
    )
    line_item_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    line_number: Mapped[int] = mapped_column(Integer)
    service_date: Mapped[date | None] = mapped_column(Date)
    service_code: Mapped[str | None] = mapped_column(String(80))
    service_code_system: Mapped[str | None] = mapped_column(String(255))
    place_of_service: Mapped[str | None] = mapped_column(String(20))
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    source_system: Mapped[str | None] = mapped_column(String(80))


class CanonicalDocument(CanonicalBase):
    __tablename__ = "document"
    __table_args__ = {"schema": "public"}
    document_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id))
    organization_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalOrganization.organization_id))
    visibility: Mapped[str] = mapped_column(String(30))
