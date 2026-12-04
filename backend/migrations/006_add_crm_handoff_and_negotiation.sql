BEGIN;

-- Additive CRM handoff and negotiation workspace tables.
-- Preserves all existing claims, disputes, and workflow_executions rows.

CREATE TABLE IF NOT EXISTS crm_dispute_cases (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    dispute_id TEXT NOT NULL UNIQUE REFERENCES disputes(id) ON DELETE CASCADE,
    claim_record_id UUID REFERENCES claims(id) ON DELETE SET NULL,
    claim_number TEXT,
    provider_name TEXT,
    payer_name TEXT NOT NULL,
    workflow_execution_id UUID REFERENCES workflow_executions(id) ON DELETE SET NULL,
    handoff_schema_version TEXT NOT NULL DEFAULT '1.0.0',
    handoff_status TEXT NOT NULL DEFAULT 'REGISTERED',
    handoff_payload BYTEA NOT NULL,
    source_event TEXT NOT NULL,
    last_handoff_idempotency_key TEXT,
    py_agent_status JSONB NOT NULL DEFAULT '{}'::jsonb,
    negotiation_status TEXT NOT NULL DEFAULT 'NOT_STARTED'
        CHECK (negotiation_status IN (
            'NOT_STARTED',
            'OPEN',
            'COUNTEROFFER_PENDING',
            'AGREEMENT_REACHED',
            'FAILED',
            'CLOSED'
        )),
    idr_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED'
        CHECK (idr_status IN (
            'NOT_REQUIRED',
            'READINESS_PENDING',
            'READY_FOR_AUTHORIZATION',
            'AUTHORIZED',
            'SUBMITTED',
            'DETERMINATION_RECORDED',
            'CLOSED'
        )),
    settlement_amount NUMERIC(14,2) CHECK (settlement_amount IS NULL OR settlement_amount >= 0),
    settlement_terms TEXT,
    settlement_approved_by TEXT,
    settlement_approved_at TIMESTAMPTZ,
    settlement_fulfillment_status TEXT NOT NULL DEFAULT 'NOT_APPLICABLE'
        CHECK (settlement_fulfillment_status IN ('NOT_APPLICABLE', 'PENDING', 'FULFILLED')),
    settlement_fulfillment_reference TEXT,
    settlement_fulfilled_at TIMESTAMPTZ,
    idr_authorized_by TEXT,
    idr_authorized_at TIMESTAMPTZ,
    idr_authorization_reason TEXT,
    idr_submitted_by TEXT,
    idr_submitted_at TIMESTAMPTZ,
    idr_reference TEXT,
    idr_determination_outcome TEXT,
    idr_determination_amount NUMERIC(14,2) CHECK (idr_determination_amount IS NULL OR idr_determination_amount >= 0),
    idr_determination_notes TEXT,
    idr_determination_at TIMESTAMPTZ,
    closed_by TEXT,
    closed_at TIMESTAMPTZ,
    handoff_created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    handoff_updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_crm_dispute_cases_tenant_updated
    ON crm_dispute_cases (organization_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_crm_dispute_cases_workflow
    ON crm_dispute_cases (organization_id, workflow_execution_id)
    WHERE workflow_execution_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_crm_dispute_cases_claim
    ON crm_dispute_cases (organization_id, claim_record_id)
    WHERE claim_record_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS crm_negotiation_events (
    id UUID PRIMARY KEY,
    case_id UUID NOT NULL REFERENCES crm_dispute_cases(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    dispute_id TEXT NOT NULL REFERENCES disputes(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    party TEXT NOT NULL CHECK (party IN ('PAYER', 'PROVIDER', 'REVIEWER', 'SYSTEM')),
    amount NUMERIC(14,2) CHECK (amount IS NULL OR amount >= 0),
    message TEXT,
    decision TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor_subject TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_crm_negotiation_events_case_created
    ON crm_negotiation_events (organization_id, case_id, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_crm_negotiation_events_dispute_created
    ON crm_negotiation_events (organization_id, dispute_id, created_at ASC);

COMMIT;
