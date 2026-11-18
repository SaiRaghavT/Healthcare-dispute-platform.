"""Database-free tests for provider-organization membership policy."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from backend.app.modules.provider_preidr.repositories.organization_membership_repository import (
    OrganizationMembership,
    find_organization_membership,
)
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    membership_allows,
    organization_membership_allows_a02,
    permissions_for_membership,
)


def _membership(
    *,
    user_id: UUID | None = None,
    organization_id: UUID | None = None,
    role_name: str = "PROVIDER_ADMIN",
    organization_type: str = "PROVIDER",
    role_organization_type: str | None = None,
    is_active: bool = True,
) -> OrganizationMembership:
    return OrganizationMembership(
        user_organization_id=uuid4(),
        user_id=user_id or uuid4(),
        organization_id=organization_id or uuid4(),
        role_id=uuid4(),
        role_name=role_name,
        organization_type=organization_type,
        role_organization_type=role_organization_type or organization_type,
        is_active=is_active,
    )


def _membership_row(**kwargs) -> dict:
    membership = _membership(**kwargs)
    return {
        "user_organization_id": membership.user_organization_id,
        "user_id": membership.user_id,
        "organization_id": membership.organization_id,
        "role_id": membership.role_id,
        "role_name": membership.role_name,
        "organization_type": membership.organization_type,
        "role_organization_type": membership.role_organization_type,
        "is_active": membership.is_active,
    }


class _MappingsResult:
    def __init__(self, row: dict | None):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class _FakeSession:
    """Capture the SQLAlchemy statement and return fixture rows without a DB."""

    def __init__(self, rows_by_membership: dict[tuple[UUID, UUID], dict]):
        self.rows_by_membership = rows_by_membership
        self.statements = []

    def execute(self, statement, params):
        self.statements.append((statement, params))
        row = self.rows_by_membership.get(
            (params["membership_user_id"], params["membership_organization_id"])
        )
        if row is not None and row.get("is_active") is not True:
            row = None
        return _MappingsResult(row)


@pytest.mark.parametrize(
    ("role_name", "can_view", "can_execute"),
    [
        ("PROVIDER_ADMIN", True, True),
        ("PROVIDER_MANAGER", True, False),
        ("PROVIDER_REVIEWER", True, False),
        ("PROVIDER_VIEWER", True, False),
    ],
)
def test_provider_membership_roles_follow_approved_a02_policy(
    role_name, can_view, can_execute
):
    membership = _membership(role_name=role_name)
    assert membership_allows(membership, "analysis:view") is can_view
    assert membership_allows(membership, "analysis:execute") is can_execute


@pytest.mark.parametrize(
    "role_name",
    ["PAYER_ADMIN", "PAYER_MANAGER", "PAYER_REVIEWER", "PAYER_VIEWER"],
)
def test_payer_membership_roles_never_authorize_provider_claims(role_name):
    membership = _membership(
        role_name=role_name,
        organization_type="PAYER",
        role_organization_type="PAYER",
    )
    assert not membership_allows(membership, "analysis:view")
    assert not membership_allows(membership, "analysis:execute")


def test_inactive_membership_is_denied_even_with_provider_admin_role():
    membership = _membership(is_active=False)
    assert not membership_allows(membership, "analysis:view")
    assert not membership_allows(membership, "analysis:execute")


def test_unknown_membership_role_is_denied():
    membership = _membership(role_name="PROVIDER_BILLING_STAFF")
    assert not membership_allows(membership, "analysis:view")
    assert not membership_allows(membership, "analysis:execute")


@pytest.mark.parametrize("action", ["analysis:view", "analysis:execute"])
def test_missing_membership_is_denied(action):
    assert not membership_allows(None, action)


def test_role_and_membership_organization_types_must_both_be_provider():
    membership = _membership(role_organization_type="PAYER")
    assert permissions_for_membership(membership).can_view is False


def test_repository_resolves_active_membership_role_and_type_for_requested_org():
    user_id, organization_id = uuid4(), uuid4()
    row = _membership_row(user_id=user_id, organization_id=organization_id)
    db = _FakeSession({(user_id, organization_id): row})

    result = find_organization_membership(
        db, user_id=user_id, organization_id=organization_id
    )

    assert result is not None
    assert result.role_name == "PROVIDER_ADMIN"
    assert result.organization_type == "PROVIDER"
    assert result.role_organization_type == "PROVIDER"
    statement, params = db.statements[0]
    assert params == {
        "membership_user_id": user_id,
        "membership_organization_id": organization_id,
    }
    assert "user_organization.is_active IS true" in str(statement.compile())


def test_inactive_membership_is_not_returned_by_repository():
    user_id, organization_id = uuid4(), uuid4()
    row = _membership_row(
        user_id=user_id, organization_id=organization_id, is_active=False
    )
    db = _FakeSession({(user_id, organization_id): row})

    assert find_organization_membership(
        db, user_id=user_id, organization_id=organization_id
    ) is None


def test_multiple_provider_memberships_are_scoped_to_claim_owner():
    user_id = uuid4()
    owned_organization_id, other_organization_id = uuid4(), uuid4()
    db = _FakeSession(
        {
            (user_id, owned_organization_id): _membership_row(
                user_id=user_id,
                organization_id=owned_organization_id,
                role_name="PROVIDER_ADMIN",
            ),
            (user_id, other_organization_id): _membership_row(
                user_id=user_id,
                organization_id=other_organization_id,
                role_name="PROVIDER_VIEWER",
            ),
        }
    )

    assert organization_membership_allows_a02(
        db,
        user_id=user_id,
        provider_organization_id=owned_organization_id,
        action="analysis:execute",
    )
    assert not organization_membership_allows_a02(
        db,
        user_id=user_id,
        provider_organization_id=other_organization_id,
        action="analysis:execute",
    )
    assert [params["membership_organization_id"] for _, params in db.statements] == [
        owned_organization_id,
        other_organization_id,
    ]
