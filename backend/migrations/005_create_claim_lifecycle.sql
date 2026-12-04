BEGIN;

-- Additive claim lifecycle tables. Existing disputes and workflow rows are untouched.
CREATE TABLE IF NOT EXISTS claims (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    claim_number TEXT NOT NULL,
    provider_name TEXT NOT NULL,
    provider_npi TEXT NOT NULL CHECK (provider_npi ~ '^\d{10}$'),
    member_id TEXT NOT NULL,
    service_date DATE NOT NULL,
    claim_type TEXT NOT NULL CHECK (claim_type IN ('PROFESSIONAL', 'INSTITUTIONAL', 'OTHER')),
    status TEXT NOT NULL CHECK (status IN ('SUBMITTED', 'VALIDATED', 'ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED')),
    total_billed NUMERIC(14,2) NOT NULL CHECK (total_billed >= 0),
    payload JSONB NOT NULL,
    submitted_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (organization_id, claim_number)
);

CREATE TABLE IF NOT EXISTS claim_adjudications (
    id UUID PRIMARY KEY,
    claim_id UUID NOT NULL REFERENCES claims(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    decisions JSONB NOT NULL,
    total_allowed NUMERIC(14,2) NOT NULL CHECK (total_allowed >= 0),
    member_responsibility NUMERIC(14,2) NOT NULL CHECK (member_responsibility >= 0),
    payer_amount NUMERIC(14,2) NOT NULL CHECK (payer_amount >= 0),
    reviewer_note TEXT,
    actor_subject TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (claim_id)
);

CREATE TABLE IF NOT EXISTS simulated_claim_payments (
    id UUID PRIMARY KEY,
    claim_id UUID NOT NULL REFERENCES claims(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    adjudication_id UUID NOT NULL REFERENCES claim_adjudications(id),
    simulation_reference TEXT NOT NULL UNIQUE,
    amount NUMERIC(14,2) NOT NULL CHECK (amount >= 0),
    status TEXT NOT NULL CHECK (status = 'SIMULATED'),
    actor_subject TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (claim_id)
);

CREATE TABLE IF NOT EXISTS claim_remittances (
    id UUID PRIMARY KEY,
    claim_id UUID NOT NULL REFERENCES claims(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    payment_id UUID NOT NULL REFERENCES simulated_claim_payments(id),
    format TEXT NOT NULL CHECK (format = 'SIMULATED_835_SUMMARY'),
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (payment_id),
    UNIQUE (claim_id)
);

CREATE TABLE IF NOT EXISTS claim_lifecycle_events (
    id BIGSERIAL PRIMARY KEY,
    claim_id UUID NOT NULL REFERENCES claims(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    agent_id TEXT NOT NULL CHECK (agent_id IN ('CL-01', 'CL-02', 'CL-03', 'PROVIDER')),
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor_subject TEXT NOT NULL,
    event_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (claim_id, agent_id, to_status)
);

CREATE TABLE IF NOT EXISTS claim_workflow_executions (
    id UUID PRIMARY KEY,
    claim_id UUID NOT NULL UNIQUE REFERENCES claims(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    current_stage TEXT NOT NULL,
    overall_status TEXT NOT NULL CHECK (overall_status IN ('RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED')),
    agent_status JSONB NOT NULL,
    workflow_state BYTEA NOT NULL,
    version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE disputes
    ADD COLUMN IF NOT EXISTS claim_record_id UUID REFERENCES claims(id);

CREATE INDEX IF NOT EXISTS idx_claims_tenant_status_created
    ON claims (organization_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_claim_events_tenant_claim
    ON claim_lifecycle_events (organization_id, claim_id, created_at);
CREATE INDEX IF NOT EXISTS idx_claim_payments_tenant_created
    ON simulated_claim_payments (organization_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_claim_remittances_tenant_created
    ON claim_remittances (organization_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_disputes_claim_record
    ON disputes (organization_id, claim_record_id)
    WHERE claim_record_id IS NOT NULL;

COMMIT;
