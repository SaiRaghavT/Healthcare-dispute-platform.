#!/usr/bin/env python3
"""Create independent local development accounts for Pre-IDR Engine and Payer CRM.

Generates cryptographically random passwords, stores only Argon2id hashes in
the gitignored ``dev_credentials.json`` file, and provisions app-scoped
organization memberships in PostgreSQL (no Platform Admin account).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import string
import sys

from argon2 import PasswordHasher

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.core.database import get_db_connection
from scripts.dev_oidc_server import DEFAULT_ISSUER

DEFAULT_CREDENTIALS_PATH = ROOT_DIR / "dev_credentials.json"
DEFAULT_LOCAL_PLAINTEXT_PATH = ROOT_DIR / ".dev_keys" / "local_dev_credentials.json"
_PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*-_"


def _generate_secure_password(length: int = 20) -> str:
    while True:
        pwd = "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))
        if (
            any(c.islower() for c in pwd)
            and any(c.isupper() for c in pwd)
            and any(c.isdigit() for c in pwd)
            and any(c in "!@#$%^&*-_" for c in pwd)
        ):
            return pwd


def provision_dev_accounts(
    credentials_path: Path | None = None,
    plaintext_path: Path | None = DEFAULT_LOCAL_PLAINTEXT_PATH,
) -> dict[str, dict[str, object]]:
    target_path = credentials_path or Path(os.getenv("DEV_CREDENTIALS_FILE", str(DEFAULT_CREDENTIALS_PATH)))
    ph = PasswordHasher()

    preidr_password = _generate_secure_password()
    crm_password = _generate_secure_password()

    accounts_payload = {
        "preidr_admin": {
            "app": "preidr",
            "subject": "preidr_admin@dev-payer.example",
            "role": "DISPUTE_ANALYST",
            "permissions": ["app:preidr"],
            "password_hash": ph.hash(preidr_password),
        },
        "crm_admin": {
            "app": "crm",
            "subject": "crm_admin@dev-payer.example",
            "role": "REVIEWER",
            "permissions": ["app:crm"],
            "password_hash": ph.hash(crm_password),
        },
    }

    target_path.write_text(json.dumps(accounts_payload, indent=2) + "\n", encoding="utf-8")

    issuer = os.getenv("OIDC_ISSUER", DEFAULT_ISSUER).strip() or DEFAULT_ISSUER
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM organizations WHERE active = TRUE ORDER BY created_at ASC LIMIT 1")
            row = cur.fetchone()
            if not row:
                raise RuntimeError("No active organization found in PostgreSQL. Run scripts/setup_dev_database.py first.")
            org_id = row[0]
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dev_local_accounts (
                    username TEXT PRIMARY KEY,
                    app TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    role TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            for username, entry in accounts_payload.items():
                cur.execute(
                    """
                    INSERT INTO organization_memberships (issuer, subject, organization_id, role, active)
                    VALUES (%s, %s, %s, %s, TRUE)
                    ON CONFLICT (issuer, subject, organization_id) DO UPDATE
                    SET role = EXCLUDED.role,
                        active = TRUE,
                        updated_at = NOW()
                    """,
                    (issuer, entry["subject"], org_id, entry["role"]),
                )
                cur.execute(
                    """
                    INSERT INTO dev_local_accounts (username, app, subject, role, password_hash, updated_at)
                    VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                    ON CONFLICT (username) DO UPDATE
                    SET app = EXCLUDED.app,
                        subject = EXCLUDED.subject,
                        role = EXCLUDED.role,
                        password_hash = EXCLUDED.password_hash,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (username, entry["app"], entry["subject"], entry["role"], entry["password_hash"]),
                )
        conn.commit()
    finally:
        conn.close()

    issued = {
        "preidr_admin": {
            "username": "preidr_admin",
            "password": preidr_password,
            "app": "preidr",
            "permissions": ["app:preidr"],
            "role": "DISPUTE_ANALYST",
        },
        "crm_admin": {
            "username": "crm_admin",
            "password": crm_password,
            "app": "crm",
            "permissions": ["app:crm"],
            "role": "REVIEWER",
        },
    }

    if plaintext_path is not None:
        plaintext_path.parent.mkdir(parents=True, exist_ok=True)
        plaintext_path.write_text(json.dumps(issued, indent=2) + "\n", encoding="utf-8")

    return issued


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision or reset separate Pre-IDR and CRM dev accounts.")
    parser.add_argument("--reset", action="store_true", help="Regenerate new passwords for preidr_admin and crm_admin.")
    args = parser.parse_args()
    issued = provision_dev_accounts()
    action = "Regenerated" if args.reset else "Provisioned"
    print(f"{action} separate Argon2id local development accounts (hashes stored in dev_credentials.json & PostgreSQL):")
    print(f"Usable plaintext credentials saved to gitignored file: {DEFAULT_LOCAL_PLAINTEXT_PATH}")
    for acct in issued.values():
        print(
            f"  username={acct['username']} | password={acct['password']} "
            f"| app={acct['app']} | permissions={','.join(acct['permissions'])} | role={acct['role']}"
        )


if __name__ == "__main__":
    main()
