"""Agent A02 Phase 3 persistence schema, triggers, and provenance-tracked RBAC.

Revision ID: 20261110_0001
Revises: None
Create Date: 2026-11-10 12:30:00

Implements frozen Specification v3.6 with transactional Alembic lifecycle
ledger ownership safeguards (pg_class.oid + xmin + alembic_revision).
"""
from __future__ import annotations

import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20261110_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEDGER00_EXPECTED_SIG = (
    "object_type:text,object_name:text,privilege_type:text,"
    "grantee:text,grantor:text,ledger_oid:oid,"
    "ledger_class_xmin:text,alembic_revision:text"
)

LEDGERC2_EXPECTED_SIG = (
    "object_type:text,object_name:text,privilege_type:text,"
    "column_name:text,grantor:text,ledger_oid:oid,"
    "ledger_class_xmin:text,alembic_revision:text"
)


def _script_00_sql() -> str:
    return f"""
-- ============================================================================
-- SCRIPT 00: Provenance-Tracked Role & Prerequisite Bootstrap (v3.6 + OID/XMIN)
-- ============================================================================
DO $$
DECLARE
    v_existing_oid OID := pg_catalog.to_regclass('public.a02_script00_state_ledger');
BEGIN
    IF v_existing_oid IS NOT NULL THEN
        RAISE EXCEPTION 'Fail-closed abort: pre-existing relation public.a02_script00_state_ledger (oid=%) blocks migration %.',
            v_existing_oid, '{revision}' USING ERRCODE = '55000';
    END IF;
END $$;

CREATE TABLE public.a02_script00_state_ledger (
    object_type TEXT NOT NULL,
    object_name TEXT NOT NULL,
    privilege_type TEXT NOT NULL,
    grantee TEXT NOT NULL,
    grantor TEXT NOT NULL,
    ledger_oid OID NOT NULL,
    ledger_class_xmin TEXT NOT NULL,
    alembic_revision TEXT NOT NULL,
    PRIMARY KEY (object_type, object_name, privilege_type, grantee)
);

REVOKE ALL PRIVILEGES ON TABLE public.a02_script00_state_ledger FROM PUBLIC;

DO $$
DECLARE
    v_oid OID := 'public.a02_script00_state_ledger'::regclass::oid;
    v_xmin TEXT;
    v_admin_oid OID;
    v_runner_oid OID := CURRENT_USER::regrole;
    v_tbl TEXT;
BEGIN
    SELECT c.xmin::text INTO v_xmin
      FROM pg_catalog.pg_class c
     WHERE c.oid = v_oid;

    EXECUTE format(
        'COMMENT ON TABLE public.a02_script00_state_ledger IS %L',
        'alembic_revision={revision};oid=' || v_oid || ';xmin=' || v_xmin || ';component=script_00_ledger'
    );

    INSERT INTO public.a02_script00_state_ledger (
        object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
    ) VALUES (
        'LEDGER_PROVENANCE', 'public.a02_script00_state_ledger', 'CREATED_IN_REVISION',
        '{revision}', CURRENT_USER, v_oid, v_xmin, '{revision}'
    );

    -- Dedicated A02 roles (provenance tracked only when newly created by this migration)
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'preidr_admin') THEN
        CREATE ROLE preidr_admin WITH NOLOGIN NOINHERIT;
        COMMENT ON ROLE preidr_admin IS 'managed_by=provider_preidr_a02_phase3;created_by_script_00=true;revision={revision}';
        INSERT INTO public.a02_script00_state_ledger (
            object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('ROLE', 'preidr_admin', 'CREATED', 'preidr_admin', CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'role_preidr_engine') THEN
        CREATE ROLE role_preidr_engine WITH NOLOGIN NOINHERIT;
        COMMENT ON ROLE role_preidr_engine IS 'managed_by=provider_preidr_a02_phase3;created_by_script_00=true;revision={revision}';
        INSERT INTO public.a02_script00_state_ledger (
            object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('ROLE', 'role_preidr_engine', 'CREATED', 'role_preidr_engine', CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;
    END IF;

    -- Shared enterprise roles: never tagged, never dropped on rollback
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'role_analyst') THEN
        CREATE ROLE role_analyst WITH NOLOGIN INHERIT;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'role_app_readonly') THEN
        CREATE ROLE role_app_readonly WITH NOLOGIN INHERIT;
    END IF;

    v_admin_oid := 'preidr_admin'::regrole;

    -- Runner SET membership in preidr_admin (PG 16-18 SET option)
    IF CURRENT_USER <> 'preidr_admin'
       AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE oid = v_runner_oid AND rolsuper)
       AND NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_auth_members m
            WHERE m.roleid = v_admin_oid AND m.member = v_runner_oid AND m.set_option = TRUE
       )
    THEN
        INSERT INTO public.a02_script00_state_ledger (
            object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('ROLE_MEMBER', 'preidr_admin', 'SET_MEMBER', CURRENT_USER, CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;

        EXECUTE format('GRANT preidr_admin TO %I WITH SET TRUE', CURRENT_USER);
    END IF;

    -- Direct USAGE on schema public
    IF NOT EXISTS (
        SELECT 1
          FROM pg_catalog.pg_namespace n
          CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a
         WHERE n.oid = 'public'::regnamespace AND a.grantee = v_admin_oid AND a.privilege_type = 'USAGE'
    ) THEN
        INSERT INTO public.a02_script00_state_ledger (
            object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('SCHEMA', 'public', 'USAGE', 'preidr_admin', CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;

        GRANT USAGE ON SCHEMA public TO preidr_admin;
    END IF;

    -- Direct CREATE on schema public
    IF NOT EXISTS (
        SELECT 1
          FROM pg_catalog.pg_namespace n
          CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a
         WHERE n.oid = 'public'::regnamespace AND a.grantee = v_admin_oid AND a.privilege_type = 'CREATE'
    ) THEN
        INSERT INTO public.a02_script00_state_ledger (
            object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('SCHEMA', 'public', 'CREATE', 'preidr_admin', CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;

        GRANT CREATE ON SCHEMA public TO preidr_admin;
    END IF;

    -- Direct REFERENCES on each parent A01 table
    FOREACH v_tbl IN ARRAY ARRAY[
        'public.claim_intake',
        'public.claim_intake_line',
        'public.dispute_claim',
        'public.dispute_line_item'
    ]
    LOOP
        IF NOT EXISTS (
            SELECT 1
              FROM pg_catalog.pg_class c
              CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, acldefault('r', c.relowner))) a
             WHERE c.oid = v_tbl::regclass AND a.grantee = v_admin_oid AND a.privilege_type = 'REFERENCES'
        ) THEN
            INSERT INTO public.a02_script00_state_ledger (
                object_type, object_name, privilege_type, grantee, grantor, ledger_oid, ledger_class_xmin, alembic_revision
            ) VALUES ('TABLE', v_tbl, 'REFERENCES', 'preidr_admin', CURRENT_USER, v_oid, v_xmin, '{revision}')
            ON CONFLICT DO NOTHING;

            EXECUTE format('GRANT REFERENCES ON TABLE %s TO preidr_admin', v_tbl);
        END IF;
    END LOOP;
END $$;
"""


