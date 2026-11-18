"""Securely provision the initial ADMIN after the reviewed migration is applied.

Invoke explicitly with: python -m backend.app.auth.bootstrap_admin
This module is never run by application startup.
"""

from __future__ import annotations

import getpass
import sys

from backend.app.core.database import get_session_factory
from backend.app.core.human_auth import bootstrap_first_admin, normalize_email


def main() -> int:
    try:
        email = normalize_email(input("Administrator email: "))
        display_name = input("Administrator display name: ").strip()
        if not display_name or len(display_name) > 200:
            raise ValueError("Display name must contain 1 to 200 characters.")
        password = getpass.getpass("Administrator password: ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            raise ValueError("Passwords do not match.")
        with get_session_factory()() as db:
            user_id = bootstrap_first_admin(db, email, display_name, password)
        print(f"Initial administrator provisioned (user ID: {user_id}).")
        return 0
    except (ValueError, RuntimeError) as exc:
        print(f"Administrator bootstrap refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
