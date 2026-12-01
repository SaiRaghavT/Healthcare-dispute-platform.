-- Additive, isolated schema for the Pre-IDR Payer Engine.
-- Run only after reviewing the target database's existing schema.
CREATE SCHEMA IF NOT EXISTS pre_idr_payer;

CREATE TABLE IF NOT EXISTS pre_idr_payer.disputes (
    id UUID PRIMARY KEY,
    reference VARCHAR(40) NOT NULL UNIQUE,
    claim_number VARCHAR(50) NOT NULL,
    provider VARCHAR(180) NOT NULL,
    payer VARCHAR(180) NOT NULL DEFAULT 'Northstar Health Plan',
    service_date DATE NOT NULL,
    billed_amount NUMERIC(12,2) NOT NULL,
    paid_amount NUMERIC(12,2) NOT NULL,
    disputed_amount NUMERIC(12,2) NOT NULL,
    qpa NUMERIC(12,2),
    status VARCHAR(40) NOT NULL DEFAULT 'Intake',
    eligibility_status VARCHAR(40) NOT NULL DEFAULT 'Pending review',
    priority VARCHAR(20) NOT NULL DEFAULT 'Medium',
    analyst VARCHAR(120) NOT NULL DEFAULT 'Unassigned',
    deadline DATE,
    source_system VARCHAR(60) NOT NULL DEFAULT 'pre-idr-payer',
    external_crm_case_id VARCHAR(100),
    demo_data BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    notes TEXT
);
CREATE INDEX IF NOT EXISTS ix_pre_idr_payer_disputes_reference ON pre_idr_payer.disputes(reference);
CREATE INDEX IF NOT EXISTS ix_pre_idr_payer_disputes_claim_number ON pre_idr_payer.disputes(claim_number);
CREATE INDEX IF NOT EXISTS ix_pre_idr_payer_disputes_provider ON pre_idr_payer.disputes(provider);
CREATE INDEX IF NOT EXISTS ix_pre_idr_payer_disputes_service_date ON pre_idr_payer.disputes(service_date);
