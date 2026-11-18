"""Add the global A02 analysis execution permission.

Revision ID: 20261114_0007
Revises: 20261113_0006
"""

from alembic import op


revision = "20261114_0007"
down_revision = "20261113_0006"
branch_labels = None
depends_on = None


# Stable IDs let downgrade remove only rows this migration inserted. If the
# permission already exists under another ID, it is preserved.
_PERMISSION_ID = "6a8bd82c-6e60-4bc6-a7a3-9f2b6be8a007"
_ROLE_PERMISSION_ID = "6a8bd82c-6e60-4bc6-a7a3-9f2b6be8a008"
_PERMISSION_CODE = "analysis:execute"
_PERMISSION_DESCRIPTION = "A02 claim analysis execution permission."


def upgrade() -> None:
    op.execute(
        f"""
DO $migration$
DECLARE
    permission_id_value uuid := '{_PERMISSION_ID}';
    role_permission_id_value uuid := '{_ROLE_PERMISSION_ID}';
    provider_role_id uuid;
    actual_permission_id uuid;
BEGIN
    INSERT INTO public.app_permission (permission_id, code, description)
    VALUES (permission_id_value, '{_PERMISSION_CODE}', '{_PERMISSION_DESCRIPTION}')
    ON CONFLICT (code) DO NOTHING;

    SELECT permission_id
      INTO actual_permission_id
      FROM public.app_permission
     WHERE code = '{_PERMISSION_CODE}'
       AND description = '{_PERMISSION_DESCRIPTION}';
    IF actual_permission_id IS NULL THEN
        RAISE EXCEPTION 'Expected permission analysis:execute with the migration description';
    END IF;

    SELECT role_id
      INTO provider_role_id
      FROM public.app_role
     WHERE code = 'PROVIDER';
    IF provider_role_id IS NULL THEN
        RAISE EXCEPTION 'Required application role PROVIDER is missing';
    END IF;

    INSERT INTO public.app_role_permission (
        role_permission_id, role_id, permission_id
    )
    VALUES (role_permission_id_value, provider_role_id, actual_permission_id)
    ON CONFLICT DO NOTHING;

    IF NOT EXISTS (
        SELECT 1
          FROM public.app_role_permission
         WHERE role_id = provider_role_id
           AND permission_id = actual_permission_id
           AND revoked_at IS NULL
    ) THEN
        RAISE EXCEPTION 'Could not assign analysis:execute to PROVIDER';
    END IF;
END
$migration$;
"""
    )


def downgrade() -> None:
    op.execute(
        f"""
DELETE FROM public.app_role_permission
 WHERE role_permission_id = '{_ROLE_PERMISSION_ID}'
   AND role_id = (
       SELECT role_id FROM public.app_role WHERE code = 'PROVIDER'
   )
   AND permission_id = (
       SELECT permission_id
         FROM public.app_permission
        WHERE code = '{_PERMISSION_CODE}'
   );

DELETE FROM public.app_permission p
 WHERE p.permission_id = '{_PERMISSION_ID}'
   AND p.code = '{_PERMISSION_CODE}'
   AND NOT EXISTS (
       SELECT 1
         FROM public.app_role_permission rp
        WHERE rp.permission_id = p.permission_id
   );
"""
    )
