import os
import pytest
from uuid import UUID
from cryptography.fernet import Fernet

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.main import app


@pytest.fixture(autouse=True)
def isolated_workflow_encryption_key(monkeypatch):
    """Use disposable encryption for mocked persistence without deployment secrets."""
    monkeypatch.setenv("WORKFLOW_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))


_AI_ENV_PREFIXES = ("LLM_", "OPENAI_", "XAI_", "GROK_", "GROQ_", "LOCAL_EMBEDDING_")


@pytest.fixture(autouse=True)
def isolate_ai_env_from_dotenv(monkeypatch):
    """Prevent .env external AI keys from causing live network calls in automated tests."""
    for key in list(os.environ):
        if key.startswith(_AI_ENV_PREFIXES):
            monkeypatch.delenv(key, raising=False)
    # Pin enabled flags to false so spawned child processes calling load_dotenv(override=False) stay isolated.
    monkeypatch.setenv("LLM_ENABLED", "false")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "false")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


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
