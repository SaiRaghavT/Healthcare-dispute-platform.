"""Append-only reviewer decisions for warning-bearing remittance batches.

Revision ID: 20261112_0005
Revises: 20261112_0004
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261112_0005"
down_revision = "20261112_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL ROLE preidr_admin;")
    op.create_table(
        "provider_preidr_remittance_batch_review",
        sa.Column("review_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("authenticated_client_id", sa.String(255), nullable=False),
        sa.Column("validation_fingerprint", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("decision IN ('APPROVE', 'REJECT')", name="chk_remittance_batch_review_decision"),
        sa.UniqueConstraint("batch_id", "validation_fingerprint", name="uq_remittance_batch_review_snapshot"),
        schema="public",
    )
    op.create_index("idx_remittance_batch_review_latest", "provider_preidr_remittance_batch_review", ["batch_id", "created_at"], schema="public")
    op.execute("""
GRANT SELECT, INSERT ON TABLE public.provider_preidr_remittance_batch_review TO role_preidr_engine;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.provider_preidr_remittance_batch_review FROM role_preidr_engine;
CREATE TRIGGER trg_immutable_provider_preidr_remittance_batch_review
BEFORE UPDATE OR DELETE ON public.provider_preidr_remittance_batch_review
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();
RESET ROLE;
""")


def downgrade() -> None:
    raise RuntimeError("Refusing to remove append-only remittance review history; forward-only migration.")
