import asyncio
import base64
import unittest
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from psycopg2 import IntegrityError, OperationalError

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
            "filename": "eob.txt",
            "document_type": "EOB",
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {"claim_id": "CLM-WORKFLOW-1"},
        }
        self.reconciliation = {
            "status": "RECONCILED",
            "review_required": False,
            "comparisons": {},
            "summary": {},
        }
        self.validation = {
            "status": "VALID",
            "is_valid": True,
            "review_required": False,
            "summary": {},
            "issues": [],
        }
        self.qpa_validation = {
            "agent_id": "PY-05",
            "agent_name": "QPA Validation",
            "status": "VALIDATED",
            "review_required": False,
            "validation_checks": [],
            "discrepancies": [],
            "missing_evidence": [],
            "explanation": "Validated QPA.",
        }
        self.payment_validation = {
            "agent_id": "PY-06",
            "status": "PASSED",
            "review_required": False,
            "summary": {},
            "comparisons": {},
            "issues": [],
        }
        self.eligibility_pathway = {
            "agent_id": "PY-07",
            "agent_name": "Eligibility & Pathway",
            "status": "ELIGIBLE",
            "review_required": False,
            "dispute_type": "OUT_OF_NETWORK_PAYMENT",
            "selected_pathway": "FEDERAL_IDR",
            "federal_idr_eligibility": "ELIGIBLE",
            "eligibility_conditions": [],
            "failed_conditions": [],
            "missing_information": [],
            "explanation": "Eligible for Federal IDR.",
        }
        self.deadline_compliance = {
            "agent_id": "PY-08",
            "agent_name": "Deadline & Compliance",
            "status": "COMPLETED",
            "review_required": False,
            "selected_pathway": "FEDERAL_IDR",
            "deadlines": [],
            "upcoming_deadlines": [],
            "overdue_deadlines": [],
            "completed_deadlines": [],
            "compliance_findings": [],
            "missing_information": [],
            "explanation": "All configured deadlines compliant.",
        }
        self.evidence_readiness = {
            "agent_id": "PY-09",
            "readiness_status": "NOT_ASSESSED",
            "review_required": False,
            "findings": [],
            "missing_evidence": [],
        }
        self.communication_quality = {
            "agent_id": "PY-10",
            "communication_status": "NO_DRAFT",
            "human_review_required": False,
            "contradictions": [],
            "unsupported_statements": [],
            "ambiguous_statements": [],
            "missing_information": [],
        }
        self.similar_dispute = {
            "agent_id": "PY-14",
            "status": "INSUFFICIENT_DATA",
            "similar_disputes": [],
            "similarity_scores": [],
            "matching_attributes": [],
            "pattern_categories": [],
            "recurring_issues": [],
            "analysis_context": {},
            "historical_resolution_summary": None,
            "confidence": None,
            "recommended_actions": [],
        }
        self.batching = {"overall_status": "PASS", "human_review_required": False}
        self.financial_exposure = {"status": "PASS", "human_review_required": False}
        self.dispute_triage = {"priority_status": "CONFIGURED", "escalation_required": False, "human_review_required": False}
        self.negotiation_strategy = {"recommendation_status": "RECOMMENDED", "escalation_required": False, "human_review_required": False}
        self.idr_readiness = {"overall_status": "READY_FOR_NEXT_STAGE", "human_review_requirements": []}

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
            register=lambda payload, existing, audit_actor=None: (
                order.append("PY-01") or SimpleNamespace(
                    validation_errors=(),
                    duplicates=(),
                    dispute=self.dispute,
                    duplicate_check_status="COMPLETED",
                    duplicate_check_review_required=False,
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
        def qpa_validate(**kwargs):
            order.append("PY-05")
            self.assertEqual(kwargs["validation_result"], self.validation)
            return self.qpa_validation
        def payment_validate(state):
            order.append("PY-06")
            self.assertEqual(state["validation_result"], self.validation)
            return {"payment_validation_result": self.payment_validation}

        def evaluate_eligibility(**kwargs):
            order.append("PY-07")
            self.assertEqual(
                kwargs["payment_validation_result"],
                self.payment_validation,
            )
            return self.eligibility_pathway

        def evaluate_deadlines(**kwargs):
            order.append("PY-08")
            self.assertEqual(
                kwargs["eligibility_pathway_result"],
                self.eligibility_pathway,
            )
            return self.deadline_compliance

        def assess_evidence(state):
            order.append("PY-09")
            self.assertEqual(
                state["payment_validation_result"],
                self.payment_validation,
            )
            return self.evidence_readiness

        def assess_communication(state):
            order.append("PY-10")
            self.assertEqual(
                state["evidence_readiness_result"],
                self.evidence_readiness,
            )
            return self.communication_quality

        def find_similar(state, organization_id):
            order.append("PY-14")
            self.assertEqual(state["evidence_readiness_result"], self.evidence_readiness)
            self.assertEqual(
                state["communication_quality_result"],
                self.communication_quality,
            )
            self.assertEqual(organization_id, "00000000-0000-0000-0000-000000000001")
            return self.similar_dispute

        with (
            patch.object(workflow.dispute_repository, "find_existing_disputes", return_value=[]),
            patch.object(workflow.dispute_repository, "find_dispute_by_workflow_execution_id", return_value=None),
            patch.object(workflow.dispute_repository, "save_dispute"),
            patch.object(workflow, "DisputeIntakeAgent", return_value=fake_intake),
            patch.object(workflow, "_analyze_document_isolated", new=AsyncMock(side_effect=lambda *args: analyze(*args))),
            patch.object(workflow.claim_reconciliation_agent, "run", side_effect=reconcile),
            patch.object(workflow.data_validation_agent, "validate", side_effect=validate),
            patch.object(workflow.qpa_validation_agent, "validate", side_effect=qpa_validate),
            patch.object(workflow.payment_validation_graph, "invoke", side_effect=payment_validate),
            patch.object(workflow.eligibility_pathway_agent, "evaluate", side_effect=evaluate_eligibility),
            patch.object(workflow.deadline_compliance_agent, "evaluate", side_effect=evaluate_deadlines),
            patch.object(workflow.evidence_readiness_agent, "assess", side_effect=assess_evidence),
            patch.object(workflow.communication_quality_agent, "evaluate", side_effect=assess_communication),
            patch.object(workflow.similar_dispute_agent, "analyze", side_effect=find_similar),
            patch.object(workflow, "run_py11_for_workflow", side_effect=lambda s: order.append("PY-11") or self.batching),
            patch.object(workflow, "run_py12_for_workflow", side_effect=lambda s: order.append("PY-12") or self.financial_exposure),
            patch.object(workflow, "run_py13_for_workflow", side_effect=lambda s: order.append("PY-13") or self.dispute_triage),
            patch.object(workflow, "run_py15_for_workflow", side_effect=lambda s: order.append("PY-15") or self.negotiation_strategy),
            patch.object(workflow, "run_py16_for_workflow", side_effect=lambda s: order.append("PY-16") or self.idr_readiness),
        ):
            result = self.invoke()

        self.assertEqual(
            order,
            [
                "PY-01",
                "PY-02",
                "PY-03",
                "PY-04",
                "PY-05",
                "PY-06",
                "PY-07",
                "PY-08",
                "PY-09",
                "PY-10",
                "PY-11",
                "PY-12",
                "PY-13",
                "PY-14",
                "PY-15",
                "PY-16",
            ],
        )
        self.assertEqual(result["workflow_status"], "COMPLETED")
        self.assertEqual(set(result["agent_status"].values()), {"COMPLETED"})
        self.assertEqual(result["validation_result"], self.validation)
        self.assertEqual(result["payment_validation_result"], self.payment_validation)
        self.assertEqual(result["eligibility_pathway_result"], self.eligibility_pathway)
        self.assertEqual(result["deadline_compliance_result"], self.deadline_compliance)
        self.assertEqual(result["evidence_readiness_result"], self.evidence_readiness)
        self.assertEqual(
            result["communication_quality_result"],
            self.communication_quality,
        )
        self.assertEqual(result["similar_dispute_result"], self.similar_dispute)

    def test_checkpoints_each_agent_and_terminal_state(self):
        fake_intake = SimpleNamespace(
            register=lambda payload, existing, audit_actor=None: SimpleNamespace(
                validation_errors=(),
                duplicates=(),
                dispute=self.dispute,
                duplicate_check_status="COMPLETED",
                duplicate_check_review_required=False,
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
            patch.object(workflow.qpa_validation_agent, "validate", return_value=self.qpa_validation),
            patch.object(
                workflow.payment_validation_graph,
                "invoke",
                return_value={"payment_validation_result": self.payment_validation},
            ),
            patch.object(
                workflow.eligibility_pathway_agent,
                "evaluate",
                return_value=self.eligibility_pathway,
            ),
            patch.object(
                workflow.deadline_compliance_agent,
                "evaluate",
                return_value=self.deadline_compliance,
            ),
            patch.object(
                workflow.evidence_readiness_agent,
                "assess",
                return_value=self.evidence_readiness,
            ),
            patch.object(
                workflow.communication_quality_agent,
                "evaluate",
                return_value=self.communication_quality,
            ),
            patch.object(
                workflow.similar_dispute_agent,
                "analyze",
                return_value=self.similar_dispute,
            ),
            patch.object(workflow, "run_py11_for_workflow", return_value=self.batching),
            patch.object(workflow, "run_py12_for_workflow", return_value=self.financial_exposure),
            patch.object(workflow, "run_py13_for_workflow", return_value=self.dispute_triage),
            patch.object(workflow, "run_py15_for_workflow", return_value=self.negotiation_strategy),
            patch.object(workflow, "run_py16_for_workflow", return_value=self.idr_readiness),
            patch.object(workflow.workflow_repository, "checkpoint") as checkpoint,
        ):
            result = self.invoke(persistent=True)

        self.assertEqual(result["workflow_status"], "COMPLETED")
        self.assertEqual(checkpoint.call_count, 17)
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
        self.assertIn(
            "eligibility_pathway_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )
        self.assertIn(
            "deadline_compliance_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )
        self.assertIn(
            "evidence_readiness_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )
        self.assertIn(
            "communication_quality_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )
        self.assertIn(
            "similar_dispute_result",
            checkpoint.call_args_list[-1].kwargs["workflow_state"],
        )

    def test_persisted_checkpoint_preserves_duplicate_review_status(self):
        state = {
            "agent_status": {agent: "COMPLETED" for agent in workflow._AGENTS},
            "duplicate_check_status": "INDETERMINATE",
            "duplicate_check_review_required": True,
            "dispute": {"id": "PD-SYNTHETIC"},
            "document_result": {
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
            },
            "reconciliation_result": {
                "status": "RECONCILED",
                "review_required": False,
            },
            "validation_result": {"status": "VALID", "review_required": False},
            "qpa_validation_result": {"status": "VALIDATED", "review_required": False},
            "payment_validation_result": {
                "status": "PASSED",
                "review_required": False,
            },
            "eligibility_pathway_result": {
                "status": "ELIGIBLE",
                "review_required": False,
            },
            "deadline_compliance_result": {
                "status": "COMPLETED",
                "review_required": False,
            },
            "evidence_readiness_result": {
                "readiness_status": "READY",
                "review_required": False,
            },
            "communication_quality_result": {
                "communication_status": "NO_DRAFT",
                "human_review_required": False,
            },
            "batching_result": {"overall_status": "PASS", "human_review_required": False},
            "financial_exposure_result": {"status": "PASS", "human_review_required": False},
            "dispute_triage_result": {"priority_status": "CONFIGURED", "escalation_required": False, "human_review_required": False},
            "negotiation_strategy_result": {"recommendation_status": "RECOMMENDED", "escalation_required": False, "human_review_required": False},
            "idr_readiness_result": {"overall_status": "READY_FOR_NEXT_STAGE", "human_review_required": False},
            "similar_dispute_result": {"status": "INSUFFICIENT_DATA"},
        }

        checkpoint = workflow._persistable_state(state, 1)

        self.assertEqual(
            checkpoint["duplicate_check_status"],
            "INDETERMINATE",
        )
        self.assertTrue(checkpoint["duplicate_check_review_required"])
        self.assertEqual(
            workflow.derive_business_status(checkpoint),
            "REVIEW_REQUIRED",
        )

    def test_multi_document_reconciliation_survives_checkpoint_round_trip(self):
        documents = [
            {
                "document_id": "doc-eob",
                "filename": "eob.pdf",
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
                "extracted_fields": {
                    "claim_id": "CLM-1",
                    "billed_amount": "100.00",
                },
                "field_candidates": {
                    "claim_id": [
                        {
                            "raw_value": "CLM-1",
                            "page_number": 1,
                            "source_snippet": "Claim ID CLM-1",
                        }
                    ]
                },
            },
            {
                "document_id": "doc-era",
                "filename": "era.pdf",
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
                "extracted_fields": {
                    "claim_id": "CLM-1",
                    "billed_amount": "100.00",
                },
            },
        ]
        reconciliation = workflow.claim_reconciliation_agent.run(
            {
                "id": "PD-SYNTHETIC",
                "claimId": "CLM-1",
                "billedAmount": "100.00",
            },
            documents[0],
            document_results=documents,
        )
        state = {
            "document_result": documents[0],
            "document_results": documents,
            "reconciliation_result": reconciliation,
            "agent_status": {"PY-03": "COMPLETED"},
        }
        checkpoint = workflow._persistable_state(state, 1)

        with (
            patch.object(
                workflow.workflow_repository,
                "encrypt_workflow_value",
                side_effect=lambda value: value,
            ),
            patch.object(
                workflow.workflow_repository,
                "decrypt_workflow_value",
                side_effect=lambda value: value,
            ),
        ):
            restored = workflow.workflow_repository._open_json(
                workflow.workflow_repository._seal_json(checkpoint)
            )

        self.assertEqual(
            [document["document_id"] for document in restored["document_results"]],
            ["doc-eob", "doc-era"],
        )
        self.assertEqual(
            restored["reconciliation_result"]["comparisons"]["claim_id"][
                "reconciliation_status"
            ],
            "MATCH",
        )
        self.assertEqual(
            restored["reconciliation_result"]["comparisons"]["claim_id"][
                "evidence"
            ][0]["document_id"],
            "doc-eob",
        )

    def test_graph_resumes_after_completed_intake(self):
        order = []
        with (
            patch.object(workflow, "run_py01", side_effect=AssertionError("PY-01 must not rerun")),
            patch.object(workflow, "_analyze_document_isolated", new=AsyncMock(side_effect=lambda *args: order.append("PY-02") or self.document)),
            patch.object(workflow.claim_reconciliation_agent, "run", side_effect=lambda **kwargs: order.append("PY-03") or self.reconciliation),
            patch.object(workflow.data_validation_agent, "validate", side_effect=lambda **kwargs: order.append("PY-04") or self.validation),
            patch.object(workflow.qpa_validation_agent, "validate", side_effect=lambda **kwargs: order.append("PY-05") or self.qpa_validation),
            patch.object(
                workflow.payment_validation_graph,
                "invoke",
                side_effect=lambda state: order.append("PY-06") or {
                    "payment_validation_result": self.payment_validation
                },
            ),
            patch.object(
                workflow.eligibility_pathway_agent,
                "evaluate",
                side_effect=lambda **kwargs: order.append("PY-07") or self.eligibility_pathway,
            ),
            patch.object(
                workflow.deadline_compliance_agent,
                "evaluate",
                side_effect=lambda **kwargs: order.append("PY-08") or self.deadline_compliance,
            ),
            patch.object(
                workflow.evidence_readiness_agent,
                "assess",
                side_effect=lambda state: order.append("PY-09") or self.evidence_readiness,
            ),
            patch.object(
                workflow.communication_quality_agent,
                "evaluate",
                side_effect=lambda state: order.append("PY-10") or self.communication_quality,
            ),
            patch.object(
                workflow.similar_dispute_agent,
                "analyze",
                side_effect=lambda state, organization_id: order.append("PY-14") or self.similar_dispute,
            ),
            patch.object(workflow, "run_py11_for_workflow", side_effect=lambda s: order.append("PY-11") or self.batching),
            patch.object(workflow, "run_py12_for_workflow", side_effect=lambda s: order.append("PY-12") or self.financial_exposure),
            patch.object(workflow, "run_py13_for_workflow", side_effect=lambda s: order.append("PY-13") or self.dispute_triage),
            patch.object(workflow, "run_py15_for_workflow", side_effect=lambda s: order.append("PY-15") or self.negotiation_strategy),
            patch.object(workflow, "run_py16_for_workflow", side_effect=lambda s: order.append("PY-16") or self.idr_readiness),
        ):
            result = self.invoke(
                state_updates={
                    "agent_status": {
                        "PY-01": "COMPLETED",
                        "PY-02": "PENDING",
                        "PY-03": "PENDING",
                        "PY-04": "PENDING",
                        "PY-05": "PENDING",
                        "PY-06": "PENDING",
                        "PY-07": "PENDING",
                        "PY-08": "PENDING",
                        "PY-11": "PENDING",
                        "PY-12": "PENDING",
                        "PY-13": "PENDING",
                        "PY-15": "PENDING",
                        "PY-16": "PENDING",
                    },
                    "dispute": self.dispute,
                }
            )

        self.assertEqual(
            order,
            ["PY-02", "PY-03", "PY-04", "PY-05", "PY-06", "PY-07", "PY-08", "PY-09", "PY-10", "PY-11", "PY-12", "PY-13", "PY-14", "PY-15", "PY-16"],
        )
        self.assertEqual(result["workflow_status"], "COMPLETED")

    def test_graph_resumes_from_completed_py04_into_py06(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "qpa_validation_result": self.qpa_validation,
            "agent_status": {
                "PY-01": "COMPLETED",
                "PY-02": "COMPLETED",
                "PY-03": "COMPLETED",
                "PY-04": "COMPLETED",
                "PY-05": "COMPLETED",
                "PY-06": "PENDING",
                "PY-07": "PENDING",
                "PY-08": "PENDING",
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
            patch.object(
                workflow.eligibility_pathway_agent,
                "evaluate",
                return_value=self.eligibility_pathway,
            ),
            patch.object(
                workflow.deadline_compliance_agent,
                "evaluate",
                return_value=self.deadline_compliance,
            ),
            patch.object(
                workflow.evidence_readiness_agent,
                "assess",
                return_value=self.evidence_readiness,
            ),
            patch.object(
                workflow.communication_quality_agent,
                "evaluate",
                return_value=self.communication_quality,
            ),
            patch.object(
                workflow.similar_dispute_agent,
                "analyze",
                return_value=self.similar_dispute,
            ),
        ):
            result = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

        self.assertEqual(result["agent_status"]["PY-06"], "COMPLETED")
        self.assertEqual(result["agent_status"]["PY-07"], "COMPLETED")
        self.assertEqual(result["agent_status"]["PY-08"], "COMPLETED")
        self.assertEqual(result["workflow_status"], "COMPLETED")
        invoke.assert_called_once()
        self.assertEqual(result["agent_status"]["PY-09"], "COMPLETED")
        self.assertEqual(result["agent_status"]["PY-10"], "COMPLETED")
        self.assertEqual(result["agent_status"]["PY-14"], "COMPLETED")

    def test_graph_resumes_after_py09_py10_and_py14_without_rerunning_completed_agents(self):
        state_fields = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "communication_quality_result": self.communication_quality,
            "similar_dispute_result": self.similar_dispute,
        }
        cases = (
            ("PY-09", ["PY-09", "PY-10", "PY-11", "PY-12", "PY-13", "PY-14", "PY-15", "PY-16"]),
            ("PY-10", ["PY-10", "PY-11", "PY-12", "PY-13", "PY-14", "PY-15", "PY-16"]),
            ("PY-14", ["PY-14", "PY-15", "PY-16"]),
        )

        for start_agent, expected_order in cases:
            with self.subTest(start_agent=start_agent):
                start_index = workflow._AGENTS.index(start_agent)
                order = []
                statuses = {
                    agent: (
                        "COMPLETED"
                        if index < start_index
                        else "PENDING"
                    )
                    for index, agent in enumerate(workflow._AGENTS)
                }

                def assess_evidence(state):
                    self.assertEqual(state["dispute"], self.dispute)
                    order.append("PY-09")
                    return self.evidence_readiness

                def assess_communication(state):
                    self.assertEqual(
                        state["evidence_readiness_result"],
                        self.evidence_readiness,
                    )
                    order.append("PY-10")
                    return self.communication_quality

                def find_similar(state, organization_id):
                    self.assertEqual(
                        state["evidence_readiness_result"],
                        self.evidence_readiness,
                    )
                    self.assertEqual(
                        state["communication_quality_result"],
                        self.communication_quality,
                    )
                    self.assertEqual(
                        organization_id,
                        "00000000-0000-0000-0000-000000000001",
                    )
                    order.append("PY-14")
                    return self.similar_dispute

                with (
                    patch.object(
                        workflow,
                        "run_py01",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py02",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py03",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py04",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py06",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py07",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow,
                        "run_py08",
                        side_effect=AssertionError("completed agents must not rerun"),
                    ),
                    patch.object(
                        workflow.evidence_readiness_agent,
                        "assess",
                        side_effect=assess_evidence,
                    ),
                    patch.object(
                        workflow.communication_quality_agent,
                        "evaluate",
                        side_effect=assess_communication,
                    ),
                    patch.object(
                        workflow.similar_dispute_agent,
                        "analyze",
                        side_effect=find_similar,
                    ),
                    patch.object(workflow, "run_py11_for_workflow", side_effect=lambda s: order.append("PY-11") or self.batching),
                    patch.object(workflow, "run_py12_for_workflow", side_effect=lambda s: order.append("PY-12") or self.financial_exposure),
                    patch.object(workflow, "run_py13_for_workflow", side_effect=lambda s: order.append("PY-13") or self.dispute_triage),
                    patch.object(workflow, "run_py15_for_workflow", side_effect=lambda s: order.append("PY-15") or self.negotiation_strategy),
                    patch.object(workflow, "run_py16_for_workflow", side_effect=lambda s: order.append("PY-16") or self.idr_readiness),
                ):
                    result = self.invoke(
                        state_updates={
                            **state_fields,
                            "agent_status": statuses,
                        }
                    )

                self.assertEqual(
                    order,
                    expected_order,
                    f"agent_status={result['agent_status']!r}; errors={result['errors']!r}",
                )
                self.assertEqual(result["workflow_status"], "COMPLETED")
                self.assertEqual(
                    set(result["agent_status"].values()),
                    {"COMPLETED"},
                )

    def test_py10_failure_does_not_block_optional_py14(self):
        state_updates = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "agent_status": {
                **{agent: "COMPLETED" for agent in workflow._AGENTS},
                "PY-10": "PENDING",
                "PY-14": "PENDING",
            },
        }
        with (
            patch.object(
                workflow.communication_quality_agent,
                "evaluate",
                side_effect=RuntimeError("optional communication failure"),
            ),
            patch.object(
                workflow.similar_dispute_agent,
                "analyze",
                return_value=self.similar_dispute,
            ) as find_similar,
        ):
            result = self.invoke(state_updates=state_updates)

        self.assertEqual(result["agent_status"]["PY-10"], "FAILED")
        self.assertEqual(result["agent_status"]["PY-14"], "COMPLETED")
        self.assertEqual(result["workflow_status"], "PARTIAL")
        find_similar.assert_called_once()

    def test_recovery_does_not_rerun_completed_py14_after_py10(self):
        state_updates = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "similar_dispute_result": self.similar_dispute,
            "agent_status": {
                **{agent: "COMPLETED" for agent in workflow._AGENTS},
                "PY-10": "PENDING",
            },
        }
        with (
            patch.object(
                workflow.communication_quality_agent,
                "evaluate",
                return_value=self.communication_quality,
            ),
            patch.object(
                workflow.similar_dispute_agent,
                "analyze",
                side_effect=AssertionError("completed PY-14 must not rerun"),
            ),
        ):
            result = self.invoke(state_updates=state_updates)

        self.assertEqual(result["workflow_status"], "COMPLETED")
        self.assertEqual(result["agent_status"]["PY-14"], "COMPLETED")

    def test_document_failure_is_isolated_and_downstream_agents_are_skipped(self):
        fake_intake = SimpleNamespace(
            register=lambda payload, existing, audit_actor=None: SimpleNamespace(
                validation_errors=(),
                duplicates=(),
                dispute=self.dispute,
                duplicate_check_status="COMPLETED",
                duplicate_check_review_required=False,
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
        self.assertEqual(result["agent_status"]["PY-09"], "SKIPPED")
        self.assertEqual(result["agent_status"]["PY-10"], "SKIPPED")
        self.assertEqual(result["agent_status"]["PY-14"], "SKIPPED")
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
        def wrapped_database_error(*args, **kwargs):
            try:
                raise OperationalError("connection unavailable")
            except OperationalError as error:
                raise RuntimeError("database secret and claim PHI") from error

        with patch.object(
            workflow.dispute_repository,
            "find_existing_disputes",
            side_effect=wrapped_database_error,
        ) as find_existing:
            result = workflow.run_py01(state)

        self.assertEqual(result["agent_status"]["PY-01"], "FAILED")
        self.assertEqual(result["errors"][0]["code"], "DATABASE_UNAVAILABLE")
        self.assertTrue(result["errors"][0]["retryable"])
        self.assertEqual(find_existing.call_count, 2)
        self.assertEqual(
            result["errors"][0]["failure_category"],
            "DATABASE_CONNECTION",
        )
        self.assertNotIn("secret", str(result["errors"]))
        self.assertNotIn("PHI", str(result["errors"]))

    def test_py01_non_database_runtime_error_is_not_retryable(self):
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
            side_effect=RuntimeError("unexpected processing failure"),
        ) as find_existing:
            result = workflow.run_py01(state)

        self.assertEqual(result["agent_status"]["PY-01"], "FAILED")
        self.assertEqual(result["errors"][0]["failure_category"], "PERMANENT_PROCESSING")
        self.assertFalse(result["errors"][0]["retryable"])
        find_existing.assert_called_once()

    def test_py03_and_py04_failures_are_safe_and_preserve_stage(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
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

        with patch.object(
            workflow.evidence_readiness_agent,
            "assess",
            side_effect=RuntimeError("sensitive evidence details"),
        ):
            failed_evidence = workflow.run_py09(state)
        self.assertEqual(failed_evidence["agent_status"]["PY-09"], "FAILED")
        self.assertEqual(
            failed_evidence["errors"][0]["code"],
            "EVIDENCE_READINESS_FAILED",
        )
        self.assertNotIn("sensitive", str(failed_evidence["errors"]))

        with patch.object(
            workflow.communication_quality_agent,
            "evaluate",
            side_effect=RuntimeError("sensitive communication text"),
        ):
            failed_communication = workflow.run_py10(state)
        self.assertEqual(failed_communication["agent_status"]["PY-10"], "FAILED")
        self.assertEqual(
            failed_communication["errors"][0]["code"],
            "COMMUNICATION_QUALITY_FAILED",
        )
        self.assertNotIn("sensitive", str(failed_communication["errors"]))

        with patch.object(
            workflow.similar_dispute_agent,
            "analyze",
            side_effect=RuntimeError("sensitive historical data"),
        ):
            failed_similarity = workflow.run_py14(state)
        self.assertEqual(failed_similarity["agent_status"]["PY-14"], "FAILED")
        self.assertEqual(
            failed_similarity["errors"][0]["code"],
            "SIMILAR_DISPUTE_FAILED",
        )
        self.assertNotIn("sensitive", str(failed_similarity["errors"]))

    def test_py03_through_py14_retry_only_transient_failure_categories(self):
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "agent_status": {agent: "COMPLETED" for agent in workflow._AGENTS},
            "errors": [],
        }
        cases = (
            (OSError("network unavailable"), "TRANSIENT_INFRASTRUCTURE", True),
            (TimeoutError("processing timed out"), "TIMEOUT", True),
            (ValueError("invalid input"), "INVALID_INPUT", False),
            (
                workflow.BusinessRuleFailure("business rejection"),
                "BUSINESS_RULE",
                False,
            ),
            (RuntimeError("unexpected processing error"), "PERMANENT_PROCESSING", False),
        )
        runners = (
            (
                workflow.run_py03,
                workflow.claim_reconciliation_agent,
                "run",
            ),
            (
                workflow.run_py04,
                workflow.data_validation_agent,
                "validate",
            ),
            (
                workflow.run_py06,
                workflow.payment_validation_graph,
                "invoke",
            ),
            (
                workflow.run_py09,
                workflow.evidence_readiness_agent,
                "assess",
            ),
            (
                workflow.run_py10,
                workflow.communication_quality_agent,
                "evaluate",
            ),
            (
                workflow.run_py14,
                workflow.similar_dispute_agent,
                "analyze",
            ),
        )

        for runner, owner, method in runners:
            for error, category, retryable in cases:
                with self.subTest(agent=runner.__name__, category=category):
                    with patch.object(owner, method, side_effect=error):
                        result = runner(state)
                    failure = result["errors"][-1]
                    self.assertEqual(failure["failure_category"], category)
                    self.assertEqual(failure["retryable"], retryable)

    def test_py03_collection_is_passed_to_py04_and_py06_as_aggregated_evidence(self):
        second_document = {
            **self.document,
            "document_id": "doc-second",
            "filename": "era.txt",
        }
        documents = [
            {**self.document, "document_id": "doc-first"},
            second_document,
        ]
        aggregated_document = {
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {
                "claim_id": "CLM-WORKFLOW-1",
                "paid_amount": "100.00",
            },
            "source_references": [
                {"document_id": "doc-first", "page_number": 1},
                {"document_id": "doc-second", "page_number": 2},
            ],
        }
        reconciliation = {
            **self.reconciliation,
            "aggregated_document_result": aggregated_document,
        }
        state = {
            "workflow_id": "workflow-test-id",
            "organization_id": "00000000-0000-0000-0000-000000000001",
            "dispute": self.dispute,
            "document_result": documents[0],
            "document_results": documents,
            "reconciliation_result": reconciliation,
            "validation_result": self.validation,
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow.claim_reconciliation_agent,
            "run",
            return_value=reconciliation,
        ) as reconcile:
            py03_result = workflow.run_py03(state)

        self.assertEqual(py03_result["agent_status"]["PY-03"], "COMPLETED")
        self.assertEqual(
            reconcile.call_args.kwargs["document_results"],
            documents,
        )

        with patch.object(
            workflow.data_validation_agent,
            "validate",
            return_value=self.validation,
        ) as validate:
            py04_result = workflow.run_py04(
                {**state, **py03_result}
            )
        self.assertEqual(py04_result["agent_status"]["PY-04"], "COMPLETED")
        self.assertEqual(
            validate.call_args.kwargs["document_result"],
            aggregated_document,
        )

        with patch.object(
            workflow.payment_validation_graph,
            "invoke",
            return_value={"payment_validation_result": self.payment_validation},
        ) as validate_payment:
            py06_result = workflow.run_py06(
                {
                    **state,
                    **py03_result,
                    "validation_result": self.validation,
                }
            )
        self.assertEqual(py06_result["agent_status"]["PY-06"], "COMPLETED")
        self.assertEqual(
            validate_payment.call_args.args[0]["document_result"],
            aggregated_document,
        )

    def test_py10_receives_template_and_py09_collection_findings(self):
        state = {
            "dispute": self.dispute,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "evidence_readiness_result": {
                **self.evidence_readiness,
                "readiness_status": "INCOMPLETE",
                "missing_evidence": ["EOB"],
                "source_references": [
                    {"source_agent": "PY-02", "document_id": "doc-eob"}
                ],
            },
            "communication_template": "EVIDENCE_CLARIFICATION",
            "generate_communication_draft": True,
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow.communication_quality_agent,
            "evaluate",
            return_value={
                **self.communication_quality,
                "communication_status": "REVIEW_REQUIRED",
                "human_review_required": True,
            },
        ) as evaluate:
            result = workflow.run_py10(state)

        payload = evaluate.call_args.args[0]
        self.assertEqual(payload["communication_template"], "EVIDENCE_CLARIFICATION")
        self.assertEqual(
            payload["evidence_readiness_result"]["missing_evidence"],
            ["EOB"],
        )
        self.assertEqual(result["agent_status"]["PY-10"], "COMPLETED")

    def test_wrapped_timeout_is_classified_as_retryable(self):
        try:
            raise TimeoutError("timed out")
        except TimeoutError as timeout:
            wrapped = RuntimeError("worker failed")
            wrapped.__cause__ = timeout

        self.assertEqual(
            workflow._failure_category(wrapped),
            ("TIMEOUT", True),
        )

    def test_wrapped_database_connection_retries_but_integrity_error_does_not(self):
        try:
            raise OperationalError("connection unavailable")
        except OperationalError as database_error:
            wrapped = RuntimeError("database request failed")
            wrapped.__cause__ = database_error

        self.assertEqual(
            workflow._failure_category(wrapped),
            ("DATABASE_CONNECTION", True),
        )
        self.assertEqual(
            workflow._failure_category(IntegrityError("constraint violation")),
            ("INTEGRITY_ERROR", False),
        )

    def test_wrapped_nontransient_errors_are_never_retried(self):
        for error, category in (
            (PermissionError("permission denied"), "PERMISSION_DENIED"),
            (FileNotFoundError("missing document"), "MISSING_FILE"),
            (IntegrityError("constraint violation"), "INTEGRITY_ERROR"),
        ):
            with self.subTest(category=category):
                wrapped = RuntimeError("worker failed")
                wrapped.__cause__ = error
                self.assertEqual(
                    workflow._failure_category(wrapped),
                    (category, False),
                )

    def test_unknown_document_worker_failure_is_not_retryable(self):
        state = {
            "filename": "eob.txt",
            "content": b"document",
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow,
            "_analyze_document_isolated",
            new=AsyncMock(
                side_effect=workflow.DocumentWorkerError(
                    "worker failed",
                    "PERMANENT_PROCESSING",
                )
            ),
        ):
            result = asyncio.run(workflow.run_py02(state))

        self.assertEqual(result["errors"][0]["failure_category"], "PERMANENT_PROCESSING")
        self.assertFalse(result["errors"][0]["retryable"])

    def test_py02_analyzes_each_upload_and_isolates_a_bad_document(self):
        state = {
            "filename": "eob.txt",
            "content": b"first document",
            "document_id": "doc-1",
            "uploaded_documents": [
                {
                    "filename": "claim.txt",
                    "content_base64": base64.b64encode(b"second document").decode("ascii"),
                    "document_id": "doc-2",
                }
            ],
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }

        async def analyze(filename, content):
            if filename == "claim.txt":
                raise ValueError("unreadable document")
            return {**self.document, "filename": filename}

        with patch.object(
            workflow,
            "_analyze_document_isolated",
            new=AsyncMock(side_effect=analyze),
        ) as analyze_document:
            result = asyncio.run(workflow.run_py02(state))

        self.assertEqual(result["agent_status"]["PY-02"], "COMPLETED")
        self.assertEqual(
            [document["document_id"] for document in result["document_results"]],
            ["doc-1", "doc-2"],
        )
        self.assertEqual(result["document_result"], result["document_results"][0])
        self.assertEqual(result["document_results"][1]["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual(result["uploaded_documents"], [])
        self.assertEqual(analyze_document.await_count, 2)

    def test_transient_document_worker_failure_remains_retryable(self):
        state = {
            "filename": "eob.txt",
            "content": b"document",
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        with patch.object(
            workflow,
            "_analyze_document_isolated",
            new=AsyncMock(
                side_effect=workflow.DocumentWorkerError(
                    "worker unavailable",
                    "TRANSIENT_INFRASTRUCTURE",
                )
            ),
        ):
            result = asyncio.run(workflow.run_py02(state))

        self.assertEqual(
            result["errors"][0]["failure_category"],
            "TRANSIENT_INFRASTRUCTURE",
        )
        self.assertTrue(result["errors"][0]["retryable"])

    def test_py06_business_validation_failure_does_not_fail_workflow_execution(self):
        state = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "agent_status": {agent: "PENDING" for agent in workflow._AGENTS},
            "errors": [],
        }
        financial_failure = {
            "payment_validation_result": {
                "agent_id": "PY-06",
                "status": "FAILED",
                "review_required": True,
                "summary": {},
                "comparisons": {},
                "issues": [],
            }
        }
        with patch.object(
            workflow.payment_validation_graph,
            "invoke",
            return_value=financial_failure,
        ):
            result = workflow.run_py06(state)

        self.assertEqual(result["agent_status"]["PY-06"], "COMPLETED")
        self.assertEqual(
            result["payment_validation_result"]["status"],
            "FAILED",
        )
        self.assertEqual(result.get("errors", []), [])

    def test_isolated_worker_is_terminated_when_timed_out(self):
        async def run():
            return await workflow._run_isolated_process(time.sleep, (2,), 0.1)

        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(run())

    def test_langgraph_passes_py14_similar_disputes_to_py15_negotiation_strategy(self):
        py14_output = {
            "status": "MATCHES_FOUND",
            "similar_disputes": [
                {"id": "HIST-LG-1", "resolution_outcome": "SETTLED", "settlement_amount": "180.00", "similarity_score": 0.92}
            ],
            "similarity_scores": [0.92],
            "matching_attributes": ["procedure_code"],
            "pattern_categories": ["QPA_UNDERPAYMENT"],
            "historical_resolution_summary": "LangGraph historical match settled at 180.00 USD.",
            "similarity_explanation": {"similarity_rationale": "Matching QPA dispute settled at 180.00 USD."},
            "review_required": False,
        }
        state_updates = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "communication_quality_result": self.communication_quality,
            "agent_status": {
                **{agent: "COMPLETED" for agent in workflow._AGENTS},
                "PY-14": "PENDING",
                "PY-15": "PENDING",
                "PY-16": "PENDING",
            },
        }
        with (
            patch.object(workflow.similar_dispute_agent, "analyze", return_value=py14_output),
            patch.object(workflow, "run_py16_for_workflow", return_value=self.idr_readiness),
        ):
            result = self.invoke(state_updates=state_updates)

        self.assertEqual(result["workflow_status"], "COMPLETED")
        py15_res = result["negotiation_strategy_result"]
        self.assertIsNotNone(py15_res["py14_similar_dispute_context"])
        self.assertEqual(py15_res["py14_similar_dispute_context"]["match_count"], 1)
        self.assertEqual(py15_res["py14_similar_dispute_context"]["historical_outcomes"], ["SETTLED"])
        self.assertTrue(any(f["source_agent"] == "PY-14" for f in py15_res["factors"]))
        self.assertFalse(py15_res["execution_authorized"])
        self.assertEqual(py15_res["approval_status"], "NOT_APPROVED")

    def test_py16_initial_execution_and_resume_approval_states(self):
        from uuid import UUID
        from backend.app.core.authorization import AuthenticatedActor, Role
        from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import (
            UnauthorizedReviewActionError,
            apply_review_action,
        )

        base_state = {
            "dispute": self.dispute,
            "document_result": self.document,
            "reconciliation_result": self.reconciliation,
            "validation_result": self.validation,
            "payment_validation_result": self.payment_validation,
            "eligibility_pathway_result": self.eligibility_pathway,
            "deadline_compliance_result": self.deadline_compliance,
            "evidence_readiness_result": self.evidence_readiness,
            "communication_quality_result": self.communication_quality,
            "similar_dispute_result": self.similar_dispute,
            "agent_status": {
                **{agent: "COMPLETED" for agent in workflow._AGENTS},
                "PY-16": "PENDING",
            },
        }

        # 1. Initial workflow execution: review_lifecycle absent -> PY-16 receives explicit PENDING
        initial_res = self.invoke(state_updates=base_state)
        self.assertEqual(initial_res["workflow_status"], "COMPLETED")
        self.assertEqual(initial_res["review_lifecycle"]["status"], "PENDING_REVIEW")
        self.assertFalse(initial_res["review_lifecycle"]["human_approved"])
        py16_init = initial_res["idr_readiness_result"]
        self.assertFalse(py16_init["is_submission_authorization"])
        approvals_init = py16_init["audit_inputs"]["approvals"]
        self.assertEqual(len(approvals_init), 1)
        self.assertEqual(approvals_init[0]["approval_id"], "human-review-lifecycle")
        self.assertEqual(approvals_init[0]["status"], "PENDING")

        # 2. Resume with existing PENDING_REVIEW -> preserved
        pending_lifecycle = dict(initial_res["review_lifecycle"])
        pending_res = self.invoke(state_updates={**base_state, "review_lifecycle": pending_lifecycle})
        self.assertEqual(pending_res["review_lifecycle"]["status"], "PENDING_REVIEW")
        self.assertFalse(pending_res["review_lifecycle"]["human_approved"])
        self.assertEqual(pending_res["idr_readiness_result"]["audit_inputs"]["approvals"][0]["status"], "PENDING")

        # 3. Resume with APPROVED -> preserved, PY-16 sees APPROVED, still no auto IDR authorization
        approved_lifecycle = {
            "status": "APPROVED",
            "current_reviewer": "senior-reviewer-1",
            "last_action": "APPROVE",
            "last_action_timestamp": "2026-11-10T10:00:00+00:00",
            "last_decision_reason": "Approved by human reviewer.",
            "human_approved": True,
            "approval_timestamp": "2026-11-10T10:00:00+00:00",
            "history": [],
        }
        approved_res = self.invoke(state_updates={**base_state, "review_lifecycle": approved_lifecycle})
        self.assertEqual(approved_res["review_lifecycle"]["status"], "APPROVED")
        self.assertTrue(approved_res["review_lifecycle"]["human_approved"])
        self.assertEqual(approved_res["idr_readiness_result"]["audit_inputs"]["approvals"][0]["status"], "APPROVED")
        self.assertEqual(approved_res["idr_readiness_result"]["audit_inputs"]["approvals"][0]["approved_by"], "senior-reviewer-1")
        self.assertFalse(approved_res["idr_readiness_result"]["is_submission_authorization"])

        # 4. Resume with REJECTED -> remains REJECTED, PY-16 sees REJECTED
        rejected_lifecycle = {
            "status": "REJECTED",
            "current_reviewer": "senior-reviewer-1",
            "last_action": "REJECT",
            "last_action_timestamp": "2026-11-10T11:00:00+00:00",
            "last_decision_reason": "Rejected by human reviewer.",
            "human_approved": False,
            "approval_timestamp": None,
            "history": [],
        }
        rejected_res = self.invoke(state_updates={**base_state, "review_lifecycle": rejected_lifecycle})
        self.assertEqual(rejected_res["review_lifecycle"]["status"], "REJECTED")
        self.assertFalse(rejected_res["review_lifecycle"]["human_approved"])
        self.assertEqual(rejected_res["idr_readiness_result"]["audit_inputs"]["approvals"][0]["status"], "REJECTED")
        self.assertFalse(rejected_res["idr_readiness_result"]["is_submission_authorization"])

        # 5. Unauthorized user cannot approve
        analyst = AuthenticatedActor("https://idp.test", "analyst-1", UUID("00000000-0000-0000-0000-000000000001"), Role.DISPUTE_ANALYST)
        with self.assertRaises(UnauthorizedReviewActionError):
            apply_review_action("wf-1", "00000000-0000-0000-0000-000000000001", analyst, "APPROVE", "Unauthorized attempt")


if __name__ == "__main__":
    unittest.main()
