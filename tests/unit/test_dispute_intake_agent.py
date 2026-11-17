import unittest
from datetime import datetime, timezone

from backend.app.modules.payer_preidr.agents.dispute_intake_agent import (
    DisputeIntakeAgent,
)


class DisputeIntakeAgentTests(unittest.TestCase):
    def setUp(self):
        self.agent = DisputeIntakeAgent(
            id_generator=lambda: "A1B2C3D4",
            clock=lambda: datetime(2026, 11, 5, tzinfo=timezone.utc),
        )
        self.payload = {
            "claimId": " CLM-123 ",
            "provider": "Provider One",
            "member": "Member One",
            "serviceDate": "2026-10-01",
            "receivedDate": "2026-11-01",
            "assignedUser": "Case Owner",
            "deadline": "2027-01-01",
            "amount": "125.50",
            "billedAmount": "500",
        }

    def test_registers_complete_intake_for_pre_idr_review(self):
        result = self.agent.register(self.payload, [])

        self.assertEqual(result.validation_errors, ())
        self.assertEqual(result.missing_fields, ())
        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.dispute["id"], "PD-A1B2C3D4")
        self.assertEqual(result.dispute["claimId"], "CLM-123")
        self.assertEqual(result.dispute["amount"], 125.5)
        self.assertEqual(result.dispute["currentStage"], "Pre-IDR Review")
        self.assertEqual(result.dispute["status"], "Pending")
        self.assertEqual(result.dispute["reason"], "New dispute intake")
        self.assertEqual(result.dispute["priority"], "Medium")
        self.assertEqual(result.dispute["claimType"], "")
        self.assertEqual(result.dispute["pos"], "")
        self.assertEqual(result.duplicate_check_status, "COMPLETED")
        self.assertFalse(result.duplicate_check_review_required)

    def test_blocks_duplicate_claim_provider_member_and_service_date(self):
        existing = {
            "id": "PD-EXISTING",
            "claimId": "clm-123",
            "provider": " provider one ",
            "member": "MEMBER ONE",
            "serviceDate": "2026-10-01",
        }

        result = self.agent.register(self.payload, [existing])

        self.assertIsNone(result.dispute)
        self.assertEqual(result.duplicates, (existing,))

    def test_creates_incomplete_intake_for_missing_required_fields(self):
        payload = {**self.payload, "assignedUser": "", "amount": ""}

        result = self.agent.register(payload, [])

        self.assertIsNotNone(result.dispute)
        self.assertEqual(
            result.missing_fields,
            ("Assigned owner", "Amount in dispute"),
        )
        self.assertEqual(result.dispute["currentStage"], "Dispute Intake")
        self.assertEqual(result.dispute["status"], "Needs information")

    def test_rejects_invalid_or_negative_amounts(self):
        payload = {**self.payload, "billedAmount": "-1"}

        result = self.agent.register(payload, [])

        self.assertIsNone(result.dispute)
        self.assertEqual(
            result.validation_errors,
            ("Billed amount must be a finite, non-negative number.",),
        )

    def test_rejects_nested_values_for_text_fields(self):
        result = self.agent.register(
            {**self.payload, "provider": {"name": "Unexpected object"}},
            [],
        )

        self.assertIsNone(result.dispute)
        self.assertEqual(result.validation_errors, ("Provider must be text.",))

    def test_rejects_non_finite_amounts(self):
        for amount in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(amount=amount):
                result = self.agent.register(
                    {**self.payload, "amount": amount}, []
                )
                self.assertIsNone(result.dispute)
                self.assertIn(
                    "Amount in dispute must be a finite, non-negative number.",
                    result.validation_errors,
                )

    def test_rejects_unsupported_notation_precision_and_grouping(self):
        for amount in ("1e10000", "1.001", "1,2.00"):
            with self.subTest(amount=amount):
                result = self.agent.register(
                    {**self.payload, "amount": amount}, []
                )
                self.assertIsNone(result.dispute)
                self.assertIn(
                    "Amount in dispute must be a valid amount with at most two decimal places and correctly grouped commas.",
                    result.validation_errors,
                )

    def test_accepts_usd_amount_and_preserves_cents(self):
        result = self.agent.register(
            {**self.payload, "amount": "$1,234.50"}, []
        )

        self.assertEqual(result.validation_errors, ())
        self.assertEqual(result.dispute["amount"], 1234.5)

    def test_rejects_invalid_iso_dates_before_duplicate_check(self):
        existing = {
            "id": "PD-EXISTING",
            "claimId": "CLM-123",
            "provider": "Provider One",
            "member": "Member One",
            "serviceDate": "2026-10-01",
        }
        result = self.agent.register(
            {**self.payload, "receivedDate": "11/01/2026"}, [existing]
        )

        self.assertIsNone(result.dispute)
        self.assertEqual(result.duplicates, ())
        self.assertIn(
            "Received date must use YYYY-MM-DD format.",
            result.validation_errors,
        )

    def test_rejects_received_date_before_service_date(self):
        result = self.agent.register(
            {**self.payload, "receivedDate": "2026-09-30"}, []
        )

        self.assertIsNone(result.dispute)
        self.assertIn(
            "Received date cannot be before the service date.",
            result.validation_errors,
        )

    def test_accepts_overdue_deadline_for_downstream_review(self):
        result = self.agent.register(
            {**self.payload, "deadline": "2026-10-15"}, []
        )

        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.dispute["deadline"], "2026-10-15")

    def test_does_not_block_partial_intake_as_duplicate(self):
        existing = {
            "id": "PD-EXISTING",
            "claimId": "CLM-123",
            "provider": "Provider One",
            "member": "Member One",
            "serviceDate": "2026-10-01",
        }
        result = self.agent.register(
            {**self.payload, "provider": ""}, [existing]
        )

        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.duplicates, ())
        self.assertEqual(result.dispute["currentStage"], "Dispute Intake")
        self.assertEqual(result.duplicate_check_status, "INDETERMINATE")
        self.assertTrue(result.duplicate_check_review_required)

    def test_incomplete_existing_identity_keeps_valid_intake_for_manual_review(self):
        existing = {
            "id": "PD-PARTIAL",
            "claimId": "CLM-123",
            "provider": "Provider One",
            "member": "Member One",
            "serviceDate": "",
        }

        result = self.agent.register(self.payload, [existing])

        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.duplicates, ())
        self.assertEqual(result.duplicate_check_status, "INDETERMINATE")
        self.assertTrue(result.duplicate_check_review_required)

    def test_rejects_generated_identifier_collision(self):
        existing = {"id": "pd-a1b2c3d4"}

        result = self.agent.register(self.payload, [existing])

        self.assertIsNone(result.dispute)
        self.assertIn(
            "Generated dispute ID PD-A1B2C3D4 already exists.",
            result.validation_errors,
        )

    def test_rejects_blank_or_non_string_generated_identifier(self):
        for generated_id in ("", "  ", None):
            with self.subTest(generated_id=generated_id):
                agent = DisputeIntakeAgent(
                    id_generator=lambda: generated_id,
                    clock=lambda: datetime(2026, 11, 5, tzinfo=timezone.utc),
                )
                result = agent.register(self.payload, [])

                self.assertIsNone(result.dispute)
                self.assertEqual(
                    result.validation_errors,
                    ("Generated dispute ID must be a non-empty string.",),
                )

    def test_normalizes_naive_clock_to_utc_for_audit(self):
        agent = DisputeIntakeAgent(
            id_generator=lambda: "UTC00001",
            clock=lambda: datetime(2026, 11, 5, 8, 30),
        )

        result = agent.register(self.payload, [])

        self.assertEqual(
            result.dispute["auditHistory"][0]["timestamp"],
            "2026-11-05T08:30:00+00:00",
        )

    def test_rejects_invalid_call_shapes(self):
        with self.assertRaisesRegex(TypeError, "payload must be a mapping"):
            self.agent.register(None, [])
        with self.assertRaisesRegex(TypeError, "sequence of mappings"):
            self.agent.register(self.payload, "not-a-list")
        with self.assertRaisesRegex(TypeError, "each existing dispute"):
            self.agent.register(self.payload, [None])

    def test_preserves_diagnosis_codes_from_payload(self):
        payload = {
            **self.payload,
            "diagnosisCodes": ["J06.9", "U07.1", "  E11.9  ", "J06.9"],
        }
        result = self.agent.register(payload, [])

        self.assertIsNotNone(result.dispute)
        self.assertEqual(
            result.dispute["claim"]["diagnosisCodes"],
            ["J06.9", "U07.1", "E11.9"],
        )

    def test_preserves_diagnosis_codes_from_nested_claim(self):
        payload = {
            **self.payload,
            "claim": {"diagnosisCodes": ["U09.9", "I10"]},
        }
        result = self.agent.register(payload, [])

        self.assertIsNotNone(result.dispute)
        self.assertEqual(
            result.dispute["claim"]["diagnosisCodes"],
            ["U09.9", "I10"],
        )

    def test_handles_empty_or_missing_diagnosis_codes(self):
        result = self.agent.register(self.payload, [])

        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.dispute["claim"]["diagnosisCodes"], [])


if __name__ == "__main__":
    unittest.main()
