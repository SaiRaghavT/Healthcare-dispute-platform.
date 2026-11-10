BEGIN;

CREATE TABLE organizations (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE organization_memberships (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (
        role IN (
            'PAYER_ADMINISTRATOR',
            'DISPUTE_ANALYST',
            'REVIEWER',
            'READ_ONLY_AUDITOR'
        )
    ),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (issuer, subject, organization_id)
);

ALTER TABLE disputes
    ADD COLUMN organization_id UUID REFERENCES organizations(id);

ALTER TABLE workflow_executions
    ADD COLUMN organization_id UUID REFERENCES organizations(id);

ALTER TABLE workflow_executions
    DROP CONSTRAINT IF EXISTS workflow_executions_idempotency_key_key;

CREATE UNIQUE INDEX idx_workflow_execution_tenant_idempotency
    ON workflow_executions (organization_id, idempotency_key);

CREATE INDEX idx_disputes_organization_id ON disputes (organization_id);
CREATE INDEX idx_workflow_executions_organization_id
    ON workflow_executions (organization_id);
CREATE INDEX idx_memberships_subject ON organization_memberships (issuer, subject, active);

COMMIT;
