#!/usr/bin/env python3
"""Bootstrap script for isolated development database (healthcare_dispute_dev_db).

MANDATORY SAFEGUARDS:
1. Validates SELECT current_database() == 'healthcare_dispute_dev_db' before ANY write.
2. Refuses to write to 'healthcare_dispute_db' or any production-named database.
3. Applies official migrations in sequence.
4. Seeds synthetic tenant organizations and test memberships for local development only.
"""

import argparse
import os
from pathlib import Path
import sys
from uuid import UUID

import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from psycopg2.extras import register_uuid
from dotenv import load_dotenv

register_uuid()

# Ensure project root is on PYTHONPATH
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

ENV_FILE = ROOT_DIR / ".env"
load_dotenv(ENV_FILE)

TARGET_DEV_DB = "healthcare_dispute_dev_db"
FORBIDDEN_DATABASES = {"healthcare_dispute_db", "healthcare_dispute_prod_db", "postgres"}

MIGRATIONS = [
    ROOT_DIR / "backend" / "migrations" / "001_create_dispute_tables.sql",
    ROOT_DIR / "backend" / "migrations" / "002_create_workflow_executions.sql",
    ROOT_DIR / "backend" / "migrations" / "003_add_workflow_observability.sql",
    ROOT_DIR / "backend" / "migrations" / "004_add_authentication_and_tenants.sql",
    ROOT_DIR / "backend" / "migrations" / "005_create_claim_lifecycle.sql",
    ROOT_DIR / "backend" / "migrations" / "006_add_crm_handoff_and_negotiation.sql",
    ROOT_DIR / "backend" / "migrations" / "007_add_dispute_embeddings.sql",
    ROOT_DIR / "backend" / "migrations" / "008_add_rule_configurations.sql",
    ROOT_DIR / "backend" / "migrations" / "009_expand_rule_onboarding_and_demo.sql",
]

DEV_ISSUER = os.getenv("OIDC_ISSUER", "http://127.0.0.1:8081")

TENANT_A_ID = UUID("11111111-1111-1111-1111-111111111111")
TENANT_B_ID = UUID("22222222-2222-2222-2222-222222222222")

SYNTHETIC_MEMBERSHIPS = [
    # Tenant A (Primary Dev Organization)
    ("admin@dev-payer.example", TENANT_A_ID, "PAYER_ADMINISTRATOR"),
    ("analyst@dev-payer.example", TENANT_A_ID, "DISPUTE_ANALYST"),
    ("reviewer@dev-payer.example", TENANT_A_ID, "REVIEWER"),
    ("auditor@dev-payer.example", TENANT_A_ID, "READ_ONLY_AUDITOR"),
    # Tenant B (Cross-Tenant Isolation Testing)
    ("admin@tenant-b.example", TENANT_B_ID, "PAYER_ADMINISTRATOR"),
]


def _get_postgres_config():
    return {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "5432")),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", ""),
    }


def ensure_database_exists():
    """Ensure healthcare_dispute_dev_db exists using maintenance db connection."""
    cfg = _get_postgres_config()
    print(f"[*] Checking database existence on {cfg['host']}:{cfg['port']}...")
    conn = psycopg2.connect(dbname="postgres", **cfg)
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TARGET_DEV_DB,))
            exists = cur.fetchone() is not None
            if not exists:
                print(f"[+] Creating isolated development database: {TARGET_DEV_DB}")
                cur.execute(f'CREATE DATABASE "{TARGET_DEV_DB}"')
            else:
                print(f"[*] Development database '{TARGET_DEV_DB}' already exists.")
    finally:
        conn.close()


def verify_active_database(cur):
    """MANDATORY SAFEGUARD: Assert that the connected database is strictly TARGET_DEV_DB."""
    cur.execute("SELECT current_database()")
    current_db = cur.fetchone()[0]
    if current_db != TARGET_DEV_DB:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION ABORT: Active database is '{current_db}', "
            f"expected '{TARGET_DEV_DB}'. Refusing any write operation!"
        )
    if current_db in FORBIDDEN_DATABASES:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION ABORT: Attempted to write to protected database '{current_db}'!"
        )
    return current_db


