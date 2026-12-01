"""Add append-only grant administration history; never fabricate assessments."""
from alembic import op
import sqlalchemy as sa

revision = "20261124_01_py07_authz"
down_revision = "20261120_01_py07_canonical"
branch_labels = None
depends_on = None


def upgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    schema = "pre_idr_payer" if pg else None
    op.create_table("py07_grant_audit_events",
        sa.Column("id",sa.Uuid(),primary_key=True),
        sa.Column("dispute_id",sa.Uuid(),sa.ForeignKey("public.dispute_case.dispute_id" if pg else "dispute_case.dispute_id"),nullable=False),
        sa.Column("subject_reference",sa.String(180),nullable=False),
        sa.Column("permission",sa.String(60),nullable=False), sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("actor_reference",sa.String(180),nullable=False),
        sa.Column("operation",sa.String(60),nullable=False), sa.Column("occurred_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("payload_snapshot",sa.Text(),nullable=False), sa.Column("payload_digest",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(128),nullable=False),sa.Column("request_digest",sa.String(64),nullable=False),
        sa.Column("response_snapshot",sa.Text(),nullable=False),
        sa.UniqueConstraint("actor_reference","operation","request_key",name="uq_py07_grant_retry"),
        sa.UniqueConstraint("dispute_id","subject_reference","permission","revision",name="uq_py07_grant_revision"),schema=schema)
    if pg:
        op.execute("CREATE TRIGGER py07_grant_audit_events_immutable BEFORE UPDATE OR DELETE ON pre_idr_payer.py07_grant_audit_events FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py07_immutable_row()")
    else:
        for action in ("UPDATE","DELETE"):
            op.execute(f"CREATE TRIGGER py07_grant_audit_events_{action.lower()} BEFORE {action} ON py07_grant_audit_events BEGIN SELECT RAISE(ABORT,'PY07 immutable record'); END")


def downgrade():
    op.drop_table("py07_grant_audit_events",schema="pre_idr_payer" if op.get_bind().dialect.name=="postgresql" else None)
