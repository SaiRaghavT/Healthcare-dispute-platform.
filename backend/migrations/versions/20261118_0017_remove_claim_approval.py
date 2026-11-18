"""Remove A01 claim approval decision table and approval permission.

Revision ID: 20261118_0017
Revises: 20261117_0016
"""

from alembic import op

revision = "20261118_0017"
down_revision = "20261117_0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_immutable_claim_approval_decision ON public.claim_approval_decision CASCADE;")
    op.execute("DROP TABLE IF EXISTS public.claim_approval_decision CASCADE;")
    op.execute("DROP FUNCTION IF EXISTS public.fn_prevent_claim_approval_mutation() CASCADE;")

    op.execute("""
        DELETE FROM public.app_role_permission
        WHERE permission_id IN (
            SELECT permission_id FROM public.app_permission WHERE code = 'claim:approve'
        );
        DELETE FROM public.app_permission WHERE code = 'claim:approve';
    """)


def downgrade() -> None:
    pass
