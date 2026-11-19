
"""Central policy for A02 and A03 access through provider-organization membership."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.repositories.organization_membership_repository import (
    OrganizationMembership,
    find_organization_membership,
)


# ---------------------------------------------------------------------------
# A02 membership policy
# ---------------------------------------------------------------------------

A02MembershipAction = Literal["analysis:view", "analysis:execute"]


@dataclass(frozen=True, slots=True)
class A02MembershipPermissions:
    can_view: bool = False
    can_execute: bool = False


A02_MEMBERSHIP_ROLE_POLICY: dict[str, A02MembershipPermissions] = {
    "PROVIDER_ADMIN": A02MembershipPermissions(
        can_view=True,
        can_execute=True,
    ),
    "PROVIDER_MANAGER": A02MembershipPermissions(can_view=True),
    "PROVIDER_REVIEWER": A02MembershipPermissions(can_view=True),
    "PROVIDER_VIEWER": A02MembershipPermissions(can_view=True),
}


def permissions_for_membership(
    membership: OrganizationMembership | None,
) -> A02MembershipPermissions:
    """Return A02 permissions only for active provider-scoped memberships."""
    if membership is None or membership.is_active is not True:
        return A02MembershipPermissions()

    if (
        (membership.organization_type or "").strip().upper() != "PROVIDER"
        or (membership.role_organization_type or "").strip().upper()
        != "PROVIDER"
    ):
        return A02MembershipPermissions()

    return A02_MEMBERSHIP_ROLE_POLICY.get(
        (membership.role_name or "").strip().upper(),
        A02MembershipPermissions(),
    )


def membership_allows(
    membership: OrganizationMembership | None,
    action: A02MembershipAction,
) -> bool:
    permissions = permissions_for_membership(membership)

    if action == "analysis:view":
        return permissions.can_view

    if action == "analysis:execute":
        return permissions.can_execute

    raise ValueError(f"Unsupported A02 membership action: {action}")


def organization_membership_allows_a02(
    db: Session,
    *,
    user_id: UUID,
    provider_organization_id: UUID,
    action: A02MembershipAction,
) -> bool:
    """Check A02 membership policy for the claim-owning provider.

    Callers must separately enforce the persisted global application permission.
    """
    membership = find_organization_membership(
        db,
        user_id=user_id,
        organization_id=provider_organization_id,
    )
    return membership_allows(membership, action)


# ---------------------------------------------------------------------------
# A03 membership policy
# ---------------------------------------------------------------------------

A03MembershipAction = Literal[
    "underpayment:view",
    "underpayment:execute",
]


@dataclass(frozen=True, slots=True)
class A03MembershipPermissions:
    can_view: bool = False
    can_execute: bool = False


# A03 policy is intentionally separate from A02.
# Unknown, inactive and payer-scoped memberships fail closed.
A03_MEMBERSHIP_ROLE_POLICY: dict[str, A03MembershipPermissions] = {
    "PROVIDER_ADMIN": A03MembershipPermissions(
        can_view=True,
        can_execute=True,
    ),
    "PROVIDER_MANAGER": A03MembershipPermissions(can_view=True),
    "PROVIDER_REVIEWER": A03MembershipPermissions(can_view=True),
    "PROVIDER_VIEWER": A03MembershipPermissions(can_view=True),
}


def a03_permissions_for_membership(
    membership: OrganizationMembership | None,
) -> A03MembershipPermissions:
    """Return A03 permissions only for active provider-scoped memberships."""
    if membership is None or membership.is_active is not True:
        return A03MembershipPermissions()

    if (
        (membership.organization_type or "").strip().upper() != "PROVIDER"
        or (membership.role_organization_type or "").strip().upper()
        != "PROVIDER"
    ):
        return A03MembershipPermissions()

    return A03_MEMBERSHIP_ROLE_POLICY.get(
        (membership.role_name or "").strip().upper(),
        A03MembershipPermissions(),
    )


def membership_allows_a03(
    membership: OrganizationMembership | None,
    action: A03MembershipAction,
) -> bool:
    permissions = a03_permissions_for_membership(membership)

    if action == "underpayment:view":
        return permissions.can_view

    if action == "underpayment:execute":
        return permissions.can_execute

    raise ValueError(f"Unsupported A03 membership action: {action}")


def organization_membership_allows_a03(
    db: Session,
    *,
    user_id: UUID,
    provider_organization_id: UUID,
    action: A03MembershipAction,
) -> bool:
    """Check A03 membership policy for the claim-owning provider.

    Callers must separately enforce the persisted global application permission.
    """
    membership = find_organization_membership(
        db,
        user_id=user_id,
        organization_id=provider_organization_id,
    )
    return membership_allows_a03(membership, action)


def organization_membership_allows_claim_approval(
    db: Session,
    *,
    user_id: UUID,
    provider_organization_id: UUID,
) -> bool:
    """Require active membership in the exact provider organization.

    Approval authority comes from the separately checked application-level
    ``claim:approve`` permission; membership does not infer a job title or
    grant approval by itself.
    """
    membership = find_organization_membership(
        db,
        user_id=user_id,
        organization_id=provider_organization_id,
    )
    return bool(
        membership is not None
        and membership.is_active is True
        and (membership.organization_type or "").strip().upper() == "PROVIDER"
        and (membership.role_organization_type or "").strip().upper() == "PROVIDER"
    )


organization_membership_allows_claim_intake = organization_membership_allows_claim_approval
