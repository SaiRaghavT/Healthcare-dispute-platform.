from sqlalchemy import Column, Table, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy import String, text

from backend.app.core.base import Base


metadata = Base.metadata

Table(
    "patient",
    metadata,
    Column("patient_id", UUID(as_uuid=True), primary_key=True),
    schema="public",
    extend_existing=True,
)

Table(
    "organization",
    metadata,
    Column(
        "organization_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_type", String(20), nullable=False),
    UniqueConstraint(
        "organization_id",
        "organization_type",
        name="uq_organization_id_type",
    ),
    schema="public",
    extend_existing=True,
)

Table(
    "dispute_claim",
    metadata,
    Column("dispute_claim_id", UUID(as_uuid=True), primary_key=True),
    Column("dispute_id", UUID(as_uuid=True), nullable=False),
    UniqueConstraint(
        "dispute_claim_id",
        "dispute_id",
        name="uq_metadata_dispute_claim_id_dispute_id",
    ),
    schema="public",
    extend_existing=True,
)

Table(
    "dispute_case",
    metadata,
    Column("dispute_id", UUID(as_uuid=True), primary_key=True),
    schema="public",
    extend_existing=True,
)

Table(
    "dispute_line_item",
    metadata,
    Column("line_item_id", UUID(as_uuid=True), primary_key=True),
    schema="public",
    extend_existing=True,
)
