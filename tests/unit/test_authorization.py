import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.app.core import authorization
from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    ROLE_PERMISSIONS,
    Role,
    get_current_actor,
)
from backend.app.main import app


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")
TENANT_B = UUID("00000000-0000-0000-0000-000000000002")
ISSUER = "https://identity.example"
AUDIENCE = "healthcare-dispute-api"
JWKS_URL = "https://identity.example/.well-known/jwks.json"


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.previous_override = app.dependency_overrides.pop(get_current_actor, None)
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_key = self.private_key.public_key()
        self.token = self._token()
        self.env = patch.dict(
            os.environ,
            {
                "OIDC_ISSUER": ISSUER,
                "OIDC_AUDIENCE": AUDIENCE,
                "OIDC_JWKS_URL": JWKS_URL,
                "APP_ENV": "test",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client_provider = patch.dict(
            authorization._jwks_clients,
            {JWKS_URL: SimpleNamespace(
                get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=self.public_key)
            )},
        )
        self.client_provider.start()
        self.addCleanup(self.client_provider.stop)
        self.addCleanup(self.client.close)
        self.addCleanup(self._restore_override)

    def _restore_override(self):
        app.dependency_overrides.pop(get_current_actor, None)
        if self.previous_override is not None:
            app.dependency_overrides[get_current_actor] = self.previous_override

    def _token(self, **overrides):
        claims = {
            "iss": ISSUER,
            "sub": "provider-user-123",
            "aud": AUDIENCE,
            "iat": int(time.time()),
            "exp": int(time.time()) + 3600,
            "role": "PAYER_ADMINISTRATOR",
            "organization_id": str(TENANT_B),
            **overrides,
        }
        return jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": "test"})

    def _membership_connection(self, rows):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = rows
        return connection, cursor

    def test_missing_bearer_token_is_rejected(self):
        response = self.client.post(
            "/api/payer-preidr/validation/run",
            json={"dispute": {}},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("WWW-Authenticate", response.headers)

    def test_expired_token_is_rejected_before_membership_lookup(self):
        expired = self._token(iat=1_600_000_000, exp=1_600_000_001)
        with patch.object(authorization, "get_db_connection") as connect:
            response = self.client.get(
                f"/api/payer-preidr/workflows/{TENANT_A}",
                headers={"Authorization": f"Bearer {expired}"},
            )
        self.assertEqual(response.status_code, 401)
        connect.assert_not_called()

    def test_invalid_token_signature_is_rejected_before_membership_lookup(self):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        invalid_token = jwt.encode(
            {
                "iss": ISSUER,
                "sub": "provider-user-123",
                "aud": AUDIENCE,
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
            },
            other_key,
            algorithm="RS256",
            headers={"kid": "test"},
        )
        with patch.object(authorization, "get_db_connection") as connect:
            response = self.client.get(
                f"/api/payer-preidr/workflows/{TENANT_A}",
                headers={"Authorization": f"Bearer {invalid_token}"},
            )
        self.assertEqual(response.status_code, 401)
        connect.assert_not_called()

    def test_invalid_issuer_or_audience_is_rejected_before_membership_lookup(self):
        for overrides in (
            {"iss": "https://other-identity.example"},
            {"aud": "other-api"},
        ):
            with self.subTest(overrides=overrides):
                token = self._token(**overrides)
                with patch.object(authorization, "get_db_connection") as connect:
                    response = self.client.get(
                        f"/api/payer-preidr/workflows/{TENANT_A}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                self.assertEqual(response.status_code, 401)
                connect.assert_not_called()

    def test_identity_role_and_tenant_are_resolved_from_database(self):
        connection, cursor = self._membership_connection(
            [(TENANT_A, "REVIEWER")]
        )
        with patch.object(authorization, "get_db_connection", return_value=connection):
            actor = self._direct_actor({"X-Organization-ID": str(TENANT_A)})
        self.assertEqual(actor.organization_id, TENANT_A)
        self.assertEqual(actor.role, Role.REVIEWER)
        self.assertEqual(actor.subject, "provider-user-123")
        self.assertEqual(cursor.execute.call_args.args[1][-2:], (TENANT_A, TENANT_A))

    def test_tenant_header_cannot_select_an_unassigned_organization(self):
        connection, _ = self._membership_connection([])
        with patch.object(authorization, "get_db_connection", return_value=connection):
            with self.assertRaises(HTTPException) as raised:
                self._direct_actor({"X-Organization-ID": str(TENANT_B)})
        self.assertEqual(raised.exception.status_code, 403)

    def test_missing_or_inactive_membership_is_forbidden(self):
        connection, cursor = self._membership_connection([])
        with patch.object(authorization, "get_db_connection", return_value=connection):
            with self.assertRaises(HTTPException) as raised:
                self._direct_actor({"X-Organization-ID": str(TENANT_A)})
        self.assertEqual(raised.exception.status_code, 403)
        self.assertIn("m.active = TRUE", cursor.execute.call_args.args[0])
        self.assertIn("o.active = TRUE", cursor.execute.call_args.args[0])

    def test_multiple_organizations_require_selection_of_an_active_membership(self):
        connection, _ = self._membership_connection(
            [(TENANT_A, "REVIEWER"), (TENANT_B, "DISPUTE_ANALYST")]
        )
        with patch.object(authorization, "get_db_connection", return_value=connection):
            with self.assertRaises(HTTPException) as raised:
                self._direct_actor({})
        self.assertEqual(raised.exception.status_code, 400)

        selected_connection, _ = self._membership_connection(
            [(TENANT_B, "DISPUTE_ANALYST")]
        )
        with patch.object(
            authorization,
            "get_db_connection",
            return_value=selected_connection,
        ):
            actor = self._direct_actor({"X-Organization-ID": str(TENANT_B)})
        self.assertEqual(actor.organization_id, TENANT_B)
        self.assertEqual(actor.role, Role.DISPUTE_ANALYST)

    def test_insufficient_role_is_denied(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "auditor-1", TENANT_A, Role.READ_ONLY_AUDITOR
        )
        response = self.client.post(
            "/api/payer-preidr/disputes/intake",
            json={"claimId": "CLM-1"},
        )
        self.assertEqual(response.status_code, 403)

    def test_valid_role_can_use_permission_gated_route(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "analyst-1", TENANT_A, Role.DISPUTE_ANALYST
        )
        payload = {
            "claimId": "CLM-1",
            "provider": "Provider",
            "member": "Synthetic Member",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-10-20",
            "deadline": "2026-11-20",
            "assignedUser": "Case Owner",
            "amount": "300.00",
            "organization_id": str(TENANT_B),
            "role": "PAYER_ADMINISTRATOR",
        }
        with (
            patch(
                "backend.app.api.dispute_intake.dispute_repository.find_existing_disputes",
                return_value=[],
            ) as lookup,
            patch("backend.app.api.dispute_intake.dispute_repository.save_dispute") as save,
        ):
            response = self.client.post(
                "/api/payer-preidr/disputes/intake",
                json=payload,
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(lookup.call_args.args[1], str(TENANT_A))
        self.assertEqual(save.call_args.kwargs["organization_id"], str(TENANT_A))

    def test_cross_tenant_workflow_status_and_history_are_not_found(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "analyst-1", TENANT_A, Role.DISPUTE_ANALYST
        )
        workflow_id = "00000000-0000-0000-0000-000000000099"
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
                return_value=None,
            ) as read_status,
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_history"
            ) as read_history,
        ):
            status_response = self.client.get(
                f"/api/payer-preidr/workflows/{workflow_id}"
            )
            history_response = self.client.get(
                f"/api/payer-preidr/workflows/{workflow_id}/history"
            )
        self.assertEqual(status_response.status_code, 404)
        self.assertEqual(history_response.status_code, 404)
        self.assertEqual(read_status.call_args.args[1], str(TENANT_A))
        read_history.assert_not_called()

    def test_workflow_request_cannot_choose_its_persistence_tenant(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "analyst-1", TENANT_A, Role.DISPUTE_ANALYST
        )
        execution = {
            "id": "00000000-0000-0000-0000-000000000033",
            "created": True,
            "trace_id": "trace-test",
        }
        with (
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.create_or_get_execution",
                return_value=execution,
            ) as create_execution,
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.claim_execution",
                return_value={"state": "RUNNING"},
            ) as claim_execution,
            patch(
                "backend.app.api.preidr_workflow.workflow_repository.get_execution_status",
                return_value={},
            ),
        ):
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": (
                        '{"claimId":"CLM-1","organization_id":"'
                        f'{TENANT_B}","role":"PAYER_ADMINISTRATOR"}}'
                    )
                },
                files={"file": ("eob.txt", b"synthetic claim document", "text/plain")},
            )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(
            create_execution.call_args.kwargs["organization_id"],
            str(TENANT_A),
        )
        self.assertEqual(claim_execution.call_args.args[1], str(TENANT_A))

    def test_tenant_admin_cannot_grant_an_administrator_role(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "admin-1", TENANT_A, Role.PAYER_ADMINISTRATOR
        )
        response = self.client.post(
            "/api/admin/memberships",
            json={"subject": "new-user", "role": "PAYER_ADMINISTRATOR"},
        )
        self.assertEqual(response.status_code, 422)

    def test_tenant_administrator_provisions_only_within_own_tenant(self):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            ISSUER, "admin-1", TENANT_A, Role.PAYER_ADMINISTRATOR
        )
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        with patch(
            "backend.app.api.tenant_admin.get_db_connection",
            return_value=connection,
        ):
            response = self.client.post(
                "/api/admin/memberships",
                json={"subject": "analyst-1", "role": "DISPUTE_ANALYST"},
                headers={"X-Organization-ID": str(TENANT_B)},
            )
        self.assertEqual(response.status_code, 201)
        params = cursor.execute.call_args.args[1]
        self.assertEqual(params[0], ISSUER)
        self.assertEqual(params[2], TENANT_A)
        self.assertEqual(params[3], "DISPUTE_ANALYST")

    def test_role_permission_matrix_is_restrictive(self):
        self.assertIn(Permission.TENANT_ADMIN, ROLE_PERMISSIONS[Role.PAYER_ADMINISTRATOR])
        self.assertIn(Permission.CLAIM_SUBMIT, ROLE_PERMISSIONS[Role.DISPUTE_ANALYST])
        self.assertIn(Permission.WORKFLOW_EXECUTE, ROLE_PERMISSIONS[Role.DISPUTE_ANALYST])
        self.assertNotIn(Permission.TENANT_ADMIN, ROLE_PERMISSIONS[Role.DISPUTE_ANALYST])
        self.assertIn(Permission.WORKFLOW_REVIEW, ROLE_PERMISSIONS[Role.REVIEWER])
        self.assertNotIn(Permission.CLAIM_SUBMIT, ROLE_PERMISSIONS[Role.REVIEWER])
        self.assertNotIn(Permission.WORKFLOW_EXECUTE, ROLE_PERMISSIONS[Role.REVIEWER])
        self.assertIn(Permission.WORKFLOW_READ, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])
        self.assertIn(Permission.CLAIM_READ, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])
        self.assertNotIn(Permission.WORKFLOW_EXECUTE, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])
        self.assertNotIn(Permission.WORKFLOW_REVIEW, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])
        self.assertNotIn(Permission.CLAIM_SUBMIT, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])
        self.assertNotIn(Permission.TENANT_ADMIN, ROLE_PERMISSIONS[Role.READ_ONLY_AUDITOR])

    def test_openapi_declares_http_bearer_authentication(self):
        operation = app.openapi()["paths"]["/api/payer-preidr/workflows/run"]["post"]
        self.assertIn("security", operation)

    @staticmethod
    def _request(headers):
        from starlette.requests import Request

        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [
                    (key.lower().encode("latin-1"), value.encode("latin-1"))
                    for key, value in headers.items()
                ],
                "query_string": b"",
                "server": ("testserver", 80),
                "client": ("testclient", 50000),
                "scheme": "http",
            }
        )

    def _direct_actor(self, headers):
        return authorization.get_current_actor(
            self._request(headers),
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=self.token),
        )

    def test_empty_membership_lookup_raises_403_no_active_membership(self):
        connection, cursor = self._membership_connection([])
        with patch.object(authorization, "get_db_connection", return_value=connection):
            with self.assertRaises(HTTPException) as ctx:
                self._direct_actor({})
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.detail, "No active organization membership.")
        executed_sql = cursor.execute.call_args.args[0]
        self.assertIn("m.active = TRUE AND o.active = TRUE", executed_sql)

    def test_payer_crm_me_returns_expected_permissions_for_all_roles(self):
        for role in (
            Role.PAYER_ADMINISTRATOR,
            Role.DISPUTE_ANALYST,
            Role.REVIEWER,
            Role.READ_ONLY_AUDITOR,
        ):
            with self.subTest(role=role):
                app.dependency_overrides[get_current_actor] = lambda r=role: AuthenticatedActor(
                    ISSUER, f"user-{r.value.lower()}", TENANT_A, r
                )
                response = self.client.get("/api/payer-crm/me")
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["role"], role.value)
                self.assertEqual(body["organization_id"], str(TENANT_A))
                self.assertEqual(
                    set(body["permissions"]),
                    {perm.value for perm in ROLE_PERMISSIONS[role]},
                )

    def test_claim_lifecycle_endpoints_reject_cross_tenant_organization_header(self):
        for path in (
            "/api/claims",
            "/api/claims/payments",
            "/api/claims/remittances",
            "/api/claims/dashboard",
        ):
            with self.subTest(path=path):
                connection, _ = self._membership_connection([])
                with patch.object(authorization, "get_db_connection", return_value=connection):
                    response = self.client.get(
                        path,
                        headers={
                            "Authorization": f"Bearer {self.token}",
                            "X-Organization-ID": str(TENANT_B),
                        },
                    )
                self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
