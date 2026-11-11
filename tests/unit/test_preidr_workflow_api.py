import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.modules.payer_preidr.repositories.workflow_repository import (
    IdempotencyConflict,
)


class PreIDRWorkflowAPITests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.workflow_id = str(uuid4())
        self.workflow_result = {
            "workflow_status": "COMPLETED",
            "agent_status": {
                **{f"PY-0{i}": "COMPLETED" for i in range(1, 5)},
                "PY-06": "COMPLETED",
            },
            "errors": [],
            "dispute": {"id": "PD-1"},
            "document_result": {"document_type": "EOB"},
            "reconciliation_result": {"status": "MATCHED"},
            "validation_result": {"status": "VALID"},
            "payment_validation_result": {"agent_id": "PY-06", "status": "PASSED"},
        }
        self.execution_record = {
            "id": self.workflow_id,
            "created": True,
            "trace_id": "trace-test",
            "workflow_state": {},
            "intake_payload": {"claimId": "CLM-1"},
            "document_extension": ".txt",
            "document_content": b"claim content",
            "agent_status": {},
            "error_details": [],
            "current_stage": "PY-01",
            "dispute_id": None,
        }

    def _persistence_patches(self):
        return (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
                return_value=self.execution_record,
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.claim_execution",
                return_value={"state": "CLAIMED", "lease_token": str(uuid4())},
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution",
                return_value=self.execution_record,
            ),
        )

    def test_openapi_registers_workflow_endpoint(self):
        schema = app.openapi()
        self.assertIn("post", schema["paths"]["/api/payer-preidr/workflows/run"])
        self.assertIn("get", schema["paths"]["/api/payer-preidr/workflows/{workflow_id}"])

    def test_runs_workflow_and_returns_consolidated_contract(self):
        with (
            self._persistence_patches()[0],
            self._persistence_patches()[1],
            self._persistence_patches()[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=self.workflow_result),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["workflow_status"], "COMPLETED")
        self.assertEqual(body["data"]["validation_result"]["status"], "VALID")
        self.assertEqual(
            body["data"]["payment_validation_result"]["agent_id"],
            "PY-06",
        )
        invoke.assert_awaited_once()

    def test_rejects_non_object_intake_json(self):
        response = self.client.post(
            "/api/payer-preidr/workflows/run",
            data={"dispute": "[]"},
            files={"file": ("eob.txt", b"claim content", "text/plain")},
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_reused_idempotency_key_with_different_body(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
            side_effect=IdempotencyConflict("key conflict"),
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                headers={"Idempotency-Key": "same-request"},
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )
        self.assertEqual(response.status_code, 409)

    def test_rejects_oversized_document_before_persistence(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution"
        ) as create_execution:
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"x" * (10 * 1024 * 1024 + 1), "text/plain")},
            )
        self.assertEqual(response.status_code, 413)
        create_execution.assert_not_called()

    def test_status_endpoint_returns_safe_status_record(self):
        status = {
            "workflow_id": self.workflow_id,
            "dispute_id": "PD-1",
            "current_stage": "PY-02",
            "workflow_status": "PARTIAL",
            "agent_status": {"PY-01": "COMPLETED", "PY-02": "FAILED"},
            "started_at": "2026-11-10T00:00:00+00:00",
            "completed_at": None,
            "errors": [{"agent": "PY-02", "code": "DOCUMENT_TIMEOUT", "message": "Safe"}],
            "retry_count": 1,
            "recovery_status": "BLOCKED",
            "trace_id": "trace-test",
            "created_at": "2026-11-10T00:00:00+00:00",
            "updated_at": "2026-11-10T00:00:00+00:00",
        }
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
            return_value=status,
        ):
            response = self.client.get(f"/api/payer-preidr/workflows/{self.workflow_id}")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("document_content", response.json())
        self.assertEqual(response.json()["workflow_status"], "PARTIAL")
        self.assertEqual(response.json()["agent_status"]["PY-06"], "SKIPPED")

    def test_status_endpoint_validates_workflow_id(self):
        response = self.client.get("/api/payer-preidr/workflows/not-a-uuid")
        self.assertEqual(response.status_code, 422)

    def test_completed_workflow_replay_does_not_run_graph_again(self):
        complete_record = {
            **self.execution_record,
            "created": False,
            "workflow_state": self.workflow_result,
        }
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
                return_value=complete_record,
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.claim_execution",
                return_value={"state": "COMPLETED"},
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution",
                return_value={"workflow_state": self.workflow_result},
            ),
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["workflow_status"], "COMPLETED")
        invoke.assert_not_awaited()

    def test_in_progress_duplicate_request_returns_accepted_without_rerun(self):
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
                return_value=self.execution_record,
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.claim_execution",
                return_value={"state": "RUNNING"},
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
                return_value={
                    "workflow_status": "RUNNING",
                    "agent_status": {"PY-01": "PENDING"},
                    "errors": [],
                },
            ),
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["workflow_status"], "RUNNING")
        invoke.assert_not_awaited()

    def test_retry_resumes_from_last_completed_agent(self):
        partial_record = {
            **self.execution_record,
            "created": False,
            "current_stage": "PY-02",
            "dispute_id": "PD-1",
            "agent_status": {
                "PY-01": "COMPLETED",
                "PY-02": "FAILED",
                "PY-03": "SKIPPED",
                "PY-04": "SKIPPED",
                "PY-06": "SKIPPED",
            },
            "error_details": [
                {
                    "agent": "PY-02",
                    "code": "DOCUMENT_TIMEOUT",
                    "message": "Safe timeout",
                    "retryable": True,
                }
            ],
            "workflow_state": {
                "dispute": {"id": "PD-1"},
                "agent_status": {
                    "PY-01": "COMPLETED",
                    "PY-02": "FAILED",
                    "PY-03": "SKIPPED",
                    "PY-04": "SKIPPED",
                    "PY-06": "SKIPPED",
                },
                "errors": [
                    {
                        "agent": "PY-02",
                        "code": "DOCUMENT_TIMEOUT",
                        "message": "Safe timeout",
                        "retryable": True,
                    }
                ],
            },
        }
        successful_retry = {
            **self.workflow_result,
            "dispute": {"id": "PD-1"},
        }
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
                return_value=partial_record,
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.claim_execution",
                return_value={"state": "CLAIMED", "lease_token": str(uuid4())},
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution",
                return_value=partial_record,
            ),
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=successful_retry),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 200)
        invocation_state = invoke.await_args.args[0]
        self.assertEqual(invocation_state["agent_status"]["PY-01"], "COMPLETED")
        self.assertEqual(invocation_state["agent_status"]["PY-02"], "PENDING")
        self.assertEqual(invocation_state["agent_status"]["PY-06"], "PENDING")
        self.assertEqual(invocation_state["errors"], [])

    def test_database_unavailable_returns_safe_response(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
            side_effect=RuntimeError("database password and PHI"),
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("password", response.text)
        self.assertNotIn("PHI", response.text)


if __name__ == "__main__":
    unittest.main()
