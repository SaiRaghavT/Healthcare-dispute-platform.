BEGIN;

CREATE TABLE IF NOT EXISTS workflow_executions (
    id UUID PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    dispute_id TEXT REFERENCES disputes(id) ON DELETE SET NULL,
    current_stage TEXT NOT NULL DEFAULT 'PY-01',
    overall_status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (overall_status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED')),
    agent_status JSONB NOT NULL DEFAULT '{"PY-01":"PENDING","PY-02":"PENDING","PY-03":"PENDING","PY-04":"PENDING"}'::jsonb,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error_details JSONB NOT NULL DEFAULT '[]'::jsonb,
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    recovery_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED'
        CHECK (recovery_status IN ('NOT_REQUIRED', 'RECOVERING', 'RECOVERED', 'BLOCKED')),
    intake_payload BYTEA NOT NULL,
    document_extension TEXT NOT NULL,
    document_content BYTEA NOT NULL,
    workflow_state BYTEA NOT NULL,
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE disputes
    ADD COLUMN IF NOT EXISTS workflow_execution_id UUID
    REFERENCES workflow_executions(id) ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_disputes_workflow_execution
    ON disputes (workflow_execution_id)
    WHERE workflow_execution_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_workflow_executions_status_updated
    ON workflow_executions (overall_status, updated_at);

CREATE TABLE IF NOT EXISTS workflow_execution_events (
    id BIGSERIAL PRIMARY KEY,
    workflow_id UUID NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_workflow_execution_events_history
    ON workflow_execution_events (workflow_id, created_at);

COMMIT;
