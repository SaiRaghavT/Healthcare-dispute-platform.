"""Persist A10 human evidence review decisions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261119_0018"
down_revision = "20261118_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evidence_readiness_review",
        sa.Column("review_id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("assessment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("public.organization.organization_id",
                                name="fk_evidence_review_organization", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("dispute_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("public.dispute_case.dispute_id",
                                name="fk_evidence_review_dispute", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("reviewer_user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("public.app_user.user_id",
                                name="fk_evidence_review_user", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("checklist_version", sa.String(32), nullable=False),
        sa.Column("requirement_code", sa.String(100), nullable=False),
        sa.Column("automated_status", sa.String(32), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("source_references", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'[]'::jsonb")),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint(
            "decision IN ('SATISFIED', 'MISSING', 'INCOMPLETE', 'UNREADABLE')",
            name="chk_evidence_review_decision",
        ),
        sa.CheckConstraint("automated_status = 'REQUIRES_REVIEW'",
                           name="chk_evidence_review_automated_status"),
        sa.CheckConstraint(
            "stage IN ('INITIATION', 'ENTITY_SELECTION', 'OFFER_SUBMISSION', 'GENERAL')",
            name="chk_evidence_review_stage",
        ),
        sa.CheckConstraint("length(requirement_code) BETWEEN 1 AND 100",
                           name="chk_evidence_review_requirement_code"),
        sa.CheckConstraint("review_notes IS NULL OR length(review_notes) <= 2000",
                           name="chk_evidence_review_notes_length"),
        sa.UniqueConstraint("assessment_id", "requirement_code",
                            name="uq_evidence_review_assessment_requirement"),
        schema="public",
    )
    op.create_index(
        "idx_evidence_review_org_dispute_time", "evidence_readiness_review",
        ["organization_id", "dispute_id", "reviewed_at"], schema="public",
    )
    op.create_index(
        "idx_evidence_review_assessment", "evidence_readiness_review",
        ["assessment_id"], schema="public",
    )


def downgrade() -> None:
    op.drop_index("idx_evidence_review_assessment",
                  table_name="evidence_readiness_review", schema="public")
    op.drop_index("idx_evidence_review_org_dispute_time",
                  table_name="evidence_readiness_review", schema="public")
    op.drop_table("evidence_readiness_review", schema="public")