def _script_a_functions_sql() -> str:
    return """
CREATE OR REPLACE FUNCTION public.fn_derive_claim_lock_key(p_namespace INT, p_claim_id UUID)
RETURNS BIGINT AS $$
DECLARE
    v_clean_uuid TEXT;
    v_uuid_version CHAR(1);
    v_entropy_bits BIGINT;
    v_ns_bits BIGINT;
    v_hash_hex TEXT;
BEGIN
    IF p_namespace < 1 OR p_namespace > 32767 THEN
        RAISE EXCEPTION 'Namespace % out of bounds [1, 32767]', p_namespace USING ERRCODE = '22003';
    END IF;

    v_clean_uuid := replace(p_claim_id::text, '-', '');
    v_uuid_version := substr(v_clean_uuid, 13, 1);

    IF v_uuid_version = '4' THEN
        v_entropy_bits := ('x' || substr(v_clean_uuid, 1, 12))::bit(48)::bigint;
    ELSE
        v_hash_hex := md5(p_claim_id::text);
        v_entropy_bits := ('x' || substr(v_hash_hex, 1, 12))::bit(48)::bigint;
    END IF;

    v_ns_bits := (p_namespace::bigint & 32767) << 48;

    RETURN (v_ns_bits | v_entropy_bits);
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;

CREATE OR REPLACE FUNCTION public.fn_validate_claim_analysis_snapshot()
RETURNS TRIGGER AS $$
DECLARE
    v_schema_version TEXT;
    v_computed_hash TEXT;
BEGIN
    v_schema_version := NEW.source_snapshot->>'snapshot_schema_version';
    IF v_schema_version IS NULL OR v_schema_version <> '1.0' THEN
        RAISE EXCEPTION 'Invalid source_snapshot: snapshot_schema_version must be ''1.0''' USING ERRCODE = '23514';
    END IF;

    IF NEW.source_snapshot IS DISTINCT FROM NEW.source_snapshot_canonical::jsonb THEN
        RAISE EXCEPTION 'Cryptographic violation: source_snapshot JSONB does not match source_snapshot_canonical text' USING ERRCODE = '23514';
    END IF;

    v_computed_hash := encode(sha256(NEW.source_snapshot_canonical::bytea), 'hex');

    IF NEW.source_snapshot_hash IS DISTINCT FROM v_computed_hash THEN
        RAISE EXCEPTION 'Cryptographic hash mismatch: persisted source_snapshot_hash (%) does not match calculated digest (%) of source_snapshot_canonical',
            NEW.source_snapshot_hash, v_computed_hash USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_validate_claim_line_analysis_parent()
RETURNS TRIGGER AS $$
DECLARE
    v_parent_intake_id UUID;
    v_parent_dispute_claim_id UUID;
    v_source_line_num INT;
BEGIN
    SELECT intake_id, dispute_claim_id
      INTO v_parent_intake_id, v_parent_dispute_claim_id
      FROM public.claim_analysis
     WHERE analysis_id = NEW.analysis_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Parent claim_analysis % does not exist', NEW.analysis_id USING ERRCODE = '23503';
    END IF;

    IF v_parent_intake_id IS NOT NULL THEN
        IF NEW.intake_line_id IS NULL OR NEW.line_item_id IS NOT NULL THEN
            RAISE EXCEPTION 'Staged analysis % requires intake_line_id and NULL line_item_id', NEW.analysis_id USING ERRCODE = '23514';
        END IF;

        SELECT line_number INTO v_source_line_num
          FROM public.claim_intake_line
         WHERE intake_line_id = NEW.intake_line_id AND intake_id = v_parent_intake_id
           FOR SHARE;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Cross-claim violation: intake_line_id % does not belong to parent intake_id %',
                NEW.intake_line_id, v_parent_intake_id USING ERRCODE = '23514';
        END IF;

        IF v_source_line_num <> NEW.line_number THEN
            RAISE EXCEPTION 'Line number mismatch: intake_line_id % has line_number %, but analysis specifies %',
                NEW.intake_line_id, v_source_line_num, NEW.line_number USING ERRCODE = '23514';
        END IF;

    ELSIF v_parent_dispute_claim_id IS NOT NULL THEN
        IF NEW.line_item_id IS NULL OR NEW.intake_line_id IS NOT NULL THEN
            RAISE EXCEPTION 'Canonical analysis % requires line_item_id and NULL intake_line_id', NEW.analysis_id USING ERRCODE = '23514';
        END IF;

        SELECT line_number INTO v_source_line_num
          FROM public.dispute_line_item
         WHERE line_item_id = NEW.line_item_id AND dispute_claim_id = v_parent_dispute_claim_id
           FOR SHARE;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Cross-claim violation: line_item_id % does not belong to parent dispute_claim_id %',
                NEW.line_item_id, v_parent_dispute_claim_id USING ERRCODE = '23514';
        END IF;

        IF v_source_line_num <> NEW.line_number THEN
            RAISE EXCEPTION 'Line number mismatch: line_item_id % has line_number %, but analysis specifies %',
                NEW.line_item_id, v_source_line_num, NEW.line_number USING ERRCODE = '23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'Corrupt claim_analysis %: parent references are missing', NEW.analysis_id USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_prevent_claim_analysis_mutation()
RETURNS TRIGGER AS $$
DECLARE
    v_old_clone public.claim_analysis%ROWTYPE;
BEGIN
    IF OLD.is_latest = TRUE AND NEW.is_latest = FALSE THEN
        v_old_clone := NEW;
        v_old_clone.is_latest := OLD.is_latest;

        IF v_old_clone IS NOT DISTINCT FROM OLD THEN
            RETURN NEW;
        ELSE
            RAISE EXCEPTION 'claim_analysis mutation rejected: only is_latest may transition from TRUE to FALSE. Other fields were modified.'
                USING ERRCODE = '55000';
        END IF;
    END IF;

    RAISE EXCEPTION 'claim_analysis records are immutable historical snapshots. Modification forbidden.'
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_prevent_claim_analysis_deletion()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'claim_analysis records are immutable historical snapshots. Deletion is prohibited (analysis_id: %, status: %, version: %).',
        OLD.analysis_id, OLD.analysis_status, OLD.analysis_version
        USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_prevent_claim_analysis_truncate()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'TRUNCATE is strictly prohibited on table public.%. Historical analysis snapshots are immutable legal records.',
        TG_TABLE_NAME USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_prevent_claim_line_mutation()
RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'claim_line_analysis records are strictly immutable. Deletions are prohibited (line_analysis_id: %, analysis_id: %).',
            OLD.line_analysis_id, OLD.analysis_id
            USING ERRCODE = '55000';
    ELSE
        RAISE EXCEPTION 'claim_line_analysis records are strictly immutable. Updates are prohibited (line_analysis_id: %, analysis_id: %).',
            NEW.line_analysis_id, NEW.analysis_id
            USING ERRCODE = '55000';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION public.fn_enforce_completed_analysis_line_count()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.analysis_status = 'COMPLETED' THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.claim_line_analysis WHERE analysis_id = NEW.analysis_id
        ) THEN
            RAISE EXCEPTION 'Integrity violation: Completed claim_analysis % must have at least one claim_line_analysis row persisted before commit.',
                NEW.analysis_id USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

REVOKE ALL ON FUNCTION public.fn_derive_claim_lock_key(INT, UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_validate_claim_analysis_snapshot() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_validate_claim_line_analysis_parent() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_mutation() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_deletion() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_truncate() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_prevent_claim_line_mutation() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_enforce_completed_analysis_line_count() FROM PUBLIC;
"""


