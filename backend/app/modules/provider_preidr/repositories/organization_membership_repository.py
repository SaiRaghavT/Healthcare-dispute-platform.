"""Read-only access to existing user-to-organization membership records."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import bindparam, select
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.organization_membership import (
    organization_role,
    user_organization,
)


@dataclass(frozen=True, slots=True)
class OrganizationMembership:
    user_organization_id: UUID
    user_id: UUID
    organization_id: UUID
    role_id: UUID
    role_name: str
    organization_type: str | None
    role_organization_type: str | None
    is_active: bool | None


def find_organization_membership(
    db: Session, *, user_id: UUID, organization_id: UUID
) -> OrganizationMembership | None:
    """Resolve the user's membership and actual legacy role for one organization.

    The organization ID is part of the predicate, so a user's membership in a
    different provider organization can never satisfy this lookup.
    """
    statement = (
        select(
            user_organization.c.user_organization_id,
            user_organization.c.user_id,
            user_organization.c.organization_id,
            user_organization.c.role_id,
            organization_role.c.role_name,
            user_organization.c.organization_type,
            organization_role.c.organization_type.label("role_organization_type"),
            user_organization.c.is_active,
        )
        .select_from(
            user_organization.join(
                organization_role,
                user_organization.c.role_id == organization_role.c.role_id,
            )
        )
        .where(
            user_organization.c.user_id == bindparam("membership_user_id"),
            user_organization.c.organization_id == bindparam("membership_organization_id"),
            user_organization.c.is_active.is_(True),
        )
    )
    row = db.execute(
        statement,
        {
            "membership_user_id": user_id,
            "membership_organization_id": organization_id,
        },
    ).mappings().one_or_none()
    if row is None:
        return None
    return OrganizationMembership(**dict(row))
