import unittest
import json
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app


class DisputeIntakeAPITests(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)

        self.valid_payload = {
            "claimId": "CLM-API-1001",
            "provider": "Apex Health Systems",
            "member": "Jane Doe",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-10-20",
            "assignedUser": "Case Owner",
            "deadline": "2026-11-20",
            "amount": "300.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "900.00",
        }

        self.lookup_patch = patch(
            "backend.app.api.dispute_intake.dispute_repository.find_existing_disputes",
            return_value=[],
        )
        self.save_patch = patch(
            "backend.app.api.dispute_intake.dispute_repository.save_dispute",
        )

        self.mock_lookup = self.lookup_patch.start()
        self.mock_save = self.save_patch.start()

        self.addCleanup(self.lookup_patch.stop)
        self.addCleanup(self.save_patch.stop)

    def test_api_processes_complete_dispute_intake(self):
        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=self.valid_payload,
        )

        self.assertEqual(response.status_code, 201)

        data = response.json()
        self.assertTrue(data["success"])
        self.assertIsNotNone(data["data"]["dispute"])
        self.assertEqual(
            data["data"]["dispute"]["currentStage"],
            "Pre-IDR Review",
        )
        self.assertEqual(
            data["data"]["dispute"]["status"],
            "Pending",
        )
        self.assertEqual(
            data["data"]["duplicate_check"]["status"],
            "COMPLETED",
        )
        self.mock_lookup.assert_called_once()
        self.mock_save.assert_called_once()

    def test_api_rejects_empty_and_malformed_json_without_registration(self):
        for body in (b"", b'{"claimId":'):
            with self.subTest(body=body):
                response = self.client.post(
                    "/api/payer-preidr/disputes/intake",
                    content=body,
                    headers={"content-type": "application/json"},
                )

                self.assertEqual(response.status_code, 422)

        self.mock_lookup.assert_not_called()
        self.mock_save.assert_not_called()

    def test_repeated_submission_is_rejected_before_a_second_registration(self):
        existing_dispute = {
            "id": "PD-FIRST-SUBMISSION",
            "claimId": self.valid_payload["claimId"],
            "provider": self.valid_payload["provider"],
            "member": self.valid_payload["member"],
            "serviceDate": self.valid_payload["serviceDate"],
        }
        self.mock_lookup.side_effect = [[], [existing_dispute]]

        first_response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=self.valid_payload,
        )
        second_response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=self.valid_payload,
        )

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 409)
        self.assertEqual(self.mock_save.call_count, 1)
        self.assertEqual(
            [call.args[1] for call in self.mock_lookup.call_args_list],
            [
                "00000000-0000-0000-0000-000000000001",
                "00000000-0000-0000-0000-000000000001",
            ],
        )

    def test_audit_creator_comes_from_authenticated_actor_not_assignment(self):
        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json={**self.valid_payload, "assignedUser": "Another Person"},
        )

        self.assertEqual(response.status_code, 201)
        dispute = self.mock_save.call_args.args[0]
        self.assertEqual(dispute["assignedUser"], "Another Person")
        self.assertEqual(dispute["auditHistory"][0]["user"], "test-subject")
        self.assertEqual(
            response.json()["data"]["dispute"]["auditHistory"][0]["user"],
            "test-subject",
        )

    def test_api_parses_json_money_as_decimal_and_serializes_as_fixed_strings(self):
        body = json.dumps(self.valid_payload).replace(
            '"amount": "300.00"',
            '"amount": 300.00',
        ).encode("utf-8")
        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            content=body,
            headers={"content-type": "application/json"},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            self.mock_save.call_args.args[0]["amount"],
            Decimal("300.00"),
        )
        self.assertEqual(
            response.json()["data"]["dispute"]["amount"],
            "300.00",
        )

    def test_api_accepts_incomplete_intake(self):
        payload = {
            **self.valid_payload,
            "assignedUser": "",
            "amount": "",
        }

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=payload,
        )

        self.assertEqual(response.status_code, 201)

        data = response.json()
        self.assertTrue(data["success"])
        self.assertEqual(
            data["data"]["dispute"]["currentStage"],
            "Dispute Intake",
        )
        self.assertEqual(
            data["data"]["dispute"]["status"],
            "Needs information",
        )
        self.assertIn("Assigned owner", data["data"]["missing_fields"])
        self.assertIn("Amount in dispute", data["data"]["missing_fields"])
        self.assertEqual(
            data["data"]["duplicate_check"]["status"],
            "COMPLETED",
        )
        self.mock_save.assert_called_once()

    def test_api_marks_incomplete_duplicate_identity_for_review(self):
        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json={**self.valid_payload, "provider": ""},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json()["data"]["duplicate_check"],
            {
                "status": "INDETERMINATE",
                "matching_records": 0,
                "review_required": True,
            },
        )
        self.mock_save.assert_called_once()

    def test_api_rejects_invalid_amount(self):
        payload = {
            **self.valid_payload,
            "billedAmount": "-100",
        }

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=payload,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "validation_errors",
            response.json()["detail"],
        )
        self.mock_save.assert_not_called()

    def test_api_rejects_invalid_date(self):
        payload = {
            **self.valid_payload,
            "receivedDate": "20-10-2026",
        }

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=payload,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "validation_errors",
            response.json()["detail"],
        )
        self.mock_save.assert_not_called()

    def test_api_rejects_nested_text_fields_before_database_lookup(self):
        payload = {
            **self.valid_payload,
            "provider": {"name": "Unexpected object"},
        }

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=payload,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Provider must be text.", str(response.json()["detail"]))
        self.mock_lookup.assert_not_called()
        self.mock_save.assert_not_called()

    def test_api_rejects_duplicate_dispute(self):
        existing_dispute = {
            "id": "PD-EXISTING01",
            "claimId": self.valid_payload["claimId"],
            "provider": self.valid_payload["provider"],
            "member": self.valid_payload["member"],
            "serviceDate": self.valid_payload["serviceDate"],
        }
        self.mock_lookup.return_value = [existing_dispute]

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=self.valid_payload,
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"]["duplicates"][0]["id"],
            "PD-EXISTING01",
        )
        self.mock_save.assert_not_called()

    def test_api_rejects_multiple_duplicate_matches(self):
        self.mock_lookup.return_value = [
            {
                "id": f"PD-{suffix}",
                "claimId": self.valid_payload["claimId"],
                "provider": self.valid_payload["provider"],
                "member": self.valid_payload["member"],
                "serviceDate": self.valid_payload["serviceDate"],
            }
            for suffix in ("ONE", "TWO")
        ]
        response = self.client.post(
            "/api/payer-preidr/disputes/intake", json=self.valid_payload
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(response.json()["detail"]["duplicates"]), 2)
        self.mock_save.assert_not_called()

    def test_invalid_date_is_rejected_before_database_lookup(self):
        payload = {**self.valid_payload, "serviceDate": "not-a-date"}
        response = self.client.post(
            "/api/payer-preidr/disputes/intake", json=payload
        )
        self.assertEqual(response.status_code, 400)
        self.mock_lookup.assert_not_called()

    def test_database_insert_failure_is_controlled(self):
        from psycopg2 import OperationalError

        self.mock_save.side_effect = OperationalError("sensitive SQL details")
        response = self.client.post(
            "/api/payer-preidr/disputes/intake", json=self.valid_payload
        )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("sensitive SQL details", response.text)

    def test_api_handles_database_unavailability(self):
        self.mock_lookup.side_effect = RuntimeError(
            "Database connection failed"
        )

        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json=self.valid_payload,
        )

        self.assertEqual(response.status_code, 503)
        self.mock_save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