def _script_a_triggers_sql() -> str:
    return """
REVOKE ALL PRIVILEGES ON TABLE public.claim_analysis FROM PUBLIC;
REVOKE ALL PRIVILEGES ON TABLE public.claim_line_analysis FROM PUBLIC;

CREATE TRIGGER trg_validate_claim_analysis_snapshot
BEFORE INSERT OR UPDATE ON public.claim_analysis
FOR EACH ROW EXECUTE FUNCTION public.fn_validate_claim_analysis_snapshot();

CREATE TRIGGER trg_validate_claim_line_analysis_parent
BEFORE INSERT OR UPDATE ON public.claim_line_analysis
FOR EACH ROW EXECUTE FUNCTION public.fn_validate_claim_line_analysis_parent();

CREATE TRIGGER trg_prevent_claim_analysis_mutation
BEFORE UPDATE ON public.claim_analysis
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_analysis_mutation();

CREATE TRIGGER trg_prevent_claim_analysis_deletion
BEFORE DELETE ON public.claim_analysis
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_analysis_deletion();

CREATE TRIGGER trg_prevent_claim_analysis_truncate
BEFORE TRUNCATE ON public.claim_analysis
FOR EACH STATEMENT EXECUTE FUNCTION public.fn_prevent_claim_analysis_truncate();

CREATE TRIGGER trg_prevent_claim_line_mutation
BEFORE UPDATE OR DELETE ON public.claim_line_analysis
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_line_mutation();

CREATE TRIGGER trg_prevent_claim_line_analysis_truncate
BEFORE TRUNCATE ON public.claim_line_analysis
FOR EACH STATEMENT EXECUTE FUNCTION public.fn_prevent_claim_analysis_truncate();

CREATE CONSTRAINT TRIGGER trg_enforce_completed_analysis_line_count
AFTER INSERT OR UPDATE OF analysis_status ON public.claim_analysis
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION public.fn_enforce_completed_analysis_line_count();
"""


def _script_b_sql() -> str:
    return """
SET LOCAL ROLE preidr_admin;

CREATE OR REPLACE FUNCTION public.fn_prevent_referenced_source_line_reassignment()
RETURNS TRIGGER
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_analysis_id UUID;
BEGIN
    IF (TG_TABLE_NAME = 'claim_intake_line') THEN
        IF (OLD.intake_id IS DISTINCT FROM NEW.intake_id OR OLD.line_number IS DISTINCT FROM NEW.line_number) THEN
            IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Reassigning or renumbering claim_intake_line requires READ COMMITTED transaction isolation so concurrent claim_line_analysis references remain visible (current: %).',
                    pg_catalog.current_setting('transaction_isolation') USING ERRCODE = '55000';
            END IF;

            SELECT analysis_id INTO v_analysis_id
              FROM public.claim_line_analysis
             WHERE intake_line_id = OLD.intake_line_id
             LIMIT 1;

            IF FOUND THEN
                RAISE EXCEPTION 'Cannot reassign or renumber claim_intake_line %: it is referenced by existing claim_analysis %. Ingest a new claim version instead.',
                    OLD.intake_line_id, v_analysis_id USING ERRCODE = '55000';
            END IF;
        END IF;
    ELSIF (TG_TABLE_NAME = 'dispute_line_item') THEN
        IF (OLD.dispute_claim_id IS DISTINCT FROM NEW.dispute_claim_id OR OLD.dispute_id IS DISTINCT FROM NEW.dispute_id OR OLD.line_number IS DISTINCT FROM NEW.line_number) THEN
            IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Reassigning or renumbering dispute_line_item requires READ COMMITTED transaction isolation so concurrent claim_line_analysis references remain visible (current: %).',
                    pg_catalog.current_setting('transaction_isolation') USING ERRCODE = '55000';
            END IF;

            SELECT analysis_id INTO v_analysis_id
              FROM public.claim_line_analysis
             WHERE line_item_id = OLD.line_item_id
             LIMIT 1;

            IF FOUND THEN
                RAISE EXCEPTION 'Cannot reassign or renumber dispute_line_item %: it is referenced by existing claim_analysis %.',
                    OLD.line_item_id, v_analysis_id USING ERRCODE = '55000';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

REVOKE ALL ON FUNCTION public.fn_prevent_referenced_source_line_reassignment() FROM PUBLIC;

RESET ROLE;

CREATE TRIGGER trg_prevent_claim_intake_line_reassignment
BEFORE UPDATE OF intake_id, line_number ON public.claim_intake_line
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_referenced_source_line_reassignment();

CREATE TRIGGER trg_prevent_dispute_line_reassignment
BEFORE UPDATE OF dispute_claim_id, dispute_id, line_number ON public.dispute_line_item
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_referenced_source_line_reassignment();
"""


def _script_c1_sql() -> str:
    return """
SET LOCAL ROLE preidr_admin;

GRANT EXECUTE ON FUNCTION public.fn_derive_claim_lock_key(INT, UUID) TO role_preidr_engine;
GRANT SELECT, INSERT ON TABLE public.claim_analysis TO role_preidr_engine;
GRANT SELECT, INSERT ON TABLE public.claim_line_analysis TO role_preidr_engine;
GRANT UPDATE (is_latest) ON TABLE public.claim_analysis TO role_preidr_engine;

REVOKE DELETE, TRUNCATE ON TABLE public.claim_analysis FROM role_preidr_engine;
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.claim_line_analysis FROM role_preidr_engine;

GRANT SELECT ON TABLE public.claim_analysis TO role_analyst, role_app_readonly;
GRANT SELECT ON TABLE public.claim_line_analysis TO role_analyst, role_app_readonly;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_catalog.pg_default_acl
         WHERE defaclrole = 'preidr_admin'::regrole
           AND defaclnamespace = 'public'::regnamespace
           AND defaclobjtype = 'r'
    ) THEN
        RAISE EXCEPTION 'Pre-existing pg_default_acl table rule detected for preidr_admin in schema public.';
    END IF;
END $$;

RESET ROLE;
"""


