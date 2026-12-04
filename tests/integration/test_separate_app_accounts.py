"""Integration tests for separate Argon2id Pre-IDR and CRM development accounts."""

import json
import os
from pathlib import Path

from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from backend.app.main import app
from scripts.dev_oidc_server import DEFAULT_AUDIENCE, DEFAULT_ISSUER


def test_separate_preidr_and_crm_argon2id_accounts(tmp_path: Path, monkeypatch) -> None:
    ph = PasswordHasher()
    preidr_pass = "PreIdr#Secure2026!"
    crm_pass = "CrmOnly#Secure2026!"

    creds_file = tmp_path / "dev_credentials.json"
    creds_file.write_text(
        json.dumps(
            {
                "preidr_admin": {
                    "app": "preidr",
                    "subject": "preidr_admin@dev-payer.example",
                    "role": "DISPUTE_ANALYST",
                    "permissions": ["app:preidr"],
                    "password_hash": ph.hash(preidr_pass),
                },
                "crm_admin": {
                    "app": "crm",
                    "subject": "crm_admin@dev-payer.example",
                    "role": "REVIEWER",
                    "permissions": ["app:crm"],
                    "password_hash": ph.hash(crm_pass),
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("OIDC_ISSUER", DEFAULT_ISSUER)
    monkeypatch.setenv("OIDC_AUDIENCE", DEFAULT_AUDIENCE)
    monkeypatch.setenv("OIDC_JWKS_URL", f"{DEFAULT_ISSUER}/.well-known/jwks.json")
    monkeypatch.setenv("DEV_CREDENTIALS_FILE", str(creds_file))

    client = TestClient(app)

    # 1. Pre-IDR credentials succeed for Pre-IDR app
    r_preidr = client.post(
        "/api/auth/dev-login",
        json={"username": "preidr_admin", "password": preidr_pass, "app": "preidr"},
    )
    assert r_preidr.status_code == 200, r_preidr.text
    preidr_token = r_preidr.json()["access_token"]

    # 2. CRM credentials succeed for CRM app
    r_crm = client.post(
        "/api/auth/dev-login",
        json={"username": "crm_admin", "password": crm_pass, "app": "crm"},
    )
    assert r_crm.status_code == 200, r_crm.text
    crm_token = r_crm.json()["access_token"]

    # 3. Pre-IDR credentials rejected by CRM
    r_cross_1 = client.post(
        "/api/auth/dev-login",
        json={"username": "preidr_admin", "password": preidr_pass, "app": "crm"},
    )
    assert r_cross_1.status_code == 403

    # 4. CRM credentials rejected by Pre-IDR
    r_cross_2 = client.post(
        "/api/auth/dev-login",
        json={"username": "crm_admin", "password": crm_pass, "app": "preidr"},
    )
    assert r_cross_2.status_code == 403

    # 5. Wrong password rejected with 401
    r_bad = client.post(
        "/api/auth/dev-login",
        json={"username": "preidr_admin", "password": "wrong-password", "app": "preidr"},
    )
    assert r_bad.status_code == 401

    # 6. Backend RBAC & application permissions enforced on protected APIs (requires seeded dev DB)
    if os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") == "1":
        from http.server import HTTPServer
        import threading
        import urllib.request
        from backend.app.core.authorization import get_current_actor
        from scripts.dev_oidc_server import OIDCRequestHandler, load_or_create_keypair

        server = None
        try:
            urllib.request.urlopen(f"{DEFAULT_ISSUER}/.well-known/jwks.json", timeout=1)
        except Exception:
            _, jwk = load_or_create_keypair()
            OIDCRequestHandler.jwk_dict = jwk
            OIDCRequestHandler.issuer = DEFAULT_ISSUER
            server = HTTPServer(("127.0.0.1", 8081), OIDCRequestHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()

        overridden_actor = app.dependency_overrides.pop(get_current_actor, None)
        try:
            me_preidr = client.get("/api/payer-crm/me", headers={"Authorization": f"Bearer {preidr_token}"})
            assert me_preidr.status_code == 200
            assert "app:preidr" in me_preidr.json()["permissions"]
            assert "app:crm" not in me_preidr.json()["permissions"]

            me_crm = client.get("/api/payer-crm/me", headers={"Authorization": f"Bearer {crm_token}"})
            assert me_crm.status_code == 200
            assert "app:crm" in me_crm.json()["permissions"]
            assert "app:preidr" not in me_crm.json()["permissions"]

            # Unauthorized cross-app API calls return 403
            assert client.get("/api/payer-crm/cases", headers={"Authorization": f"Bearer {preidr_token}"}).status_code == 403
            assert client.get("/api/payer-crm/cases", headers={"Authorization": f"Bearer {crm_token}"}).status_code == 200
            assert client.post(
                "/api/payer-crm/cases/CASE-1/handoff",
                headers={"Authorization": f"Bearer {crm_token}", "Idempotency-Key": "cross-app-check"},
            ).status_code == 403
        finally:
            if overridden_actor is not None:
                app.dependency_overrides[get_current_actor] = overridden_actor
            if server is not None:
                server.shutdown()

    # 7. Production environment blocks dev-login
    monkeypatch.setenv("APP_ENV", "production")
    r_prod = client.post(
        "/api/auth/dev-login",
        json={"username": "preidr_admin", "password": preidr_pass, "app": "preidr"},
    )
    assert r_prod.status_code == 403
