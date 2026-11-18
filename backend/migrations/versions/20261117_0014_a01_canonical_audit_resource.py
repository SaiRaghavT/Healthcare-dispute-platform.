"""Allow independent canonical claim audit resources without removing A03 types."""
from alembic import op

revision = "20261117_0014"
down_revision = "20261117_0013"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("chk_app_auth_audit_resource_type", "app_auth_audit_event", schema="public", type_="check")
    op.create_check_constraint("chk_app_auth_audit_resource_type", "app_auth_audit_event",
        "resource_type IS NULL OR resource_type IN ('STAGED_CLAIM','DISPUTE_CLAIM','ANALYSIS','UNDERPAYMENT_ASSESSMENT','CANONICAL_CLAIM')", schema="public")


def downgrade():
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM public.app_auth_audit_event WHERE resource_type='CANONICAL_CLAIM') THEN
        RAISE EXCEPTION 'Canonical claim audit history requires an archival plan before downgrade';
      END IF;
    END $$""")
    op.drop_constraint("chk_app_auth_audit_resource_type", "app_auth_audit_event", schema="public", type_="check")
    op.create_check_constraint("chk_app_auth_audit_resource_type", "app_auth_audit_event",
        "resource_type IS NULL OR resource_type IN ('STAGED_CLAIM','DISPUTE_CLAIM','ANALYSIS','UNDERPAYMENT_ASSESSMENT')", schema="public")
