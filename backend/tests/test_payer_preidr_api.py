import os

from fastapi.testclient import TestClient

# These API contract tests do not access the database. Force an in-memory URL so
# tests never connect to or mutate a configured PostgreSQL database.
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["JWT_SECRET"] = "test-only-secret-not-for-real-use"

from app.modules.payer_preidr.main import app


client = TestClient(app)


def test_root_describes_application():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["name"] == "Pre-IDR Payer Engine"


def test_create_dispute_validates_required_fields_without_database_write():
    response = client.post("/api/v1/disputes", json={})
    assert response.status_code == 422


def test_dispute_id_must_be_uuid():
    response = client.get("/api/v1/disputes/not-a-uuid")
    assert response.status_code == 422