def get_script_c2_sql() -> str:
    """Return Topology B isolated A01 lock-grant SQL with OID+XMIN+revision ledger safeguard."""
    return f"""
DO $$
DECLARE
    v_existing_oid OID := pg_catalog.to_regclass('public.a02_c2_privilege_ledger');
BEGIN
    IF v_existing_oid IS NOT NULL THEN
        RAISE EXCEPTION 'Fail-closed abort: pre-existing relation public.a02_c2_privilege_ledger (oid=%) blocks migration %.',
            v_existing_oid, '{revision}' USING ERRCODE = '55000';
    END IF;
END $$;

CREATE TABLE public.a02_c2_privilege_ledger (
    object_type TEXT NOT NULL,
    object_name TEXT NOT NULL,
    privilege_type TEXT NOT NULL,
    column_name TEXT NOT NULL DEFAULT '',
    grantor TEXT NOT NULL,
    ledger_oid OID NOT NULL,
    ledger_class_xmin TEXT NOT NULL,
    alembic_revision TEXT NOT NULL,
    PRIMARY KEY (object_type, object_name, privilege_type, column_name)
);

REVOKE ALL PRIVILEGES ON TABLE public.a02_c2_privilege_ledger FROM PUBLIC;

DO $$
DECLARE
    v_oid OID := 'public.a02_c2_privilege_ledger'::regclass::oid;
    v_xmin TEXT;
    v_role_oid OID := 'role_preidr_engine'::regrole;
    v_adj_lock_col TEXT;
    v_rec RECORD;
BEGIN
    SELECT c.xmin::text INTO v_xmin
      FROM pg_catalog.pg_class c
     WHERE c.oid = v_oid;

    EXECUTE format(
        'COMMENT ON TABLE public.a02_c2_privilege_ledger IS %L',
        'alembic_revision={revision};oid=' || v_oid || ';xmin=' || v_xmin || ';component=script_c2_ledger'
    );

    INSERT INTO public.a02_c2_privilege_ledger (
        object_type, object_name, privilege_type, column_name, grantor, ledger_oid, ledger_class_xmin, alembic_revision
    ) VALUES (
        'LEDGER_PROVENANCE', 'public.a02_c2_privilege_ledger', 'CREATED_IN_REVISION',
        '{revision}', CURRENT_USER, v_oid, v_xmin, '{revision}'
    );

    IF NOT EXISTS (
        SELECT 1
          FROM pg_catalog.pg_namespace n
          CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a
         WHERE n.oid = 'public'::regnamespace
           AND a.grantee = v_role_oid
           AND a.privilege_type = 'USAGE'
    ) THEN
        INSERT INTO public.a02_c2_privilege_ledger (
            object_type, object_name, privilege_type, column_name, grantor, ledger_oid, ledger_class_xmin, alembic_revision
        ) VALUES ('SCHEMA', 'public', 'USAGE', '', CURRENT_USER, v_oid, v_xmin, '{revision}')
        ON CONFLICT DO NOTHING;

        GRANT USAGE ON SCHEMA public TO role_preidr_engine;
    END IF;

    WITH RECURSIVE attr_types AS (
        SELECT a.attname, a.attnum, t.oid AS type_oid, t.typnamespace, t.typname, t.typtype, t.typbasetype, 0 AS depth
          FROM pg_catalog.pg_attribute a
          JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = 'public.claim_adjustment'::regclass
           AND a.attnum > 0
           AND NOT a.attisdropped
           AND a.attname IN ('updated_at', 'created_at')
           AND NOT EXISTS (
               SELECT 1 FROM pg_catalog.pg_index i
                WHERE i.indrelid = a.attrelid AND i.indisprimary AND a.attnum = ANY(i.indkey)
           )
           AND NOT EXISTS (
               SELECT 1 FROM pg_catalog.pg_constraint con
                WHERE con.conrelid = a.attrelid AND con.contype = 'f' AND a.attnum = ANY(con.conkey)
           )
        UNION ALL
        SELECT at.attname, at.attnum, b.oid, b.typnamespace, b.typname, b.typtype, b.typbasetype, at.depth + 1
          FROM attr_types at
          JOIN pg_catalog.pg_type b ON b.oid = at.typbasetype
         WHERE at.typtype = 'd' AND at.depth < 16
    )
    SELECT attname INTO v_adj_lock_col
      FROM attr_types
     WHERE typtype = 'b'
       AND typnamespace = 'pg_catalog'::regnamespace
       AND typname IN ('timestamp', 'timestamptz')
     ORDER BY CASE attname WHEN 'updated_at' THEN 1 ELSE 2 END
     LIMIT 1;

    IF v_adj_lock_col IS NULL THEN
        RAISE EXCEPTION 'Script C2 aborted (fail-closed): public.claim_adjustment lacks an approved non-PK, non-FK timestamp/timestamptz column (updated_at/created_at).'
            USING ERRCODE = '55000';
    END IF;

    FOR v_rec IN
        SELECT * FROM (VALUES
            ('public.claim_intake',      'updated_at'),
            ('public.claim_intake_line', 'updated_at'),
            ('public.dispute_claim',     'created_at'),
            ('public.dispute_line_item', 'created_at'),
            ('public.claim_adjustment',  v_adj_lock_col)
        ) AS targets(tbl, lock_col)
    LOOP
        IF NOT EXISTS (
            SELECT 1
              FROM pg_catalog.pg_class c
              CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, acldefault('r', c.relowner))) a
             WHERE c.oid = v_rec.tbl::regclass
               AND a.grantee = v_role_oid
               AND a.privilege_type = 'SELECT'
        ) THEN
            INSERT INTO public.a02_c2_privilege_ledger (
                object_type, object_name, privilege_type, column_name, grantor, ledger_oid, ledger_class_xmin, alembic_revision
            ) VALUES ('TABLE', v_rec.tbl, 'SELECT', '', CURRENT_USER, v_oid, v_xmin, '{revision}')
            ON CONFLICT DO NOTHING;

            EXECUTE format('GRANT SELECT ON TABLE %s TO role_preidr_engine', v_rec.tbl);
        END IF;

        IF NOT EXISTS (
            SELECT 1
              FROM pg_catalog.pg_class c
              CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, acldefault('r', c.relowner))) a
             WHERE c.oid = v_rec.tbl::regclass
               AND a.grantee = v_role_oid
               AND a.privilege_type = 'UPDATE'
        ) AND NOT EXISTS (
            SELECT 1
              FROM pg_catalog.pg_attribute att
              CROSS JOIN LATERAL aclexplode(att.attacl) a
             WHERE att.attrelid = v_rec.tbl::regclass
               AND att.attname = v_rec.lock_col
               AND a.grantee = v_role_oid
               AND a.privilege_type = 'UPDATE'
        ) THEN
            INSERT INTO public.a02_c2_privilege_ledger (
                object_type, object_name, privilege_type, column_name, grantor, ledger_oid, ledger_class_xmin, alembic_revision
            ) VALUES ('COLUMN', v_rec.tbl, 'UPDATE', v_rec.lock_col, CURRENT_USER, v_oid, v_xmin, '{revision}')
            ON CONFLICT DO NOTHING;

            EXECUTE format('GRANT UPDATE (%I) ON TABLE %s TO role_preidr_engine', v_rec.lock_col, v_rec.tbl);
        END IF;
    END LOOP;
END $$;
"""


