from uuid import UUID as PyUUID
from sqlalchemy import event, select, inspect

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


def validate_source_update(previous, current):
    """Keep captured evidence immutable while allowing review metadata/status."""
    old = previous.get("validation_result") or {}
    if "_a01_source" not in old:
        return
    new = current.get("validation_result") or {}
    if old["_a01_source"] != new.get("_a01_source") or any(
        previous.get(key) != current.get(key) for key in
        ("raw_source", "source_system", "source_claim_id", "provider_organization_id")
    ):
        raise ValueError("Captured A01 source evidence is immutable")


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
            "'PENDING_REVIEW', 'APPROVED', 'REJECTED', 'RETURNED_FOR_CORRECTION', "
            "'READY_FOR_REVIEW', 'DUPLICATE_REVIEW', 'READY_TO_LINK', 'LINKED')",
            name="chk_claim_intake_status",
        ),
        UniqueConstraint(
            "intake_id",
            "provider_organization_id",
            name="uq_claim_intake_id_provider",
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
    @property
    def target_dispute_id(self) -> PyUUID | None:
        validation = getattr(self, "validation_result", None) or {}
        if "_a01_source" in validation:
            value = validation.get("_a01_workflow", {}).get("target_dispute_id")
            return PyUUID(value) if value else self.linked_dispute_id
        if isinstance(getattr(self, "raw_source", None), dict):
            val = self.raw_source.get("target_dispute_id")
            if val:
                return PyUUID(str(val)) if not isinstance(val, PyUUID) else val
        return self.linked_dispute_id

    @target_dispute_id.setter
    def target_dispute_id(self, value: PyUUID | None) -> None:
        normalized = (
            value if (value is None or isinstance(value, PyUUID)) else PyUUID(str(value))
        )
        validation = getattr(self, "validation_result", None) or {}
        if "_a01_source" in validation:
            self.validation_result = {**validation, "_a01_workflow": {"target_dispute_id": str(normalized) if normalized else None}}
            return
        # Assign a fresh JSON value so SQLAlchemy tracks updates on loaded rows.
        source = dict(self.raw_source) if isinstance(self.raw_source, dict) else {}
        if normalized is not None:
            source["target_dispute_id"] = str(normalized)
        else:
            source.pop("target_dispute_id", None)
        self.raw_source = source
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

    @property
    def reference_status(self) -> str | None:
        from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
            summarize_reference_validation,
        )

        status, _ = summarize_reference_validation(
            self.validation_result,
            patient_id=self.patient_id,
            provider_organization_id=self.provider_organization_id,
            payer_organization_id=self.payer_organization_id,
        )
        return status

    @property
    def reference_summary(self) -> dict | None:
        from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
            summarize_reference_validation,
        )

        _, summary = summarize_reference_validation(
            self.validation_result,
            patient_id=self.patient_id,
            provider_organization_id=self.provider_organization_id,
            payer_organization_id=self.payer_organization_id,
        )
        return summary

    @property
    def a02_eligible(self) -> bool:
        return str(self.intake_status or "").strip().upper() not in (
            "REFERENCE_FAILED",
            "VALIDATION_FAILED",
        )

    @property
    def a02_ineligible_reason(self) -> str | None:
        status = str(self.intake_status or "").strip().upper()
        if status == "REFERENCE_FAILED":
            return "Entity reference validation failed; resolve missing or invalid Patient/Provider/Payer references before running A02 analysis."
        if status == "VALIDATION_FAILED":
            return "Mandatory business validation checks failed; resolve claim validation errors before running A02 analysis."
        return None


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


@event.listens_for(ClaimIntake, "before_update")
def protect_captured_source(mapper, connection, target):
    fields = ("validation_result", "raw_source", "source_system", "source_claim_id", "provider_organization_id")
    state = inspect(target)
    if not any(state.attrs[key].history.has_changes() for key in fields):
        return
    previous = connection.execute(select(*(ClaimIntake.__table__.c[key] for key in fields))
        .where(ClaimIntake.intake_id == target.intake_id)).mappings().one()
    validate_source_update(previous, {key: getattr(target, key) for key in fields})
