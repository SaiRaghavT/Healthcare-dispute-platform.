
from dataclasses import dataclass

import pytest

from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    a03_permissions_for_membership,
    membership_allows_a03,
)


@dataclass
class FakeMembership:
    is_active: bool = True
    organization_type: str = "PROVIDER"
    role_organization_type: str = "PROVIDER"
    role_name: str = "PROVIDER_ADMIN"


@pytest.mark.parametrize(
    ("role", "can_view", "can_execute"),
    [
        ("PROVIDER_ADMIN", True, True),
        ("PROVIDER_MANAGER", True, False),
        ("PROVIDER_REVIEWER", True, False),
        ("PROVIDER_VIEWER", True, False),
    ],
)
def test_a03_provider_role_permissions(role, can_view, can_execute):
    membership = FakeMembership(role_name=role)

    permissions = a03_permissions_for_membership(membership)

    assert permissions.can_view is can_view
    assert permissions.can_execute is can_execute


@pytest.mark.parametrize(
    "action",
    ["underpayment:view", "underpayment:execute"],
)
def test_a03_payer_membership_is_denied(action):
    membership = FakeMembership(
        organization_type="PAYER",
        role_organization_type="PAYER",
        role_name="PAYER_ADMIN",
    )

    assert membership_allows_a03(membership, action) is False


@pytest.mark.parametrize(
    "action",
    ["underpayment:view", "underpayment:execute"],
)
def test_a03_inactive_membership_is_denied(action):
    membership = FakeMembership(is_active=False)

    assert membership_allows_a03(membership, action) is False


@pytest.mark.parametrize(
    "action",
    ["underpayment:view", "underpayment:execute"],
)
def test_a03_unknown_role_is_denied(action):
    membership = FakeMembership(role_name="UNKNOWN_ROLE")

    assert membership_allows_a03(membership, action) is False


@pytest.mark.parametrize(
    "action",
    ["underpayment:view", "underpayment:execute"],
)
def test_a03_missing_membership_is_denied(action):
    assert membership_allows_a03(None, action) is False


def test_a03_unsupported_action_raises_value_error():
    membership = FakeMembership()

    with pytest.raises(ValueError, match="Unsupported A03 membership action"):
        membership_allows_a03(membership, "analysis:execute")