def get_rollback_c2_sql() -> str:
    """Return Topology B ledger-verified rollback SQL."""
    return f"""
DO $$
DECLARE
    v_oid OID := pg_catalog.to_regclass('public.a02_c2_privilege_ledger');
    v_xmin TEXT;
    v_comment TEXT;
    v_col_sig TEXT;
    v_prov_count INT;
    v_is_super BOOLEAN;
    v_row RECORD;
BEGIN
    IF v_oid IS NULL THEN
        RAISE NOTICE 'Rollback C2: ledger public.a02_c2_privilege_ledger absent; zero A01 grants revoked.';
        RETURN;
    END IF;

    SELECT c.xmin::text, pg_catalog.obj_description(v_oid, 'pg_class')
      INTO v_xmin, v_comment
      FROM pg_catalog.pg_class c
     WHERE c.oid = v_oid;

    SELECT string_agg(attname || ':' || pg_catalog.format_type(atttypid, atttypmod), ',' ORDER BY attnum)
      INTO v_col_sig
      FROM pg_catalog.pg_attribute
     WHERE attrelid = v_oid AND attnum > 0 AND NOT attisdropped;

    IF v_comment IS DISTINCT FROM ('alembic_revision={revision};oid=' || v_oid || ';xmin=' || v_xmin || ';component=script_c2_ledger')
       OR v_col_sig IS DISTINCT FROM '{LEDGERC2_EXPECTED_SIG}'
    THEN
        RAISE EXCEPTION 'Rollback C2 aborted (fail-closed): public.a02_c2_privilege_ledger failed live pg_class.oid/xmin/comment provenance verification.'
            USING ERRCODE = '55000';
    END IF;

    SELECT COUNT(*) INTO v_prov_count
      FROM public.a02_c2_privilege_ledger
     WHERE object_type = 'LEDGER_PROVENANCE'
       AND object_name = 'public.a02_c2_privilege_ledger'
       AND privilege_type = 'CREATED_IN_REVISION'
       AND column_name = '{revision}'
       AND ledger_oid = v_oid
       AND ledger_class_xmin = v_xmin
       AND alembic_revision = '{revision}';

    IF v_prov_count <> 1 THEN
        RAISE EXCEPTION 'Rollback C2 aborted (fail-closed): missing or mismatched LEDGER_PROVENANCE record for oid=% xmin=%.',
            v_oid, v_xmin USING ERRCODE = '55000';
    END IF;

    SELECT rolsuper INTO v_is_super FROM pg_catalog.pg_roles WHERE rolname = CURRENT_USER;

    FOR v_row IN
        SELECT object_type, object_name, privilege_type, column_name, grantor
          FROM public.a02_c2_privilege_ledger
         WHERE object_type <> 'LEDGER_PROVENANCE'
         ORDER BY CASE object_type WHEN 'COLUMN' THEN 1 WHEN 'TABLE' THEN 2 ELSE 3 END
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_row.grantor) THEN
            RAISE EXCEPTION 'Rollback C2 aborted (fail-closed): original grantor "%" no longer exists.', v_row.grantor USING ERRCODE = '42501';
        END IF;

        IF CURRENT_USER <> v_row.grantor
           AND NOT v_is_super
           AND NOT pg_has_role(CURRENT_USER, v_row.grantor, 'SET')
        THEN
            RAISE EXCEPTION 'Rollback C2 aborted (fail-closed): principal "%" cannot reverse C2 grant introduced by "%".',
                CURRENT_USER, v_row.grantor USING ERRCODE = '42501';
        END IF;

        IF CURRENT_USER <> v_row.grantor THEN
            EXECUTE format('SET LOCAL ROLE %I', v_row.grantor);
        END IF;

        IF v_row.object_type = 'COLUMN' THEN
            EXECUTE format('REVOKE %s (%I) ON TABLE %s FROM role_preidr_engine',
                v_row.privilege_type, v_row.column_name, v_row.object_name);
        ELSIF v_row.object_type = 'TABLE' THEN
            EXECUTE format('REVOKE %s ON TABLE %s FROM role_preidr_engine',
                v_row.privilege_type, v_row.object_name);
        ELSIF v_row.object_type = 'SCHEMA' THEN
            EXECUTE format('REVOKE %s ON SCHEMA %I FROM role_preidr_engine',
                v_row.privilege_type, v_row.object_name);
        END IF;

        RESET ROLE;

        DELETE FROM public.a02_c2_privilege_ledger
         WHERE object_type = v_row.object_type
           AND object_name = v_row.object_name
           AND privilege_type = v_row.privilege_type
           AND column_name = v_row.column_name;
    END LOOP;

    DROP TABLE public.a02_c2_privilege_ledger;
END $$;
"""


def _rollback_00_sql() -> str:
    return f"""
DO $$
DECLARE
    v_oid OID := pg_catalog.to_regclass('public.a02_script00_state_ledger');
    v_xmin TEXT;
    v_comment TEXT;
    v_col_sig TEXT;
    v_prov_count INT;
    v_is_super BOOLEAN;
    v_row RECORD;
    v_total_shdepend INT;
    v_default_acl INT;
    v_member_count INT;
    v_role_provenance TEXT;
BEGIN
    IF v_oid IS NULL THEN
        RAISE NOTICE 'Rollback 00: ledger public.a02_script00_state_ledger absent; zero Script 00 grants or roles touched.';
        RETURN;
    END IF;

    SELECT c.xmin::text, pg_catalog.obj_description(v_oid, 'pg_class')
      INTO v_xmin, v_comment
      FROM pg_catalog.pg_class c
     WHERE c.oid = v_oid;

    SELECT string_agg(attname || ':' || pg_catalog.format_type(atttypid, atttypmod), ',' ORDER BY attnum)
      INTO v_col_sig
      FROM pg_catalog.pg_attribute
     WHERE attrelid = v_oid AND attnum > 0 AND NOT attisdropped;

    IF v_comment IS DISTINCT FROM ('alembic_revision={revision};oid=' || v_oid || ';xmin=' || v_xmin || ';component=script_00_ledger')
       OR v_col_sig IS DISTINCT FROM '{LEDGER00_EXPECTED_SIG}'
    THEN
        RAISE EXCEPTION 'Rollback 00 aborted (fail-closed): public.a02_script00_state_ledger failed live pg_class.oid/xmin/comment provenance verification.'
            USING ERRCODE = '55000';
    END IF;

    SELECT COUNT(*) INTO v_prov_count
      FROM public.a02_script00_state_ledger
     WHERE object_type = 'LEDGER_PROVENANCE'
       AND object_name = 'public.a02_script00_state_ledger'
       AND privilege_type = 'CREATED_IN_REVISION'
       AND grantee = '{revision}'
       AND ledger_oid = v_oid
       AND ledger_class_xmin = v_xmin
       AND alembic_revision = '{revision}';

    IF v_prov_count <> 1 THEN
        RAISE EXCEPTION 'Rollback 00 aborted (fail-closed): missing or mismatched LEDGER_PROVENANCE record for oid=% xmin=%.',
            v_oid, v_xmin USING ERRCODE = '55000';
    END IF;

    SELECT rolsuper INTO v_is_super FROM pg_catalog.pg_roles WHERE rolname = CURRENT_USER;

    FOR v_row IN
        SELECT object_type, object_name, privilege_type, grantee, grantor
          FROM public.a02_script00_state_ledger
         WHERE object_type IN ('TABLE', 'SCHEMA', 'ROLE_MEMBER')
         ORDER BY CASE object_type WHEN 'TABLE' THEN 1 WHEN 'SCHEMA' THEN 2 ELSE 3 END
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_row.grantor) THEN
            RAISE EXCEPTION 'Rollback 00 aborted (fail-closed): original grantor "%" no longer exists.', v_row.grantor USING ERRCODE = '42501';
        END IF;

        IF CURRENT_USER <> v_row.grantor
           AND NOT v_is_super
           AND NOT pg_has_role(CURRENT_USER, v_row.grantor, 'SET')
        THEN
            RAISE EXCEPTION 'Rollback 00 aborted (fail-closed): principal "%" cannot reverse Script 00 grant introduced by "%".',
                CURRENT_USER, v_row.grantor USING ERRCODE = '42501';
        END IF;

        IF CURRENT_USER <> v_row.grantor THEN
            EXECUTE format('SET LOCAL ROLE %I', v_row.grantor);
        END IF;

        IF v_row.object_type = 'TABLE' THEN
            EXECUTE format('REVOKE %s ON TABLE %s FROM %I', v_row.privilege_type, v_row.object_name, v_row.grantee);
        ELSIF v_row.object_type = 'SCHEMA' THEN
            EXECUTE format('REVOKE %s ON SCHEMA %I FROM %I', v_row.privilege_type, v_row.object_name, v_row.grantee);
        ELSIF v_row.object_type = 'ROLE_MEMBER' THEN
            EXECUTE format('REVOKE %I FROM %I', v_row.object_name, v_row.grantee);
        END IF;

        RESET ROLE;

        DELETE FROM public.a02_script00_state_ledger
         WHERE object_type = v_row.object_type
           AND object_name = v_row.object_name
           AND privilege_type = v_row.privilege_type
           AND grantee = v_row.grantee;
    END LOOP;

    FOR v_row IN
        SELECT object_name AS role_name
          FROM public.a02_script00_state_ledger
         WHERE object_type = 'ROLE' AND privilege_type = 'CREATED'
         ORDER BY CASE object_name WHEN 'role_preidr_engine' THEN 1 ELSE 2 END
    LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_row.role_name) THEN
            SELECT pg_catalog.shobj_description(oid, 'pg_authid') INTO v_role_provenance
              FROM pg_catalog.pg_roles WHERE rolname = v_row.role_name;

            IF v_role_provenance IS DISTINCT FROM 'managed_by=provider_preidr_a02_phase3;created_by_script_00=true;revision={revision}' THEN
                RAISE NOTICE 'Preserving role %: lacks Script 00 provenance comment.', v_row.role_name;
            ELSE
                SELECT COUNT(*) INTO v_total_shdepend FROM pg_catalog.pg_shdepend d JOIN pg_catalog.pg_roles r ON d.refobjid = r.oid WHERE r.rolname = v_row.role_name;
                SELECT COUNT(*) INTO v_default_acl FROM pg_catalog.pg_default_acl a JOIN pg_catalog.pg_roles r ON a.defaclrole = r.oid WHERE r.rolname = v_row.role_name;
                SELECT COUNT(*) INTO v_member_count FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles r ON (m.roleid = r.oid OR m.member = r.oid) WHERE r.rolname = v_row.role_name;

                IF v_total_shdepend = 0 AND v_default_acl = 0 AND v_member_count = 0 THEN
                    EXECUTE format('DROP ROLE %I', v_row.role_name);
                ELSE
                    RAISE NOTICE 'Preserving role %: remaining references (shdepend=%, default_acl=%, members=%).',
                        v_row.role_name, v_total_shdepend, v_default_acl, v_member_count;
                END IF;
            END IF;
        END IF;

        DELETE FROM public.a02_script00_state_ledger
         WHERE object_type = 'ROLE' AND object_name = v_row.role_name AND privilege_type = 'CREATED';
    END LOOP;

    DROP TABLE public.a02_script00_state_ledger;
END $$;
"""


