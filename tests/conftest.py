import pytest
from uuid import UUID

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app


TEST_ACTOR = AuthenticatedActor(
    issuer="https://test-identity.example",
    subject="test-subject",
    organization_id=UUID("00000000-0000-0000-0000-000000000001"),
    role=Role.PAYER_ADMINISTRATOR,
)


@pytest.fixture(autouse=True)
def authenticated_api_test_actor():
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: TEST_ACTOR
    yield
    if original is None:
        app.dependency_overrides.pop(get_current_actor, None)
    else:
        app.dependency_overrides[get_current_actor] = original
