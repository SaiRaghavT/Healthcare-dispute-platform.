BEGIN;

-- 010: Additive workflow state for Provider Agreement closure, 30-day Negotiation
-- deadlines, 4-day IDR Selection, EOB submission, judgment payment tracking, and
-- tenant-scoped CRM notifications.

ALTER TABLE claims
    DROP CONSTRAINT IF EXISTS claims_status_check,
    ADD CONSTRAINT claims_status_check CHECK (
        status IN (
            'SUBMITTED',
            'VALIDATED',
            'ADJUDICATED',
            'PAYMENT_PROCESSED',
            'REMITTANCE_GENERATED',
            'CLOSED_AGREED'
        )
    ),
    ADD COLUMN IF NOT EXISTS provider_decision TEXT,
    ADD COLUMN IF NOT EXISTS provider_decision_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS provider_decision_by TEXT;

ALTER TABLE crm_dispute_cases
    ADD COLUMN IF NOT EXISTS handed_over BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS handed_over_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS handed_over_by TEXT,
    ADD COLUMN IF NOT EXISTS negotiation_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS negotiation_deadline_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS negotiation_completed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS idr_selection_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS idr_selection_deadline_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS idr_selected_entity TEXT,
    ADD COLUMN IF NOT EXISTS idr_selected_by TEXT,
    ADD COLUMN IF NOT EXISTS idr_selected_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS eob_submitted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS eob_submitted_by TEXT,
    ADD COLUMN IF NOT EXISTS eob_document_ref TEXT,
    ADD COLUMN IF NOT EXISTS eob_submission_status TEXT NOT NULL DEFAULT 'NOT_SUBMITTED',
    ADD COLUMN IF NOT EXISTS payment_status TEXT NOT NULL DEFAULT 'NOT_APPLICABLE',
    ADD COLUMN IF NOT EXISTS payment_reference TEXT,
    ADD COLUMN IF NOT EXISTS payment_amount NUMERIC(14,2),
    ADD COLUMN IF NOT EXISTS payment_processed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS remittance_reference TEXT;

ALTER TABLE crm_dispute_cases
    DROP CONSTRAINT IF EXISTS crm_dispute_cases_idr_status_check,
    ADD CONSTRAINT crm_dispute_cases_idr_status_check CHECK (
        idr_status IN (
            'NOT_REQUIRED',
            'READINESS_PENDING',
            'READY_FOR_AUTHORIZATION',
            'AUTHORIZED',
            'IDR_SELECTION',
            'EOB_SUBMITTED',
            'SUBMITTED',
            'DETERMINATION_RECORDED',
            'CLOSED'
        )
    );

CREATE TABLE IF NOT EXISTS crm_notifications (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    case_id UUID REFERENCES crm_dispute_cases(id) ON DELETE CASCADE,
    dispute_id TEXT NOT NULL REFERENCES disputes(id) ON DELETE CASCADE,
    notification_type TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'UNREAD'
        CHECK (status IN ('UNREAD', 'ACKNOWLEDGED', 'RESOLVED')),
    acknowledged_by TEXT,
    acknowledged_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_crm_notifications_tenant_created
    ON crm_notifications (organization_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_crm_notifications_dispute
    ON crm_notifications (organization_id, dispute_id, created_at DESC);

COMMIT;