def upgrade() -> None:
    # Step 0: Script 00 (Roles, SET membership, schema & A01 REFERENCES prerequisites)
    op.execute(_script_00_sql())

    # Step 1: Script A (Create core tables & indexes first so %ROWTYPE compiles, then functions, then triggers as preidr_admin)
    op.execute("SET LOCAL ROLE preidr_admin;")

    op.create_table(
        "claim_analysis",
        sa.Column("analysis_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("intake_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("dispute_claim_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("dispute_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("analysis_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("is_latest", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("analysis_status", sa.String(length=30), server_default=sa.text("'COMPLETED'"), nullable=False),
        sa.Column("source_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_snapshot_canonical", sa.Text(), nullable=False),
        sa.Column("source_snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("currency_consistent", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("header_billed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("header_allowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("header_paid_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("line_total_billed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("line_total_allowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("line_total_paid_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("effective_billed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("effective_billed_source", sa.String(length=30), server_default=sa.text("'UNAVAILABLE'"), nullable=False),
        sa.Column("effective_allowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("effective_allowed_source", sa.String(length=30), server_default=sa.text("'UNAVAILABLE'"), nullable=False),
        sa.Column("effective_paid_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("effective_paid_source", sa.String(length=30), server_default=sa.text("'UNAVAILABLE'"), nullable=False),
        sa.Column("total_disallowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("total_disputed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("payment_ratio_billed", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("payment_ratio_allowed", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("data_completeness", sa.String(length=30), nullable=True),
        sa.Column("consistency_status", sa.String(length=30), nullable=True),
        sa.Column("remittance_status", sa.String(length=30), nullable=True),
        sa.Column("is_remittance_reconciled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("remittance_total_adjustments", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("remittance_unreconciled_delta", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("assigned_segment", sa.String(length=30), nullable=True),
        sa.Column("segmentation_confidence", sa.Double(), nullable=True),
        sa.Column("segmentation_model_version", sa.String(length=50), nullable=True),
        sa.Column("is_anomaly", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("anomaly_score", sa.Double(), nullable=True),
        sa.Column("anomaly_severity", sa.String(length=30), nullable=True),
        sa.Column("detection_method", sa.String(length=30), nullable=True),
        sa.Column("anomaly_cohort_key", sa.String(length=100), nullable=True),
        sa.Column("anomaly_cohort_size", sa.Integer(), nullable=True),
        sa.Column("anomaly_model_version", sa.String(length=50), nullable=True),
        sa.Column("analysis_details", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.PrimaryKeyConstraint("analysis_id"),
        sa.ForeignKeyConstraint(["intake_id"], ["public.claim_intake.intake_id"], name="fk_claim_analysis_intake", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispute_claim_id", "dispute_id"], ["public.dispute_claim.dispute_claim_id", "public.dispute_claim.dispute_id"], name="fk_claim_analysis_dispute_claim", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "(intake_id IS NOT NULL AND dispute_claim_id IS NULL AND dispute_id IS NULL) "
            "OR (intake_id IS NULL AND dispute_claim_id IS NOT NULL AND dispute_id IS NOT NULL)",
            name="chk_claim_analysis_parent_exclusivity",
        ),
        sa.CheckConstraint("analysis_version IS NOT NULL AND analysis_version >= 1", name="chk_claim_analysis_version_positive"),
        sa.CheckConstraint("analysis_status IS NOT NULL AND analysis_status IN ('COMPLETED', 'FAILED')", name="chk_claim_analysis_status"),
        sa.CheckConstraint(
            "(analysis_status IS NOT NULL AND analysis_status = 'FAILED') "
            "OR (analysis_status IS NOT NULL AND analysis_status = 'COMPLETED' "
            "AND data_completeness IS NOT NULL AND consistency_status IS NOT NULL "
            "AND remittance_status IS NOT NULL AND assigned_segment IS NOT NULL "
            "AND segmentation_confidence IS NOT NULL AND anomaly_score IS NOT NULL "
            "AND anomaly_severity IS NOT NULL AND detection_method IS NOT NULL)",
            name="chk_claim_analysis_completed_fields",
        ),
        sa.CheckConstraint("currency IS NULL OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')", name="chk_claim_analysis_currency_format"),
        sa.CheckConstraint(
            "(currency_consistent = TRUE AND (consistency_status IS NULL OR consistency_status <> 'CURRENCY_MISMATCH')) "
            "OR (currency_consistent = FALSE AND currency IS NULL "
            "AND line_total_billed_amount IS NULL AND line_total_allowed_amount IS NULL AND line_total_paid_amount IS NULL "
            "AND effective_billed_amount IS NULL AND effective_billed_source = 'UNAVAILABLE' "
            "AND effective_allowed_amount IS NULL AND effective_allowed_source = 'UNAVAILABLE' "
            "AND effective_paid_amount IS NULL AND effective_paid_source = 'UNAVAILABLE' "
            "AND consistency_status IS NOT NULL AND consistency_status = 'CURRENCY_MISMATCH')",
            name="chk_claim_analysis_currency_mismatch_integrity",
        ),
        sa.CheckConstraint(
            "(header_billed_amount IS NULL OR (header_billed_amount >= 0 AND header_billed_amount <> 'NaN'::numeric)) "
            "AND (header_allowed_amount IS NULL OR (header_allowed_amount >= 0 AND header_allowed_amount <> 'NaN'::numeric)) "
            "AND (header_paid_amount IS NULL OR (header_paid_amount >= 0 AND header_paid_amount <> 'NaN'::numeric)) "
            "AND (line_total_billed_amount IS NULL OR (line_total_billed_amount >= 0 AND line_total_billed_amount <> 'NaN'::numeric)) "
            "AND (line_total_allowed_amount IS NULL OR (line_total_allowed_amount >= 0 AND line_total_allowed_amount <> 'NaN'::numeric)) "
            "AND (line_total_paid_amount IS NULL OR (line_total_paid_amount >= 0 AND line_total_paid_amount <> 'NaN'::numeric)) "
            "AND (effective_billed_amount IS NULL OR (effective_billed_amount >= 0 AND effective_billed_amount <> 'NaN'::numeric)) "
            "AND (effective_allowed_amount IS NULL OR (effective_allowed_amount >= 0 AND effective_allowed_amount <> 'NaN'::numeric)) "
            "AND (effective_paid_amount IS NULL OR (effective_paid_amount >= 0 AND effective_paid_amount <> 'NaN'::numeric)) "
            "AND (total_disputed_amount IS NULL OR (total_disputed_amount >= 0 AND total_disputed_amount <> 'NaN'::numeric))",
            name="chk_claim_analysis_non_negative_amounts",
        ),
        sa.CheckConstraint("total_disallowed_amount IS NULL OR total_disallowed_amount <> 'NaN'::numeric", name="chk_claim_analysis_disallowed_amount_finite"),
        sa.CheckConstraint(
            "effective_billed_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE') "
            "AND effective_allowed_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE') "
            "AND effective_paid_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE')",
            name="chk_claim_analysis_amount_sources",
        ),
        sa.CheckConstraint(
            "((effective_billed_source = 'UNAVAILABLE' AND effective_billed_amount IS NULL) "
            "OR (effective_billed_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_billed_amount IS NOT NULL)) "
            "AND ((effective_allowed_source = 'UNAVAILABLE' AND effective_allowed_amount IS NULL) "
            "OR (effective_allowed_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_allowed_amount IS NOT NULL)) "
            "AND ((effective_paid_source = 'UNAVAILABLE' AND effective_paid_amount IS NULL) "
            "OR (effective_paid_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_paid_amount IS NOT NULL))",
            name="chk_claim_analysis_effective_amount_integrity",
        ),
        sa.CheckConstraint(
            "(payment_ratio_billed IS NULL OR (payment_ratio_billed >= 0 AND payment_ratio_billed <> 'NaN'::numeric)) "
            "AND (payment_ratio_allowed IS NULL OR (payment_ratio_allowed >= 0 AND payment_ratio_allowed <> 'NaN'::numeric))",
            name="chk_claim_analysis_ratios",
        ),
        sa.CheckConstraint(
            "data_completeness IS NULL OR data_completeness IN ('COMPLETE', 'PARTIAL_DATA', 'MISSING_PAYMENT_DATA', 'UNBILLED', 'NO_LINES')",
            name="chk_claim_analysis_data_completeness",
        ),
        sa.CheckConstraint(
            "consistency_status IS NULL OR consistency_status IN ('PERFECT_MATCH', 'ROUNDING_VARIANCE', 'MATERIAL_DISCREPANCY', 'CURRENCY_MISMATCH', 'DATA_INCOMPLETE')",
            name="chk_claim_analysis_consistency_status",
        ),
        sa.CheckConstraint(
            "remittance_status IS NULL OR remittance_status IN ('BALANCED', 'ROUNDING_VARIANCE', 'UNRECONCILED_GAP', 'MISSING_REMITTANCE', 'MISSING_CLAIM_TOTALS')",
            name="chk_claim_analysis_remittance_status",
        ),
        sa.CheckConstraint(
            "(remittance_status IS NULL AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NULL AND remittance_unreconciled_delta IS NULL) "
            "OR (remittance_status IS NOT NULL AND ("
            "(remittance_status = 'BALANCED' AND is_remittance_reconciled = TRUE AND remittance_unreconciled_delta IS NOT NULL AND remittance_unreconciled_delta = 0.00 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'ROUNDING_VARIANCE' AND is_remittance_reconciled = TRUE AND remittance_unreconciled_delta IS NOT NULL AND ABS(remittance_unreconciled_delta) > 0.00 AND ABS(remittance_unreconciled_delta) <= 0.05 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'UNRECONCILED_GAP' AND is_remittance_reconciled = FALSE AND remittance_unreconciled_delta IS NOT NULL AND ABS(remittance_unreconciled_delta) > 0.05 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'MISSING_REMITTANCE' AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NULL AND remittance_unreconciled_delta IS NULL) "
            "OR (remittance_status = 'MISSING_CLAIM_TOTALS' AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric AND remittance_unreconciled_delta IS NULL)"
            "))",
            name="chk_claim_analysis_remittance_integrity",
        ),
        sa.CheckConstraint(
            "assigned_segment IS NULL OR assigned_segment IN ('HIGH_DOLLAR_SURGICAL', 'MULTI_LINE_DIAGNOSTIC', 'EMERGENCY_E_AND_M', 'ROUTINE_OUTPATIENT', 'OTHER')",
            name="chk_claim_analysis_segment",
        ),
        sa.CheckConstraint(
            "segmentation_confidence IS NULL OR (segmentation_confidence >= 0.0 AND segmentation_confidence <= 1.0 AND segmentation_confidence <> 'NaN'::double precision AND segmentation_confidence <> 'Infinity'::double precision AND segmentation_confidence <> '-Infinity'::double precision)",
            name="chk_claim_analysis_confidence_bounds",
        ),
        sa.CheckConstraint(
            "anomaly_score IS NULL OR (anomaly_score >= 0.0 AND anomaly_score <= 1.0 AND anomaly_score <> 'NaN'::double precision AND anomaly_score <> 'Infinity'::double precision AND anomaly_score <> '-Infinity'::double precision)",
            name="chk_claim_analysis_score_bounds",
        ),
        sa.CheckConstraint(
            "anomaly_severity IS NULL OR anomaly_severity IN ('NORMAL', 'LOW', 'MEDIUM', 'HIGH', 'INSUFFICIENT_DATA')",
            name="chk_claim_analysis_anomaly_severity",
        ),
        sa.CheckConstraint(
            "detection_method IS NULL OR detection_method IN ('ROBUST_MAD_PAYER', 'ROBUST_MAD_SERVICE_CODE', 'CMS_PUF_BENCHMARK', 'ISOLATION_FOREST', 'INSUFFICIENT_DATA')",
            name="chk_claim_analysis_detection_method",
        ),
        sa.CheckConstraint(
            "(anomaly_severity IS NULL AND is_anomaly = FALSE) "
            "OR (anomaly_severity IS NOT NULL AND anomaly_severity IN ('NORMAL', 'INSUFFICIENT_DATA') AND is_anomaly = FALSE) "
            "OR (anomaly_severity IS NOT NULL AND anomaly_severity IN ('LOW', 'MEDIUM', 'HIGH') AND is_anomaly = TRUE)",
            name="chk_claim_analysis_anomaly_severity_alignment",
        ),
        schema="public",
    )

    op.create_index("uq_claim_analysis_version_intake", "claim_analysis", ["intake_id", "analysis_version"], unique=True, schema="public", postgresql_where=sa.text("intake_id IS NOT NULL"))
    op.create_index("uq_claim_analysis_version_dispute", "claim_analysis", ["dispute_claim_id", "analysis_version"], unique=True, schema="public", postgresql_where=sa.text("dispute_claim_id IS NOT NULL"))
    op.create_index("uq_claim_analysis_latest_intake", "claim_analysis", ["intake_id"], unique=True, schema="public", postgresql_where=sa.text("intake_id IS NOT NULL AND is_latest = TRUE"))
    op.create_index("uq_claim_analysis_latest_dispute", "claim_analysis", ["dispute_claim_id"], unique=True, schema="public", postgresql_where=sa.text("dispute_claim_id IS NOT NULL AND is_latest = TRUE"))
    op.create_index("idx_claim_analysis_cohort", "claim_analysis", ["anomaly_cohort_key"], unique=False, schema="public", postgresql_where=sa.text("anomaly_cohort_key IS NOT NULL"))
    op.create_index("idx_claim_analysis_created_at", "claim_analysis", ["created_at"], unique=False, schema="public")

    op.create_table(
        "claim_line_analysis",
        sa.Column("line_analysis_id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("analysis_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("intake_line_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("line_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("billed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("allowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("paid_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("disallowed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("disputed_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("payment_ratio_billed", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("payment_ratio_allowed", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("line_details", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False),
        sa.PrimaryKeyConstraint("line_analysis_id"),
        sa.ForeignKeyConstraint(["analysis_id"], ["public.claim_analysis.analysis_id"], name="fk_claim_line_analysis_parent", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["intake_line_id"], ["public.claim_intake_line.intake_line_id"], name="fk_claim_line_analysis_intake_line", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["line_item_id"], ["public.dispute_line_item.line_item_id"], name="fk_claim_line_analysis_dispute_line", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "(intake_line_id IS NOT NULL AND line_item_id IS NULL) "
            "OR (intake_line_id IS NULL AND line_item_id IS NOT NULL)",
            name="chk_claim_line_analysis_source_exclusivity",
        ),
        sa.CheckConstraint("line_number IS NOT NULL AND line_number >= 1", name="chk_claim_line_analysis_line_num"),
        sa.CheckConstraint("currency IS NULL OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')", name="chk_claim_line_analysis_currency"),
        sa.CheckConstraint(
            "(billed_amount IS NULL OR (billed_amount >= 0 AND billed_amount <> 'NaN'::numeric)) "
            "AND (allowed_amount IS NULL OR (allowed_amount >= 0 AND allowed_amount <> 'NaN'::numeric)) "
            "AND (paid_amount IS NULL OR (paid_amount >= 0 AND paid_amount <> 'NaN'::numeric)) "
            "AND (disputed_amount IS NULL OR (disputed_amount >= 0 AND disputed_amount <> 'NaN'::numeric))",
            name="chk_claim_line_analysis_amounts",
        ),
        sa.CheckConstraint("disallowed_amount IS NULL OR disallowed_amount <> 'NaN'::numeric", name="chk_claim_line_analysis_disallowed_finite"),
        sa.CheckConstraint(
            "(payment_ratio_billed IS NULL OR (payment_ratio_billed >= 0 AND payment_ratio_billed <> 'NaN'::numeric)) "
            "AND (payment_ratio_allowed IS NULL OR (payment_ratio_allowed >= 0 AND payment_ratio_allowed <> 'NaN'::numeric))",
            name="chk_claim_line_analysis_ratios",
        ),
        schema="public",
    )

    op.create_index("uq_claim_line_analysis_line", "claim_line_analysis", ["analysis_id", "line_number"], unique=True, schema="public")
    op.create_index("idx_claim_line_analysis_intake_line", "claim_line_analysis", ["intake_line_id"], unique=False, schema="public", postgresql_where=sa.text("intake_line_id IS NOT NULL"))
    op.create_index("idx_claim_line_analysis_dispute_line", "claim_line_analysis", ["line_item_id"], unique=False, schema="public", postgresql_where=sa.text("line_item_id IS NOT NULL"))

    op.execute(_script_a_functions_sql())
    op.execute(_script_a_triggers_sql())
    op.execute("RESET ROLE;")

    # Step 2: Script B (Source-line protection triggers)
    op.execute(_script_b_sql())

    # Step 3: Script C1 (A02-only grants & pg_default_acl verification)
    op.execute(_script_c1_sql())

    # Step 3B: Optional Topology B isolated A01 lock grants
    if os.getenv("A02_ENABLE_TOPOLOGY_B", "false").lower() == "true":
        op.execute(get_script_c2_sql())


def downgrade() -> None:
    # Step 1 (Topology B if present & proven): Reverse Script C2 grants + drop proven ledger
    op.execute(get_rollback_c2_sql())

    # Step 2: Rollback Script C1
    op.execute("""
SET LOCAL ROLE preidr_admin;
REVOKE ALL PRIVILEGES ON TABLE public.claim_analysis FROM role_preidr_engine, role_analyst, role_app_readonly;
REVOKE ALL PRIVILEGES ON TABLE public.claim_line_analysis FROM role_preidr_engine, role_analyst, role_app_readonly;
REVOKE ALL ON FUNCTION public.fn_derive_claim_lock_key(INT, UUID) FROM role_preidr_engine;
RESET ROLE;
""")

    # Step 3: Rollback Script B
    op.execute("""
DROP TRIGGER IF EXISTS trg_prevent_claim_intake_line_reassignment ON public.claim_intake_line;
DROP TRIGGER IF EXISTS trg_prevent_dispute_line_reassignment ON public.dispute_line_item;
SET LOCAL ROLE preidr_admin;
DROP FUNCTION IF EXISTS public.fn_prevent_referenced_source_line_reassignment();
RESET ROLE;
""")

    # Step 4: Rollback Script A
    op.execute("""
SET LOCAL ROLE preidr_admin;
DROP TRIGGER IF EXISTS trg_enforce_completed_analysis_line_count ON public.claim_analysis;
DROP TRIGGER IF EXISTS trg_prevent_claim_line_analysis_truncate ON public.claim_line_analysis;
DROP TRIGGER IF EXISTS trg_prevent_claim_line_mutation ON public.claim_line_analysis;
DROP TRIGGER IF EXISTS trg_prevent_claim_analysis_truncate ON public.claim_analysis;
DROP TRIGGER IF EXISTS trg_prevent_claim_analysis_deletion ON public.claim_analysis;
DROP TRIGGER IF EXISTS trg_prevent_claim_analysis_mutation ON public.claim_analysis;
DROP TRIGGER IF EXISTS trg_validate_claim_line_analysis_parent ON public.claim_line_analysis;
DROP TRIGGER IF EXISTS trg_validate_claim_analysis_snapshot ON public.claim_analysis;
""")

    op.drop_index("idx_claim_line_analysis_dispute_line", table_name="claim_line_analysis", schema="public")
    op.drop_index("idx_claim_line_analysis_intake_line", table_name="claim_line_analysis", schema="public")
    op.drop_index("uq_claim_line_analysis_line", table_name="claim_line_analysis", schema="public")
    op.drop_table("claim_line_analysis", schema="public")

    op.drop_index("idx_claim_analysis_created_at", table_name="claim_analysis", schema="public")
    op.drop_index("idx_claim_analysis_cohort", table_name="claim_analysis", schema="public")
    op.drop_index("uq_claim_analysis_latest_dispute", table_name="claim_analysis", schema="public")
    op.drop_index("uq_claim_analysis_latest_intake", table_name="claim_analysis", schema="public")
    op.drop_index("uq_claim_analysis_version_dispute", table_name="claim_analysis", schema="public")
    op.drop_index("uq_claim_analysis_version_intake", table_name="claim_analysis", schema="public")
    op.drop_table("claim_analysis", schema="public")

    op.execute("""
DROP FUNCTION IF EXISTS public.fn_enforce_completed_analysis_line_count();
DROP FUNCTION IF EXISTS public.fn_prevent_claim_line_mutation();
DROP FUNCTION IF EXISTS public.fn_prevent_claim_analysis_truncate();
DROP FUNCTION IF EXISTS public.fn_prevent_claim_analysis_deletion();
DROP FUNCTION IF EXISTS public.fn_prevent_claim_analysis_mutation();
DROP FUNCTION IF EXISTS public.fn_validate_claim_line_analysis_parent();
DROP FUNCTION IF EXISTS public.fn_validate_claim_analysis_snapshot();
DROP FUNCTION IF EXISTS public.fn_derive_claim_lock_key(INT, UUID);
RESET ROLE;
""")

    # Step 5: Provenance-verified Rollback Script 00
    op.execute(_rollback_00_sql())
