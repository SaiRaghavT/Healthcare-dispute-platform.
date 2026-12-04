"""Integration tests for safe local development authentication setup.

Verifies:
1. GET /ready returns 200 with isolated development database.
2. Missing token returns 401.
3. Invalid token signature returns 401.
4. Valid synthetic identity authenticates successfully.
5. Missing tenant membership returns 403.
6. Cross-tenant access is blocked with 404.
7. Reviewer approval permissions (Analyst blocked, Reviewer allowed).
8. Complete eight-agent synthetic workflow execution under isolated dev database.
"""

from http.server import HTTPServer
import os
from pathlib import Path
import threading
import time
import unittest
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.core.authorization import get_current_actor
from backend.app.core.database import close_db_pool, get_db_connection
from backend.app.main import app
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import ReviewStatus
from scripts.dev_oidc_server import (
    DEFAULT_AUDIENCE,
    DEFAULT_ISSUER,
    OIDCRequestHandler,
    load_or_create_keypair,
    mint_token,
)
from scripts.setup_dev_database import TARGET_DEV_DB, TENANT_A_ID, TENANT_B_ID


@unittest.skipUnless(
    os.getenv("RUN_LOCAL_DEV_AUTH_INTEGRATION_TESTS") == "1",
    "Set RUN_LOCAL_DEV_AUTH_INTEGRATION_TESTS=1 only with an isolated healthcare_dispute_dev_db.",
)
class LocalDevAuthIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 1. Start local mock OIDC/JWKS server on port 8081 if not already running
        _, jwk = load_or_create_keypair()
        OIDCRequestHandler.jwk_dict = jwk
        OIDCRequestHandler.issuer = DEFAULT_ISSUER
        cls.server = None
        try:
            cls.server = HTTPServer(("127.0.0.1", 8081), OIDCRequestHandler)
            cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
            cls.server_thread.start()
        except OSError:
            # Port already in use by a running dev_oidc_server instance
            pass

        # 2. Point environment variables to isolated development database and local OIDC provider
        cls.orig_env = {
            "APP_ENV": os.getenv("APP_ENV"),
            "DB_NAME": os.getenv("DB_NAME"),
            "OIDC_ISSUER": os.getenv("OIDC_ISSUER"),
            "OIDC_AUDIENCE": os.getenv("OIDC_AUDIENCE"),
            "OIDC_JWKS_URL": os.getenv("OIDC_JWKS_URL"),
        }

        os.environ["APP_ENV"] = "development"
        os.environ["DB_NAME"] = TARGET_DEV_DB
        os.environ["OIDC_ISSUER"] = DEFAULT_ISSUER
        os.environ["OIDC_AUDIENCE"] = DEFAULT_AUDIENCE
        os.environ["OIDC_JWKS_URL"] = f"{DEFAULT_ISSUER}/.well-known/jwks.json"

        # Re-initialize DB pool to target healthcare_dispute_dev_db
        close_db_pool()
        cls.client = TestClient(app)

        # 3. Double-check mandatory safety guardrail: assert connected database is healthcare_dispute_dev_db
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database()")
                connected_db = cur.fetchone()[0]
                if connected_db != TARGET_DEV_DB:
                    raise RuntimeError(
                        f"SAFETY GUARDRAIL FAILURE: Expected '{TARGET_DEV_DB}', connected to '{connected_db}'!"
                    )
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls):
        close_db_pool()
        for k, v in cls.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        close_db_pool()
        if cls.server is not None:
            cls.server.shutdown()
            cls.server.server_close()

    def setUp(self):
        # Remove pytest dependency override to test real OIDC/JWT & DB authorization
        self.orig_override = app.dependency_overrides.pop(get_current_actor, None)

    def tearDown(self):
        if self.orig_override is not None:
            app.dependency_overrides[get_current_actor] = self.orig_override

    # -------------------------------------------------------------------------
    # 1. Verify GET /ready
    # -------------------------------------------------------------------------
    def test_readiness_probe_returns_200_ready(self):
        response = self.client.get("/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ready", "database": "available"})

    # -------------------------------------------------------------------------
    # 2. Verify missing token returns 401
    # -------------------------------------------------------------------------
    def test_missing_token_returns_401(self):
        response = self.client.post(
            "/api/payer-preidr/workflows/run",
            data={"dispute": "{}"},
            files={"files": ("claim.txt", b"dummy content", "text/plain")},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("WWW-Authenticate", response.headers)
        self.assertIn("Bearer authentication is required", response.json()["detail"])

    # -------------------------------------------------------------------------
    # 3. Verify invalid signature returns 401
    # -------------------------------------------------------------------------
    def test_invalid_signature_returns_401(self):
        bad_token = mint_token(
            subject="admin@dev-payer.example",
            invalid_signature=True,
        )
        response = self.client.get(
            f"/api/payer-preidr/workflows/{uuid4()}",
            headers={"Authorization": f"Bearer {bad_token}"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("Invalid or expired bearer token", response.json()["detail"])

    # -------------------------------------------------------------------------
    # 4. Verify valid synthetic identity authenticates successfully across roles
    # -------------------------------------------------------------------------
    def test_valid_synthetic_identity_succeeds(self):
        admin_token = mint_token(subject="admin@dev-payer.example")
        me_resp = self.client.get(
            "/api/payer-crm/me",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(me_resp.status_code, 200)
        me_data = me_resp.json()
        self.assertEqual(me_data["subject"], "admin@dev-payer.example")
        self.assertEqual(me_data["role"], "PAYER_ADMINISTRATOR")
        self.assertEqual(me_data["organization_id"], str(TENANT_A_ID))
        self.assertIn("tenant:admin", me_data["permissions"])

        dash_resp = self.client.get(
            "/api/claims/dashboard",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(dash_resp.status_code, 200)

        for role_alias, expected_role in (
            ("analyst@dev-payer.example", "DISPUTE_ANALYST"),
            ("reviewer@dev-payer.example", "REVIEWER"),
            ("auditor@dev-payer.example", "READ_ONLY_AUDITOR"),
        ):
            tok = mint_token(subject=role_alias)
            role_resp = self.client.get(
                "/api/payer-crm/me",
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(role_resp.status_code, 200)
            self.assertEqual(role_resp.json()["role"], expected_role)
            self.assertEqual(role_resp.json()["organization_id"], str(TENANT_A_ID))

        non_existent_wf = str(uuid4())
        # Call protected endpoint: authenticates and queries DB, returning 404 for non-existent WF
        response = self.client.get(
            f"/api/payer-preidr/workflows/{non_existent_wf}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        # 404 indicates successful authentication and authorization (passed auth, reached domain logic)
        self.assertEqual(response.status_code, 404)

    # -------------------------------------------------------------------------
    # 5. Verify missing and inactive tenant memberships return 403
    # -------------------------------------------------------------------------
    def test_missing_tenant_membership_returns_403(self):
        # Identity has a valid signature and issuer, but is NOT in organization_memberships table
        unassigned_token = mint_token(subject="unassigned@random.example")
        response = self.client.get(
            f"/api/payer-preidr/workflows/{uuid4()}",
            headers={"Authorization": f"Bearer {unassigned_token}"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("No active organization membership", response.json()["detail"])

    def test_inactive_membership_and_inactive_org_return_403(self):
        inactive_subject = f"inactive-{uuid4().hex[:8]}@dev-payer.example"
        inactive_org = uuid4()
        conn = get_db_connection()
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO organizations (id, name, active) VALUES (%s, %s, TRUE)",
                        (inactive_org, f"Inactive Membership Org {inactive_org.hex[:6]}"),
                    )
                    cur.execute(
                        """
                        INSERT INTO organization_memberships (issuer, subject, organization_id, role, active)
                        VALUES (%s, %s, %s, 'PAYER_ADMINISTRATOR', FALSE)
                        """,
                        (DEFAULT_ISSUER, inactive_subject, inactive_org),
                    )
            token = mint_token(subject=inactive_subject)
            resp_inactive_mem = self.client.get(
                "/api/payer-crm/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(resp_inactive_mem.status_code, 403)
            self.assertIn("No active organization membership", resp_inactive_mem.json()["detail"])

            # Reactivate membership but deactivate organization -> still blocked with 403
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE organization_memberships SET active = TRUE WHERE issuer = %s AND subject = %s",
                        (DEFAULT_ISSUER, inactive_subject),
                    )
                    cur.execute(
                        "UPDATE organizations SET active = FALSE WHERE id = %s",
                        (inactive_org,),
                    )
            resp_inactive_org = self.client.get(
                "/api/payer-crm/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(resp_inactive_org.status_code, 403)
            self.assertIn("No active organization membership", resp_inactive_org.json()["detail"])
        finally:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM organization_memberships WHERE subject = %s", (inactive_subject,))
                    cur.execute("DELETE FROM organizations WHERE id = %s", (inactive_org,))
            conn.close()

    # -------------------------------------------------------------------------
    # 6. Verify cross-tenant access is blocked
    # -------------------------------------------------------------------------
    def test_cross_tenant_access_blocked(self):
        wf_id = str(uuid4())
        # Create execution record belonging to Tenant A in healthcare_dispute_dev_db
        workflow_repository.create_or_get_execution(
            execution_id=wf_id,
            idempotency_key=f"idemp-{wf_id}",
            request_hash="hash-demo",
            intake_payload={"claimId": "CLM-ISOLATION-1"},
            document_extension=".txt",
            document_content=b"Dispute text content",
            organization_id=str(TENANT_A_ID),
        )

        # Tenant B admin tries to access Tenant A's workflow
        tenant_b_token = mint_token(subject="admin@tenant-b.example")
        response = self.client.get(
            f"/api/payer-preidr/workflows/{wf_id}",
            headers={
                "Authorization": f"Bearer {tenant_b_token}",
                "X-Organization-ID": str(TENANT_B_ID),
            },
        )
        # Cross-tenant query returns 404 (tenant isolation ensures Tenant B cannot even discover Tenant A's workflow)
        self.assertEqual(response.status_code, 404)

        # Cross-tenant review action is also blocked
        review_response = self.client.post(
            f"/api/payer-preidr/workflows/{wf_id}/review",
            headers={
                "Authorization": f"Bearer {tenant_b_token}",
                "X-Organization-ID": str(TENANT_B_ID),
            },
            json={"action": "APPROVE", "reason": "Attempting cross tenant approval"},
        )
        self.assertEqual(review_response.status_code, 404)

    # -------------------------------------------------------------------------
    # 7. Verify reviewer approval permissions
    # -------------------------------------------------------------------------
    def test_reviewer_approval_permissions(self):
        wf_id = str(uuid4())
        workflow_repository.create_or_get_execution(
            execution_id=wf_id,
            idempotency_key=f"idemp-{wf_id}",
            request_hash="hash-demo",
            intake_payload={"claimId": "CLM-REVIEW-1"},
            document_extension=".txt",
            document_content=b"Dispute text",
            organization_id=str(TENANT_A_ID),
        )

        # Step 7a: Dispute Analyst cannot approve
        analyst_token = mint_token(subject="analyst@dev-payer.example")
        analyst_resp = self.client.post(
            f"/api/payer-preidr/workflows/{wf_id}/review",
            headers={"Authorization": f"Bearer {analyst_token}"},
            json={"action": "APPROVE", "reason": "Analyst trying to approve"},
        )
        self.assertEqual(analyst_resp.status_code, 403)
        self.assertIn("not authorized to perform review action", analyst_resp.json()["detail"])

        # Step 7b: Reviewer CAN approve
        reviewer_token = mint_token(subject="reviewer@dev-payer.example")
        reviewer_resp = self.client.post(
            f"/api/payer-preidr/workflows/{wf_id}/review",
            headers={"Authorization": f"Bearer {reviewer_token}"},
            json={"action": "APPROVE", "reason": "Reviewer approving dispute claim"},
        )
        self.assertEqual(reviewer_resp.status_code, 200)
        self.assertEqual(reviewer_resp.json()["status"], "APPROVED")
        self.assertTrue(reviewer_resp.json()["human_approved"])

    # -------------------------------------------------------------------------
    # 8. Verify complete eight-agent synthetic workflow under isolated dev database
    # -------------------------------------------------------------------------
    def test_complete_eight_agent_workflow_with_real_auth_and_dev_db(self):
        admin_token = mint_token(subject="admin@dev-payer.example")
        dispute_payload = {
            "claimId": f"CLM-E2E-DEV-{uuid4().hex[:8]}",
            "provider": "Metropolitan Emergency Physicians",
            "member": "Dev Test Patient",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-11-01",
            "deadline": "2027-01-01",
            "amount": "500.00",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "1000.00",
            "adjustments": "200.00",
            "memberResponsibility": "0.00",
        }

        eob_path = Path("tests/fixtures/integration_eob.txt")
        self.assertTrue(eob_path.exists())

        import json
        with open(eob_path, "rb") as f:
            response = self.client.post(
                "/api/payer-preidr/workflows/run",
                headers={
                    "Authorization": f"Bearer {admin_token}",
                    "Idempotency-Key": f"e2e-run-{uuid4()}",
                },
                data={"dispute": json.dumps(dispute_payload)},
                files={"file": ("eob.txt", f.read(), "text/plain")},
            )

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data["execution_success"])
        self.assertEqual(data["workflow_status"], "COMPLETED")
        self.assertIn("workflow_id", data)

        wf_id = data["workflow_id"]

        # Verify review lifecycle endpoint under authenticated admin
        review_resp = self.client.get(
            f"/api/payer-preidr/workflows/{wf_id}/review",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(review_resp.status_code, 200)
        self.assertEqual(review_resp.json()["status"], "PENDING_REVIEW")

    # -------------------------------------------------------------------------
    # 9. Verify development-only automatic Demo Admin session & prod/staging guard
    # -------------------------------------------------------------------------
    def test_dev_demo_session_authenticates_with_real_jwks_and_blocks_non_dev(self):
        with unittest.mock.patch.dict(os.environ, {"APP_ENV": "staging"}, clear=False):
            staging_resp = self.client.post("/api/auth/dev-demo-session")
            self.assertEqual(staging_resp.status_code, 403)

        with unittest.mock.patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            prod_resp = self.client.post("/api/auth/dev-demo-session")
            self.assertEqual(prod_resp.status_code, 403)

        with unittest.mock.patch.dict(os.environ, {"APP_ENV": "development"}, clear=False):
            session_resp = self.client.post("/api/auth/dev-demo-session")
        self.assertEqual(session_resp.status_code, 200, session_resp.text)
        demo_token = session_resp.json()["access_token"]

        me_resp = self.client.get(
            "/api/payer-crm/me",
            headers={"Authorization": f"Bearer {demo_token}"},
        )
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.json()["role"], "PAYER_ADMINISTRATOR")
        self.assertEqual(me_resp.json()["organization_id"], str(TENANT_A_ID))

        dash_resp = self.client.get(
            "/api/claims/dashboard",
            headers={"Authorization": f"Bearer {demo_token}"},
        )
        self.assertEqual(dash_resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
