BEGIN;

-- Phase 5 additive migration: expand onboarding to PY-05, PY-06, PY-09
-- and track rule_origin (PRODUCTION vs SYNTHETIC_DEMO) + required_reviewer_role.

ALTER TABLE tenant_rule_configurations
    DROP CONSTRAINT IF EXISTS tenant_rule_configurations_agent_id_check;

ALTER TABLE tenant_rule_configurations
    ADD CONSTRAINT tenant_rule_configurations_agent_id_check
    CHECK (
        agent_id IN (
            'PY-05', 'PY-06', 'PY-07', 'PY-08', 'PY-09',
            'PY-11', 'PY-12', 'PY-13', 'PY-15', 'PY-16'
        )
    );

ALTER TABLE tenant_rule_configurations
    ADD COLUMN IF NOT EXISTS rule_origin TEXT NOT NULL DEFAULT 'PRODUCTION'
    CHECK (rule_origin IN ('PRODUCTION', 'SYNTHETIC_DEMO'));

ALTER TABLE tenant_rule_configurations
    ADD COLUMN IF NOT EXISTS required_reviewer_role TEXT NOT NULL DEFAULT 'COMPLIANCE';

ALTER TABLE rule_configuration_audit_events
    ADD COLUMN IF NOT EXISTS rule_origin TEXT NOT NULL DEFAULT 'PRODUCTION';

ALTER TABLE rule_configuration_audit_events
    ADD COLUMN IF NOT EXISTS required_reviewer_role TEXT;

COMMIT;