def apply_migrations(conn):
    """Apply migrations 001 - 009 safely to healthcare_dispute_dev_db only."""
    with conn.cursor() as cur:
        verify_active_database(cur)
        cur.execute(
            """
            SELECT
                to_regclass('organizations'),
                to_regclass('claims'),
                to_regclass('crm_dispute_cases'),
                to_regclass('dispute_embeddings'),
                to_regclass('tenant_rule_configurations'),
                EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'tenant_rule_configurations'
                      AND column_name = 'rule_origin'
                )
            """
        )
        orgs, claims_tbl, crm_cases_tbl, emb_tbl, rules_tbl, has_rule_origin = cur.fetchone()
        pending = []
        if orgs is None:
            pending = list(MIGRATIONS)
        else:
            if claims_tbl is None:
                pending.append(ROOT_DIR / "backend" / "migrations" / "005_create_claim_lifecycle.sql")
            if crm_cases_tbl is None:
                pending.append(ROOT_DIR / "backend" / "migrations" / "006_add_crm_handoff_and_negotiation.sql")
            if emb_tbl is None:
                pending.append(ROOT_DIR / "backend" / "migrations" / "007_add_dispute_embeddings.sql")
            if rules_tbl is None:
                pending.append(ROOT_DIR / "backend" / "migrations" / "008_add_rule_configurations.sql")
            if not has_rule_origin:
                pending.append(ROOT_DIR / "backend" / "migrations" / "009_expand_rule_onboarding_and_demo.sql")
        if not pending:
            print(f"[*] All migrations (001-009) already applied to {TARGET_DEV_DB}.")
            return

        print(f"[*] Applying migrations to {TARGET_DEV_DB}...")
        for migration_path in pending:
            if not migration_path.exists():
                raise FileNotFoundError(f"Migration file not found: {migration_path}")
            print(f"    - Applying {migration_path.name}")
            sql = migration_path.read_text(encoding="utf-8")
            cur.execute(sql)
    conn.commit()
    print("[+] Migrations successfully applied.")


def reset_synthetic_demo_data(conn):
    """Safely clear synthetic demo transaction rows in healthcare_dispute_dev_db only."""
    print(f"[*] Resetting synthetic demo records in {TARGET_DEV_DB}...")
    tenant_ids = [TENANT_A_ID, TENANT_B_ID]
    with conn.cursor() as cur:
        verify_active_database(cur)
        for table in (
            "rule_configuration_audit_events",
            "tenant_rule_configurations",
            "crm_negotiation_events",
            "crm_dispute_cases",
            "dispute_embeddings",
        ):
            cur.execute(f"DELETE FROM {table} WHERE organization_id = ANY(%s)", (tenant_ids,))
        cur.execute(
            "DELETE FROM workflow_execution_events WHERE workflow_id IN (SELECT id FROM workflow_executions WHERE organization_id = ANY(%s))",
            (tenant_ids,),
        )
        cur.execute("DELETE FROM workflow_executions WHERE organization_id = ANY(%s)", (tenant_ids,))
        cur.execute(
            "DELETE FROM dispute_audit_history WHERE dispute_id IN (SELECT id FROM disputes WHERE organization_id = ANY(%s))",
            (tenant_ids,),
        )
        cur.execute("DELETE FROM disputes WHERE organization_id = ANY(%s)", (tenant_ids,))
        for table in (
            "claim_remittances",
            "simulated_claim_payments",
            "claim_adjudications",
            "claim_lifecycle_events",
            "claim_workflow_executions",
            "claims",
        ):
            cur.execute(f"DELETE FROM {table} WHERE organization_id = ANY(%s)", (tenant_ids,))
    conn.commit()
    print("[+] Synthetic demo transaction records cleared; organizations and memberships preserved.")


