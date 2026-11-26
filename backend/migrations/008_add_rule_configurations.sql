BEGIN;

-- Additive tenant-scoped business and regulatory rule configuration registry.
-- Preserves all existing claims, disputes, workflows, and CRM cases.

CREATE TABLE IF NOT EXISTS tenant_rule_configurations (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL CHECK (
        agent_id IN ('PY-07', 'PY-08', 'PY-11', 'PY-12', 'PY-13', 'PY-15', 'PY-16')
    ),
    configuration_name TEXT NOT NULL,
    ruleset_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    effective_date DATE NOT NULL,
    expiration_date DATE,
    approval_status TEXT NOT NULL CHECK (
        approval_status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REVOKED')
    ),
    approving_authority TEXT,
    source_reference TEXT NOT NULL,
    environment_scope TEXT NOT NULL DEFAULT 'production',
    config_payload JSONB NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (expiration_date IS NULL OR expiration_date >= effective_date)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_tenant_rule_configs_unique_version
    ON tenant_rule_configurations (organization_id, agent_id, environment_scope, rule_version);

CREATE UNIQUE INDEX IF NOT EXISTS idx_tenant_rule_configs_single_active
    ON tenant_rule_configurations (organization_id, agent_id, environment_scope)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_tenant_rule_configs_org_agent
    ON tenant_rule_configurations (organization_id, agent_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS rule_configuration_audit_events (
    id UUID PRIMARY KEY,
    configuration_id UUID NOT NULL REFERENCES tenant_rule_configurations(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL,
    action TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    approval_status TEXT NOT NULL,
    approving_authority TEXT,
    actor_subject TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_rule_config_audit_org_agent
    ON rule_configuration_audit_events (organization_id, agent_id, created_at DESC);

COMMIT;
