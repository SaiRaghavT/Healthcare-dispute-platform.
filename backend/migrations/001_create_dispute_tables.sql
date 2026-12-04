BEGIN;

CREATE TABLE disputes (
    id TEXT PRIMARY KEY,
    claim_id TEXT,
    provider TEXT,
    member TEXT,

    service_date DATE,
    received_date DATE,
    deadline DATE,

    assigned_user TEXT,
    amount NUMERIC(14,2),
    billed_amount NUMERIC(14,2),
    allowed_amount NUMERIC(14,2),
    paid_amount NUMERIC(14,2),
    adjustments NUMERIC(14,2),
    member_responsibility NUMERIC(14,2),

    reason TEXT,
    current_stage TEXT NOT NULL,
    status TEXT NOT NULL,
    priority TEXT,

    claim_type TEXT,
    place_of_service TEXT,
    claim_review_complete BOOLEAN NOT NULL DEFAULT FALSE,
    claim JSONB NOT NULL DEFAULT '{}'::jsonb,

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_dispute_amount_nonnegative CHECK (
        (amount IS NULL OR amount >= 0) AND
        (billed_amount IS NULL OR billed_amount >= 0) AND
        (allowed_amount IS NULL OR allowed_amount >= 0) AND
        (paid_amount IS NULL OR paid_amount >= 0) AND
        (adjustments IS NULL OR adjustments >= 0) AND
        (member_responsibility IS NULL OR member_responsibility >= 0)
    )
);

CREATE INDEX idx_disputes_claim_id
    ON disputes (claim_id);

CREATE INDEX idx_disputes_status
    ON disputes (status);

CREATE INDEX idx_disputes_stage
    ON disputes (current_stage);

CREATE INDEX idx_disputes_duplicate_lookup
    ON disputes (
        LOWER(BTRIM(claim_id)),
        LOWER(BTRIM(provider)),
        LOWER(BTRIM(member)),
        service_date
    );

CREATE TABLE dispute_audit_history (
    id BIGSERIAL PRIMARY KEY,
    dispute_id TEXT NOT NULL REFERENCES disputes(id) ON DELETE CASCADE,

    event_date DATE NOT NULL,
    event_timestamp TIMESTAMPTZ NOT NULL,
    action TEXT NOT NULL,
    user_name TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_dispute_audit_history_dispute_id
    ON dispute_audit_history (dispute_id);

COMMIT;