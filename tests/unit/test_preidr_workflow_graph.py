import asyncio
import unittest
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow


class PreIDRWorkflowGraphTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "claimId": "CLM-WORKFLOW-1",
            "provider": "Provider",
            "member": "Member",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-10-16",
            "assignedUser": "Owner",
            "deadline": "2026-11-20",
            "amount": "300.00",
        }
        self.dispute = {"id": "PD-WORKFLOW-1", **self.payload}
        self.document = {
            "document_type": "EOB",
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {"claim_id": "CLM-WORKFLOW-1"},
        }
        self.reconciliation = {"status": "MATCHED", "comparisons": {}}
        self.validation = {"status": "VALID", "is_valid": True}
        self.payment_validation = {
            "agent_id": "PY-06",
            "status": "PASSED",
            "review_required": False,
        }

    def invoke(self, persistent=False, state_updates=None):
        state = {
            "workflow_id": str(uuid4()) if persistent else "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "intake_payload": self.payload,
            "filename": "eob.txt",
            "content": b"test document content",
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        if persistent:
            state["lease_token"] = str(uuid4())
            state["trace_id"] = str(uuid4())
        state.update(state_updates or {})
        return asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

    def test_coordinates_agents_in_order_and_consolidates_results(self):
        order = []
        fake_intake = SimpleNamespace(
            register=lambda payload, existing: (
                order.append("PY-01") or SimpleNamespace(
                    validation_errors=(), duplicates=(), dispute=self.dispute
                )
            )
        )
        def analyze(*args):
            order.append("PY-02")
            return self.document
        def reconcile(**kwargs):
            order.append("PY-03")
            self.assertEqual(kwargs["dispute"], self.dispute)
            self.assertEqual(kwargs["document_result"], self.document)
            return self.reconciliation
        def validate(**kwargs):
            order.append("PY-04")
            self.assertEqual(kwargs["reconciliation_result"], self.reconciliation)
            return self.validation
        def payment_validate(state):
            order.append("PY-06")
            self.assertEqual(state["validation_result"], self.validation)
            return {"payment_validation_result": self.payment_validation}

        with (
            patch.object(workflow.dispute_repository, "find_existing_disputes", return_value=[]),
            patch.object(workflow.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
            patch.object(workflow.dispute_repository, "save_dispute"),
            patch.object(workflow, "DisputeIntakeAgent", return_value=fake_intake),
            patch.object(workflow, "_analyze_document_isolated", new=AsyncMock(side_effect=lambda *args: analyze(*args))),
            patch.object(workflow.claim_reconciliation_agent, "run", side_effect=reconcile),
            patch.object(workflow.data_validation_agent, "validate", side_effect=validate),
            patch.object(workflow.payment_validation_graph, "invoke", side_effect=payment_validate),
        ):
            result = self.invoke()

        self.assertEqual(order, ["PY-01", "PY-02", "PY-03", "PY-04", "PY-06"])
        self.assertEqual(result["workflow_status"], "COMPLETED")
        self.assertEqual(set(result["agent_status"].values()), {"COMPLETED"})
        self.assertEqual(result["validation_result"], self.validation)
        self.assertEqual(result["payment_validation_result"], self.payment_validation)

    def test_checkpoints_each_agent_and_terminal_state(self):
        fake_intake = SimpleNamespace(
            register=lambda payload, existing: SimpleNamespace(
                validation_errors=(), duplicates=(), dispute=self.dispute
            )
        )
        with (
            patch.object(workflow.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
            patch.object(workflow.dispute_repository, "find_existing_disputes", return_value=[]),
            patch.object(workflow.dispute_repository, "save_dispute"),
            patch.object(workflow, "DisputeIntakeAgent", return_value=fake_intake),
            patch.object(workflow, "_analyze_document_isolated", new=AsyncMock(return_value=self.document)),
            patch.object(workflow.claim_reconciliation_agent, "run", return_value=self.reconciliation),
            patch.object(workflow.data_validation_agent, "validate", return_value=self.validation),
            patch.object(
                workflow.payment_validation_graph,
                "invoke",
                return_value={"payment_validation_result": self.payment_validation},
            ),
            patch.object(workflow.workflow_repository, "checkpoint") as checkpoint,
        ):
            result = self.invoke(persistent=True)

        self.assertEqual(result["workflow_status"], "COMPLETED")
        self.assertEqual(checkpoint.call_count, 6)
        first_state = checkpoint.call_args_list[0].kwargs["workflow_state"]
        self.assertEqual(first_state["agent_status"]["PY-01"], "COMPLETED")
        self.assertNotIn("content", first_state)
        self.assertEqual(
            checkpoint.call_args_list[-1].kwargs["overall_status"],
            "COMPLETED",
        )
        self.assertIn(
            "payment_validation_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )

    def test_graph_resumes_after_completed_intake(self):
        order = []
        with (
            patch.object(workflow, "run_py01", side_effect=AssertionError("PY-01 must not rerun")),
            patch.object(workflow, "_analyze_document_isolated", new=AsyncMock(side_effect=lambda *args: order.append("PY-02") or self.document)),
            patch.object(workflow.claim_reconciliation_agent, "run", side_effect=lambda **kwargs: order.append("PY-03") or self.reconciliation),
            patch.object(workflow.data_validation_agent, "validate", side_effect=lambda **kwargs: order.append("PY-04") or self.validation),
            patch.object(
                workflow.payment_validation_graph,
                "invoke",
                side_effect=lambda state: order.append("PY-06") or {
                    "payment_validation_result": self.payment_validation
                },
            ),
        ):
            result = self.invoke(
                state_updates={
                    "agent_status": {
                        "PY-01": "COMPLETED",
                        "PY-02": "PENDING",
                        "PY-03": "PENDING",
                        "PY-04": "PENDING",
                        "PY-06": "PENDING",
                    },
                    "dispute": self.dispute,
                }
            )

        self.assertEqual(order, ["PY-02", "PY-03", "PY-04", "PY-06"])
        self.assertEqual(result["workflow_status"], "COMPLETED")

    def test_graph_resumes_from_completed_py04_into_py06(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "agent_status": {
                "PY-01": "COMPLETED",
                "PY-02": "COMPLETED",
                "PY-03": "COMPLETED",
                "PY-04": "COMPLETED",
                "PY-06": "PENDING",
            },
            "errors": [],
        }
        with (
            patch.object(
                workflow,
                "run_py01",
                side_effect=AssertionError("PY-01 must not rerun"),
            ),
            patch.object(
                workflow,
                "run_py02",
                side_effect=AssertionError("PY-02 must not rerun"),
            ),
            patch.object(
                workflow,
                "run_py03",
                side_effect=AssertionError("PY-03 must not rerun"),
            ),
            patch.object(
                workflow,
                "run_py04",
                side_effect=AssertionError("PY-04 must not rerun"),
            ),
            patch.object(
                workflow.payment_validation_graph,
                "invoke",
                return_value={"payment_validation_result": self.payment_validation},
            ) as invoke,
        ):
            result = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

        self.assertEqual(result["agent_status"]["PY-06"], "COMPLETED")
        self.assertEqual(result["workflow_status"], "COMPLETED")
        invoke.assert_called_once()

    def test_document_failure_is_isolated_and_downstream_agents_are_skipped(self):
        fake_intake = SimpleNamespace(
            register=lambda payload, existing: SimpleNamespace(
                validation_errors=(), duplicates=(), dispute=self.dispute
            )
        )
        with (
            patch.object(workflow.dispute_repository, "find_existing_disputes", return_value=[]),
            patch.object(workflow.dispute_repository, "save_dispute"),
            patch.object(workflow, "DisputeIntakeAgent", return_value=fake_intake),
            patch.object(
                workflow,
                "_analyze_document_isolated",
                new=AsyncMock(side_effect=RuntimeError("sensitive document details")),
            ),
            patch.object(workflow.claim_reconciliation_agent, "run") as reconcile,
            patch.object(workflow.data_validation_agent, "validate") as validate,
            patch.object(workflow.payment_validation_graph, "invoke") as payment_validate,
        ):
            with self.assertLogs(workflow.logger, level="WARNING") as captured:
                result = self.invoke()

        self.assertEqual(result["workflow_status"], "PARTIAL")
        self.assertEqual(result["agent_status"]["PY-02"], "FAILED")
        self.assertEqual(result["agent_status"]["PY-03"], "SKIPPED")
        self.assertEqual(result["agent_status"]["PY-04"], "SKIPPED")
        self.assertEqual(result["agent_status"]["PY-06"], "SKIPPED")
        self.assertNotIn("sensitive", str(result["errors"]))
        self.assertNotIn("sensitive", "\n".join(captured.output))
        reconcile.assert_not_called()
        validate.assert_not_called()
        payment_validate.assert_not_called()

    def test_py01_database_failure_is_retryable_and_safe(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "intake_payload": self.payload,
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow.dispute_repository,
            "find_existing_disputes",
            side_effect=RuntimeError("database secret and claim PHI"),
        ):
            result = workflow.run_py01(state)

        self.assertEqual(result["agent_status"]["PY-01"], "FAILED")
        self.assertEqual(result["errors"][0]["code"], "DATABASE_UNAVAILABLE")
        self.assertTrue(result["errors"][0]["retryable"])
        self.assertNotIn("secret", str(result["errors"]))
        self.assertNotIn("PHI", str(result["errors"]))

    def test_py03_and_py04_failures_are_safe_and_preserve_stage(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "agent_status": {agent: "COMPLETED" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow.claim_reconciliation_agent,
            "run",
            side_effect=RuntimeError("sensitive reconciliation"),
        ):
            failed_reconciliation = workflow.run_py03(state)
        self.assertEqual(failed_reconciliation["agent_status"]["PY-03"], "FAILED")
        self.assertNotIn("sensitive", str(failed_reconciliation["errors"]))

        with patch.object(
            workflow.data_validation_agent,
            "validate",
            side_effect=RuntimeError("sensitive validation"),
        ):
            failed_validation = workflow.run_py04(state)
        self.assertEqual(failed_validation["agent_status"]["PY-04"], "FAILED")
        self.assertNotIn("sensitive", str(failed_validation["errors"]))

        with patch.object(
            workflow.payment_validation_graph,
            "invoke",
            side_effect=RuntimeError("sensitive payment details"),
        ):
            failed_payment = workflow.run_py06(state)
        self.assertEqual(failed_payment["agent_status"]["PY-06"], "FAILED")
        self.assertEqual(
            failed_payment["errors"][0]["code"],
            "PAYMENT_VALIDATION_FAILED",
        )
        self.assertNotIn("sensitive", str(failed_payment["errors"]))

    def test_isolated_worker_is_terminated_when_timed_out(self):
        async def run():
            return await workflow._run_isolated_process(time.sleep, (2,), 0.1)

        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
