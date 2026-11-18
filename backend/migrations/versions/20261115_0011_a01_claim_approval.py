"""Append-only A01 claim approval decisions and permission.

Revision ID: 20261115_0011
Revises: 20261114_0010
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261115_0011"
down_revision = "20261114_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_claim_intake_id_provider",
        "claim_intake",
        ["intake_id", "provider_organization_id"],
        schema="public",
    )
    op.create_table(
        "claim_approval_decision",
        sa.Column("approval_id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("intake_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("canonical_dispute_claim_id", postgresql.UUID(as_uuid=True)),
        sa.Column("canonical_dispute_id", postgresql.UUID(as_uuid=True)),
        sa.Column("provider_organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approver_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("decision_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("comments", sa.Text()),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED', 'RETURNED_FOR_CORRECTION')",
            name="chk_claim_approval_decision",
        ),
        sa.CheckConstraint(
            "(decision = 'APPROVED' AND canonical_dispute_claim_id IS NOT NULL "
            "AND canonical_dispute_id IS NOT NULL) OR "
            "(decision <> 'APPROVED' AND canonical_dispute_claim_id IS NULL "
            "AND canonical_dispute_id IS NULL)",
            name="chk_claim_approval_canonical_link",
        ),
        sa.ForeignKeyConstraint(
            ["intake_id", "provider_organization_id"],
            ["public.claim_intake.intake_id", "public.claim_intake.provider_organization_id"],
            name="fk_claim_approval_intake_provider", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["canonical_dispute_claim_id", "canonical_dispute_id"],
            ["public.dispute_claim.dispute_claim_id", "public.dispute_claim.dispute_id"],
            name="fk_claim_approval_canonical_claim", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["provider_organization_id"],
                                ["public.organization.organization_id"],
                                name="fk_claim_approval_provider", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approver_user_id"], ["public.app_user.user_id"],
                                name="fk_claim_approval_approver", ondelete="RESTRICT"),
        schema="public",
    )
    op.create_index("idx_claim_approval_intake_time", "claim_approval_decision",
                    ["intake_id", "decision_at"], schema="public")
    op.create_index("idx_claim_approval_provider_time", "claim_approval_decision",
                    ["provider_organization_id", "decision_at"], schema="public")
    op.create_index(
        "uq_claim_approval_approved_intake", "claim_approval_decision", ["intake_id"],
        unique=True, schema="public",
        postgresql_where=sa.text("decision = 'APPROVED'"),
    )
    op.execute("""
INSERT INTO public.app_permission (code, description)
VALUES ('claim:approve', 'Approve or reject provider claim intakes')
ON CONFLICT (code) DO NOTHING;
INSERT INTO public.app_role_permission (role_id, permission_id)
SELECT r.role_id, p.permission_id FROM public.app_role r
CROSS JOIN public.app_permission p
WHERE r.code = 'PROVIDER' AND p.code = 'claim:approve'
ON CONFLICT DO NOTHING;
GRANT SELECT, INSERT ON TABLE public.claim_approval_decision TO role_preidr_engine;
CREATE FUNCTION public.fn_prevent_claim_approval_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'claim_approval_decision is append-only';
END;
$$;
CREATE TRIGGER trg_immutable_claim_approval_decision
BEFORE UPDATE OR DELETE ON public.claim_approval_decision
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_approval_mutation();
""")


def downgrade() -> None:
    raise RuntimeError("Refusing to remove approval decisions or their audit history.")
