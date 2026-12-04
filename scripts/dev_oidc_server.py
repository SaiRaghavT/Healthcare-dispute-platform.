#!/usr/bin/env python3
"""Local OIDC and JWKS mock server for safe local development.

Provides:
- 2048-bit RSA keypair generated in .dev_keys/ (ignored by git).
- RFC 7517 compliant JWKS endpoint at /.well-known/jwks.json.
- OpenID Connect discovery document at /.well-known/openid-configuration.
- CLI subcommands to mint short-lived RS256 JWT bearer tokens for synthetic identities.
"""

import argparse
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

ROOT_DIR = Path(__file__).resolve().parent.parent
DEV_KEYS_DIR = ROOT_DIR / ".dev_keys"
KEY_FILE = DEV_KEYS_DIR / "dev_oidc_key.pem"

KEY_ID = "dev-key-1"
DEFAULT_ISSUER = "http://127.0.0.1:8081"
DEFAULT_AUDIENCE = "healthcare-dispute-api"
DEFAULT_PORT = 8081

ROLE_SUBJECTS = {
    "admin": "admin@dev-payer.example",
    "analyst": "analyst@dev-payer.example",
    "reviewer": "reviewer@dev-payer.example",
    "auditor": "auditor@dev-payer.example",
    "tenant_b": "admin@tenant-b.example",
    "unassigned": "unassigned@random.example",
}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def load_or_create_keypair() -> tuple[rsa.RSAPrivateKey, dict]:
    """Load or generate development RSA keypair and return (private_key, jwk_dict)."""
    DEV_KEYS_DIR.mkdir(parents=True, exist_ok=True)
    if KEY_FILE.exists():
        pem_data = KEY_FILE.read_bytes()
        private_key = serialization.load_pem_private_key(pem_data, password=None)
    else:
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem_data = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        KEY_FILE.write_bytes(pem_data)
        try:
            os.chmod(KEY_FILE, 0o600)
        except OSError:
            pass

    pub = private_key.public_key().public_numbers()
    n_bytes = pub.n.to_bytes((pub.n.bit_length() + 7) // 8, byteorder="big")
    e_bytes = pub.e.to_bytes((pub.e.bit_length() + 7) // 8, byteorder="big")

    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": KEY_ID,
        "n": _b64url_encode(n_bytes),
        "e": _b64url_encode(e_bytes),
    }
    return private_key, jwk


def mint_token(
    subject: str,
    issuer: str = DEFAULT_ISSUER,
    audience: str = DEFAULT_AUDIENCE,
    lifetime_seconds: int = 1800,
    invalid_signature: bool = False,
) -> str:
    """Mint a short-lived RS256 token matching the authorization.py expectations."""
    if invalid_signature:
        # Use an ephemeral untrusted key to produce an invalid signature
        signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    else:
        signing_key, _ = load_or_create_keypair()

    now = int(time.time())
    claims = {
        "iss": issuer,
        "aud": audience,
        "sub": subject,
        "iat": now,
        "exp": now + lifetime_seconds,
    }
    token = jwt.encode(
        claims,
        signing_key,
        algorithm="RS256",
        headers={"kid": KEY_ID, "alg": "RS256"},
    )
    return token


class OIDCRequestHandler(BaseHTTPRequestHandler):
    jwk_dict: dict = {}
    issuer: str = DEFAULT_ISSUER

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/.well-known/jwks.json", "/jwks.json"):
            self._send_json(200, {"keys": [self.jwk_dict]})
        elif self.path in ("/.well-known/openid-configuration", "/openid-configuration"):
            self._send_json(
                200,
                {
                    "issuer": self.issuer,
                    "jwks_uri": f"{self.issuer}/.well-known/jwks.json",
                    "response_types_supported": ["token", "id_token"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        elif self.path == "/health":
            self._send_json(200, {"status": "healthy", "service": "dev-oidc-server"})
        else:
            self._send_json(404, {"error": "Not found"})

    def log_message(self, format, *args):
        # Keep server output clean
        sys.stderr.write(f"[OIDC Mock] {args[0]} {args[1]}\n")


def run_server(port: int = DEFAULT_PORT, issuer: str = DEFAULT_ISSUER):
    _, jwk = load_or_create_keypair()
    OIDCRequestHandler.jwk_dict = jwk
    OIDCRequestHandler.issuer = issuer

    server = HTTPServer(("127.0.0.1", port), OIDCRequestHandler)
    print("=" * 70)
    print(f"  LOCAL OIDC & JWKS SERVER RUNNING")
    print("=" * 70)
    print(f"[*] Serving on: http://127.0.0.1:{port}")
    print(f"[*] JWKS Endpoint: http://127.0.0.1:{port}/.well-known/jwks.json")
    print(f"[*] Issuer: {issuer}")
    print(f"[*] Key ID: {KEY_ID}")
    print("\nPress Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local OIDC server...")
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Local OIDC development identity provider.")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Serve command
    serve_parser = subparsers.add_parser("serve", help="Start the mock JWKS HTTP server")
    serve_parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Port to listen on (default 8081)")
    serve_parser.add_argument("--issuer", default=DEFAULT_ISSUER, help="OIDC Issuer URI")

    # Token command
    token_parser = subparsers.add_parser("token", help="Mint a signed RS256 bearer token")
    token_parser.add_argument("--role", choices=list(ROLE_SUBJECTS.keys()), help="Target test role alias")
    token_parser.add_argument("--sub", help="Explicit subject URI/email")
    token_parser.add_argument("--issuer", default=DEFAULT_ISSUER, help="OIDC Issuer URI")
    token_parser.add_argument("--aud", default=DEFAULT_AUDIENCE, help="OIDC Audience")
    token_parser.add_argument("--invalid-sig", action="store_true", help="Mint with an untrusted signing key")

    args = parser.parse_args()

    if args.command == "serve" or args.command is None:
        port = getattr(args, "port", DEFAULT_PORT)
        issuer = getattr(args, "issuer", DEFAULT_ISSUER)
        run_server(port, issuer)
    elif args.command == "token":
        if args.sub:
            subject = args.sub
        elif args.role:
            subject = ROLE_SUBJECTS[args.role]
        else:
            subject = ROLE_SUBJECTS["admin"]

        token = mint_token(
            subject=subject,
            issuer=args.issuer,
            audience=args.aud,
            invalid_signature=args.invalid_sig,
        )
        print(token)


if __name__ == "__main__":
    main()