def seed_synthetic_dev_data(conn, issuer: str):
    """Seed synthetic organizations and test identities."""
    print(f"[*] Seeding synthetic organizations and memberships for issuer '{issuer}'...")
    with conn.cursor() as cur:
        verify_active_database(cur)

        # 1. Seed Tenant Organizations
        cur.execute(
            """
            INSERT INTO organizations (id, name, active)
            VALUES (%s, %s, TRUE), (%s, %s, TRUE)
            ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, active = TRUE
            """,
            (
                str(TENANT_A_ID),
                "Synthetic Dev Health Plan Alpha",
                str(TENANT_B_ID),
                "Synthetic Dev Health Plan Beta",
            ),
        )

        # 2. Seed Memberships
        for subject, tenant_id, role in SYNTHETIC_MEMBERSHIPS:
            cur.execute(
                """
                INSERT INTO organization_memberships (issuer, subject, organization_id, role, active)
                VALUES (%s, %s, %s, %s, TRUE)
                ON CONFLICT (issuer, subject, organization_id)
                DO UPDATE SET role = EXCLUDED.role, active = TRUE, updated_at = CURRENT_TIMESTAMP
                """,
                (issuer, subject, str(tenant_id), role),
            )
            print(f"    - Seeded: {subject} -> {role} (Tenant: {tenant_id})")

    conn.commit()
    print("[+] Synthetic development organizations and memberships successfully seeded.")


def seed_active_database_memberships(conn, issuer: str, db_name: str):
    """Additively seed local OIDC dev role memberships into the configured non-production DB.

    Resolves the existing primary active demo organization (without deleting or modifying
    existing claims, disputes, workflows, or negotiation cases) and provisions Tenant B for
    cross-tenant isolation testing.
    """
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    if app_env == "production" or "prod" in db_name.lower():
        raise RuntimeError(
            f"SAFETY ABORT: Refusing to seed local OIDC test identities into '{db_name}' (APP_ENV={app_env})."
        )

    print(f"[*] Additively seeding local OIDC dev memberships in '{db_name}' for issuer '{issuer}'...")
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('organizations'), to_regclass('organization_memberships')")
        orgs_tbl, mems_tbl = cur.fetchone()
        if orgs_tbl is None or mems_tbl is None:
            raise RuntimeError(
                f"Database '{db_name}' is missing organizations/organization_memberships tables (apply migrations 001-009 first)."
            )

        # Prefer existing primary demo org ('Synthetic PY Pre-IDR Verification'), or first active non-E2E org.
        cur.execute(
            """
            SELECT id, name
            FROM organizations
            WHERE active = TRUE
              AND name NOT LIKE 'CLAIM_LIFECYCLE_E2E_%%'
              AND name NOT LIKE 'CRM_BROWSER_E2E_%%'
              AND name NOT LIKE 'P6_AUDIT_%%'
              AND id <> %s
            ORDER BY (name = 'Synthetic PY Pre-IDR Verification') DESC, created_at ASC
            LIMIT 1
            """,
            (TENANT_B_ID,),
        )
        primary_row = cur.fetchone()
        if primary_row is None:
            primary_org_id = TENANT_A_ID
            primary_org_name = "Synthetic Dev Health Plan Alpha"
            cur.execute(
                """
                INSERT INTO organizations (id, name, active)
                VALUES (%s, %s, TRUE)
                ON CONFLICT (id) DO UPDATE SET active = TRUE
                """,
                (primary_org_id, primary_org_name),
            )
        else:
            primary_org_id, primary_org_name = primary_row

        # Ensure an isolated secondary tenant exists for tenant_b testing.
        cur.execute(
            """
            INSERT INTO organizations (id, name, active)
            VALUES (%s, %s, TRUE)
            ON CONFLICT (id) DO UPDATE SET active = TRUE
            """,
            (TENANT_B_ID, "Synthetic Dev Health Plan Beta"),
        )

        role_subjects = [
            ("admin@dev-payer.example", primary_org_id, "PAYER_ADMINISTRATOR"),
            ("analyst@dev-payer.example", primary_org_id, "DISPUTE_ANALYST"),
            ("reviewer@dev-payer.example", primary_org_id, "REVIEWER"),
            ("auditor@dev-payer.example", primary_org_id, "READ_ONLY_AUDITOR"),
            ("admin@tenant-b.example", TENANT_B_ID, "PAYER_ADMINISTRATOR"),
        ]
        for subject, org_id, role in role_subjects:
            cur.execute(
                """
                INSERT INTO organization_memberships (issuer, subject, organization_id, role, active)
                VALUES (%s, %s, %s, %s, TRUE)
                ON CONFLICT (issuer, subject, organization_id)
                DO UPDATE SET role = EXCLUDED.role, active = TRUE, updated_at = CURRENT_TIMESTAMP
                """,
                (issuer, subject, org_id, role),
            )
            org_label = primary_org_name if org_id == primary_org_id else "Synthetic Dev Health Plan Beta"
            print(f"    - Seeded: {subject} -> {role} (Org: {org_label} [{org_id}])")

    conn.commit()
    print(f"[+] Active non-production memberships ready in '{db_name}' (existing demo records preserved).")


