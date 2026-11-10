BEGIN;

ALTER TABLE workflow_executions
    ADD COLUMN IF NOT EXISTS trace_id TEXT;

ALTER TABLE workflow_execution_events
    ADD COLUMN IF NOT EXISTS duration_ms INTEGER
    CHECK (duration_ms IS NULL OR duration_ms >= 0);

COMMIT;
