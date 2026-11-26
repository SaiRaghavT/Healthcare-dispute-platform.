from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.app.modules.provider_preidr.services.provider_context import (
    get_provider_context,
    require_active_dispute_party,
)
import backend.app.modules.provider_preidr.services.A08_document_processing.repository as repository_module


class FakeScalars:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class FakeResult:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return FakeScalars(self.values)


class FakeSession:
    def __init__(self, organizations):
        self.organizations = organizations

    def execute(self, statement):
        return FakeResult(self.organizations)


def test_context_uses_one_active_provider_membership_without_header():
    organization_id = uuid4()
    user_id = uuid4()

    context = get_provider_context(
        organization_id=None,
        principal=SimpleNamespace(user_id=user_id),
        db=FakeSession([organization_id]),
    )

    assert context.organization_id == organization_id
    assert context.user_id == user_id


def test_context_denies_unmatched_or_missing_membership():
    with pytest.raises(HTTPException) as error:
        get_provider_context(
            organization_id=uuid4(),
            principal=SimpleNamespace(user_id=uuid4()),
            db=FakeSession([]),
        )

    assert error.value.status_code == 403


def test_context_requires_header_for_multiple_active_provider_memberships():
    with pytest.raises(HTTPException) as error:
        get_provider_context(
            organization_id=None,
            principal=SimpleNamespace(user_id=uuid4()),
            db=FakeSession([uuid4(), uuid4()]),
        )

    assert error.value.status_code == 400


@pytest.mark.parametrize(
    ("exists", "is_party", "expected_status"),
    [(False, False, 404), (True, False, 403)],
)
def test_dispute_scope_rejects_missing_dispute_or_inactive_party(
    monkeypatch, exists, is_party, expected_status
):
    class FakeRepository:
        def dispute_exists(self, dispute_id):
            return exists

        def is_active_dispute_party(self, *, dispute_id, organization_id):
            return is_party

    monkeypatch.setattr(
        repository_module,
        "DocumentRepository",
        FakeRepository,
    )
    with pytest.raises(HTTPException) as error:
        require_active_dispute_party(
            dispute_id=uuid4(),
            organization_id=uuid4(),
        )
    assert error.value.status_code == expected_status


def test_dispute_scope_allows_an_active_party(monkeypatch):
    class FakeRepository:
        def dispute_exists(self, dispute_id):
            return True

        def is_active_dispute_party(self, *, dispute_id, organization_id):
            return True

    monkeypatch.setattr(repository_module, "DocumentRepository", FakeRepository)
    assert require_active_dispute_party(
        dispute_id=uuid4(),
        organization_id=uuid4(),
    ) is None
