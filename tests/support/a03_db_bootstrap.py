"""
Dedicated prerequisite bootstrap helper for isolated A03 PostgreSQL tests.

Idempotently provisions the minimal required A01 parent tables and the canonical
pre-0006 legacy app_user directory table required by the Alembic migration chain.
Operates exclusively on verified disposable test database targets.
"""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection


def bootstrap_a03_prerequisites(conn: Connection) -> list[str]:
    """
    Ensure all prerequisite tables required prior to running Alembic migrations exist.
    
    Returns the list of tables that were newly created during this invocation.
    """
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names(schema="public"))
    created: list[str] = []

    # 1. Organization
    if "organization" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.organization (
                    organization_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    organization_name VARCHAR NOT NULL,
                    organization_type VARCHAR NOT NULL,
                    CONSTRAINT uq_organization_id_type UNIQUE (organization_id, organization_type)
                );
                """
            )
        )
        created.append("organization")

    # 2. Patient
    if "patient" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.patient (
                    patient_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    external_patient_id VARCHAR
                );
                """
            )
        )
        created.append("patient")

    # 3. Dispute case
    if "dispute_case" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.dispute_case (
                    dispute_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    organization_id UUID NOT NULL REFERENCES public.organization(organization_id),
                    opposing_organization_id UUID,
                    dispute_reference VARCHAR NOT NULL UNIQUE,
                    dispute_type VARCHAR NOT NULL,
                    workflow_side VARCHAR NOT NULL,
                    title VARCHAR NOT NULL,
                    status VARCHAR NOT NULL DEFAULT 'DRAFT',
                    organization_type VARCHAR NOT NULL
                );
                """
            )
        )
        created.append("dispute_case")

    # 4. Dispute claim
    if "dispute_claim" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.dispute_claim (
                    dispute_claim_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    dispute_id UUID NOT NULL REFERENCES public.dispute_case(dispute_id),
                    claim_number VARCHAR NOT NULL,
                    claim_type VARCHAR,
                    claim_status VARCHAR,
                    patient_reference VARCHAR,
                    payer_claim_identifier VARCHAR,
                    claim_received_date DATE,
                    claim_created_date DATE,
                    billed_amount NUMERIC,
                    allowed_amount NUMERIC,
                    paid_amount NUMERIC,
                    currency CHAR(3) DEFAULT 'USD',
                    fhir_claim_id VARCHAR,
                    source_system VARCHAR DEFAULT 'DEMO',
                    raw_source JSONB DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    patient_id UUID REFERENCES public.patient(patient_id),
                    CONSTRAINT uq_claim_id_dispute UNIQUE (dispute_claim_id, dispute_id)
                );
                """
            )
        )
        created.append("dispute_claim")

    # 5. Dispute line item
    if "dispute_line_item" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.dispute_line_item (
                    line_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    dispute_claim_id UUID NOT NULL,
                    line_number INT NOT NULL,
                    service_code_system VARCHAR,
                    service_code VARCHAR,
                    service_description TEXT,
                    modifiers TEXT[],
                    place_of_service VARCHAR,
                    service_date DATE,
                    units NUMERIC DEFAULT 1,
                    billed_amount NUMERIC,
                    allowed_amount NUMERIC,
                    paid_amount NUMERIC,
                    disputed_amount NUMERIC,
                    currency CHAR(3) DEFAULT 'USD',
                    fhir_item_sequence INT,
                    source_system VARCHAR DEFAULT 'DEMO',
                    raw_source JSONB DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    dispute_id UUID NOT NULL,
                    CONSTRAINT fk_line_item_claim_dispute
                        FOREIGN KEY (dispute_claim_id, dispute_id)
                        REFERENCES public.dispute_claim(dispute_claim_id, dispute_id),
                    CONSTRAINT uq_line_item_dispute_claim_line UNIQUE (dispute_claim_id, line_number)
                );
                """
            )
        )
        created.append("dispute_line_item")

    # 6. Claim intake
    if "claim_intake" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.claim_intake (
                    intake_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    source_system VARCHAR NOT NULL,
                    source_claim_id VARCHAR NOT NULL,
                    claim_type VARCHAR,
                    claim_status VARCHAR,
                    claim_created_date DATE,
                    claim_received_date TIMESTAMPTZ NOT NULL DEFAULT now(),
                    patient_id UUID REFERENCES public.patient(patient_id),
                    provider_organization_id UUID REFERENCES public.organization(organization_id),
                    payer_organization_id UUID REFERENCES public.organization(organization_id),
                    target_dispute_id UUID REFERENCES public.dispute_case(dispute_id),
                    date_of_service DATE,
                    billed_amount NUMERIC,
                    allowed_amount NUMERIC,
                    paid_amount NUMERIC,
                    currency VARCHAR,
                    intake_status VARCHAR NOT NULL DEFAULT 'RECEIVED',
                    validation_result JSONB,
                    duplicate_result JSONB,
                    raw_source JSONB NOT NULL DEFAULT '{}'::jsonb,
                    linked_dispute_claim_id UUID,
                    linked_dispute_id UUID,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    CONSTRAINT uq_claim_intake_id_provider UNIQUE (intake_id, provider_organization_id)
                );
                """
            )
        )
        created.append("claim_intake")

    # 7. Claim intake line
    if "claim_intake_line" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.claim_intake_line (
                    intake_line_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    intake_id UUID NOT NULL REFERENCES public.claim_intake(intake_id) ON DELETE CASCADE,
                    line_number INT NOT NULL,
                    service_code_system VARCHAR,
                    service_code VARCHAR,
                    description TEXT,
                    service_date DATE,
                    units NUMERIC,
                    source_net_amount NUMERIC,
                    currency VARCHAR,
                    linked_dispute_line_item_id UUID REFERENCES public.dispute_line_item(line_item_id),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    CONSTRAINT uq_claim_intake_line_number UNIQUE (intake_id, line_number)
                );
                """
            )
        )
        created.append("claim_intake_line")

    # 8. Claim adjustment
    if "claim_adjustment" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.claim_adjustment (
                    adjustment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    dispute_claim_id UUID NOT NULL,
                    dispute_id UUID NOT NULL,
                    group_code VARCHAR NOT NULL,
                    reason_code VARCHAR NOT NULL,
                    adjustment_amount NUMERIC NOT NULL CHECK (adjustment_amount >= 0),
                    source_system VARCHAR DEFAULT 'CLAIM_ADJUDICATION',
                    source_reference VARCHAR,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                    CONSTRAINT fk_claim_adjustment_claim
                        FOREIGN KEY (dispute_claim_id, dispute_id)
                        REFERENCES public.dispute_claim(dispute_claim_id, dispute_id)
                );
                """
            )
        )
        created.append("claim_adjustment")

    # 9. PUF benchmark record
    if "puf_benchmark_record" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.puf_benchmark_record (
                    record_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    dataset_type VARCHAR NOT NULL,
                    dimensions JSONB NOT NULL DEFAULT '{}'::jsonb,
                    metrics JSONB NOT NULL DEFAULT '{}'::jsonb
                );
                """
            )
        )
        created.append("puf_benchmark_record")

    # 10. Canonical pre-0006 AppUser legacy table
    if "app_user" not in existing_tables:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS public.app_user (
                    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    email VARCHAR NOT NULL,
                    full_name VARCHAR NOT NULL,
                    password_hash TEXT,
                    is_active BOOLEAN NOT NULL DEFAULT true,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_login_at TIMESTAMPTZ
                );
                """
            )
        )
        created.append("app_user")

    return created

