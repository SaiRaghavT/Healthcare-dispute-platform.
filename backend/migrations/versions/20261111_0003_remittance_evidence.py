"""Add append-only Contract v1.0 remittance evidence storage.

Revision ID: 20261111_0003
Revises: 20261110_0002
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261111_0003"
down_revision = "20261110_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL ROLE preidr_admin;")
    op.create_table(
        "provider_preidr_remittance_artifact",
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("storage_key", sa.String(128), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("access_policy_id", sa.String(100), nullable=False),
        sa.Column("retention_policy_id", sa.String(100), nullable=False),
        sa.Column("uploaded_by_client_id", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("content_sha256", name="uq_remittance_artifact_content_hash"),
        schema="public",
    )
    op.create_index("idx_remittance_artifact_created", "provider_preidr_remittance_artifact", ["created_at"], schema="public")
    op.create_table(
        "provider_preidr_remittance_batch",
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_artifact.artifact_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sender_id", sa.String(255), nullable=False),
        sa.Column("idempotency_key", sa.String(512), nullable=False),
        sa.Column("source_file_sha256", sa.String(64), nullable=False),
        sa.Column("artifact_metadata", postgresql.JSONB(), nullable=False),
        sa.Column("contract_payload", postgresql.JSONB(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_remittance_batch_idempotency"),
        schema="public",
    )
    op.create_index("idx_remittance_batch_received", "provider_preidr_remittance_batch", ["received_at"], schema="public")
    op.create_table(
        "provider_preidr_remittance_transaction",
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("group_control_number", sa.String(32), nullable=False),
        sa.Column("transaction_control_number", sa.String(32), nullable=False),
        sa.Column("evidence_payload", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("batch_id", "group_control_number", "transaction_control_number", name="uq_remittance_transaction_control"),
        schema="public",
    )
    op.create_index("idx_remittance_transaction_batch", "provider_preidr_remittance_transaction", ["batch_id"], schema="public")
    op.create_table(
        "provider_preidr_remittance_reconciliation",
        sa.Column("reconciliation_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_transaction.transaction_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("evidence_payload", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("reconciliation_id", name="uq_remittance_reconciliation_identity"),
        schema="public",
    )
    op.create_index("idx_remittance_reconciliation_transaction", "provider_preidr_remittance_reconciliation", ["transaction_id"], schema="public")
    op.create_table(
        "provider_preidr_remittance_adjudication",
        sa.Column("record_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_batch.batch_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_transaction.transaction_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("adjudication_id", sa.String(255), nullable=False),
        sa.Column("payer_identifier", sa.String(255)),
        sa.Column("payer_claim_control_number", sa.String(255)),
        sa.Column("provider_claim_identifier", sa.String(255)),
        sa.Column("evidence_payload", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("transaction_id", "adjudication_id", name="uq_remittance_adjudication_identity"),
        schema="public",
    )
    op.create_index("idx_remittance_adjudication_control", "provider_preidr_remittance_adjudication", ["payer_claim_control_number"], schema="public")
    op.create_index("idx_remittance_adjudication_provider_claim", "provider_preidr_remittance_adjudication", ["provider_claim_identifier"], schema="public")
    op.create_table(
        "provider_preidr_remittance_match_decision",
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("adjudication_record_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_adjudication.record_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("decision_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("ruleset_version", sa.String(64), nullable=False),
        sa.Column("actor_client_id", sa.String(255), nullable=False),
        sa.Column("decision_payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("adjudication_record_id", "decision_number", name="uq_remittance_match_decision_number"),
        schema="public",
    )
    op.create_index("idx_remittance_match_latest", "provider_preidr_remittance_match_decision", ["adjudication_record_id", "decision_number"], schema="public")
    op.create_table(
        "provider_preidr_remittance_resolution",
        sa.Column("resolution_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("adjudication_record_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.provider_preidr_remittance_adjudication.record_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("authenticated_client_id", sa.String(255), nullable=False),
        sa.Column("asserted_reviewer_id", sa.String(255), nullable=False),
        sa.Column("resolution_payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema="public",
    )
    op.create_index("idx_remittance_resolution_adjudication", "provider_preidr_remittance_resolution", ["adjudication_record_id", "created_at"], schema="public")
    op.execute("""