def main():
    parser = argparse.ArgumentParser(description="Bootstrap isolated development database.")
    parser.add_argument(
        "--target-db",
        default=TARGET_DEV_DB,
        help="Target database name (must be healthcare_dispute_dev_db)",
    )
    parser.add_argument(
        "--issuer",
        default=DEV_ISSUER,
        help="OIDC issuer URL (default: http://127.0.0.1:8081)",
    )
    parser.add_argument(
        "--reset-demo-data",
        action="store_true",
        help="Safely delete synthetic demo transaction rows in healthcare_dispute_dev_db and re-seed memberships.",
    )
    parser.add_argument(
        "--seed-active-db",
        action="store_true",
        help="Additively seed local OIDC dev memberships into DB_NAME from .env without modifying existing demo data.",
    )
    args = parser.parse_args()

    if args.seed_active_db:
        if args.reset_demo_data:
            print("ERROR: --reset-demo-data cannot be combined with --seed-active-db.")
            sys.exit(1)
        active_db = os.getenv("DB_NAME", TARGET_DEV_DB).strip() or TARGET_DEV_DB
        cfg = _get_postgres_config()
        print("=" * 70)
        print(f"  ADDITIVE LOCAL OIDC MEMBERSHIP SEED: {active_db}")
        print("=" * 70)
        conn = psycopg2.connect(dbname=active_db, **cfg)
        try:
            seed_active_database_memberships(conn, args.issuer, active_db)
        finally:
            conn.close()
        return

    if args.target_db != TARGET_DEV_DB:
        print(f"ERROR: Target database must be '{TARGET_DEV_DB}' for safety reasons.")
        sys.exit(1)

    print("=" * 70)
    print("  SAFE LOCAL DEV DATABASE SETUP: healthcare_dispute_dev_db")
    print("=" * 70)

    # 1. Create database if not exists
    ensure_database_exists()

    # 2. Connect directly to healthcare_dispute_dev_db
    cfg = _get_postgres_config()
    print(f"[*] Connecting to {TARGET_DEV_DB}...")
    conn = psycopg2.connect(dbname=TARGET_DEV_DB, **cfg)
    try:
        # 3. Apply migrations with safety checks
        apply_migrations(conn)

        # 4. Optional synthetic demo transaction reset
        if args.reset_demo_data:
            reset_synthetic_demo_data(conn)

        # 5. Seed synthetic test data with safety checks
        seed_synthetic_dev_data(conn, args.issuer)

        print("\n[SUCCESS] Development database is fully configured and ready for local testing.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
