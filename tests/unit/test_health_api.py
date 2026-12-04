import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.main import app


class HealthAPITests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_liveness_does_not_depend_on_database(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "healthy")

    def test_readiness_requires_workflow_migrations(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (None, None, False, False, None, None, False, False)
        with patch(
            "backend.app.main.get_db_connection",
            return_value=connection,
        ), patch(
            "backend.app.main.oidc_configuration_is_ready",
            return_value=True,
        ):
            response = self.client.get("/ready")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")
        connection.close.assert_called_once()

    def test_readiness_requires_oidc_configuration(self):
        with (
            patch("backend.app.main.oidc_configuration_is_ready", return_value=False),
            patch("backend.app.main.get_db_connection") as connect,
        ):
            response = self.client.get("/ready")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["reason"],
            "authentication is not configured",
        )
        connect.assert_not_called()

    def test_readiness_reports_database_and_migrations(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (
            "workflow_executions",
            "workflow_execution_events",
            True,
            True,
            "organizations",
            "organization_memberships",
            True,
            True,
        )
        with patch(
            "backend.app.main.get_db_connection",
            return_value=connection,
        ), patch(
            "backend.app.main.oidc_configuration_is_ready",
            return_value=True,
        ):
            response = self.client.get("/ready")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")

    def test_trace_header_is_validated_and_returned(self):
        trace_id = str(uuid4())
        valid = self.client.get("/health", headers={"X-Trace-ID": trace_id})
        invalid = self.client.get("/health", headers={"X-Trace-ID": "member-123"})

        self.assertEqual(valid.headers["x-trace-id"], trace_id)
        self.assertNotEqual(invalid.headers["x-trace-id"], "member-123")
        UUID(invalid.headers["x-trace-id"])


if __name__ == "__main__":
    unittest.main()
