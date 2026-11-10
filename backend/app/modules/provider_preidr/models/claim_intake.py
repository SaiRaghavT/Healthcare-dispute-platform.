from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.base import Base


class ClaimIntake(Base):
    """Normalized claim received before a formal dispute exists."""

    __tablename__ = "claim_intake"
    __table_args__ = (
        CheckConstraint(
            "((linked_dispute_claim_id IS NULL AND linked_dispute_id IS NULL) "
            "OR (linked_dispute_claim_id IS NOT NULL AND linked_dispute_id IS NOT NULL))",
            name="chk_claim_intake_link_consistency",
        ),
        CheckConstraint(
            "intake_status IN "
            "('RECEIVED', 'VALIDATION_FAILED', 'REFERENCE_FAILED', "
            "'READY_FOR_REVIEW', 'DUPLICATE_REVIEW', 'READY_TO_LINK', 'LINKED')",
            name="chk_claim_intake_status",
        ),
        CheckConstraint(
            "(billed_amount IS NULL OR billed_amount >= 0) "
            "AND (allowed_amount IS NULL OR allowed_amount >= 0) "
            "AND (paid_amount IS NULL OR paid_amount >= 0)",
            name="chk_claim_intake_amounts",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_claim_intake_currency",
        ),
        CheckConstraint(
            "LENGTH(TRIM(source_system)) > 0 "
            "AND LENGTH(TRIM(source_claim_id)) > 0",
            name="chk_claim_intake_source",
        ),
        ForeignKeyConstraint(
            ["linked_dispute_claim_id", "linked_dispute_id"],
            [
                "public.dispute_claim.dispute_claim_id",
                "public.dispute_claim.dispute_id",
            ],
            name="fk_claim_intake_linked_dispute_claim",
        ),
        Index(
            "idx_claim_intake_source_claim",
            "source_system",
            "source_claim_id",
        ),
        Index("idx_claim_intake_patient", "patient_id"),
        Index("idx_claim_intake_provider", "provider_organization_id"),
        Index("idx_claim_intake_payer", "payer_organization_id"),
        Index("idx_claim_intake_status", "intake_status"),
        {"schema": "public"},
    )

    intake_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    source_system: Mapped[str] = mapped_column(String(100), nullable=False)
    source_claim_id: Mapped[str] = mapped_column(String(255), nullable=False)

    claim_type: Mapped[str | None] = mapped_column(String(100))
    claim_status: Mapped[str | None] = mapped_column(String(50))
    claim_created_date: Mapped[Date | None] = mapped_column(Date)
    claim_received_date: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    patient_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.patient.patient_id", name="fk_claim_intake_patient"),
    )
    provider_organization_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.organization.organization_id",
            name="fk_claim_intake_provider",
        ),
    )
    payer_organization_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.organization.organization_id",
            name="fk_claim_intake_payer",
        ),
    )

    date_of_service: Mapped[Date | None] = mapped_column(Date)

    billed_amount: Mapped[float | None] = mapped_column(Numeric(18, 2))
    allowed_amount: Mapped[float | None] = mapped_column(Numeric(18, 2))
    paid_amount: Mapped[float | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))

    intake_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'RECEIVED'"),
    )

    validation_result: Mapped[dict | None] = mapped_column(JSONB)
    duplicate_result: Mapped[dict | None] = mapped_column(JSONB)
    raw_source: Mapped[dict] = mapped_column(JSONB, nullable=False)

    linked_dispute_claim_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )
    linked_dispute_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True)
    )

    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    lines: Mapped[list["ClaimIntakeLine"]] = relationship(
        back_populates="intake",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ClaimIntakeLine(Base):
    """Normalized service line belonging to a staged claim."""

    __tablename__ = "claim_intake_line"
    __table_args__ = (
        UniqueConstraint(
            "intake_id",
            "line_number",
            name="uq_claim_intake_line_number",
        ),
        CheckConstraint(
            "line_number > 0",
            name="chk_claim_intake_line_number",
        ),
        CheckConstraint(
            "units IS NULL OR units > 0",
            name="chk_claim_intake_line_units",
        ),
        CheckConstraint(
            "source_net_amount IS NULL OR source_net_amount >= 0",
            name="chk_claim_intake_line_amount",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_claim_intake_line_currency",
        ),
        Index("idx_claim_intake_line_parent", "intake_id"),
        {"schema": "public"},
    )

    intake_line_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    intake_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.claim_intake.intake_id",
            name="fk_claim_intake_line_parent",
            ondelete="CASCADE",
        ),
        nullable=False,
    )

    line_number: Mapped[int] = mapped_column(Integer, nullable=False)

    service_code_system: Mapped[str | None] = mapped_column(String(255))
    service_code: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)

    service_date: Mapped[Date | None] = mapped_column(Date)

    units: Mapped[float | None] = mapped_column(Numeric(12, 3))
    source_net_amount: Mapped[float | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))

    linked_dispute_line_item_id: Mapped[UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.dispute_line_item.line_item_id",
            name="fk_claim_intake_line_canonical",
        ),
    )

    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    intake: Mapped["ClaimIntake"] = relationship(back_populates="lines")