SET LOCAL ROLE preidr_admin;
GRANT SELECT, INSERT ON TABLE
  public.provider_preidr_remittance_artifact,
  public.provider_preidr_remittance_batch,
  public.provider_preidr_remittance_transaction,
  public.provider_preidr_remittance_reconciliation,
  public.provider_preidr_remittance_adjudication,
  public.provider_preidr_remittance_match_decision,
  public.provider_preidr_remittance_resolution
TO role_preidr_engine;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE
  public.provider_preidr_remittance_artifact,
  public.provider_preidr_remittance_batch,
  public.provider_preidr_remittance_transaction,
  public.provider_preidr_remittance_reconciliation,
  public.provider_preidr_remittance_adjudication,
  public.provider_preidr_remittance_match_decision,
  public.provider_preidr_remittance_resolution
FROM role_preidr_engine;
CREATE FUNCTION public.fn_prevent_remittance_evidence_mutation() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'Remittance evidence is append-only.' USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;
REVOKE ALL ON FUNCTION public.fn_prevent_remittance_evidence_mutation() FROM PUBLIC;
RESET ROLE;
""")
    for table in (
        "provider_preidr_remittance_artifact",
        "provider_preidr_remittance_batch",
        "provider_preidr_remittance_transaction",
        "provider_preidr_remittance_reconciliation",
        "provider_preidr_remittance_adjudication",
        "provider_preidr_remittance_match_decision",
        "provider_preidr_remittance_resolution",
    ):
        op.execute(f"CREATE TRIGGER trg_immutable_{table} BEFORE UPDATE OR DELETE ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation()")


def downgrade() -> None:
    # This removes only tables introduced by this revision. Production rollback
    # must not be run after evidence has been ingested; preserve the batch rows.
    bind = op.get_bind()
    for table in (
        "provider_preidr_remittance_artifact",
        "provider_preidr_remittance_resolution",
        "provider_preidr_remittance_match_decision",
        "provider_preidr_remittance_adjudication",
        "provider_preidr_remittance_transaction",
        "provider_preidr_remittance_reconciliation",
        "provider_preidr_remittance_batch",
    ):
        count = bind.execute(sa.text(f'SELECT count(*) FROM public."{table}"')).scalar_one()
        if count:
            raise RuntimeError(f"Refusing to remove non-empty remittance evidence table {table}.")
    op.execute("SET LOCAL ROLE preidr_admin;")
    for table in (
        "provider_preidr_remittance_artifact",
        "provider_preidr_remittance_batch",
        "provider_preidr_remittance_transaction",
        "provider_preidr_remittance_reconciliation",
        "provider_preidr_remittance_adjudication",
        "provider_preidr_remittance_match_decision",
        "provider_preidr_remittance_resolution",
    ):
        op.execute(f"DROP TRIGGER trg_immutable_{table} ON public.{table}")
    op.execute("DROP FUNCTION public.fn_prevent_remittance_evidence_mutation()")
    op.drop_index("idx_remittance_resolution_adjudication", table_name="provider_preidr_remittance_resolution", schema="public")
    op.drop_table("provider_preidr_remittance_resolution", schema="public")
    op.drop_index("idx_remittance_match_latest", table_name="provider_preidr_remittance_match_decision", schema="public")
    op.drop_table("provider_preidr_remittance_match_decision", schema="public")
    op.drop_index("idx_remittance_adjudication_provider_claim", table_name="provider_preidr_remittance_adjudication", schema="public")
    op.drop_index("idx_remittance_adjudication_control", table_name="provider_preidr_remittance_adjudication", schema="public")
    op.drop_table("provider_preidr_remittance_adjudication", schema="public")
    op.drop_index("idx_remittance_reconciliation_transaction", table_name="provider_preidr_remittance_reconciliation", schema="public")
    op.drop_table("provider_preidr_remittance_reconciliation", schema="public")
    op.drop_index("idx_remittance_transaction_batch", table_name="provider_preidr_remittance_transaction", schema="public")
    op.drop_table("provider_preidr_remittance_transaction", schema="public")
    op.drop_index("idx_remittance_batch_received", table_name="provider_preidr_remittance_batch", schema="public")
    op.drop_table("provider_preidr_remittance_batch", schema="public")
    op.drop_index("idx_remittance_artifact_created", table_name="provider_preidr_remittance_artifact", schema="public")
    op.drop_table("provider_preidr_remittance_artifact", schema="public")
    op.execute("RESET ROLE;")
