import unittest
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.modules.payer_preidr.repositories.workflow_repository import (
    IdempotencyConflict,
)
from backend.app.modules.payer_preidr.services.document_upload_service import (
    MAX_TOTAL_UPLOAD_SIZE,
    MAX_WORKFLOW_DOCUMENTS,
)


class PreIDRWorkflowAPITests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.workflow_id = str(uuid4())
        self.workflow_result = {
            "workflow_status": "COMPLETED",
            "agent_status": {
                f"PY-{i:02d}": "COMPLETED" for i in range(1, 17)
            },
            "errors": [],
            "dispute": {"id": "PD-1"},
            "duplicate_check_status": "COMPLETED",
            "duplicate_check_review_required": False,
            "document_result": {
                "document_type": "EOB",
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
            },
            "reconciliation_result": {
                "status": "RECONCILED",
                "review_required": False,
            },
            "validation_result": {
                "status": "VALID",
                "is_valid": True,
                "review_required": False,
            },
            "qpa_validation_result": {
                "agent_id": "PY-05",
                "status": "VALIDATED",
                "review_required": False,
            },
            "payment_validation_result": {
                "agent_id": "PY-06",
                "status": "PASSED",
                "review_required": False,
            },
            "eligibility_pathway_result": {
                "agent_id": "PY-07",
                "status": "ELIGIBLE",
                "selected_pathway": "FEDERAL_IDR",
                "federal_idr_eligibility": "ELIGIBLE",
                "review_required": False,
            },
            "deadline_compliance_result": {
                "agent_id": "PY-08",
                "status": "COMPLETED",
                "selected_pathway": "FEDERAL_IDR",
                "review_required": False,
            },
            "evidence_readiness_result": {
                "agent_id": "PY-09",
                "readiness_status": "READY",
                "review_required": False,
            },
            "communication_quality_result": {
                "agent_id": "PY-10",
                "communication_status": "NO_DRAFT",
                "human_review_required": False,
            },
            "batching_result": {
                "overall_status": "PASS",
                "human_review_required": False,
            },
            "financial_exposure_result": {
                "status": "PASS",
                "human_review_required": False,
            },
            "dispute_triage_result": {
                "priority_status": "CONFIGURED",
                "escalation_required": False,
                "human_review_required": False,
            },
            "negotiation_strategy_result": {
                "recommendation_status": "RECOMMENDED",
                "escalation_required": False,
                "human_review_required": False,
            },
            "idr_readiness_result": {
                "overall_status": "READY_FOR_NEXT_STAGE",
                "human_review_required": False,
            },
            "similar_dispute_result": {
                "agent_id": "PY-14",
                "status": "INSUFFICIENT_DATA",
                "analysis_context": {
                    "communication_quality": {
                        "status": "REVIEW_REQUIRED",
                        "human_review_required": True,
                        "findings": [{"category": "contradictions", "field": "claim_id"}],
                    }
                },
            },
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
        self.assertIn(
            "get",
            schema["paths"]["/api/payer-preidr/workflows/{workflow_id}/result"],
        )

    def test_runs_workflow_and_returns_consolidated_contract(self):
        with (
            self._persistence_patches()[0] as create_execution,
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
        self.assertTrue(body["execution_success"])
        self.assertEqual(body["business_status"], "PASSED")
        self.assertEqual(body["workflow_status"], "COMPLETED")
        self.assertEqual(body["data"]["validation_result"]["status"], "VALID")
        self.assertEqual(
            body["data"]["payment_validation_result"]["agent_id"],
            "PY-06",
        )
        self.assertEqual(
            body["data"]["evidence_readiness_result"]["agent_id"],
            "PY-09",
        )
        self.assertEqual(
            body["data"]["communication_quality_result"]["agent_id"],
            "PY-10",
        )
        self.assertEqual(
            body["data"]["similar_dispute_result"]["agent_id"],
            "PY-14",
        )
        self.assertEqual(
            body["data"]["similar_dispute_result"]["analysis_context"][
                "communication_quality"
            ]["findings"][0]["category"],
            "contradictions",
        )
        invoke.assert_awaited_once()
        self.assertEqual(
            create_execution.call_args.kwargs["audit_actor"],
            "test-subject",
        )

    def test_serializes_retry_category_in_workflow_errors(self):
        partial_result = {
            **self.workflow_result,
            "workflow_status": "PARTIAL",
            "agent_status": {
                "PY-01": "COMPLETED",
                "PY-02": "COMPLETED",
                "PY-03": "FAILED",
                "PY-04": "SKIPPED",
                "PY-06": "SKIPPED",
            },
            "errors": [
                {
                    "agent": "PY-03",
                    "code": "RECONCILIATION_FAILED",
                    "message": "Claim reconciliation could not be completed.",
                    "retryable": True,
                    "failure_category": "DATABASE_CONNECTION",
                }
            ],
        }
        persistence_patches = self._persistence_patches()
        with (
            persistence_patches[0] as create_execution,
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=partial_result),
            ),
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 207)
        self.assertEqual(
            response.json()["errors"][0]["failure_category"],
            "DATABASE_CONNECTION",
        )

    def test_rejects_non_object_intake_json(self):
        response = self.client.post(
            "/api/payer-preidr/workflows/run",
            data={"dispute": "[]"},
            files={"file": ("eob.txt", b"claim content", "text/plain")},
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_excess_precision_in_json_numeric_amount(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution"
        ) as create_execution:
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"amount":1.230}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("at most two decimal places", str(response.json()["detail"]))
        create_execution.assert_not_called()

    def test_preserves_decimal_request_and_returns_amounts_as_strings(self):
        result = {
            **self.workflow_result,
            "dispute": {"amount": Decimal("100.01")},
            "document_result": {
                "extracted_fields": {"billed_amount": Decimal("100.02")}
            },
        }
        persistence_patches = self._persistence_patches()
        with (
            persistence_patches[0] as create_execution,
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=result),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"amount":100.01}'},
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            create_execution.call_args.kwargs["intake_payload"]["amount"],
            Decimal("100.01"),
        )
        self.assertEqual(response.json()["data"]["dispute"]["amount"], "100.01")
        self.assertEqual(
            response.json()["data"]["document_result"]["extracted_fields"]["billed_amount"],
            "100.02",
        )
        invoke.assert_awaited_once()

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

    def test_accepts_and_persists_multiple_documents(self):
        persistence_patches = self._persistence_patches()
        with (
            persistence_patches[0] as create_execution,
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=self.workflow_result),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files=[
                    ("file", ("eob.txt", b"eob content", "text/plain")),
                    ("files", ("claim.txt", b"claim content", "text/plain")),
                ],
            )

        self.assertEqual(response.status_code, 201)
        saved_documents = create_execution.call_args.kwargs["uploaded_documents"]
        self.assertEqual(len(saved_documents), 1)
        self.assertEqual(saved_documents[0]["filename"], "claim.txt")
        self.assertEqual(saved_documents[0]["content"], b"claim content")
        self.assertEqual(
            invoke.await_args.args[0]["uploaded_documents"][0]["filename"],
            "claim.txt",
        )
        self.assertEqual(
            invoke.await_args.args[0]["uploaded_documents"][0]["content_base64"],
            "Y2xhaW0gY29udGVudA==",
        )

    def test_accepts_the_maximum_number_of_documents(self):
        persistence_patches = self._persistence_patches()
        uploads = [
            ("file", ("document-1.txt", b"x", "text/plain")),
            *[
                ("files", (f"document-{index}.txt", b"x", "text/plain"))
                for index in range(2, MAX_WORKFLOW_DOCUMENTS + 1)
            ],
        ]
        with (
            persistence_patches[0] as create_execution,
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=self.workflow_result),
            ),
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files=uploads,
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            1 + len(create_execution.call_args.kwargs["uploaded_documents"]),
            MAX_WORKFLOW_DOCUMENTS,
        )

    def test_rejects_combined_document_size_over_limit_before_persistence(self):
        half_limit = MAX_TOTAL_UPLOAD_SIZE // 2
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution"
            ) as create_execution,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files=[
                    ("file", ("first.txt", b"x" * half_limit, "text/plain")),
                    (
                        "files",
                        ("second.txt", b"x" * (half_limit + 1), "text/plain"),
                    ),
                ],
            )

        self.assertEqual(response.status_code, 413)
        create_execution.assert_not_called()

    def test_rejects_too_many_documents_before_persistence(self):
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution"
            ) as create_execution,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": '{"claimId":"CLM-1"}'},
                files=[
                    ("file", ("document-1.txt", b"x", "text/plain")),
                    *[
                        ("files", (f"document-{index}.txt", b"x", "text/plain"))
                        for index in range(2, MAX_WORKFLOW_DOCUMENTS + 2)
                    ],
                ],
            )

        self.assertEqual(response.status_code, 400)
        create_execution.assert_not_called()

    def test_persists_optional_communication_input_for_py10(self):
        persistence_patches = self._persistence_patches()
        with (
            persistence_patches[0] as create_execution,
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=self.workflow_result),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": '{"claimId":"CLM-1"}',
                    "communication_draft": "Original correspondence.",
                    "generate_communication_draft": "true",
                    "communication_template": "MISSING_INFORMATION",
                },
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            create_execution.call_args.kwargs["communication_draft"],
            "Original correspondence.",
        )
        self.assertTrue(
            create_execution.call_args.kwargs["generate_communication_draft"]
        )
        self.assertEqual(
            create_execution.call_args.kwargs["communication_template"],
            "MISSING_INFORMATION",
        )
        invocation_state = invoke.await_args.args[0]
        self.assertEqual(
            invocation_state["communication_draft"],
            "Original correspondence.",
        )
        self.assertTrue(invocation_state["generate_communication_draft"])
        self.assertEqual(
            invocation_state["communication_template"],
            "MISSING_INFORMATION",
        )

    def test_workflow_api_returns_generated_draft_and_review_corrections(self):
        response_quality = {
            **self.workflow_result["communication_quality_result"],
            "communication_status": "REVIEW_REQUIRED",
            "template_used": "SUPPORTING_DOCUMENTATION",
            "original_draft": "Please review review this claim",
            "generated_draft": "Please provide the EOB. [human review required]",
            "suggested_corrections": [
                {
                    "kind": "REPEATED_WORD",
                    "original_text": "review review",
                    "suggested_text": "review",
                }
            ],
            "grammar_findings": [{"kind": "REPEATED_WORD"}],
            "human_review_required": True,
        }
        workflow_result = {
            **self.workflow_result,
            "communication_quality_result": response_quality,
        }
        persistence_patches = self._persistence_patches()
        with (
            persistence_patches[0],
            persistence_patches[1],
            persistence_patches[2],
            patch(
                "backend.app.api.preidr_workflow.preidr_workflow_graph.ainvoke",
                new=AsyncMock(return_value=workflow_result),
            ) as invoke,
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": '{"claimId":"CLM-1"}',
                    "generate_communication_draft": "true",
                    "communication_template": "SUPPORTING_DOCUMENTATION",
                },
                files={"file": ("eob.txt", b"claim content", "text/plain")},
            )

        self.assertEqual(response.status_code, 201)
        quality = response.json()["data"]["communication_quality_result"]
        self.assertEqual(quality["template_used"], "SUPPORTING_DOCUMENTATION")
        self.assertEqual(quality["original_draft"], "Please review review this claim")
        self.assertEqual(
            quality["suggested_corrections"][0]["suggested_text"],
            "review",
        )
        self.assertTrue(quality["human_review_required"])
        self.assertEqual(
            invoke.await_args.args[0]["communication_template"],
            "SUPPORTING_DOCUMENTATION",
        )

    def test_rejects_oversized_communication_draft_before_persistence(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution"
        ) as create_execution:
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": '{"claimId":"CLM-1"}',
                    "communication_draft": "x" * (64 * 1024 + 1),
                },
                files={"file": ("eob.txt", b"claim content", "text/plain")},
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

    def test_result_endpoint_returns_completed_agent_outputs_without_storage_blobs(self):
        state = {
            **self.workflow_result,
            "document_content": b"must not be returned",
            "intake_payload": {"claimId": "must not be returned"},
        }
        record = {
            "workflow_status": "COMPLETED",
            "agent_status": self.workflow_result["agent_status"],
            "errors": [],
            "workflow_state": state,
        }
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_result",
            return_value=record,
        ) as get_result:
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/result"
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["workflow_status"], "COMPLETED")
        self.assertEqual(body["agent_status"], self.workflow_result["agent_status"])
        self.assertEqual(
            body["data"]["similar_dispute_result"]["agent_id"],
            "PY-14",
        )
        self.assertNotIn("workflow_state", body)
        self.assertNotIn("document_content", body)
        self.assertNotIn("intake_payload", body)
        self.assertEqual(
            get_result.call_args.args,
            (self.workflow_id, "00000000-0000-0000-0000-000000000001"),
        )

    def test_result_endpoint_preserves_partial_and_failed_statuses(self):
        for status in ("PARTIAL", "FAILED"):
            state = {
                "agent_status": {"PY-01": "COMPLETED", "PY-02": "FAILED"},
                "errors": [
                    {
                        "agent": "PY-02",
                        "code": "DOCUMENT_TIMEOUT",
                        "message": "Safe failure",
                        "retryable": True,
                        "failure_category": "TIMEOUT",
                    }
                ],
            }
            record = {
                "workflow_status": status,
                "agent_status": state["agent_status"],
                "errors": state["errors"],
                "workflow_state": state,
            }
            with self.subTest(status=status), patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_result",
                return_value=record,
            ):
                response = self.client.get(
                    f"/api/payer-preidr/workflows/{self.workflow_id}/result"
                )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["workflow_status"], status)
            self.assertFalse(response.json()["execution_success"])
            self.assertEqual(
                response.json()["errors"][0]["failure_category"],
                "TIMEOUT",
            )

    def test_result_endpoint_returns_pending_for_incomplete_workflow(self):
        state = {
            "agent_status": {
                agent: "PENDING"
                for agent in self.workflow_result["agent_status"]
            }
        }
        record = {
            "workflow_status": "PENDING",
            "agent_status": state["agent_status"],
            "errors": [],
            "workflow_state": state,
        }
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_result",
            return_value=record,
        ):
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/result"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["workflow_status"], "PENDING")
        self.assertEqual(response.json()["business_status"], "INCOMPLETE")
        self.assertFalse(response.json()["execution_success"])

    def test_result_endpoint_hides_cross_tenant_records(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_result",
            return_value=None,
        ) as get_result:
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/result"
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            get_result.call_args.args,
            (self.workflow_id, "00000000-0000-0000-0000-000000000001"),
        )

    def test_result_endpoint_returns_safe_service_unavailable_error(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_result",
            side_effect=RuntimeError("database secret"),
        ):
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/result"
            )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("database secret", response.text)

    def test_history_endpoint_returns_tenant_scoped_agent_events(self):
        events = [
            {"stage": "PY-09", "status": "COMPLETED", "duration_ms": 4},
            {"stage": "FINALIZE", "status": "COMPLETED", "duration_ms": 1},
        ]
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
                return_value={"workflow_id": self.workflow_id},
            ) as get_status,
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_history",
                return_value=events,
            ) as get_history,
        ):
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/history"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["workflow_id"], self.workflow_id)
        self.assertEqual(response.json()["history"], events)
        self.assertEqual(
            get_status.call_args.args,
            (self.workflow_id, "00000000-0000-0000-0000-000000000001"),
        )
        self.assertEqual(
            get_history.call_args.args,
            (self.workflow_id, "00000000-0000-0000-0000-000000000001"),
        )

    def test_history_endpoint_returns_not_found_without_loading_events(self):
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
                return_value=None,
            ),
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_history"
            ) as get_history,
        ):
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/history"
            )

        self.assertEqual(response.status_code, 404)
        get_history.assert_not_called()

    def test_history_endpoint_returns_safe_service_unavailable_error(self):
        with patch(
            "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
            side_effect=RuntimeError("database secret"),
        ):
            response = self.client.get(
                f"/api/payer-preidr/workflows/{self.workflow_id}/history"
            )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("database secret", response.text)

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
                    "failure_category": "TIMEOUT",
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
                        "failure_category": "TIMEOUT",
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
        self.assertEqual(invocation_state["agent_status"]["PY-14"], "PENDING")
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
