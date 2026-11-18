
"""Add A03 permissions and structured audit resource support.

Revision ID: 20261114_0009
Revises: 20261114_0008
"""

from alembic import op


revision = "20261114_0009"
down_revision = "20261114_0008"
branch_labels = None
depends_on = None


# Stable IDs: downgrade removes only records inserted by this migration.
_VIEW_PERMISSION_ID = "7b9ce82c-6e60-4bc6-a7a3-9f2b6be8a009"
_EXECUTE_PERMISSION_ID = "7b9ce82c-6e60-4bc6-a7a3-9f2b6be8a010"

_VIEW_ROLE_PERMISSION_ID = "7b9ce82c-6e60-4bc6-a7a3-9f2b6be8a011"
_EXECUTE_ROLE_PERMISSION_ID = "7b9ce82c-6e60-4bc6-a7a3-9f2b6be8a012"

_VIEW_CODE = "underpayment:view"
_EXECUTE_CODE = "underpayment:execute"

_VIEW_DESCRIPTION = "A03 underpayment assessment viewing permission."
_EXECUTE_DESCRIPTION = "A03 underpayment assessment execution permission."


def upgrade() -> None:
    # Add A03 permissions and grant them to the global PROVIDER role.
    # Existing permission records and mappings are preserved.
    op.execute(
        f"""
DO $migration$
DECLARE
    provider_role_id uuid;
    view_permission_id uuid;
    execute_permission_id uuid;
BEGIN
    SELECT role_id
      INTO provider_role_id
      FROM public.app_role
     WHERE code = 'PROVIDER';

    IF provider_role_id IS NULL THEN
        RAISE EXCEPTION 'Required application role PROVIDER is missing';
    END IF;

    INSERT INTO public.app_permission (
        permission_id, code, description
    )
    VALUES (
        '{_VIEW_PERMISSION_ID}',
        '{_VIEW_CODE}',
        '{_VIEW_DESCRIPTION}'
    )
    ON CONFLICT (code) DO NOTHING;

    SELECT permission_id
      INTO view_permission_id
      FROM public.app_permission
     WHERE code = '{_VIEW_CODE}'
       AND description = '{_VIEW_DESCRIPTION}';

    IF view_permission_id IS NULL THEN
        RAISE EXCEPTION
            'Expected permission underpayment:view with the migration description';
    END IF;

    INSERT INTO public.app_permission (
        permission_id, code, description
    )
    VALUES (
        '{_EXECUTE_PERMISSION_ID}',
        '{_EXECUTE_CODE}',
        '{_EXECUTE_DESCRIPTION}'
    )
    ON CONFLICT (code) DO NOTHING;

    SELECT permission_id
      INTO execute_permission_id
      FROM public.app_permission
     WHERE code = '{_EXECUTE_CODE}'
       AND description = '{_EXECUTE_DESCRIPTION}';

    IF execute_permission_id IS NULL THEN
        RAISE EXCEPTION
            'Expected permission underpayment:execute with the migration description';
    END IF;

    INSERT INTO public.app_role_permission (
        role_permission_id, role_id, permission_id
    )
    VALUES (
        '{_VIEW_ROLE_PERMISSION_ID}',
        provider_role_id,
        view_permission_id
    )
    ON CONFLICT DO NOTHING;

    INSERT INTO public.app_role_permission (
        role_permission_id, role_id, permission_id
    )
    VALUES (
        '{_EXECUTE_ROLE_PERMISSION_ID}',
        provider_role_id,
        execute_permission_id
    )
    ON CONFLICT DO NOTHING;

    IF NOT EXISTS (
        SELECT 1
          FROM public.app_role_permission
         WHERE role_id = provider_role_id
           AND permission_id = view_permission_id
           AND revoked_at IS NULL
    ) THEN
        RAISE EXCEPTION
            'Could not assign underpayment:view to PROVIDER';
    END IF;

    IF NOT EXISTS (
        SELECT 1
          FROM public.app_role_permission
         WHERE role_id = provider_role_id
           AND permission_id = execute_permission_id
           AND revoked_at IS NULL
    ) THEN
        RAISE EXCEPTION
            'Could not assign underpayment:execute to PROVIDER';
    END IF;
END
$migration$;
"""
    )

    # Extend the structured audit resource constraint.
    op.drop_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        type_="check",
        schema="public",
    )

    op.create_check_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        "resource_type IS NULL OR resource_type IN "
        "('STAGED_CLAIM', 'DISPUTE_CLAIM', 'ANALYSIS', "
        "'UNDERPAYMENT_ASSESSMENT')",
        schema="public",
    )


def downgrade() -> None:
    # Do not remove support while A03 audit records still exist.
    op.execute(
        """
DO $migration$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM public.app_auth_audit_event
         WHERE resource_type = 'UNDERPAYMENT_ASSESSMENT'
    ) THEN
        RAISE EXCEPTION
            'Cannot downgrade A03 audit support while A03 audit events exist';
    END IF;
END
$migration$;
"""
    )

    op.drop_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        type_="check",
        schema="public",
    )

    op.create_check_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        "resource_type IS NULL OR resource_type IN "
        "('STAGED_CLAIM', 'DISPUTE_CLAIM', 'ANALYSIS')",
        schema="public",
    )

    # Remove only the exact role mappings inserted by this migration.
    op.execute(
        f"""
DELETE FROM public.app_role_permission
 WHERE role_permission_id IN (
     '{_VIEW_ROLE_PERMISSION_ID}',
     '{_EXECUTE_ROLE_PERMISSION_ID}'
 );

DELETE FROM public.app_permission p
 WHERE (
        (p.permission_id = '{_VIEW_PERMISSION_ID}'
         AND p.code = '{_VIEW_CODE}')
     OR (p.permission_id = '{_EXECUTE_PERMISSION_ID}'
         AND p.code = '{_EXECUTE_CODE}')
 )
 AND NOT EXISTS (
     SELECT 1
       FROM public.app_role_permission rp
      WHERE rp.permission_id = p.permission_id
 );
"""
    )
