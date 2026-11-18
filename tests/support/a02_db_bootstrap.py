"""Legacy application-table prerequisites for fresh disposable A02 databases."""

from sqlalchemy import text


def bootstrap_legacy_app_user(conn) -> None:
    """Create only the pre-0006 app_user shape required by the migration chain."""
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS public.app_user (
                user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                email VARCHAR NOT NULL,
                full_name VARCHAR NOT NULL,
                password_hash TEXT,
                is_active BOOLEAN NOT NULL DEFAULT true,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                last_login_at TIMESTAMPTZ
            )
            """
        )
    )
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS public.role (
                role_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                role_name VARCHAR(50) NOT NULL UNIQUE,
                description TEXT,
                created_at TIMESTAMPTZ DEFAULT now(),
                organization_type VARCHAR(30) NOT NULL,
                CONSTRAINT uq_role_id_organization_type UNIQUE (role_id, organization_type)
            );
            CREATE TABLE IF NOT EXISTS public.user_organization (
                user_organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID NOT NULL REFERENCES public.app_user(user_id),
                organization_id UUID NOT NULL,
                role_id UUID NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT true,
                joined_at TIMESTAMPTZ DEFAULT now(),
                organization_type VARCHAR(30) NOT NULL,
                CONSTRAINT uq_user_organization UNIQUE (user_id, organization_id),
                CONSTRAINT fk_user_org_org_type FOREIGN KEY (organization_id, organization_type)
                    REFERENCES public.organization (organization_id, organization_type),
                CONSTRAINT fk_user_org_role_type FOREIGN KEY (role_id, organization_type)
                    REFERENCES public.role (role_id, organization_type)
            );
            """
        )
    )
