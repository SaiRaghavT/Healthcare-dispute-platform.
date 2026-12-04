"""Short-lived test OIDC issuer and isolated PostgreSQL tenant for browser QA."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import UUID, uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.core.database import get_db_connection


ISSUER = "http://127.0.0.1:9100"
AUDIENCE = "payer-crm-browser-e2e"
SUBJECT = "browser-e2e-user"
ROLE_SUBJECTS = {
    "admin": "browser-e2e-admin",
    "analyst": "browser-e2e-analyst",
    "reviewer": "browser-e2e-reviewer",
    "auditor": "browser-e2e-auditor",
}
ROLE_VALUES = {
    "admin": "PAYER_ADMINISTRATOR",
    "analyst": "DISPUTE_ANALYST",
    "reviewer": "REVIEWER",
    "auditor": "READ_ONLY_AUDITOR",
}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
AUTH_CODES: dict[str, dict[str, str]] = {}
REFRESH_TOKENS: dict[str, str] = {}
REFRESH_COUNT = 0
FAILED_REFRESH_COUNT = 0
LAST_AUTH_KEYS: list[str] = []
NEXT_SUBJECT = SUBJECT
NEXT_TOKEN_TTL = 3600
FAIL_NEXT_LOGIN = False
FAIL_REFRESH = False


def _b64url(value: int) -> str:
    return base64.urlsafe_b64encode(value.to_bytes((value.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


class OidcHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        return

    def _json(self, payload, status=200):
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", self._allowed_origin())
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self._allowed_origin())
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def _allowed_origin(self):
        origin = self.headers.get("Origin", "")
        return origin if origin in {"http://127.0.0.1:5181", "http://127.0.0.1:5183"} else "http://127.0.0.1:5181"

    def do_GET(self):
        global LAST_AUTH_KEYS, NEXT_SUBJECT, NEXT_TOKEN_TTL, FAIL_NEXT_LOGIN
        path = urlparse(self.path).path
        if path == "/.well-known/openid-configuration":
            self._json({
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
            })
            return
        if path == "/jwks":
            numbers = KEY.public_key().public_numbers()
            self._json({"keys": [{"kty": "RSA", "use": "sig", "alg": "RS256", "kid": "browser-e2e", "n": _b64url(numbers.n), "e": _b64url(numbers.e)}]})
            return
        if path == "/authorize":
            query = parse_qs(urlparse(self.path).query)
            LAST_AUTH_KEYS = sorted(query)
            required = ("redirect_uri", "state", "code_challenge")
            if any(key not in query for key in required):
                self._json({"error": "authorization_request_incomplete", "missing": [key for key in required if key not in query]}, 400)
                return
            if FAIL_NEXT_LOGIN:
                FAIL_NEXT_LOGIN = False
                target = query["redirect_uri"][0] + "?" + urlencode({
                    "error": "access_denied",
                    "error_description": "Invalid username or password.",
                    "state": query["state"][0],
                })
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()
                return
            code = uuid4().hex
            AUTH_CODES[code] = {
                "challenge": query["code_challenge"][0],
                "nonce": query.get("nonce", [""])[0],
                "subject": NEXT_SUBJECT,
                "token_ttl": str(NEXT_TOKEN_TTL),
            }
            NEXT_SUBJECT = SUBJECT
            NEXT_TOKEN_TTL = 3600
            target = query["redirect_uri"][0] + "?" + urlencode({"code": code, "state": query["state"][0]})
            self.send_response(302)
            self.send_header("Location", target)
            self.end_headers()
            return
        if path == "/status":
            self._json({
                "refresh_count": REFRESH_COUNT,
                "failed_refresh_count": FAILED_REFRESH_COUNT,
                "authorization_query_keys": LAST_AUTH_KEYS,
            })
            return
        self._json({"error": "not_found"}, 404)

    def do_POST(self):
        global REFRESH_COUNT, FAILED_REFRESH_COUNT, NEXT_SUBJECT, NEXT_TOKEN_TTL, FAIL_NEXT_LOGIN, FAIL_REFRESH
        body = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
        if urlparse(self.path).path == "/test/control":
            control = json.loads(body.get("payload", ["{}"])[0]) if body else {}
            if "subject" in control:
                if control["subject"] not in (*ROLE_SUBJECTS.values(), SUBJECT):
                    self._json({"error": "unknown_test_subject"}, 400)
                    return
                NEXT_SUBJECT = control["subject"]
            if "token_ttl" in control:
                NEXT_TOKEN_TTL = max(1, min(int(control["token_ttl"]), 3600))
            if "fail_login" in control:
                FAIL_NEXT_LOGIN = bool(control["fail_login"])
            if "fail_refresh" in control:
                FAIL_REFRESH = bool(control["fail_refresh"])
            self._json({"ok": True})
            return
        grant = body.get("grant_type", [""])[0]
        if grant == "authorization_code":
            code = body.get("code", [""])[0]
            data = AUTH_CODES.pop(code, None)
            verifier = body.get("code_verifier", [""])[0]
            challenge = base64.urlsafe_b64encode(__import__("hashlib").sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if data is None or challenge != data["challenge"]:
                self._json({"error": "invalid_grant"}, 400)
                return
            nonce = data["nonce"]
            subject = data["subject"]
            token_ttl = int(data["token_ttl"])
        elif grant == "refresh_token" and body.get("refresh_token", [""])[0] in REFRESH_TOKENS:
            refresh_token = body.get("refresh_token", [""])[0]
            if FAIL_REFRESH:
                FAIL_REFRESH = False
                FAILED_REFRESH_COUNT += 1
                self._json({"error": "invalid_grant", "error_description": "Refresh token expired."}, 400)
                return
            REFRESH_COUNT += 1
            nonce = None
            subject = REFRESH_TOKENS[refresh_token]
            token_ttl = 3600
        else:
            self._json({"error": "unsupported_grant_type"}, 400)
            return

        now = int(time.time())
        claims = {"iss": ISSUER, "sub": subject, "aud": AUDIENCE, "iat": now, "exp": now + token_ttl}
        access_token = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "browser-e2e"})
        refresh_token = f"browser-refresh-{uuid4().hex}"
        REFRESH_TOKENS[refresh_token] = subject
        response = {"access_token": access_token, "token_type": "Bearer", "expires_in": token_ttl, "refresh_token": refresh_token, "scope": "openid profile email offline_access"}
        if grant == "authorization_code":
            id_claims = {**claims, "email": f"{subject}@example.invalid"}
            if nonce:
                id_claims["nonce"] = nonce
            response["id_token"] = jwt.encode(id_claims, KEY, algorithm="RS256", headers={"kid": "browser-e2e"})
        self._json(response)


def seed_tenant():
    organization_id = uuid4()
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO organizations (id,name,active) VALUES (%s,%s,TRUE)", (organization_id, f"CRM_BROWSER_E2E_{organization_id.hex}"))
                cursor.executemany(
                    "INSERT INTO organization_memberships (issuer,subject,organization_id,role,active) VALUES (%s,%s,%s,%s,TRUE)",
                    [(ISSUER, subject, organization_id, ROLE_VALUES[role]) for role, subject in ROLE_SUBJECTS.items()]
                    + [(ISSUER, SUBJECT, organization_id, 'PAYER_ADMINISTRATOR')],
                )
        print(json.dumps({"organization_id": str(organization_id)}))
    finally:
        connection.close()


def clean_tenant(organization_id: str):
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM rule_configuration_audit_events WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM tenant_rule_configurations WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM crm_negotiation_events WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM crm_dispute_cases WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM workflow_execution_events WHERE workflow_id IN (SELECT id FROM workflow_executions WHERE organization_id=%s)", (tenant_id,))
                cursor.execute("DELETE FROM workflow_executions WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM dispute_audit_history WHERE dispute_id IN (SELECT id FROM disputes WHERE organization_id=%s)", (tenant_id,))
                cursor.execute("DELETE FROM disputes WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM claim_remittances WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM simulated_claim_payments WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM claim_adjudications WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM claim_lifecycle_events WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM claim_workflow_executions WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM claims WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM organization_memberships WHERE organization_id=%s", (tenant_id,))
                cursor.execute("DELETE FROM organizations WHERE id=%s AND name=%s", (tenant_id, f"CRM_BROWSER_E2E_{tenant_id.hex}"))
    finally:
        connection.close()


def summarize_tenant(organization_id: str):
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT
                       (SELECT COUNT(*) FROM claims WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM claim_adjudications WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM simulated_claim_payments WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM claim_remittances WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM disputes WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM claim_lifecycle_events WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM workflow_executions WHERE organization_id=%s),
                       (SELECT COUNT(*) FROM disputes d JOIN claims c ON c.id=d.claim_record_id
                         WHERE d.organization_id=%s AND c.organization_id=%s)""",
                (organization_id,) * 9,
            )
            values = cursor.fetchone()
        print(json.dumps({key: value for key, value in zip(
            ("claims", "adjudications", "payments", "remittances", "disputes", "claim_events", "py_workflows", "linked_disputes"), values
        )}))
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("serve", "seed", "cleanup", "summary"))
    parser.add_argument("organization_id", nargs="?")
    args = parser.parse_args()
    if args.command == "serve":
        HTTPServer(("127.0.0.1", 9100), OidcHandler).serve_forever()
    elif args.command == "seed":
        seed_tenant()
    elif args.command == "cleanup":
        clean_tenant(args.organization_id)
    else:
        summarize_tenant(args.organization_id)


if __name__ == "__main__":
    main()
