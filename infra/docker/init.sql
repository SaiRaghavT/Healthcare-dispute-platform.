--
-- PostgreSQL database dump
--

\restrict 1iAL5epZRZFY9CihacB6CH96VihZUcptNwT9M2Ml2B5Be8ao9UqbW6yyNjxHAzw

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;


--
-- Name: EXTENSION pgcrypto; Type: COMMENT; Schema: -; Owner: 
--

COMMENT ON EXTENSION pgcrypto IS 'cryptographic functions';


--
-- Name: app_authenticate_user_lookup(text); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_authenticate_user_lookup(p_email text) RETURNS TABLE(user_id uuid, password_hash text, is_active boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        u.user_id,
        u.password_hash::TEXT,
        u.is_active
    FROM public.app_user u
    WHERE LOWER(u.email) = LOWER(TRIM(p_email))
    LIMIT 1;
$$;


ALTER FUNCTION public.app_authenticate_user_lookup(p_email text) OWNER TO postgres;

--
-- Name: app_authenticate_user_memberships(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_authenticate_user_memberships(p_user_id uuid) RETURNS TABLE(organization_id uuid, organization_name text, organization_type text, role_id uuid, role_name text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        uo.organization_id,
        o.organization_name::TEXT,
        uo.organization_type::TEXT,
        uo.role_id,
        r.role_name::TEXT
    FROM public.user_organization uo
    JOIN public.organization o
        ON o.organization_id = uo.organization_id
    JOIN public.role r
        ON r.role_id = uo.role_id
       AND r.organization_type = uo.organization_type
    JOIN public.app_user au
        ON au.user_id = uo.user_id
    WHERE uo.user_id = p_user_id
      AND uo.is_active = TRUE
      AND o.is_active = TRUE
      AND au.is_active = TRUE
    ORDER BY o.organization_name;
$$;


ALTER FUNCTION public.app_authenticate_user_memberships(p_user_id uuid) OWNER TO postgres;

--
-- Name: app_can_view_document(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_can_view_document(p_document_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.document d
            WHERE d.document_id = p_document_id
              AND (
                  d.organization_id =
                      NULLIF(
                          current_setting('app.organization_id', true),
                          ''
                      )::UUID
                  OR (
                      d.visibility = 'SHARED'
                      AND d.dispute_id IS NOT NULL
                      AND public.app_current_user_is_active_dispute_party(
                          d.dispute_id
                      )
                  )
              )
        );
$$;


ALTER FUNCTION public.app_can_view_document(p_document_id uuid) OWNER TO postgres;

--
-- Name: app_current_user_can_manage_dispute_party(uuid, uuid, text); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_can_manage_dispute_party(p_dispute_id uuid, p_party_organization_id uuid, p_party_role text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.dispute_case dc
            WHERE dc.dispute_id = p_dispute_id
              AND dc.organization_id =
                  NULLIF(
                      current_setting('app.organization_id', true),
                      ''
                  )::UUID
              AND (
                  (
                      p_party_role = 'PRIMARY'
                      AND p_party_organization_id = dc.organization_id
                  )
                  OR
                  (
                      p_party_role = 'OPPOSING'
                      AND dc.opposing_organization_id IS NOT NULL
                      AND p_party_organization_id =
                          dc.opposing_organization_id
                  )
              )
        );
$$;


ALTER FUNCTION public.app_current_user_can_manage_dispute_party(p_dispute_id uuid, p_party_organization_id uuid, p_party_role text) OWNER TO postgres;

--
-- Name: app_current_user_can_view_organization(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_can_view_organization(p_target_organization_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND (
            p_target_organization_id =
                NULLIF(
                    current_setting('app.organization_id', true),
                    ''
                )::UUID
            OR EXISTS (
                SELECT 1
                FROM public.dispute_party own_party
                JOIN public.dispute_party other_party
                    ON other_party.dispute_id = own_party.dispute_id
                WHERE own_party.organization_id =
                    NULLIF(
                        current_setting('app.organization_id', true),
                        ''
                    )::UUID
                  AND own_party.is_active = TRUE
                  AND other_party.organization_id =
                    p_target_organization_id
                  AND other_party.is_active = TRUE
            )
        );
$$;


ALTER FUNCTION public.app_current_user_can_view_organization(p_target_organization_id uuid) OWNER TO postgres;

--
-- Name: app_current_user_has_active_membership(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_has_active_membership() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.user_organization uo
        JOIN public.app_user au
            ON au.user_id = uo.user_id
        JOIN public.organization o
            ON o.organization_id = uo.organization_id
        WHERE uo.user_id =
            NULLIF(current_setting('app.user_id', true), '')::UUID
          AND uo.organization_id =
            NULLIF(current_setting('app.organization_id', true), '')::UUID
          AND uo.is_active = TRUE
          AND au.is_active = TRUE
          AND o.is_active = TRUE
    );
$$;


ALTER FUNCTION public.app_current_user_has_active_membership() OWNER TO postgres;

--
-- Name: app_current_user_is_active_dispute_party(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_is_active_dispute_party(p_dispute_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.dispute_party dp
            WHERE dp.dispute_id = p_dispute_id
              AND dp.organization_id =
                  NULLIF(
                      current_setting('app.organization_id', true),
                      ''
                  )::UUID
              AND dp.is_active = TRUE
        );
$$;


ALTER FUNCTION public.app_current_user_is_active_dispute_party(p_dispute_id uuid) OWNER TO postgres;

--
-- Name: app_current_user_owns_dispute(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_owns_dispute(p_dispute_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.dispute_case dc
            WHERE dc.dispute_id = p_dispute_id
              AND dc.organization_id =
                  NULLIF(
                      current_setting('app.organization_id', true),
                      ''
                  )::UUID
        );
$$;


ALTER FUNCTION public.app_current_user_owns_dispute(p_dispute_id uuid) OWNER TO postgres;

--
-- Name: app_current_user_owns_document(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_owns_document(p_document_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.document d
            WHERE d.document_id = p_document_id
              AND d.organization_id =
                  NULLIF(
                      current_setting('app.organization_id', true),
                      ''
                  )::UUID
        );
$$;


ALTER FUNCTION public.app_current_user_owns_document(p_document_id uuid) OWNER TO postgres;

--
-- Name: app_current_user_owns_patient(uuid); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.app_current_user_owns_patient(p_patient_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'public'
    AS $$
    SELECT
        public.app_current_user_has_active_membership()
        AND EXISTS (
            SELECT 1
            FROM public.patient p
            WHERE p.patient_id = p_patient_id
              AND p.organization_id =
                  NULLIF(
                      current_setting('app.organization_id', true),
                      ''
                  )::UUID
        );
$$;


ALTER FUNCTION public.app_current_user_owns_patient(p_patient_id uuid) OWNER TO postgres;

--
-- Name: fn_bind_underpayment_analysis(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.fn_bind_underpayment_analysis() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.analysis_kind,NEW.analysis_id,NEW.legacy_analysis_id,NEW.canonical_analysis_id,
               NEW.analysis_version,NEW.source_snapshot_hash,NEW.provider_organization_id)
          IS DISTINCT FROM ROW(OLD.analysis_kind,OLD.analysis_id,OLD.legacy_analysis_id,OLD.canonical_analysis_id,
               OLD.analysis_version,OLD.source_snapshot_hash,OLD.provider_organization_id) THEN
          RAISE EXCEPTION 'A03 source binding is immutable' USING ERRCODE='23514';
        END IF;
      ELSIF NEW.analysis_kind='LEGACY' AND NEW.legacy_analysis_id IS NULL THEN
        -- Compatibility for existing legacy INSERT clients: keep their real FK.
        NEW.legacy_analysis_id := NEW.analysis_id;
      END IF;
      IF NEW.analysis_kind='CANONICAL_CLAIM' AND (NOT EXISTS (
        SELECT 1 FROM public.canonical_claim_analysis a JOIN public.canonical_claim c
          ON c.canonical_claim_id=a.canonical_claim_id
        WHERE a.analysis_id=NEW.canonical_analysis_id AND a.analysis_id=NEW.analysis_id
          AND a.analysis_version=NEW.analysis_version AND a.source_snapshot_hash=NEW.source_snapshot_hash
          AND c.provider_organization_id=NEW.provider_organization_id)
        OR EXISTS (SELECT 1 FROM public.claim_analysis WHERE analysis_id=NEW.analysis_id)) THEN
        RAISE EXCEPTION 'Independent A03 provenance mismatch' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END; $$;


ALTER FUNCTION public.fn_bind_underpayment_analysis() OWNER TO postgres;

--
-- Name: fn_derive_claim_lock_key(integer, uuid); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_derive_claim_lock_key(p_namespace integer, p_claim_id uuid) RETURNS bigint
    LANGUAGE plpgsql IMMUTABLE STRICT
    AS $$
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
$$;


ALTER FUNCTION public.fn_derive_claim_lock_key(p_namespace integer, p_claim_id uuid) OWNER TO preidr_admin;

--
-- Name: fn_enforce_completed_analysis_line_count(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_enforce_completed_analysis_line_count() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


ALTER FUNCTION public.fn_enforce_completed_analysis_line_count() OWNER TO preidr_admin;

--
-- Name: fn_prevent_app_auth_audit_mutation(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.fn_prevent_app_auth_audit_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'app_auth_audit_event is append-only';
END;
$$;


ALTER FUNCTION public.fn_prevent_app_auth_audit_mutation() OWNER TO postgres;

--
-- Name: fn_prevent_claim_analysis_deletion(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_claim_analysis_deletion() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'claim_analysis records are immutable historical snapshots. Deletion is prohibited (analysis_id: %, status: %, version: %).',
        OLD.analysis_id, OLD.analysis_status, OLD.analysis_version
        USING ERRCODE = '55000';
END;
$$;


ALTER FUNCTION public.fn_prevent_claim_analysis_deletion() OWNER TO preidr_admin;

--
-- Name: fn_prevent_claim_analysis_mutation(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_claim_analysis_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


ALTER FUNCTION public.fn_prevent_claim_analysis_mutation() OWNER TO preidr_admin;

--
-- Name: fn_prevent_claim_analysis_truncate(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_claim_analysis_truncate() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'TRUNCATE is strictly prohibited on table public.%. Historical analysis snapshots are immutable legal records.',
        TG_TABLE_NAME USING ERRCODE = '55000';
END;
$$;


ALTER FUNCTION public.fn_prevent_claim_analysis_truncate() OWNER TO preidr_admin;

--
-- Name: fn_prevent_claim_line_mutation(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_claim_line_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


ALTER FUNCTION public.fn_prevent_claim_line_mutation() OWNER TO preidr_admin;

--
-- Name: fn_prevent_referenced_source_line_reassignment(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_referenced_source_line_reassignment() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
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
$$;


ALTER FUNCTION public.fn_prevent_referenced_source_line_reassignment() OWNER TO preidr_admin;

--
-- Name: fn_prevent_remittance_evidence_mutation(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_prevent_remittance_evidence_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  RAISE EXCEPTION 'Remittance evidence is append-only.' USING ERRCODE = '55000';
END;
$$;


ALTER FUNCTION public.fn_prevent_remittance_evidence_mutation() OWNER TO preidr_admin;

--
-- Name: fn_protect_a01_source_evidence(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.fn_protect_a01_source_evidence() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
    BEGIN
      IF TG_OP = 'TRUNCATE' THEN
        IF EXISTS (SELECT 1 FROM public.claim_intake
                   WHERE validation_result ? '_a01_source') THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
        RETURN NULL;
      END IF;
      IF OLD.validation_result ? '_a01_source' THEN
        IF TG_OP = 'DELETE' THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
        IF OLD.validation_result->'_a01_source' IS DISTINCT FROM NEW.validation_result->'_a01_source'
           OR OLD.raw_source IS DISTINCT FROM NEW.raw_source
           OR OLD.source_system IS DISTINCT FROM NEW.source_system
           OR OLD.source_claim_id IS DISTINCT FROM NEW.source_claim_id
           OR OLD.provider_organization_id IS DISTINCT FROM NEW.provider_organization_id THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
      END IF;
      IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
    END; $$;


ALTER FUNCTION public.fn_protect_a01_source_evidence() OWNER TO postgres;

--
-- Name: fn_protect_canonical_history(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.fn_protect_canonical_history() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
        BEGIN RAISE EXCEPTION 'Canonical claim and analysis history is immutable'; END; $$;


ALTER FUNCTION public.fn_protect_canonical_history() OWNER TO postgres;

--
-- Name: fn_validate_canonical_revision(); Type: FUNCTION; Schema: public; Owner: postgres
--

CREATE FUNCTION public.fn_validate_canonical_revision() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog'
    AS $$
    DECLARE previous public.canonical_claim%ROWTYPE; new_version text;
    BEGIN
      IF NEW.supersedes_canonical_claim_id IS NOT NULL THEN
        SELECT * INTO previous FROM public.canonical_claim
          WHERE canonical_claim_id=NEW.supersedes_canonical_claim_id;
        new_version := NEW.normalized_claim #>> '{provenance,resource_version}';
        IF NOT FOUND OR previous.provider_organization_id IS DISTINCT FROM NEW.provider_organization_id
          OR previous.source_system IS DISTINCT FROM NEW.source_system
          OR previous.source_claim_id IS DISTINCT FROM NEW.source_claim_id
          OR NEW.registration_version <> previous.registration_version+1
          OR new_version IS NULL OR new_version IS NOT DISTINCT FROM previous.resource_version THEN
          RAISE EXCEPTION 'Invalid canonical resource revision lineage' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END; $$;


ALTER FUNCTION public.fn_validate_canonical_revision() OWNER TO postgres;

--
-- Name: fn_validate_claim_analysis_snapshot(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_validate_claim_analysis_snapshot() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


ALTER FUNCTION public.fn_validate_claim_analysis_snapshot() OWNER TO preidr_admin;

--
-- Name: fn_validate_claim_line_analysis_parent(); Type: FUNCTION; Schema: public; Owner: preidr_admin
--

CREATE FUNCTION public.fn_validate_claim_line_analysis_parent() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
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
$$;


ALTER FUNCTION public.fn_validate_claim_line_analysis_parent() OWNER TO preidr_admin;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: a02_script00_state_ledger; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.a02_script00_state_ledger (
    object_type text NOT NULL,
    object_name text NOT NULL,
    privilege_type text NOT NULL,
    grantee text NOT NULL,
    grantor text NOT NULL,
    ledger_oid oid NOT NULL,
    ledger_class_xmin text NOT NULL,
    alembic_revision text NOT NULL
);


ALTER TABLE public.a02_script00_state_ledger OWNER TO postgres;

--
-- Name: TABLE a02_script00_state_ledger; Type: COMMENT; Schema: public; Owner: postgres
--

COMMENT ON TABLE public.a02_script00_state_ledger IS 'alembic_revision=20261110_0001;oid=90554;xmin=9688;component=script_00_ledger';


--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO postgres;

--
-- Name: app_auth_audit_event; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_auth_audit_event (
    event_id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid,
    session_id uuid,
    event_type character varying(64) NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    ip_address character varying(64),
    user_agent character varying(512),
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    organization_id uuid,
    resource_type character varying(32),
    resource_id uuid,
    request_id character varying(128),
    outcome character varying(16),
    CONSTRAINT chk_app_auth_audit_outcome CHECK (((outcome IS NULL) OR ((outcome)::text = ANY ((ARRAY['SUCCESS'::character varying, 'FAILURE'::character varying])::text[])))),
    CONSTRAINT chk_app_auth_audit_resource_type CHECK (((resource_type IS NULL) OR ((resource_type)::text = ANY ((ARRAY['STAGED_CLAIM'::character varying, 'DISPUTE_CLAIM'::character varying, 'ANALYSIS'::character varying, 'UNDERPAYMENT_ASSESSMENT'::character varying, 'CANONICAL_CLAIM'::character varying])::text[]))))
);


ALTER TABLE public.app_auth_audit_event OWNER TO postgres;

--
-- Name: app_permission; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_permission (
    permission_id uuid DEFAULT gen_random_uuid() NOT NULL,
    code character varying(100) NOT NULL,
    description character varying(255) NOT NULL
);


ALTER TABLE public.app_permission OWNER TO postgres;

--
-- Name: app_role; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_role (
    role_id uuid DEFAULT gen_random_uuid() NOT NULL,
    code character varying(64) NOT NULL,
    description character varying(255) NOT NULL
);


ALTER TABLE public.app_role OWNER TO postgres;

--
-- Name: app_role_permission; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_role_permission (
    role_permission_id uuid DEFAULT gen_random_uuid() NOT NULL,
    role_id uuid NOT NULL,
    permission_id uuid NOT NULL,
    granted_by_user_id uuid,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_by_user_id uuid,
    revoked_at timestamp with time zone,
    CONSTRAINT chk_app_role_permission_revocation CHECK ((((revoked_at IS NULL) AND (revoked_by_user_id IS NULL)) OR (revoked_at IS NOT NULL)))
);


ALTER TABLE public.app_role_permission OWNER TO postgres;

--
-- Name: app_user; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_user (
    user_id uuid DEFAULT gen_random_uuid() NOT NULL,
    full_name character varying(255) NOT NULL,
    email character varying(255) NOT NULL,
    password_hash text,
    is_active boolean DEFAULT true,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    email_normalized character varying(320) NOT NULL,
    display_name character varying(200) NOT NULL,
    CONSTRAINT chk_app_user_email_normalized CHECK (((email_normalized)::text = lower(btrim((email_normalized)::text))))
);


ALTER TABLE public.app_user OWNER TO postgres;

--
-- Name: app_user_role; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_user_role (
    assignment_id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    role_id uuid NOT NULL,
    granted_by_user_id uuid,
    granted_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_by_user_id uuid,
    revoked_at timestamp with time zone,
    CONSTRAINT chk_app_user_role_revocation CHECK ((((revoked_at IS NULL) AND (revoked_by_user_id IS NULL)) OR (revoked_at IS NOT NULL)))
);


ALTER TABLE public.app_user_role OWNER TO postgres;

--
-- Name: app_user_session; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.app_user_session (
    session_id uuid NOT NULL,
    token_family_id uuid NOT NULL,
    user_id uuid NOT NULL,
    refresh_token_hash character varying(64) NOT NULL,
    csrf_token_hash character varying(64) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    replaced_by_session_id uuid,
    user_agent character varying(512),
    ip_address character varying(64)
);


ALTER TABLE public.app_user_session OWNER TO postgres;

--
-- Name: audit_log; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.audit_log (
    audit_log_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid,
    actor_user_id uuid,
    dispute_id uuid,
    entity_type character varying(100) NOT NULL,
    entity_id uuid,
    action character varying(100) NOT NULL,
    old_values jsonb,
    new_values jsonb,
    ip_address inet,
    user_agent text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.audit_log OWNER TO postgres;

--
-- Name: canonical_claim; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.canonical_claim (
    canonical_claim_id uuid DEFAULT gen_random_uuid() NOT NULL,
    intake_id uuid NOT NULL,
    provider_organization_id uuid NOT NULL,
    registered_by_user_id uuid NOT NULL,
    source_system character varying(100) NOT NULL,
    source_claim_id character varying(255) NOT NULL,
    source_payload_sha256 character varying(64) NOT NULL,
    registration_comment text,
    normalized_claim jsonb NOT NULL,
    registered_at timestamp with time zone DEFAULT now() NOT NULL,
    registration_version integer DEFAULT 1 NOT NULL,
    supersedes_canonical_claim_id uuid,
    resource_version text GENERATED ALWAYS AS ((normalized_claim #>> '{provenance,resource_version}'::text[])) STORED,
    CONSTRAINT chk_canonical_claim_normalized_lines CHECK (((jsonb_typeof(normalized_claim) = 'object'::text) AND COALESCE((jsonb_typeof((normalized_claim -> 'lines'::text)) = 'array'::text), false) AND (COALESCE(jsonb_array_length((normalized_claim -> 'lines'::text)), 0) > 0))),
    CONSTRAINT chk_canonical_claim_resource_version CHECK (((resource_version IS NULL) OR (resource_version ~ '^[A-Za-z0-9.-]{1,64}$'::text))),
    CONSTRAINT chk_canonical_claim_revision_shape CHECK ((((registration_version = 1) AND (supersedes_canonical_claim_id IS NULL)) OR ((registration_version > 1) AND (supersedes_canonical_claim_id IS NOT NULL)))),
    CONSTRAINT chk_canonical_claim_source_hash CHECK (((source_payload_sha256)::text ~ '^[a-f0-9]{64}$'::text))
);


ALTER TABLE public.canonical_claim OWNER TO postgres;

--
-- Name: canonical_claim_analysis; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.canonical_claim_analysis (
    analysis_id uuid DEFAULT gen_random_uuid() NOT NULL,
    canonical_claim_id uuid NOT NULL,
    analysis_version integer NOT NULL,
    source_snapshot_hash character varying(64) NOT NULL,
    result jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_canonical_claim_analysis_hash CHECK ((((source_snapshot_hash)::text ~ '^[a-f0-9]{64}$'::text) AND COALESCE(((result ->> 'source_snapshot_hash'::text) = (source_snapshot_hash)::text), false))),
    CONSTRAINT chk_canonical_claim_analysis_version CHECK ((analysis_version >= 1))
);


ALTER TABLE public.canonical_claim_analysis OWNER TO postgres;

--
-- Name: claim_adjustment; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.claim_adjustment (
    adjustment_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_claim_id uuid NOT NULL,
    dispute_id uuid NOT NULL,
    group_code character varying(10) NOT NULL,
    reason_code character varying(10) NOT NULL,
    adjustment_amount numeric(18,2) NOT NULL,
    source_system character varying(50) DEFAULT 'CLAIM_ADJUDICATION'::character varying,
    source_reference character varying(100),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_claim_adjustment_amount CHECK ((adjustment_amount >= (0)::numeric))
);


ALTER TABLE public.claim_adjustment OWNER TO postgres;

--
-- Name: claim_analysis; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.claim_analysis (
    analysis_id uuid DEFAULT gen_random_uuid() NOT NULL,
    intake_id uuid,
    dispute_claim_id uuid,
    dispute_id uuid,
    analysis_version integer DEFAULT 1 NOT NULL,
    is_latest boolean DEFAULT true NOT NULL,
    analysis_status character varying(30) DEFAULT 'COMPLETED'::character varying NOT NULL,
    source_snapshot jsonb NOT NULL,
    source_snapshot_canonical text NOT NULL,
    source_snapshot_hash character varying(64) NOT NULL,
    currency character varying(3),
    currency_consistent boolean DEFAULT true NOT NULL,
    header_billed_amount numeric(18,2),
    header_allowed_amount numeric(18,2),
    header_paid_amount numeric(18,2),
    line_total_billed_amount numeric(18,2),
    line_total_allowed_amount numeric(18,2),
    line_total_paid_amount numeric(18,2),
    effective_billed_amount numeric(18,2),
    effective_billed_source character varying(30) DEFAULT 'UNAVAILABLE'::character varying NOT NULL,
    effective_allowed_amount numeric(18,2),
    effective_allowed_source character varying(30) DEFAULT 'UNAVAILABLE'::character varying NOT NULL,
    effective_paid_amount numeric(18,2),
    effective_paid_source character varying(30) DEFAULT 'UNAVAILABLE'::character varying NOT NULL,
    total_disallowed_amount numeric(18,2),
    total_disputed_amount numeric(18,2),
    payment_ratio_billed numeric(10,6),
    payment_ratio_allowed numeric(10,6),
    data_completeness character varying(30),
    consistency_status character varying(30),
    remittance_status character varying(30),
    is_remittance_reconciled boolean DEFAULT false NOT NULL,
    remittance_total_adjustments numeric(18,2),
    remittance_unreconciled_delta numeric(18,2),
    assigned_segment character varying(30),
    segmentation_confidence double precision,
    segmentation_model_version character varying(50),
    is_anomaly boolean DEFAULT false NOT NULL,
    anomaly_score double precision,
    anomaly_severity character varying(30),
    detection_method character varying(30),
    anomaly_cohort_key character varying(100),
    anomaly_cohort_size integer,
    anomaly_model_version character varying(50),
    analysis_details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    CONSTRAINT chk_claim_analysis_amount_sources CHECK ((((effective_billed_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying, 'UNAVAILABLE'::character varying])::text[])) AND ((effective_allowed_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying, 'UNAVAILABLE'::character varying])::text[])) AND ((effective_paid_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying, 'UNAVAILABLE'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_anomaly_severity CHECK (((anomaly_severity IS NULL) OR ((anomaly_severity)::text = ANY ((ARRAY['NORMAL'::character varying, 'LOW'::character varying, 'MEDIUM'::character varying, 'HIGH'::character varying, 'INSUFFICIENT_DATA'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_anomaly_severity_alignment CHECK ((((anomaly_severity IS NULL) AND (is_anomaly = false)) OR ((anomaly_severity IS NOT NULL) AND ((anomaly_severity)::text = ANY ((ARRAY['NORMAL'::character varying, 'INSUFFICIENT_DATA'::character varying])::text[])) AND (is_anomaly = false)) OR ((anomaly_severity IS NOT NULL) AND ((anomaly_severity)::text = ANY ((ARRAY['LOW'::character varying, 'MEDIUM'::character varying, 'HIGH'::character varying])::text[])) AND (is_anomaly = true)))),
    CONSTRAINT chk_claim_analysis_completed_fields CHECK ((((analysis_status IS NOT NULL) AND ((analysis_status)::text = 'FAILED'::text)) OR ((analysis_status IS NOT NULL) AND ((analysis_status)::text = 'COMPLETED'::text) AND (data_completeness IS NOT NULL) AND (consistency_status IS NOT NULL) AND (remittance_status IS NOT NULL) AND (assigned_segment IS NOT NULL) AND (segmentation_confidence IS NOT NULL) AND (anomaly_severity IS NOT NULL) AND (detection_method IS NOT NULL) AND (((anomaly_severity)::text = 'INSUFFICIENT_DATA'::text) OR (anomaly_score IS NOT NULL))))),
    CONSTRAINT chk_claim_analysis_confidence_bounds CHECK (((segmentation_confidence IS NULL) OR ((segmentation_confidence >= (0.0)::double precision) AND (segmentation_confidence <= (1.0)::double precision) AND (segmentation_confidence <> 'NaN'::double precision) AND (segmentation_confidence <> 'Infinity'::double precision) AND (segmentation_confidence <> '-Infinity'::double precision)))),
    CONSTRAINT chk_claim_analysis_consistency_status CHECK (((consistency_status IS NULL) OR ((consistency_status)::text = ANY ((ARRAY['PERFECT_MATCH'::character varying, 'ROUNDING_VARIANCE'::character varying, 'MATERIAL_DISCREPANCY'::character varying, 'CURRENCY_MISMATCH'::character varying, 'DATA_INCOMPLETE'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_currency_format CHECK (((currency IS NULL) OR ((currency IS NOT NULL) AND ((currency)::text ~ '^[A-Z]{3}$'::text)))),
    CONSTRAINT chk_claim_analysis_currency_mismatch_integrity CHECK ((((currency_consistent = true) AND ((consistency_status IS NULL) OR ((consistency_status)::text <> 'CURRENCY_MISMATCH'::text))) OR ((currency_consistent = false) AND (currency IS NULL) AND (line_total_billed_amount IS NULL) AND (line_total_allowed_amount IS NULL) AND (line_total_paid_amount IS NULL) AND (effective_billed_amount IS NULL) AND ((effective_billed_source)::text = 'UNAVAILABLE'::text) AND (effective_allowed_amount IS NULL) AND ((effective_allowed_source)::text = 'UNAVAILABLE'::text) AND (effective_paid_amount IS NULL) AND ((effective_paid_source)::text = 'UNAVAILABLE'::text) AND (consistency_status IS NOT NULL) AND ((consistency_status)::text = 'CURRENCY_MISMATCH'::text)))),
    CONSTRAINT chk_claim_analysis_data_completeness CHECK (((data_completeness IS NULL) OR ((data_completeness)::text = ANY ((ARRAY['COMPLETE'::character varying, 'PARTIAL_DATA'::character varying, 'MISSING_PAYMENT_DATA'::character varying, 'UNBILLED'::character varying, 'NO_LINES'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_detection_method CHECK (((detection_method IS NULL) OR ((detection_method)::text = ANY ((ARRAY['ROBUST_MAD_PAYER'::character varying, 'ROBUST_MAD_SERVICE_CODE'::character varying, 'CMS_PUF_BENCHMARK'::character varying, 'ISOLATION_FOREST'::character varying, 'INSUFFICIENT_DATA'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_disallowed_amount_finite CHECK (((total_disallowed_amount IS NULL) OR (total_disallowed_amount <> 'NaN'::numeric))),
    CONSTRAINT chk_claim_analysis_effective_amount_integrity CHECK ((((((effective_billed_source)::text = 'UNAVAILABLE'::text) AND (effective_billed_amount IS NULL)) OR (((effective_billed_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying])::text[])) AND (effective_billed_amount IS NOT NULL))) AND ((((effective_allowed_source)::text = 'UNAVAILABLE'::text) AND (effective_allowed_amount IS NULL)) OR (((effective_allowed_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying])::text[])) AND (effective_allowed_amount IS NOT NULL))) AND ((((effective_paid_source)::text = 'UNAVAILABLE'::text) AND (effective_paid_amount IS NULL)) OR (((effective_paid_source)::text = ANY ((ARRAY['HEADER'::character varying, 'DERIVED_FROM_LINES'::character varying])::text[])) AND (effective_paid_amount IS NOT NULL))))),
    CONSTRAINT chk_claim_analysis_non_negative_amounts CHECK ((((header_billed_amount IS NULL) OR ((header_billed_amount >= (0)::numeric) AND (header_billed_amount <> 'NaN'::numeric))) AND ((header_allowed_amount IS NULL) OR ((header_allowed_amount >= (0)::numeric) AND (header_allowed_amount <> 'NaN'::numeric))) AND ((header_paid_amount IS NULL) OR (header_paid_amount <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((line_total_billed_amount IS NULL) OR ((line_total_billed_amount >= (0)::numeric) AND (line_total_billed_amount <> 'NaN'::numeric))) AND ((line_total_allowed_amount IS NULL) OR ((line_total_allowed_amount >= (0)::numeric) AND (line_total_allowed_amount <> 'NaN'::numeric))) AND ((line_total_paid_amount IS NULL) OR (line_total_paid_amount <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((effective_billed_amount IS NULL) OR ((effective_billed_amount >= (0)::numeric) AND (effective_billed_amount <> 'NaN'::numeric))) AND ((effective_allowed_amount IS NULL) OR ((effective_allowed_amount >= (0)::numeric) AND (effective_allowed_amount <> 'NaN'::numeric))) AND ((effective_paid_amount IS NULL) OR (effective_paid_amount <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((total_disputed_amount IS NULL) OR ((total_disputed_amount >= (0)::numeric) AND (total_disputed_amount <> 'NaN'::numeric))))),
    CONSTRAINT chk_claim_analysis_parent_exclusivity CHECK ((((intake_id IS NOT NULL) AND (dispute_claim_id IS NULL) AND (dispute_id IS NULL)) OR ((intake_id IS NULL) AND (dispute_claim_id IS NOT NULL) AND (dispute_id IS NOT NULL)))),
    CONSTRAINT chk_claim_analysis_ratios CHECK ((((payment_ratio_billed IS NULL) OR (payment_ratio_billed <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((payment_ratio_allowed IS NULL) OR (payment_ratio_allowed <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))))),
    CONSTRAINT chk_claim_analysis_remittance_integrity CHECK ((((remittance_status IS NULL) AND (is_remittance_reconciled = false) AND (remittance_total_adjustments IS NULL) AND (remittance_unreconciled_delta IS NULL)) OR ((remittance_status IS NOT NULL) AND ((((remittance_status)::text = 'BALANCED'::text) AND (is_remittance_reconciled = true) AND (remittance_unreconciled_delta IS NOT NULL) AND (remittance_unreconciled_delta = 0.00) AND (remittance_unreconciled_delta <> 'NaN'::numeric) AND (remittance_total_adjustments IS NOT NULL) AND (remittance_total_adjustments >= 0.00) AND (remittance_total_adjustments <> 'NaN'::numeric)) OR (((remittance_status)::text = 'ROUNDING_VARIANCE'::text) AND (is_remittance_reconciled = true) AND (remittance_unreconciled_delta IS NOT NULL) AND (abs(remittance_unreconciled_delta) > 0.00) AND (abs(remittance_unreconciled_delta) <= 0.05) AND (remittance_unreconciled_delta <> 'NaN'::numeric) AND (remittance_total_adjustments IS NOT NULL) AND (remittance_total_adjustments >= 0.00) AND (remittance_total_adjustments <> 'NaN'::numeric)) OR (((remittance_status)::text = 'UNRECONCILED_GAP'::text) AND (is_remittance_reconciled = false) AND (remittance_unreconciled_delta IS NOT NULL) AND (abs(remittance_unreconciled_delta) > 0.05) AND (remittance_unreconciled_delta <> 'NaN'::numeric) AND (remittance_total_adjustments IS NOT NULL) AND (remittance_total_adjustments >= 0.00) AND (remittance_total_adjustments <> 'NaN'::numeric)) OR (((remittance_status)::text = 'MISSING_REMITTANCE'::text) AND (is_remittance_reconciled = false) AND (remittance_total_adjustments IS NULL) AND (remittance_unreconciled_delta IS NULL)) OR (((remittance_status)::text = 'MISSING_CLAIM_TOTALS'::text) AND (is_remittance_reconciled = false) AND (remittance_total_adjustments IS NOT NULL) AND (remittance_total_adjustments >= 0.00) AND (remittance_total_adjustments <> 'NaN'::numeric) AND (remittance_unreconciled_delta IS NULL)))))),
    CONSTRAINT chk_claim_analysis_remittance_status CHECK (((remittance_status IS NULL) OR ((remittance_status)::text = ANY ((ARRAY['BALANCED'::character varying, 'ROUNDING_VARIANCE'::character varying, 'UNRECONCILED_GAP'::character varying, 'MISSING_REMITTANCE'::character varying, 'MISSING_CLAIM_TOTALS'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_score_bounds CHECK (((anomaly_score IS NULL) OR ((anomaly_score >= (0.0)::double precision) AND (anomaly_score <= (1.0)::double precision) AND (anomaly_score <> 'NaN'::double precision) AND (anomaly_score <> 'Infinity'::double precision) AND (anomaly_score <> '-Infinity'::double precision)))),
    CONSTRAINT chk_claim_analysis_segment CHECK (((assigned_segment IS NULL) OR ((assigned_segment)::text = ANY ((ARRAY['HIGH_DOLLAR_SURGICAL'::character varying, 'MULTI_LINE_DIAGNOSTIC'::character varying, 'EMERGENCY_E_AND_M'::character varying, 'ROUTINE_OUTPATIENT'::character varying, 'OTHER'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_status CHECK (((analysis_status IS NOT NULL) AND ((analysis_status)::text = ANY ((ARRAY['COMPLETED'::character varying, 'FAILED'::character varying])::text[])))),
    CONSTRAINT chk_claim_analysis_version_positive CHECK (((analysis_version IS NOT NULL) AND (analysis_version >= 1)))
);


ALTER TABLE public.claim_analysis OWNER TO preidr_admin;

--
-- Name: claim_intake; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.claim_intake (
    intake_id uuid DEFAULT gen_random_uuid() NOT NULL,
    source_system character varying(100) NOT NULL,
    source_claim_id character varying(255) NOT NULL,
    claim_type character varying(100),
    claim_status character varying(50),
    claim_created_date date,
    claim_received_date timestamp with time zone DEFAULT now() NOT NULL,
    patient_id uuid,
    provider_organization_id uuid,
    payer_organization_id uuid,
    date_of_service date,
    billed_amount numeric(18,2),
    allowed_amount numeric(18,2),
    paid_amount numeric(18,2),
    currency character varying(3),
    intake_status character varying(30) DEFAULT 'RECEIVED'::character varying NOT NULL,
    validation_result jsonb,
    duplicate_result jsonb,
    raw_source jsonb NOT NULL,
    linked_dispute_claim_id uuid,
    linked_dispute_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_claim_intake_amounts CHECK ((((billed_amount IS NULL) OR (billed_amount >= (0)::numeric)) AND ((allowed_amount IS NULL) OR (allowed_amount >= (0)::numeric)) AND ((paid_amount IS NULL) OR (paid_amount >= (0)::numeric)))),
    CONSTRAINT chk_claim_intake_currency CHECK (((currency IS NULL) OR ((currency)::text ~ '^[A-Z]{3}$'::text))),
    CONSTRAINT chk_claim_intake_link_consistency CHECK ((((linked_dispute_claim_id IS NULL) AND (linked_dispute_id IS NULL)) OR ((linked_dispute_claim_id IS NOT NULL) AND (linked_dispute_id IS NOT NULL)))),
    CONSTRAINT chk_claim_intake_source CHECK (((length(TRIM(BOTH FROM source_system)) > 0) AND (length(TRIM(BOTH FROM source_claim_id)) > 0))),
    CONSTRAINT chk_claim_intake_status CHECK (((intake_status)::text = ANY ((ARRAY['RECEIVED'::character varying, 'VALIDATION_FAILED'::character varying, 'REFERENCE_FAILED'::character varying, 'PENDING_REVIEW'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED_FOR_CORRECTION'::character varying, 'READY_FOR_REVIEW'::character varying, 'DUPLICATE_REVIEW'::character varying, 'READY_TO_LINK'::character varying, 'LINKED'::character varying])::text[])))
);


ALTER TABLE public.claim_intake OWNER TO postgres;

--
-- Name: claim_intake_line; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.claim_intake_line (
    intake_line_id uuid DEFAULT gen_random_uuid() NOT NULL,
    intake_id uuid NOT NULL,
    line_number integer NOT NULL,
    service_code_system character varying(255),
    service_code character varying(255),
    description text,
    service_date date,
    units numeric(12,3),
    source_net_amount numeric(18,2),
    currency character varying(3),
    linked_dispute_line_item_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_claim_intake_line_amount CHECK (((source_net_amount IS NULL) OR (source_net_amount >= (0)::numeric))),
    CONSTRAINT chk_claim_intake_line_currency CHECK (((currency IS NULL) OR ((currency)::text ~ '^[A-Z]{3}$'::text))),
    CONSTRAINT chk_claim_intake_line_number CHECK ((line_number > 0)),
    CONSTRAINT chk_claim_intake_line_units CHECK (((units IS NULL) OR (units > (0)::numeric)))
);


ALTER TABLE public.claim_intake_line OWNER TO postgres;

--
-- Name: claim_line_analysis; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.claim_line_analysis (
    line_analysis_id uuid DEFAULT gen_random_uuid() NOT NULL,
    analysis_id uuid NOT NULL,
    intake_line_id uuid,
    line_item_id uuid,
    line_number integer NOT NULL,
    currency character varying(3),
    billed_amount numeric(18,2),
    allowed_amount numeric(18,2),
    paid_amount numeric(18,2),
    disallowed_amount numeric(18,2),
    disputed_amount numeric(18,2),
    payment_ratio_billed numeric(10,6),
    payment_ratio_allowed numeric(10,6),
    line_details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    CONSTRAINT chk_claim_line_analysis_amounts CHECK ((((billed_amount IS NULL) OR ((billed_amount >= (0)::numeric) AND (billed_amount <> 'NaN'::numeric))) AND ((allowed_amount IS NULL) OR ((allowed_amount >= (0)::numeric) AND (allowed_amount <> 'NaN'::numeric))) AND ((paid_amount IS NULL) OR (paid_amount <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((disputed_amount IS NULL) OR ((disputed_amount >= (0)::numeric) AND (disputed_amount <> 'NaN'::numeric))))),
    CONSTRAINT chk_claim_line_analysis_currency CHECK (((currency IS NULL) OR ((currency IS NOT NULL) AND ((currency)::text ~ '^[A-Z]{3}$'::text)))),
    CONSTRAINT chk_claim_line_analysis_disallowed_finite CHECK (((disallowed_amount IS NULL) OR (disallowed_amount <> 'NaN'::numeric))),
    CONSTRAINT chk_claim_line_analysis_line_num CHECK (((line_number IS NOT NULL) AND (line_number >= 1))),
    CONSTRAINT chk_claim_line_analysis_ratios CHECK ((((payment_ratio_billed IS NULL) OR (payment_ratio_billed <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))) AND ((payment_ratio_allowed IS NULL) OR (payment_ratio_allowed <> ALL (ARRAY['NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric]))))),
    CONSTRAINT chk_claim_line_analysis_source_exclusivity CHECK ((((intake_line_id IS NOT NULL) AND (line_item_id IS NULL)) OR ((intake_line_id IS NULL) AND (line_item_id IS NOT NULL))))
);


ALTER TABLE public.claim_line_analysis OWNER TO preidr_admin;

--
-- Name: clinical_condition; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.clinical_condition (
    condition_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    encounter_id uuid,
    external_condition_id character varying(255),
    source_system character varying(100),
    code_system character varying(500),
    condition_code character varying(100),
    condition_display character varying(500),
    category jsonb,
    clinical_status character varying(100),
    verification_status character varying(100),
    severity character varying(100),
    onset_datetime timestamp with time zone,
    abatement_datetime timestamp with time zone,
    recorded_date timestamp with time zone,
    body_site jsonb,
    evidence jsonb,
    raw_source jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.clinical_condition OWNER TO postgres;

--
-- Name: clinical_observation; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.clinical_observation (
    observation_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    encounter_id uuid,
    external_observation_id character varying(255),
    source_system character varying(100),
    status character varying(50),
    category jsonb,
    code_system character varying(500),
    observation_code character varying(100),
    observation_display character varying(500),
    value_type character varying(100),
    value_quantity numeric(20,6),
    value_unit character varying(100),
    value_json jsonb,
    interpretation jsonb,
    reference_range jsonb,
    effective_datetime timestamp with time zone,
    issued_at timestamp with time zone,
    performer jsonb,
    raw_source jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.clinical_observation OWNER TO postgres;

--
-- Name: clinical_procedure; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.clinical_procedure (
    procedure_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    encounter_id uuid,
    external_procedure_id character varying(255),
    source_system character varying(100),
    status character varying(50),
    code_system character varying(500),
    procedure_code character varying(100),
    procedure_display character varying(500),
    category jsonb,
    performed_start timestamp with time zone,
    performed_end timestamp with time zone,
    performer jsonb,
    body_site jsonb,
    reason jsonb,
    outcome jsonb,
    raw_source jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.clinical_procedure OWNER TO postgres;

--
-- Name: communication; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.communication (
    communication_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    dispute_id uuid,
    contact_id uuid,
    created_by uuid,
    communication_type character varying(20) NOT NULL,
    direction character varying(12),
    subject character varying(255),
    body text,
    communication_at timestamp with time zone DEFAULT now(),
    follow_up_at timestamp with time zone,
    status character varying(25) DEFAULT 'LOGGED'::character varying,
    metadata jsonb DEFAULT '{}'::jsonb,
    visibility character varying(30) DEFAULT 'ORGANIZATION_PRIVATE'::character varying NOT NULL,
    CONSTRAINT chk_communication_visibility CHECK ((((visibility)::text = ANY ((ARRAY['SHARED'::character varying, 'ORGANIZATION_PRIVATE'::character varying])::text[])) AND (((visibility)::text <> 'SHARED'::text) OR (dispute_id IS NOT NULL))))
);


ALTER TABLE public.communication OWNER TO postgres;

--
-- Name: contact; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.contact (
    contact_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    full_name character varying(255) NOT NULL,
    job_title character varying(120),
    department character varying(120),
    email character varying(255),
    phone character varying(40),
    contact_type character varying(30) DEFAULT 'GENERAL'::character varying,
    is_primary boolean DEFAULT false,
    is_active boolean DEFAULT true,
    notes text,
    created_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.contact OWNER TO postgres;

--
-- Name: contractual_benchmark; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.contractual_benchmark (
    benchmark_id uuid NOT NULL,
    benchmark_version integer NOT NULL,
    source_type character varying(40) NOT NULL,
    verification_status character varying(30) DEFAULT 'PENDING_REVIEW'::character varying NOT NULL,
    source_document_id uuid NOT NULL,
    source_document_hash character varying(64) NOT NULL,
    payer_identifier character varying(255) NOT NULL,
    provider_identifier character varying(255),
    service_code character varying(50) NOT NULL,
    modifiers jsonb DEFAULT '[]'::jsonb NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    currency character varying(3) NOT NULL,
    expected_allowed_amount numeric(18,2) NOT NULL,
    expected_amount_basis text NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    CONSTRAINT chk_contractual_benchmark_amount_basis CHECK ((length(TRIM(BOTH FROM expected_amount_basis)) > 0)),
    CONSTRAINT chk_contractual_benchmark_currency CHECK (((currency)::text ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT chk_contractual_benchmark_effective_dates CHECK (((effective_to IS NULL) OR (effective_to >= effective_from))),
    CONSTRAINT chk_contractual_benchmark_non_negative_amount CHECK ((expected_allowed_amount >= (0)::numeric)),
    CONSTRAINT chk_contractual_benchmark_payer_not_blank CHECK ((length(TRIM(BOTH FROM payer_identifier)) > 0)),
    CONSTRAINT chk_contractual_benchmark_provider_not_blank CHECK (((provider_identifier IS NULL) OR (length(TRIM(BOTH FROM provider_identifier)) > 0))),
    CONSTRAINT chk_contractual_benchmark_service_code_not_blank CHECK ((length(TRIM(BOTH FROM service_code)) > 0)),
    CONSTRAINT chk_contractual_benchmark_source_hash CHECK (((source_document_hash)::text ~ '^[a-fA-F0-9]{64}$'::text)),
    CONSTRAINT chk_contractual_benchmark_source_type CHECK (((source_type)::text = ANY ((ARRAY['PAYER_CONTRACT'::character varying, 'PROVIDER_CONTRACT'::character varying, 'CONTRACT_AMENDMENT'::character varying, 'OTHER_VERIFIED_CONTRACT'::character varying])::text[]))),
    CONSTRAINT chk_contractual_benchmark_verification_status CHECK (((verification_status)::text = ANY ((ARRAY['VERIFIED'::character varying, 'PENDING_REVIEW'::character varying, 'REJECTED'::character varying, 'EXPIRED'::character varying])::text[]))),
    CONSTRAINT chk_contractual_benchmark_version_positive CHECK ((benchmark_version >= 1))
);


ALTER TABLE public.contractual_benchmark OWNER TO postgres;

--
-- Name: dispute_case; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_case (
    dispute_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    opposing_organization_id uuid,
    dispute_reference character varying(80) NOT NULL,
    dispute_type character varying(30) NOT NULL,
    workflow_side character varying(10) NOT NULL,
    title character varying(255) NOT NULL,
    description text,
    status character varying(40) DEFAULT 'DRAFT'::character varying NOT NULL,
    priority character varying(15) DEFAULT 'NORMAL'::character varying,
    assigned_user_id uuid,
    date_of_service_start date,
    date_of_service_end date,
    date_of_initiation date,
    currency character(3) DEFAULT 'USD'::bpchar,
    source_system character varying(80) DEFAULT 'DEMO'::character varying,
    external_reference character varying(120),
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    organization_type character varying(30) NOT NULL,
    opposing_organization_type character varying(30),
    CONSTRAINT chk_dispute_case_opposing_organization_type CHECK (((opposing_organization_type IS NULL) OR ((opposing_organization_type)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying])::text[])))),
    CONSTRAINT chk_dispute_case_organization_type CHECK (((organization_type)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying])::text[]))),
    CONSTRAINT chk_dispute_case_workflow_org_types CHECK (((((workflow_side)::text = 'PROVIDER'::text) AND ((organization_type)::text = 'PROVIDER'::text) AND (((opposing_organization_id IS NULL) AND (opposing_organization_type IS NULL)) OR ((opposing_organization_id IS NOT NULL) AND ((opposing_organization_type)::text = 'PAYER'::text)))) OR (((workflow_side)::text = 'PAYER'::text) AND ((organization_type)::text = 'PAYER'::text) AND (((opposing_organization_id IS NULL) AND (opposing_organization_type IS NULL)) OR ((opposing_organization_id IS NOT NULL) AND ((opposing_organization_type)::text = 'PROVIDER'::text)))))),
    CONSTRAINT dispute_case_workflow_side_check CHECK (((workflow_side)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying])::text[])))
);


ALTER TABLE public.dispute_case OWNER TO postgres;

--
-- Name: dispute_claim; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_claim (
    dispute_claim_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    claim_number character varying(100) NOT NULL,
    claim_type character varying(30),
    claim_status character varying(30),
    patient_reference character varying(120),
    payer_claim_identifier character varying(120),
    claim_received_date date,
    claim_created_date date,
    billed_amount numeric(14,2),
    allowed_amount numeric(14,2),
    paid_amount numeric(14,2),
    currency character(3) DEFAULT 'USD'::bpchar,
    fhir_claim_id character varying(120),
    source_system character varying(80) DEFAULT 'DEMO'::character varying,
    raw_source jsonb DEFAULT '{}'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    patient_id uuid
);


ALTER TABLE public.dispute_claim OWNER TO postgres;

--
-- Name: dispute_eligibility; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_eligibility (
    eligibility_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    coverage_type character varying(40),
    plan_type character varying(40),
    service_category character varying(40),
    emergency_service boolean,
    out_of_network boolean,
    qualifying_payment_or_coverage_decision boolean,
    state_federal_jurisdiction character varying(20),
    open_negotiation_required boolean,
    eligibility_status character varying(30) DEFAULT 'PENDING'::character varying,
    determination_reason text,
    assessed_by uuid,
    assessed_at timestamp with time zone,
    evidence jsonb DEFAULT '{}'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    CONSTRAINT dispute_eligibility_eligibility_status_check CHECK (((eligibility_status)::text = ANY ((ARRAY['PENDING'::character varying, 'ELIGIBLE'::character varying, 'INELIGIBLE'::character varying, 'NEEDS_REVIEW'::character varying])::text[])))
);


ALTER TABLE public.dispute_eligibility OWNER TO postgres;

--
-- Name: dispute_line_item; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_line_item (
    line_item_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_claim_id uuid NOT NULL,
    line_number integer NOT NULL,
    service_code_system character varying(255),
    service_code character varying(80),
    service_description text,
    modifiers text[],
    place_of_service character varying(20),
    service_date date,
    units numeric(12,3) DEFAULT 1,
    billed_amount numeric(14,2),
    allowed_amount numeric(14,2),
    paid_amount numeric(14,2),
    disputed_amount numeric(14,2),
    currency character(3) DEFAULT 'USD'::bpchar,
    fhir_item_sequence integer,
    source_system character varying(80) DEFAULT 'DEMO'::character varying,
    raw_source jsonb DEFAULT '{}'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    dispute_id uuid NOT NULL
);


ALTER TABLE public.dispute_line_item OWNER TO postgres;

--
-- Name: dispute_party; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_party (
    dispute_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    party_role character varying(20) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_dispute_party_role CHECK (((party_role)::text = ANY ((ARRAY['PRIMARY'::character varying, 'OPPOSING'::character varying])::text[])))
);


ALTER TABLE public.dispute_party OWNER TO postgres;

--
-- Name: dispute_status_history; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.dispute_status_history (
    status_history_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    previous_status character varying(40),
    new_status character varying(40) NOT NULL,
    changed_by uuid,
    change_reason text,
    changed_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.dispute_status_history OWNER TO postgres;

--
-- Name: document; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.document (
    document_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid NOT NULL,
    dispute_id uuid,
    document_type character varying(50) NOT NULL,
    document_name character varying(255) NOT NULL,
    mime_type character varying(120),
    storage_uri text,
    content_sha256 character varying(64),
    source_system character varying(80) DEFAULT 'DEMO'::character varying,
    fhir_document_reference_id character varying(120),
    uploaded_by uuid,
    document_date date,
    metadata jsonb DEFAULT '{}'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    patient_id uuid,
    visibility character varying(30) DEFAULT 'ORGANIZATION_PRIVATE'::character varying NOT NULL,
    CONSTRAINT chk_document_visibility CHECK ((((visibility)::text = ANY ((ARRAY['SHARED'::character varying, 'ORGANIZATION_PRIVATE'::character varying])::text[])) AND (((visibility)::text <> 'SHARED'::text) OR (dispute_id IS NOT NULL))))
);


ALTER TABLE public.document OWNER TO postgres;

--
-- Name: document_version; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.document_version (
    document_version_id uuid DEFAULT gen_random_uuid() NOT NULL,
    document_id uuid NOT NULL,
    version_number integer NOT NULL,
    storage_uri text NOT NULL,
    content_sha256 character varying(64),
    file_size_bytes bigint,
    mime_type character varying(150),
    uploaded_by_user_id uuid,
    version_notes text,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.document_version OWNER TO postgres;

--
-- Name: encounter; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.encounter (
    encounter_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    organization_id uuid,
    external_encounter_id character varying(255),
    source_system character varying(100),
    status character varying(50),
    class_code character varying(100),
    class_display character varying(255),
    encounter_type_code character varying(100),
    encounter_type_system character varying(500),
    encounter_type_display character varying(255),
    period_start timestamp with time zone,
    period_end timestamp with time zone,
    reason jsonb,
    location jsonb,
    service_provider_org_id uuid,
    raw_source jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.encounter OWNER TO postgres;

--
-- Name: evidence_readiness_review; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.evidence_readiness_review (
    review_id uuid DEFAULT gen_random_uuid() NOT NULL,
    assessment_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    dispute_id uuid NOT NULL,
    reviewer_user_id uuid NOT NULL,
    stage character varying(32) NOT NULL,
    checklist_version character varying(32) NOT NULL,
    requirement_code character varying(100) NOT NULL,
    automated_status character varying(32) NOT NULL,
    decision character varying(32) NOT NULL,
    source_references jsonb DEFAULT '[]'::jsonb NOT NULL,
    review_notes text,
    reviewed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_evidence_review_automated_status CHECK (((automated_status)::text = 'REQUIRES_REVIEW'::text)),
    CONSTRAINT chk_evidence_review_decision CHECK (((decision)::text = ANY ((ARRAY['SATISFIED'::character varying, 'MISSING'::character varying, 'INCOMPLETE'::character varying, 'UNREADABLE'::character varying])::text[]))),
    CONSTRAINT chk_evidence_review_notes_length CHECK (((review_notes IS NULL) OR (length(review_notes) <= 2000))),
    CONSTRAINT chk_evidence_review_requirement_code CHECK (((length((requirement_code)::text) >= 1) AND (length((requirement_code)::text) <= 100))),
    CONSTRAINT chk_evidence_review_stage CHECK (((stage)::text = ANY ((ARRAY['INITIATION'::character varying, 'ENTITY_SELECTION'::character varying, 'OFFER_SUBMISSION'::character varying, 'GENERAL'::character varying])::text[])))
);


ALTER TABLE public.evidence_readiness_review OWNER TO postgres;

--
-- Name: fhir_resource; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.fhir_resource (
    fhir_resource_id uuid DEFAULT gen_random_uuid() NOT NULL,
    source_system character varying(100) NOT NULL,
    source_base_url text,
    resource_type character varying(100) NOT NULL,
    fhir_id character varying(255) NOT NULL,
    version_id character varying(255),
    last_updated timestamp with time zone,
    patient_id uuid,
    raw_resource jsonb NOT NULL,
    ingestion_status character varying(50) DEFAULT 'RECEIVED'::character varying,
    ingestion_error text,
    first_received_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    last_received_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.fhir_resource OWNER TO postgres;

--
-- Name: fhir_resource_link; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.fhir_resource_link (
    fhir_resource_link_id uuid DEFAULT gen_random_uuid() NOT NULL,
    fhir_resource_id uuid NOT NULL,
    internal_entity_type character varying(100) NOT NULL,
    internal_entity_id uuid NOT NULL,
    link_type character varying(100) DEFAULT 'MAPPED'::character varying,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.fhir_resource_link OWNER TO postgres;

--
-- Name: financial_component; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.financial_component (
    financial_component_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    line_item_id uuid,
    component_type character varying(40) NOT NULL,
    amount numeric(14,2),
    currency character(3) DEFAULT 'USD'::bpchar,
    amount_status character varying(30) DEFAULT 'REPORTED'::character varying,
    original_value_token character varying(40),
    source_reference character varying(160),
    effective_date date,
    notes text,
    created_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.financial_component OWNER TO postgres;

--
-- Name: idr_outcome; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.idr_outcome (
    idr_outcome_id uuid DEFAULT gen_random_uuid() NOT NULL,
    idr_submission_id uuid NOT NULL,
    selected_party character varying(20),
    determination_amount numeric(14,2),
    currency character(3) DEFAULT 'USD'::bpchar,
    determination_date date,
    payment_due_date date,
    payment_status character varying(25),
    outcome_summary text,
    source_reference character varying(160),
    created_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.idr_outcome OWNER TO postgres;

--
-- Name: idr_submission; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.idr_submission (
    idr_submission_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    submitting_org_id uuid NOT NULL,
    certified_idr_entity character varying(255),
    federal_idr_id character varying(120),
    submission_type character varying(30) DEFAULT 'INITIAL'::character varying,
    submission_date date,
    selection_date date,
    fee_status character varying(25),
    submission_status character varying(30) DEFAULT 'DRAFT'::character varying,
    portal_reference character varying(160),
    evidence_manifest jsonb DEFAULT '[]'::jsonb,
    created_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.idr_submission OWNER TO postgres;

--
-- Name: negotiation_event; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.negotiation_event (
    negotiation_event_id uuid DEFAULT gen_random_uuid() NOT NULL,
    negotiation_id uuid NOT NULL,
    dispute_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    performed_by_user_id uuid,
    event_type character varying(100) NOT NULL,
    event_description text,
    event_date timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    document_id uuid,
    event_details jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    visibility character varying(30) DEFAULT 'ORGANIZATION_PRIVATE'::character varying NOT NULL,
    CONSTRAINT chk_negotiation_event_visibility CHECK (((visibility)::text = ANY ((ARRAY['SHARED'::character varying, 'ORGANIZATION_PRIVATE'::character varying])::text[])))
);


ALTER TABLE public.negotiation_event OWNER TO postgres;

--
-- Name: notification; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.notification (
    notification_id uuid DEFAULT gen_random_uuid() NOT NULL,
    recipient_user_id uuid NOT NULL,
    dispute_id uuid,
    task_id uuid,
    notification_type character varying(100),
    title character varying(255) NOT NULL,
    message text,
    notification_status character varying(50) DEFAULT 'UNREAD'::character varying,
    read_at timestamp with time zone,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.notification OWNER TO postgres;

--
-- Name: offer; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.offer (
    offer_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    line_item_id uuid,
    offered_by_org_id uuid NOT NULL,
    offer_round integer DEFAULT 1,
    offer_amount numeric(14,2) NOT NULL,
    currency character(3) DEFAULT 'USD'::bpchar,
    offer_type character varying(20) NOT NULL,
    offer_status character varying(20) DEFAULT 'SUBMITTED'::character varying,
    submitted_at timestamp with time zone DEFAULT now(),
    response_due_at timestamp with time zone,
    notes text,
    visibility character varying(30) DEFAULT 'ORGANIZATION_PRIVATE'::character varying NOT NULL,
    CONSTRAINT chk_offer_visibility CHECK (((visibility)::text = ANY ((ARRAY['SHARED'::character varying, 'ORGANIZATION_PRIVATE'::character varying])::text[])))
);


ALTER TABLE public.offer OWNER TO postgres;

--
-- Name: open_negotiation; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.open_negotiation (
    negotiation_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid NOT NULL,
    initiated_by_org_id uuid NOT NULL,
    notice_date date NOT NULL,
    negotiation_start_date date NOT NULL,
    negotiation_end_date date,
    negotiation_status character varying(25) DEFAULT 'OPEN'::character varying,
    agreement_amount numeric(14,2),
    agreement_date date,
    evidence_document_id uuid,
    notes text,
    created_at timestamp with time zone DEFAULT now(),
    visibility character varying(30) DEFAULT 'ORGANIZATION_PRIVATE'::character varying NOT NULL,
    CONSTRAINT chk_open_negotiation_visibility CHECK (((visibility)::text = ANY ((ARRAY['SHARED'::character varying, 'ORGANIZATION_PRIVATE'::character varying])::text[])))
);


ALTER TABLE public.open_negotiation OWNER TO postgres;

--
-- Name: organization; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.organization (
    organization_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_name character varying(255) NOT NULL,
    organization_type character varying(20) NOT NULL,
    tax_id character varying(50),
    npi character varying(20),
    contact_email character varying(255),
    contact_phone character varying(30),
    address jsonb DEFAULT '{}'::jsonb,
    is_active boolean DEFAULT true,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    CONSTRAINT organization_organization_type_check CHECK (((organization_type)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying, 'ADMIN'::character varying, 'OTHER'::character varying])::text[])))
);


ALTER TABLE public.organization OWNER TO postgres;

--
-- Name: patient; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.patient (
    patient_id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid,
    first_name character varying(150),
    middle_name character varying(150),
    last_name character varying(150),
    date_of_birth date,
    gender character varying(50),
    deceased boolean DEFAULT false,
    deceased_date date,
    email character varying(255),
    phone character varying(30),
    address jsonb,
    demographics jsonb,
    source_system character varying(100),
    external_patient_id character varying(255),
    is_active boolean DEFAULT true,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.patient OWNER TO postgres;

--
-- Name: patient_contact; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.patient_contact (
    patient_contact_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    contact_type character varying(100),
    contact_name character varying(255),
    relationship_to_patient character varying(100),
    email character varying(255),
    phone character varying(30),
    address jsonb,
    is_primary boolean DEFAULT false,
    is_emergency_contact boolean DEFAULT false,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.patient_contact OWNER TO postgres;

--
-- Name: patient_coverage; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.patient_coverage (
    patient_coverage_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    payer_organization_id uuid,
    member_id character varying(255),
    group_number character varying(255),
    plan_name character varying(255),
    plan_type character varying(100),
    coverage_type character varying(100),
    subscriber_id character varying(255),
    subscriber_relationship character varying(100),
    coverage_start_date date,
    coverage_end_date date,
    coverage_status character varying(50),
    source_system character varying(100),
    external_coverage_id character varying(255),
    raw_source jsonb,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.patient_coverage OWNER TO postgres;

--
-- Name: patient_identifier; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.patient_identifier (
    patient_identifier_id uuid DEFAULT gen_random_uuid() NOT NULL,
    patient_id uuid NOT NULL,
    identifier_type character varying(100) NOT NULL,
    identifier_value character varying(255) NOT NULL,
    identifier_system character varying(500),
    assigning_authority character varying(255),
    source_system character varying(100),
    is_primary boolean DEFAULT false,
    effective_start_date date,
    effective_end_date date,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP
);


ALTER TABLE public.patient_identifier OWNER TO postgres;

--
-- Name: provider_preidr_remittance_adjudication; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_adjudication (
    record_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    transaction_id uuid NOT NULL,
    adjudication_id character varying(255) CONSTRAINT provider_preidr_remittance_adjudicatio_adjudication_id_not_null NOT NULL,
    payer_identifier character varying(255),
    payer_claim_control_number character varying(255),
    provider_claim_identifier character varying(255),
    evidence_payload jsonb CONSTRAINT provider_preidr_remittance_adjudicati_evidence_payload_not_null NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_adjudication OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_artifact; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_artifact (
    artifact_id uuid NOT NULL,
    storage_key character varying(128) NOT NULL,
    content_sha256 character varying(64) NOT NULL,
    access_policy_id character varying(100) NOT NULL,
    retention_policy_id character varying(100) CONSTRAINT provider_preidr_remittance_artifac_retention_policy_id_not_null NOT NULL,
    uploaded_by_client_id character varying(255) CONSTRAINT provider_preidr_remittance_artif_uploaded_by_client_id_not_null NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_artifact OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_batch; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_batch (
    batch_id uuid NOT NULL,
    artifact_id uuid NOT NULL,
    sender_id character varying(255) NOT NULL,
    idempotency_key character varying(512) NOT NULL,
    source_file_sha256 character varying(64) NOT NULL,
    artifact_metadata jsonb NOT NULL,
    contract_payload jsonb NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_batch OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_batch_review; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_batch_review (
    review_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    authenticated_client_id character varying(255) CONSTRAINT provider_preidr_remittance_bat_authenticated_client_id_not_null NOT NULL,
    validation_fingerprint character varying(64) CONSTRAINT provider_preidr_remittance_batc_validation_fingerprint_not_null NOT NULL,
    decision character varying(16) NOT NULL,
    reason character varying(2000) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_remittance_batch_review_decision CHECK (((decision)::text = ANY ((ARRAY['APPROVE'::character varying, 'REJECT'::character varying])::text[])))
);


ALTER TABLE public.provider_preidr_remittance_batch_review OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_match_decision; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_match_decision (
    decision_id uuid NOT NULL,
    adjudication_record_id uuid CONSTRAINT provider_preidr_remittance_matc_adjudication_record_id_not_null NOT NULL,
    decision_number integer CONSTRAINT provider_preidr_remittance_match_decis_decision_number_not_null NOT NULL,
    status character varying(32) NOT NULL,
    ruleset_version character varying(64) CONSTRAINT provider_preidr_remittance_match_decis_ruleset_version_not_null NOT NULL,
    actor_client_id character varying(255) CONSTRAINT provider_preidr_remittance_match_decis_actor_client_id_not_null NOT NULL,
    decision_payload jsonb CONSTRAINT provider_preidr_remittance_match_deci_decision_payload_not_null NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_match_decision OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_reconciliation; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_reconciliation (
    reconciliation_id uuid CONSTRAINT provider_preidr_remittance_reconcili_reconciliation_id_not_null NOT NULL,
    batch_id uuid NOT NULL,
    transaction_id uuid CONSTRAINT provider_preidr_remittance_reconciliati_transaction_id_not_null NOT NULL,
    evidence_payload jsonb CONSTRAINT provider_preidr_remittance_reconcilia_evidence_payload_not_null NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_reconciliation OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_resolution; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_resolution (
    resolution_id uuid NOT NULL,
    adjudication_record_id uuid CONSTRAINT provider_preidr_remittance_reso_adjudication_record_id_not_null NOT NULL,
    authenticated_client_id character varying(255) CONSTRAINT provider_preidr_remittance_res_authenticated_client_id_not_null NOT NULL,
    asserted_reviewer_id character varying(255) CONSTRAINT provider_preidr_remittance_resolu_asserted_reviewer_id_not_null NOT NULL,
    resolution_payload jsonb CONSTRAINT provider_preidr_remittance_resoluti_resolution_payload_not_null NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_resolution OWNER TO preidr_admin;

--
-- Name: provider_preidr_remittance_transaction; Type: TABLE; Schema: public; Owner: preidr_admin
--

CREATE TABLE public.provider_preidr_remittance_transaction (
    transaction_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    group_control_number character varying(32) CONSTRAINT provider_preidr_remittance_transa_group_control_number_not_null NOT NULL,
    transaction_control_number character varying(32) CONSTRAINT provider_preidr_remittance__transaction_control_number_not_null NOT NULL,
    evidence_payload jsonb CONSTRAINT provider_preidr_remittance_transactio_evidence_payload_not_null NOT NULL
);


ALTER TABLE public.provider_preidr_remittance_transaction OWNER TO preidr_admin;

--
-- Name: puf_benchmark_record; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.puf_benchmark_record (
    benchmark_record_id bigint NOT NULL,
    puf_source_file_id uuid NOT NULL,
    puf_raw_record_id bigint NOT NULL,
    dataset_type character varying(40) NOT NULL,
    reporting_year smallint NOT NULL,
    reporting_quarter smallint NOT NULL,
    dispute_identifier character varying(160),
    line_item_identifier character varying(160),
    dimensions jsonb DEFAULT '{}'::jsonb NOT NULL,
    metrics jsonb DEFAULT '{}'::jsonb NOT NULL,
    dates jsonb DEFAULT '{}'::jsonb NOT NULL,
    suppression_data jsonb DEFAULT '{}'::jsonb NOT NULL,
    validation_status character varying(20) DEFAULT 'PENDING'::character varying NOT NULL,
    validation_errors jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT puf_benchmark_record_dataset_type_check CHECK (((dataset_type)::text = ANY (ARRAY[('GENERAL_OON'::character varying)::text, ('AIR_AMBULANCE'::character varying)::text, ('QPA_OFFERS'::character varying)::text]))),
    CONSTRAINT puf_benchmark_record_dates_check CHECK ((jsonb_typeof(dates) = 'object'::text)),
    CONSTRAINT puf_benchmark_record_dimensions_check CHECK ((jsonb_typeof(dimensions) = 'object'::text)),
    CONSTRAINT puf_benchmark_record_metrics_check CHECK ((jsonb_typeof(metrics) = 'object'::text)),
    CONSTRAINT puf_benchmark_record_reporting_quarter_check CHECK (((reporting_quarter >= 1) AND (reporting_quarter <= 4))),
    CONSTRAINT puf_benchmark_record_suppression_data_check CHECK ((jsonb_typeof(suppression_data) = 'object'::text)),
    CONSTRAINT puf_benchmark_record_validation_errors_check CHECK ((jsonb_typeof(validation_errors) = 'array'::text)),
    CONSTRAINT puf_benchmark_record_validation_status_check CHECK (((validation_status)::text = ANY (ARRAY[('PENDING'::character varying)::text, ('VALID'::character varying)::text, ('INVALID'::character varying)::text, ('REVIEW'::character varying)::text])))
);


ALTER TABLE public.puf_benchmark_record OWNER TO postgres;

--
-- Name: puf_benchmark_record_benchmark_record_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.puf_benchmark_record ALTER COLUMN benchmark_record_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.puf_benchmark_record_benchmark_record_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: puf_import_error; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.puf_import_error (
    puf_import_error_id bigint NOT NULL,
    puf_source_file_id uuid NOT NULL,
    puf_raw_record_id bigint,
    source_row_number bigint,
    worksheet_name character varying(255),
    severity character varying(12) NOT NULL,
    error_code character varying(100) NOT NULL,
    field_name character varying(255),
    original_value text,
    error_message text NOT NULL,
    error_details jsonb DEFAULT '{}'::jsonb NOT NULL,
    resolution_status character varying(12) DEFAULT 'OPEN'::character varying NOT NULL,
    resolved_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT puf_import_error_error_details_check CHECK ((jsonb_typeof(error_details) = 'object'::text)),
    CONSTRAINT puf_import_error_resolution_status_check CHECK (((resolution_status)::text = ANY (ARRAY[('OPEN'::character varying)::text, ('RESOLVED'::character varying)::text, ('IGNORED'::character varying)::text]))),
    CONSTRAINT puf_import_error_severity_check CHECK (((severity)::text = ANY (ARRAY[('INFO'::character varying)::text, ('WARNING'::character varying)::text, ('ERROR'::character varying)::text, ('FATAL'::character varying)::text])))
);


ALTER TABLE public.puf_import_error OWNER TO postgres;

--
-- Name: puf_import_error_puf_import_error_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.puf_import_error ALTER COLUMN puf_import_error_id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.puf_import_error_puf_import_error_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: puf_raw_record; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.puf_raw_record (
    puf_raw_record_id bigint NOT NULL,
    puf_source_file_id uuid NOT NULL,
    source_row_number bigint NOT NULL,
    dispute_identifier character varying(160),
    line_item_identifier character varying(160),
    raw_record jsonb NOT NULL,
    imported_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.puf_raw_record OWNER TO postgres;

--
-- Name: puf_raw_record_puf_raw_record_id_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

ALTER TABLE public.puf_raw_record ALTER COLUMN puf_raw_record_id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.puf_raw_record_puf_raw_record_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: puf_source_file; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.puf_source_file (
    puf_source_file_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dataset_type character varying(40) NOT NULL,
    reporting_year smallint NOT NULL,
    reporting_quarter smallint NOT NULL,
    original_file_name character varying(255) NOT NULL,
    file_format character varying(12) NOT NULL,
    file_size_bytes bigint,
    file_sha256 character varying(64),
    source_url text,
    import_status character varying(20) DEFAULT 'REGISTERED'::character varying,
    row_count bigint,
    imported_at timestamp with time zone,
    import_notes text,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT puf_source_file_reporting_quarter_check CHECK (((reporting_quarter >= 1) AND (reporting_quarter <= 4)))
);


ALTER TABLE public.puf_source_file OWNER TO postgres;

--
-- Name: qpa_benchmark_match; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.qpa_benchmark_match (
    match_id uuid DEFAULT gen_random_uuid() NOT NULL,
    line_item_id uuid NOT NULL,
    benchmark_record_id bigint NOT NULL,
    match_status character varying(30) DEFAULT 'ELIGIBLE'::character varying NOT NULL,
    code_match boolean DEFAULT false NOT NULL,
    pos_match boolean DEFAULT false NOT NULL,
    modifier_match boolean,
    geography_match boolean,
    benchmark_year smallint,
    geographic_region character varying(255),
    benchmark_modifier character varying(255),
    dispute_line_item_type character varying(50),
    benchmark_qpa numeric(18,2),
    benchmark_qpa_raw character varying(100),
    suppression_status character varying(30),
    is_selected boolean DEFAULT false NOT NULL,
    match_score numeric(5,2),
    match_explanation text,
    match_details jsonb DEFAULT '{}'::jsonb,
    matched_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_qbm_match_score CHECK (((match_score IS NULL) OR ((match_score >= (0)::numeric) AND (match_score <= (100)::numeric)))),
    CONSTRAINT chk_qbm_suppression_status CHECK (((suppression_status IS NULL) OR ((suppression_status)::text = ANY ((ARRAY['NUMERIC'::character varying, 'SUPPRESSED'::character varying, 'SPECIAL_MARKER'::character varying, 'NOT_APPLICABLE'::character varying, 'NOT_REPORTED'::character varying])::text[]))))
);


ALTER TABLE public.qpa_benchmark_match OWNER TO postgres;

--
-- Name: service_code_normalization; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.service_code_normalization (
    service_code character varying(50) NOT NULL,
    source_code_system character varying(30) NOT NULL,
    normalized_code_system character varying(30) NOT NULL,
    mapping_source character varying(100) NOT NULL,
    mapping_status character varying(30) DEFAULT 'VERIFIED'::character varying NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


ALTER TABLE public.service_code_normalization OWNER TO postgres;

--
-- Name: qpa_benchmark_review; Type: VIEW; Schema: public; Owner: postgres
--

CREATE VIEW public.qpa_benchmark_review AS
 SELECT dl.dispute_id,
    dl.dispute_claim_id,
    dl.line_item_id,
    dl.line_number,
    dl.service_code,
    dl.service_code_system,
    dl.service_description,
    dl.modifiers AS local_modifiers,
    dl.place_of_service,
    dl.service_date,
    dl.units,
    dl.billed_amount,
    dl.allowed_amount,
    dl.paid_amount,
    dl.disputed_amount,
    scn.normalized_code_system,
    scn.mapping_status,
    dc.status AS dispute_status,
    qbm.match_id,
    qbm.benchmark_record_id,
    qbm.match_status,
    qbm.match_score,
    qbm.code_match,
    qbm.pos_match,
    qbm.modifier_match,
    qbm.geography_match,
    qbm.benchmark_year,
    qbm.geographic_region,
    qbm.benchmark_modifier,
    qbm.dispute_line_item_type,
    qbm.benchmark_qpa,
    qbm.benchmark_qpa_raw,
    qbm.suppression_status,
    qbm.is_selected,
    qbm.match_explanation,
    qbm.match_details,
    pbr.dataset_type,
    pbr.reporting_year,
    pbr.reporting_quarter,
    pbr.validation_status,
    pbr.validation_errors,
    pbr.dimensions AS cms_dimensions,
    pbr.metrics AS cms_metrics,
    pbr.dates AS cms_dates,
    pbr.suppression_data AS cms_suppression_data,
        CASE
            WHEN (qbm.benchmark_qpa IS NULL) THEN 'NO_NUMERIC_QPA'::text
            WHEN (qbm.geography_match IS TRUE) THEN 'GEOGRAPHY_MATCHED'::text
            WHEN (qbm.geography_match IS FALSE) THEN 'GEOGRAPHY_MISMATCH'::text
            ELSE 'GEOGRAPHY_UNVERIFIED'::text
        END AS geography_review_status,
        CASE
            WHEN (qbm.benchmark_year IS NULL) THEN 'YEAR_UNKNOWN'::text
            WHEN ((qbm.benchmark_year)::numeric < EXTRACT(year FROM dl.service_date)) THEN 'HISTORICAL_REFERENCE'::text
            WHEN ((qbm.benchmark_year)::numeric = EXTRACT(year FROM dl.service_date)) THEN 'SAME_SERVICE_YEAR'::text
            ELSE 'FUTURE_BENCHMARK'::text
        END AS benchmark_year_status
   FROM ((((public.dispute_line_item dl
     JOIN public.qpa_benchmark_match qbm ON ((qbm.line_item_id = dl.line_item_id)))
     JOIN public.puf_benchmark_record pbr ON ((pbr.benchmark_record_id = qbm.benchmark_record_id)))
     LEFT JOIN public.service_code_normalization scn ON ((((scn.service_code)::text = (dl.service_code)::text) AND ((scn.source_code_system)::text = (dl.service_code_system)::text))))
     LEFT JOIN public.dispute_case dc ON ((dc.dispute_id = dl.dispute_id)));


ALTER VIEW public.qpa_benchmark_review OWNER TO postgres;

--
-- Name: qpa_calculation; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.qpa_calculation (
    qpa_id uuid DEFAULT gen_random_uuid() NOT NULL,
    line_item_id uuid NOT NULL,
    qpa_amount numeric(14,2),
    qpa_year smallint,
    geographic_region character varying(120),
    specialty character varying(120),
    service_code character varying(80),
    methodology character varying(80),
    source_type character varying(30),
    source_reference character varying(160),
    suppression_token character varying(30),
    calculated_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT now()
);


ALTER TABLE public.qpa_calculation OWNER TO postgres;

--
-- Name: role; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.role (
    role_id uuid DEFAULT gen_random_uuid() NOT NULL,
    role_name character varying(50) NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT now(),
    organization_type character varying(30) NOT NULL,
    CONSTRAINT chk_role_organization_type CHECK (((organization_type)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying])::text[])))
);


ALTER TABLE public.role OWNER TO postgres;

--
-- Name: task; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.task (
    task_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dispute_id uuid,
    organization_id uuid,
    assigned_to_user_id uuid,
    created_by_user_id uuid,
    task_title character varying(255) NOT NULL,
    task_description text,
    task_type character varying(100),
    priority character varying(30) DEFAULT 'MEDIUM'::character varying,
    task_status character varying(50) DEFAULT 'PENDING'::character varying,
    due_at timestamp with time zone,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_task_dispute_organization CHECK (((dispute_id IS NULL) OR (organization_id IS NOT NULL)))
);


ALTER TABLE public.task OWNER TO postgres;

--
-- Name: underpayment_assessment; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.underpayment_assessment (
    assessment_id uuid DEFAULT gen_random_uuid() NOT NULL,
    analysis_id uuid NOT NULL,
    provider_organization_id uuid NOT NULL,
    assessment_version integer DEFAULT 1 NOT NULL,
    is_latest boolean DEFAULT true NOT NULL,
    assessment_status character varying(30) DEFAULT 'COMPLETED'::character varying NOT NULL,
    analysis_version integer NOT NULL,
    source_snapshot_hash character varying(64) NOT NULL,
    currency character varying(3),
    total_potential_underpayment numeric(18,2),
    finding_counts jsonb DEFAULT '{}'::jsonb NOT NULL,
    summary text NOT NULL,
    limitations jsonb DEFAULT '[]'::jsonb NOT NULL,
    reference_signals jsonb DEFAULT '[]'::jsonb NOT NULL,
    assessment_details jsonb DEFAULT '{}'::jsonb NOT NULL,
    federal_idr_eligibility_assessed boolean DEFAULT false CONSTRAINT underpayment_assessment_federal_idr_eligibility_assess_not_null NOT NULL,
    assessed_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    analysis_kind character varying(30) DEFAULT 'LEGACY'::character varying NOT NULL,
    legacy_analysis_id uuid,
    canonical_analysis_id uuid,
    CONSTRAINT chk_underpayment_assessment_analysis_kind CHECK (((((analysis_kind)::text = 'LEGACY'::text) AND (legacy_analysis_id = analysis_id) AND (legacy_analysis_id IS NOT NULL) AND (canonical_analysis_id IS NULL)) OR (((analysis_kind)::text = 'CANONICAL_CLAIM'::text) AND (canonical_analysis_id = analysis_id) AND (canonical_analysis_id IS NOT NULL) AND (legacy_analysis_id IS NULL)))),
    CONSTRAINT chk_underpayment_assessment_analysis_version_positive CHECK ((analysis_version >= 1)),
    CONSTRAINT chk_underpayment_assessment_currency_format CHECK (((currency IS NULL) OR ((currency)::text ~ '^[A-Z]{3}$'::text))),
    CONSTRAINT chk_underpayment_assessment_currency_integrity CHECK (((total_potential_underpayment IS NULL) OR ((currency IS NOT NULL) AND (total_potential_underpayment >= (0)::numeric)))),
    CONSTRAINT chk_underpayment_assessment_no_idr_eligibility CHECK ((federal_idr_eligibility_assessed = false)),
    CONSTRAINT chk_underpayment_assessment_non_negative_total CHECK (((total_potential_underpayment IS NULL) OR (total_potential_underpayment >= (0)::numeric))),
    CONSTRAINT chk_underpayment_assessment_snapshot_hash_format CHECK (((source_snapshot_hash)::text ~ '^[a-fA-F0-9]{64}$'::text)),
    CONSTRAINT chk_underpayment_assessment_status CHECK (((assessment_status)::text = ANY ((ARRAY['COMPLETED'::character varying, 'PARTIAL'::character varying, 'INSUFFICIENT_DATA'::character varying, 'FAILED'::character varying])::text[]))),
    CONSTRAINT chk_underpayment_assessment_version_positive CHECK ((assessment_version >= 1))
);


ALTER TABLE public.underpayment_assessment OWNER TO postgres;

--
-- Name: underpayment_finding; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.underpayment_finding (
    finding_id uuid DEFAULT gen_random_uuid() NOT NULL,
    assessment_id uuid NOT NULL,
    line_number integer,
    finding_type character varying(50) NOT NULL,
    evidence_confidence character varying(30) NOT NULL,
    analysis_id uuid NOT NULL,
    analysis_version integer NOT NULL,
    source_snapshot_hash character varying(64) NOT NULL,
    benchmark_id uuid,
    benchmark_version integer,
    currency character varying(3),
    expected_allowed_amount numeric(18,2),
    actual_allowed_amount numeric(18,2),
    actual_paid_amount numeric(18,2),
    potential_underpayment_amount numeric(18,2),
    explanation text NOT NULL,
    evidence_references jsonb DEFAULT '[]'::jsonb NOT NULL,
    requires_human_review boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    CONSTRAINT chk_underpayment_finding_confidence CHECK (((evidence_confidence)::text = ANY ((ARRAY['HIGH'::character varying, 'MEDIUM'::character varying, 'LOW'::character varying, 'INSUFFICIENT'::character varying])::text[]))),
    CONSTRAINT chk_underpayment_finding_currency CHECK (((currency IS NULL) OR ((currency)::text ~ '^[A-Z]{3}$'::text))),
    CONSTRAINT chk_underpayment_finding_line_number CHECK (((line_number IS NULL) OR (line_number >= 1))),
    CONSTRAINT chk_underpayment_finding_non_negative_amounts CHECK ((((expected_allowed_amount IS NULL) OR (expected_allowed_amount >= (0)::numeric)) AND ((actual_allowed_amount IS NULL) OR (actual_allowed_amount >= (0)::numeric)) AND ((actual_paid_amount IS NULL) OR (actual_paid_amount >= (0)::numeric)))),
    CONSTRAINT chk_underpayment_finding_positive_underpayment CHECK (((potential_underpayment_amount IS NULL) OR (potential_underpayment_amount > (0)::numeric))),
    CONSTRAINT chk_underpayment_finding_potential_underpayment_completeness CHECK (((((finding_type)::text = 'POTENTIAL_UNDERPAYMENT'::text) AND (benchmark_id IS NOT NULL) AND (benchmark_version IS NOT NULL) AND (expected_allowed_amount IS NOT NULL) AND (actual_allowed_amount IS NOT NULL) AND (potential_underpayment_amount IS NOT NULL)) OR ((finding_type)::text <> 'POTENTIAL_UNDERPAYMENT'::text))),
    CONSTRAINT chk_underpayment_finding_type CHECK (((finding_type)::text = ANY ((ARRAY['POTENTIAL_UNDERPAYMENT'::character varying, 'PAYMENT_VARIANCE'::character varying, 'INSUFFICIENT_EVIDENCE'::character varying])::text[])))
);


ALTER TABLE public.underpayment_finding OWNER TO postgres;

--
-- Name: user_organization; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.user_organization (
    user_organization_id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    role_id uuid NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    joined_at timestamp with time zone DEFAULT now(),
    organization_type character varying(30) NOT NULL,
    CONSTRAINT chk_user_org_type CHECK (((organization_type)::text = ANY ((ARRAY['PROVIDER'::character varying, 'PAYER'::character varying])::text[])))
);


ALTER TABLE public.user_organization OWNER TO postgres;

--
-- Name: a02_script00_state_ledger a02_script00_state_ledger_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.a02_script00_state_ledger
    ADD CONSTRAINT a02_script00_state_ledger_pkey PRIMARY KEY (object_type, object_name, privilege_type, grantee);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: app_auth_audit_event app_auth_audit_event_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_auth_audit_event
    ADD CONSTRAINT app_auth_audit_event_pkey PRIMARY KEY (event_id);


--
-- Name: app_permission app_permission_code_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_permission
    ADD CONSTRAINT app_permission_code_key UNIQUE (code);


--
-- Name: app_permission app_permission_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_permission
    ADD CONSTRAINT app_permission_pkey PRIMARY KEY (permission_id);


--
-- Name: app_role app_role_code_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role
    ADD CONSTRAINT app_role_code_key UNIQUE (code);


--
-- Name: app_role_permission app_role_permission_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role_permission
    ADD CONSTRAINT app_role_permission_pkey PRIMARY KEY (role_permission_id);


--
-- Name: app_role app_role_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role
    ADD CONSTRAINT app_role_pkey PRIMARY KEY (role_id);


--
-- Name: app_user app_user_email_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user
    ADD CONSTRAINT app_user_email_key UNIQUE (email);


--
-- Name: app_user app_user_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user
    ADD CONSTRAINT app_user_pkey PRIMARY KEY (user_id);


--
-- Name: app_user_role app_user_role_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_role
    ADD CONSTRAINT app_user_role_pkey PRIMARY KEY (assignment_id);


--
-- Name: app_user_session app_user_session_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_session
    ADD CONSTRAINT app_user_session_pkey PRIMARY KEY (session_id);


--
-- Name: app_user_session app_user_session_refresh_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_session
    ADD CONSTRAINT app_user_session_refresh_token_hash_key UNIQUE (refresh_token_hash);


--
-- Name: audit_log audit_log_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_pkey PRIMARY KEY (audit_log_id);


--
-- Name: canonical_claim_analysis canonical_claim_analysis_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim_analysis
    ADD CONSTRAINT canonical_claim_analysis_pkey PRIMARY KEY (analysis_id);


--
-- Name: canonical_claim canonical_claim_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT canonical_claim_pkey PRIMARY KEY (canonical_claim_id);


--
-- Name: claim_adjustment claim_adjustment_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_adjustment
    ADD CONSTRAINT claim_adjustment_pkey PRIMARY KEY (adjustment_id);


--
-- Name: claim_analysis claim_analysis_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_analysis
    ADD CONSTRAINT claim_analysis_pkey PRIMARY KEY (analysis_id);


--
-- Name: claim_intake_line claim_intake_line_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake_line
    ADD CONSTRAINT claim_intake_line_pkey PRIMARY KEY (intake_line_id);


--
-- Name: claim_intake claim_intake_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT claim_intake_pkey PRIMARY KEY (intake_id);


--
-- Name: claim_line_analysis claim_line_analysis_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_line_analysis
    ADD CONSTRAINT claim_line_analysis_pkey PRIMARY KEY (line_analysis_id);


--
-- Name: clinical_condition clinical_condition_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_condition
    ADD CONSTRAINT clinical_condition_pkey PRIMARY KEY (condition_id);


--
-- Name: clinical_condition clinical_condition_source_system_external_condition_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_condition
    ADD CONSTRAINT clinical_condition_source_system_external_condition_id_key UNIQUE (source_system, external_condition_id);


--
-- Name: clinical_observation clinical_observation_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_observation
    ADD CONSTRAINT clinical_observation_pkey PRIMARY KEY (observation_id);


--
-- Name: clinical_observation clinical_observation_source_system_external_observation_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_observation
    ADD CONSTRAINT clinical_observation_source_system_external_observation_id_key UNIQUE (source_system, external_observation_id);


--
-- Name: clinical_procedure clinical_procedure_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_procedure
    ADD CONSTRAINT clinical_procedure_pkey PRIMARY KEY (procedure_id);


--
-- Name: clinical_procedure clinical_procedure_source_system_external_procedure_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_procedure
    ADD CONSTRAINT clinical_procedure_source_system_external_procedure_id_key UNIQUE (source_system, external_procedure_id);


--
-- Name: communication communication_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT communication_pkey PRIMARY KEY (communication_id);


--
-- Name: contact contact_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.contact
    ADD CONSTRAINT contact_pkey PRIMARY KEY (contact_id);


--
-- Name: dispute_case dispute_case_dispute_reference_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_dispute_reference_key UNIQUE (dispute_reference);


--
-- Name: dispute_case dispute_case_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_pkey PRIMARY KEY (dispute_id);


--
-- Name: dispute_case dispute_case_source_system_external_reference_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_source_system_external_reference_key UNIQUE (source_system, external_reference);


--
-- Name: dispute_claim dispute_claim_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_claim
    ADD CONSTRAINT dispute_claim_pkey PRIMARY KEY (dispute_claim_id);


--
-- Name: dispute_claim dispute_claim_source_system_claim_number_dispute_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_claim
    ADD CONSTRAINT dispute_claim_source_system_claim_number_dispute_id_key UNIQUE (source_system, claim_number, dispute_id);


--
-- Name: dispute_eligibility dispute_eligibility_dispute_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_eligibility
    ADD CONSTRAINT dispute_eligibility_dispute_id_key UNIQUE (dispute_id);


--
-- Name: dispute_eligibility dispute_eligibility_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_eligibility
    ADD CONSTRAINT dispute_eligibility_pkey PRIMARY KEY (eligibility_id);


--
-- Name: dispute_line_item dispute_line_item_dispute_claim_id_line_number_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_line_item
    ADD CONSTRAINT dispute_line_item_dispute_claim_id_line_number_key UNIQUE (dispute_claim_id, line_number);


--
-- Name: dispute_line_item dispute_line_item_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_line_item
    ADD CONSTRAINT dispute_line_item_pkey PRIMARY KEY (line_item_id);


--
-- Name: dispute_status_history dispute_status_history_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_status_history
    ADD CONSTRAINT dispute_status_history_pkey PRIMARY KEY (status_history_id);


--
-- Name: document document_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT document_pkey PRIMARY KEY (document_id);


--
-- Name: document_version document_version_document_id_version_number_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document_version
    ADD CONSTRAINT document_version_document_id_version_number_key UNIQUE (document_id, version_number);


--
-- Name: document_version document_version_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document_version
    ADD CONSTRAINT document_version_pkey PRIMARY KEY (document_version_id);


--
-- Name: encounter encounter_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.encounter
    ADD CONSTRAINT encounter_pkey PRIMARY KEY (encounter_id);


--
-- Name: encounter encounter_source_system_external_encounter_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.encounter
    ADD CONSTRAINT encounter_source_system_external_encounter_id_key UNIQUE (source_system, external_encounter_id);


--
-- Name: evidence_readiness_review evidence_readiness_review_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.evidence_readiness_review
    ADD CONSTRAINT evidence_readiness_review_pkey PRIMARY KEY (review_id);


--
-- Name: fhir_resource_link fhir_resource_link_fhir_resource_id_internal_entity_type_in_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource_link
    ADD CONSTRAINT fhir_resource_link_fhir_resource_id_internal_entity_type_in_key UNIQUE (fhir_resource_id, internal_entity_type, internal_entity_id);


--
-- Name: fhir_resource_link fhir_resource_link_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource_link
    ADD CONSTRAINT fhir_resource_link_pkey PRIMARY KEY (fhir_resource_link_id);


--
-- Name: fhir_resource fhir_resource_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource
    ADD CONSTRAINT fhir_resource_pkey PRIMARY KEY (fhir_resource_id);


--
-- Name: fhir_resource fhir_resource_source_system_source_base_url_resource_type_f_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource
    ADD CONSTRAINT fhir_resource_source_system_source_base_url_resource_type_f_key UNIQUE (source_system, source_base_url, resource_type, fhir_id);


--
-- Name: financial_component financial_component_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial_component
    ADD CONSTRAINT financial_component_pkey PRIMARY KEY (financial_component_id);


--
-- Name: idr_outcome idr_outcome_idr_submission_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_outcome
    ADD CONSTRAINT idr_outcome_idr_submission_id_key UNIQUE (idr_submission_id);


--
-- Name: idr_outcome idr_outcome_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_outcome
    ADD CONSTRAINT idr_outcome_pkey PRIMARY KEY (idr_outcome_id);


--
-- Name: idr_submission idr_submission_federal_idr_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_submission
    ADD CONSTRAINT idr_submission_federal_idr_id_key UNIQUE (federal_idr_id);


--
-- Name: idr_submission idr_submission_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_submission
    ADD CONSTRAINT idr_submission_pkey PRIMARY KEY (idr_submission_id);


--
-- Name: negotiation_event negotiation_event_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_pkey PRIMARY KEY (negotiation_event_id);


--
-- Name: notification notification_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.notification
    ADD CONSTRAINT notification_pkey PRIMARY KEY (notification_id);


--
-- Name: offer offer_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT offer_pkey PRIMARY KEY (offer_id);


--
-- Name: open_negotiation open_negotiation_dispute_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT open_negotiation_dispute_id_key UNIQUE (dispute_id);


--
-- Name: open_negotiation open_negotiation_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT open_negotiation_pkey PRIMARY KEY (negotiation_id);


--
-- Name: organization organization_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organization
    ADD CONSTRAINT organization_pkey PRIMARY KEY (organization_id);


--
-- Name: patient_contact patient_contact_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_contact
    ADD CONSTRAINT patient_contact_pkey PRIMARY KEY (patient_contact_id);


--
-- Name: patient_coverage patient_coverage_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_coverage
    ADD CONSTRAINT patient_coverage_pkey PRIMARY KEY (patient_coverage_id);


--
-- Name: patient_identifier patient_identifier_patient_id_identifier_type_identifier_va_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_identifier
    ADD CONSTRAINT patient_identifier_patient_id_identifier_type_identifier_va_key UNIQUE (patient_id, identifier_type, identifier_value, assigning_authority);


--
-- Name: patient_identifier patient_identifier_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_identifier
    ADD CONSTRAINT patient_identifier_pkey PRIMARY KEY (patient_identifier_id);


--
-- Name: patient patient_organization_id_source_system_external_patient_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient
    ADD CONSTRAINT patient_organization_id_source_system_external_patient_id_key UNIQUE (organization_id, source_system, external_patient_id);


--
-- Name: patient patient_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient
    ADD CONSTRAINT patient_pkey PRIMARY KEY (patient_id);


--
-- Name: contractual_benchmark pk_contractual_benchmark; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.contractual_benchmark
    ADD CONSTRAINT pk_contractual_benchmark PRIMARY KEY (benchmark_id, benchmark_version);


--
-- Name: dispute_party pk_dispute_party; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_party
    ADD CONSTRAINT pk_dispute_party PRIMARY KEY (dispute_id, organization_id);


--
-- Name: underpayment_assessment pk_underpayment_assessment; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_assessment
    ADD CONSTRAINT pk_underpayment_assessment PRIMARY KEY (assessment_id);


--
-- Name: underpayment_finding pk_underpayment_finding; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_finding
    ADD CONSTRAINT pk_underpayment_finding PRIMARY KEY (finding_id);


--
-- Name: provider_preidr_remittance_adjudication provider_preidr_remittance_adjudication_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_adjudication
    ADD CONSTRAINT provider_preidr_remittance_adjudication_pkey PRIMARY KEY (record_id);


--
-- Name: provider_preidr_remittance_artifact provider_preidr_remittance_artifact_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_artifact
    ADD CONSTRAINT provider_preidr_remittance_artifact_pkey PRIMARY KEY (artifact_id);


--
-- Name: provider_preidr_remittance_batch provider_preidr_remittance_batch_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch
    ADD CONSTRAINT provider_preidr_remittance_batch_pkey PRIMARY KEY (batch_id);


--
-- Name: provider_preidr_remittance_batch_review provider_preidr_remittance_batch_review_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch_review
    ADD CONSTRAINT provider_preidr_remittance_batch_review_pkey PRIMARY KEY (review_id);


--
-- Name: provider_preidr_remittance_match_decision provider_preidr_remittance_match_decision_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_match_decision
    ADD CONSTRAINT provider_preidr_remittance_match_decision_pkey PRIMARY KEY (decision_id);


--
-- Name: provider_preidr_remittance_resolution provider_preidr_remittance_resolution_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_resolution
    ADD CONSTRAINT provider_preidr_remittance_resolution_pkey PRIMARY KEY (resolution_id);


--
-- Name: provider_preidr_remittance_transaction provider_preidr_remittance_transaction_pkey; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_transaction
    ADD CONSTRAINT provider_preidr_remittance_transaction_pkey PRIMARY KEY (transaction_id);


--
-- Name: puf_benchmark_record puf_benchmark_record_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_benchmark_record
    ADD CONSTRAINT puf_benchmark_record_pkey PRIMARY KEY (benchmark_record_id);


--
-- Name: puf_import_error puf_import_error_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_import_error
    ADD CONSTRAINT puf_import_error_pkey PRIMARY KEY (puf_import_error_id);


--
-- Name: puf_raw_record puf_raw_record_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_raw_record
    ADD CONSTRAINT puf_raw_record_pkey PRIMARY KEY (puf_raw_record_id);


--
-- Name: puf_raw_record puf_raw_record_puf_source_file_id_source_row_number_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_raw_record
    ADD CONSTRAINT puf_raw_record_puf_source_file_id_source_row_number_key UNIQUE (puf_source_file_id, source_row_number);


--
-- Name: puf_source_file puf_source_file_dataset_type_reporting_year_reporting_quart_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_source_file
    ADD CONSTRAINT puf_source_file_dataset_type_reporting_year_reporting_quart_key UNIQUE (dataset_type, reporting_year, reporting_quarter, original_file_name);


--
-- Name: puf_source_file puf_source_file_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_source_file
    ADD CONSTRAINT puf_source_file_pkey PRIMARY KEY (puf_source_file_id);


--
-- Name: qpa_benchmark_match qpa_benchmark_match_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_benchmark_match
    ADD CONSTRAINT qpa_benchmark_match_pkey PRIMARY KEY (match_id);


--
-- Name: qpa_calculation qpa_calculation_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_calculation
    ADD CONSTRAINT qpa_calculation_pkey PRIMARY KEY (qpa_id);


--
-- Name: role role_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.role
    ADD CONSTRAINT role_pkey PRIMARY KEY (role_id);


--
-- Name: role role_role_name_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.role
    ADD CONSTRAINT role_role_name_key UNIQUE (role_name);


--
-- Name: service_code_normalization service_code_normalization_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.service_code_normalization
    ADD CONSTRAINT service_code_normalization_pkey PRIMARY KEY (service_code);


--
-- Name: task task_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT task_pkey PRIMARY KEY (task_id);


--
-- Name: app_user uq_app_user_email_normalized; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user
    ADD CONSTRAINT uq_app_user_email_normalized UNIQUE (email_normalized);


--
-- Name: canonical_claim_analysis uq_canonical_claim_analysis_version; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim_analysis
    ADD CONSTRAINT uq_canonical_claim_analysis_version UNIQUE (canonical_claim_id, analysis_version);


--
-- Name: canonical_claim uq_canonical_claim_intake; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT uq_canonical_claim_intake UNIQUE (intake_id);


--
-- Name: canonical_claim uq_canonical_claim_registration_version; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT uq_canonical_claim_registration_version UNIQUE (provider_organization_id, source_system, source_claim_id, registration_version);


--
-- Name: canonical_claim uq_canonical_claim_resource_version; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT uq_canonical_claim_resource_version UNIQUE NULLS NOT DISTINCT (provider_organization_id, source_system, source_claim_id, resource_version);


--
-- Name: canonical_claim uq_canonical_claim_single_successor; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT uq_canonical_claim_single_successor UNIQUE (supersedes_canonical_claim_id);


--
-- Name: dispute_claim uq_claim_id_dispute; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_claim
    ADD CONSTRAINT uq_claim_id_dispute UNIQUE (dispute_claim_id, dispute_id);


--
-- Name: claim_intake uq_claim_intake_id_provider; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT uq_claim_intake_id_provider UNIQUE (intake_id, provider_organization_id);


--
-- Name: claim_intake_line uq_claim_intake_line_number; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake_line
    ADD CONSTRAINT uq_claim_intake_line_number UNIQUE (intake_id, line_number);


--
-- Name: evidence_readiness_review uq_evidence_review_assessment_requirement; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.evidence_readiness_review
    ADD CONSTRAINT uq_evidence_review_assessment_requirement UNIQUE (assessment_id, requirement_code);


--
-- Name: qpa_benchmark_match uq_line_item_benchmark; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_benchmark_match
    ADD CONSTRAINT uq_line_item_benchmark UNIQUE (line_item_id, benchmark_record_id);


--
-- Name: dispute_line_item uq_line_item_dispute; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_line_item
    ADD CONSTRAINT uq_line_item_dispute UNIQUE (line_item_id, dispute_id);


--
-- Name: open_negotiation uq_negotiation_dispute; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT uq_negotiation_dispute UNIQUE (negotiation_id, dispute_id);


--
-- Name: organization uq_organization_id_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.organization
    ADD CONSTRAINT uq_organization_id_type UNIQUE (organization_id, organization_type);


--
-- Name: puf_benchmark_record uq_puf_benchmark_raw_record; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_benchmark_record
    ADD CONSTRAINT uq_puf_benchmark_raw_record UNIQUE (puf_raw_record_id);


--
-- Name: puf_raw_record uq_puf_raw_record_id_source_file; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_raw_record
    ADD CONSTRAINT uq_puf_raw_record_id_source_file UNIQUE (puf_raw_record_id, puf_source_file_id);


--
-- Name: provider_preidr_remittance_adjudication uq_remittance_adjudication_identity; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_adjudication
    ADD CONSTRAINT uq_remittance_adjudication_identity UNIQUE (transaction_id, adjudication_id);


--
-- Name: provider_preidr_remittance_artifact uq_remittance_artifact_content_hash; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_artifact
    ADD CONSTRAINT uq_remittance_artifact_content_hash UNIQUE (content_sha256);


--
-- Name: provider_preidr_remittance_batch uq_remittance_batch_idempotency; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch
    ADD CONSTRAINT uq_remittance_batch_idempotency UNIQUE (idempotency_key);


--
-- Name: provider_preidr_remittance_batch_review uq_remittance_batch_review_snapshot; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch_review
    ADD CONSTRAINT uq_remittance_batch_review_snapshot UNIQUE (batch_id, validation_fingerprint);


--
-- Name: provider_preidr_remittance_match_decision uq_remittance_match_decision_number; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_match_decision
    ADD CONSTRAINT uq_remittance_match_decision_number UNIQUE (adjudication_record_id, decision_number);


--
-- Name: provider_preidr_remittance_reconciliation uq_remittance_reconciliation_identity; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_reconciliation
    ADD CONSTRAINT uq_remittance_reconciliation_identity PRIMARY KEY (reconciliation_id);


--
-- Name: provider_preidr_remittance_transaction uq_remittance_transaction_control; Type: CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_transaction
    ADD CONSTRAINT uq_remittance_transaction_control UNIQUE (batch_id, group_control_number, transaction_control_number);


--
-- Name: role uq_role_id_organization_type; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.role
    ADD CONSTRAINT uq_role_id_organization_type UNIQUE (role_id, organization_type);


--
-- Name: underpayment_assessment uq_underpayment_assessment_analysis_version; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_assessment
    ADD CONSTRAINT uq_underpayment_assessment_analysis_version UNIQUE (analysis_id, assessment_version);


--
-- Name: user_organization user_organization_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT user_organization_pkey PRIMARY KEY (user_organization_id);


--
-- Name: user_organization user_organization_user_id_organization_id_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT user_organization_user_id_organization_id_key UNIQUE (user_id, organization_id);


--
-- Name: gin_puf_benchmark_dimensions; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX gin_puf_benchmark_dimensions ON public.puf_benchmark_record USING gin (dimensions);


--
-- Name: gin_puf_benchmark_metrics; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX gin_puf_benchmark_metrics ON public.puf_benchmark_record USING gin (metrics);


--
-- Name: idx_app_auth_audit_org_time; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_auth_audit_org_time ON public.app_auth_audit_event USING btree (organization_id, occurred_at);


--
-- Name: idx_app_auth_audit_request; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_auth_audit_request ON public.app_auth_audit_event USING btree (request_id);


--
-- Name: idx_app_auth_audit_resource; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_auth_audit_resource ON public.app_auth_audit_event USING btree (resource_type, resource_id);


--
-- Name: idx_app_auth_audit_session_time; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_auth_audit_session_time ON public.app_auth_audit_event USING btree (session_id, occurred_at);


--
-- Name: idx_app_auth_audit_user_time; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_auth_audit_user_time ON public.app_auth_audit_event USING btree (user_id, occurred_at);


--
-- Name: idx_app_role_permission_role; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_role_permission_role ON public.app_role_permission USING btree (role_id);


--
-- Name: idx_app_session_family; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_session_family ON public.app_user_session USING btree (token_family_id);


--
-- Name: idx_app_session_user_expiry; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_session_user_expiry ON public.app_user_session USING btree (user_id, expires_at);


--
-- Name: idx_app_user_active; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_user_active ON public.app_user USING btree (is_active);


--
-- Name: idx_app_user_role_role; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_app_user_role_role ON public.app_user_role USING btree (role_id);


--
-- Name: idx_audit_log_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_audit_log_dispute ON public.audit_log USING btree (dispute_id);


--
-- Name: idx_audit_log_entity; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_audit_log_entity ON public.audit_log USING btree (entity_type, entity_id);


--
-- Name: idx_canonical_claim_analysis_claim; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_canonical_claim_analysis_claim ON public.canonical_claim_analysis USING btree (canonical_claim_id);


--
-- Name: idx_canonical_claim_provider; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_canonical_claim_provider ON public.canonical_claim USING btree (provider_organization_id);


--
-- Name: idx_claim_adjustment_claim; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_adjustment_claim ON public.claim_adjustment USING btree (dispute_claim_id);


--
-- Name: idx_claim_adjustment_group_reason; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_adjustment_group_reason ON public.claim_adjustment USING btree (group_code, reason_code);


--
-- Name: idx_claim_analysis_cohort; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_claim_analysis_cohort ON public.claim_analysis USING btree (anomaly_cohort_key) WHERE (anomaly_cohort_key IS NOT NULL);


--
-- Name: idx_claim_analysis_created_at; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_claim_analysis_created_at ON public.claim_analysis USING btree (created_at);


--
-- Name: idx_claim_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_dispute ON public.dispute_claim USING btree (dispute_id);


--
-- Name: idx_claim_intake_line_parent; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_line_parent ON public.claim_intake_line USING btree (intake_id);


--
-- Name: idx_claim_intake_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_patient ON public.claim_intake USING btree (patient_id);


--
-- Name: idx_claim_intake_payer; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_payer ON public.claim_intake USING btree (payer_organization_id);


--
-- Name: idx_claim_intake_provider; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_provider ON public.claim_intake USING btree (provider_organization_id);


--
-- Name: idx_claim_intake_source_claim; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_source_claim ON public.claim_intake USING btree (source_system, source_claim_id);


--
-- Name: idx_claim_intake_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_claim_intake_status ON public.claim_intake USING btree (intake_status);


--
-- Name: idx_claim_line_analysis_dispute_line; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_claim_line_analysis_dispute_line ON public.claim_line_analysis USING btree (line_item_id) WHERE (line_item_id IS NOT NULL);


--
-- Name: idx_claim_line_analysis_intake_line; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_claim_line_analysis_intake_line ON public.claim_line_analysis USING btree (intake_line_id) WHERE (intake_line_id IS NOT NULL);


--
-- Name: idx_communication_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_communication_dispute ON public.communication USING btree (dispute_id);


--
-- Name: idx_communication_org_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_communication_org_dispute ON public.communication USING btree (organization_id, dispute_id);


--
-- Name: idx_condition_code; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_condition_code ON public.clinical_condition USING btree (condition_code);


--
-- Name: idx_condition_encounter; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_condition_encounter ON public.clinical_condition USING btree (encounter_id);


--
-- Name: idx_condition_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_condition_patient ON public.clinical_condition USING btree (patient_id);


--
-- Name: idx_contact_org; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_contact_org ON public.contact USING btree (organization_id);


--
-- Name: idx_contractual_benchmark_effective_dates; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_contractual_benchmark_effective_dates ON public.contractual_benchmark USING btree (effective_from, effective_to);


--
-- Name: idx_contractual_benchmark_lookup; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_contractual_benchmark_lookup ON public.contractual_benchmark USING btree (payer_identifier, service_code, currency, verification_status);


--
-- Name: idx_contractual_benchmark_provider; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_contractual_benchmark_provider ON public.contractual_benchmark USING btree (provider_identifier);


--
-- Name: idx_contractual_benchmark_source_document; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_contractual_benchmark_source_document ON public.contractual_benchmark USING btree (source_document_id);


--
-- Name: idx_dispute_claim_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_dispute_claim_patient ON public.dispute_claim USING btree (patient_id);


--
-- Name: idx_dispute_org_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_dispute_org_status ON public.dispute_case USING btree (organization_id, status);


--
-- Name: idx_dispute_party_org_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_dispute_party_org_dispute ON public.dispute_party USING btree (organization_id, dispute_id);


--
-- Name: idx_document_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_document_dispute ON public.document USING btree (dispute_id);


--
-- Name: idx_document_org_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_document_org_dispute ON public.document USING btree (organization_id, dispute_id);


--
-- Name: idx_document_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_document_patient ON public.document USING btree (patient_id);


--
-- Name: idx_document_version_document; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_document_version_document ON public.document_version USING btree (document_id);


--
-- Name: idx_encounter_organization; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_encounter_organization ON public.encounter USING btree (organization_id);


--
-- Name: idx_encounter_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_encounter_patient ON public.encounter USING btree (patient_id);


--
-- Name: idx_encounter_period; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_encounter_period ON public.encounter USING btree (period_start, period_end);


--
-- Name: idx_evidence_review_assessment; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_evidence_review_assessment ON public.evidence_readiness_review USING btree (assessment_id);


--
-- Name: idx_evidence_review_org_dispute_time; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_evidence_review_org_dispute_time ON public.evidence_readiness_review USING btree (organization_id, dispute_id, reviewed_at);


--
-- Name: idx_fhir_link_internal; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_fhir_link_internal ON public.fhir_resource_link USING btree (internal_entity_type, internal_entity_id);


--
-- Name: idx_fhir_resource_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_fhir_resource_patient ON public.fhir_resource USING btree (patient_id);


--
-- Name: idx_fhir_resource_source; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_fhir_resource_source ON public.fhir_resource USING btree (source_system);


--
-- Name: idx_fhir_resource_type; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_fhir_resource_type ON public.fhir_resource USING btree (resource_type);


--
-- Name: idx_financial_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_financial_dispute ON public.financial_component USING btree (dispute_id);


--
-- Name: idx_history_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_history_dispute ON public.dispute_status_history USING btree (dispute_id, changed_at);


--
-- Name: idx_idr_submission_dispute_org; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_idr_submission_dispute_org ON public.idr_submission USING btree (dispute_id, submitting_org_id);


--
-- Name: idx_line_claim; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_line_claim ON public.dispute_line_item USING btree (dispute_claim_id);


--
-- Name: idx_negotiation_event_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_negotiation_event_dispute ON public.negotiation_event USING btree (dispute_id);


--
-- Name: idx_negotiation_event_negotiation; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_negotiation_event_negotiation ON public.negotiation_event USING btree (negotiation_id);


--
-- Name: idx_notification_recipient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_notification_recipient ON public.notification USING btree (recipient_user_id);


--
-- Name: idx_notification_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_notification_status ON public.notification USING btree (notification_status);


--
-- Name: idx_observation_code; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_observation_code ON public.clinical_observation USING btree (observation_code);


--
-- Name: idx_observation_effective; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_observation_effective ON public.clinical_observation USING btree (effective_datetime);


--
-- Name: idx_observation_encounter; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_observation_encounter ON public.clinical_observation USING btree (encounter_id);


--
-- Name: idx_observation_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_observation_patient ON public.clinical_observation USING btree (patient_id);


--
-- Name: idx_offer_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_offer_dispute ON public.offer USING btree (dispute_id);


--
-- Name: idx_patient_contact_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_contact_patient ON public.patient_contact USING btree (patient_id);


--
-- Name: idx_patient_coverage_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_coverage_patient ON public.patient_coverage USING btree (patient_id);


--
-- Name: idx_patient_coverage_payer; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_coverage_payer ON public.patient_coverage USING btree (payer_organization_id);


--
-- Name: idx_patient_identifier; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_identifier ON public.patient_identifier USING btree (identifier_value);


--
-- Name: idx_patient_name; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_name ON public.patient USING btree (last_name, first_name);


--
-- Name: idx_patient_organization; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_patient_organization ON public.patient USING btree (organization_id);


--
-- Name: idx_procedure_code; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_procedure_code ON public.clinical_procedure USING btree (procedure_code);


--
-- Name: idx_procedure_encounter; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_procedure_encounter ON public.clinical_procedure USING btree (encounter_id);


--
-- Name: idx_procedure_patient; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_procedure_patient ON public.clinical_procedure USING btree (patient_id);


--
-- Name: idx_puf_qpa_service_pos_year; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_puf_qpa_service_pos_year ON public.puf_benchmark_record USING btree (((dimensions ->> 'Service Code'::text)), ((dimensions ->> 'Type of Service Code'::text)), ((dimensions ->> 'Place of Service Code'::text)), ((dimensions ->> 'Year of Service'::text))) WHERE ((dataset_type)::text = 'QPA_OFFERS'::text);


--
-- Name: idx_puf_quarter; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_puf_quarter ON public.puf_source_file USING btree (reporting_year, reporting_quarter);


--
-- Name: idx_puf_record_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_puf_record_dispute ON public.puf_raw_record USING btree (dispute_identifier);


--
-- Name: idx_puf_record_json; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_puf_record_json ON public.puf_raw_record USING gin (raw_record);


--
-- Name: idx_qbm_benchmark; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_qbm_benchmark ON public.qpa_benchmark_match USING btree (benchmark_record_id);


--
-- Name: idx_qbm_line_item; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_qbm_line_item ON public.qpa_benchmark_match USING btree (line_item_id);


--
-- Name: idx_qbm_match_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_qbm_match_status ON public.qpa_benchmark_match USING btree (match_status);


--
-- Name: idx_qbm_selected; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_qbm_selected ON public.qpa_benchmark_match USING btree (line_item_id) WHERE (is_selected = true);


--
-- Name: idx_remittance_adjudication_control; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_adjudication_control ON public.provider_preidr_remittance_adjudication USING btree (payer_claim_control_number);


--
-- Name: idx_remittance_adjudication_provider_claim; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_adjudication_provider_claim ON public.provider_preidr_remittance_adjudication USING btree (provider_claim_identifier);


--
-- Name: idx_remittance_artifact_created; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_artifact_created ON public.provider_preidr_remittance_artifact USING btree (created_at);


--
-- Name: idx_remittance_batch_received; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_batch_received ON public.provider_preidr_remittance_batch USING btree (received_at);


--
-- Name: idx_remittance_batch_review_latest; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_batch_review_latest ON public.provider_preidr_remittance_batch_review USING btree (batch_id, created_at);


--
-- Name: idx_remittance_match_latest; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_match_latest ON public.provider_preidr_remittance_match_decision USING btree (adjudication_record_id, decision_number);


--
-- Name: idx_remittance_reconciliation_transaction; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_reconciliation_transaction ON public.provider_preidr_remittance_reconciliation USING btree (transaction_id);


--
-- Name: idx_remittance_resolution_adjudication; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_resolution_adjudication ON public.provider_preidr_remittance_resolution USING btree (adjudication_record_id, created_at);


--
-- Name: idx_remittance_transaction_batch; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE INDEX idx_remittance_transaction_batch ON public.provider_preidr_remittance_transaction USING btree (batch_id);


--
-- Name: idx_task_assigned_user; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_task_assigned_user ON public.task USING btree (assigned_to_user_id);


--
-- Name: idx_task_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_task_dispute ON public.task USING btree (dispute_id);


--
-- Name: idx_task_due_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_task_due_at ON public.task USING btree (due_at);


--
-- Name: idx_task_org_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_task_org_dispute ON public.task USING btree (organization_id, dispute_id);


--
-- Name: idx_underpayment_assessment_analysis; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_assessment_analysis ON public.underpayment_assessment USING btree (analysis_id);


--
-- Name: idx_underpayment_assessment_created_at; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_assessment_created_at ON public.underpayment_assessment USING btree (created_at);


--
-- Name: idx_underpayment_assessment_org; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_assessment_org ON public.underpayment_assessment USING btree (provider_organization_id);


--
-- Name: idx_underpayment_finding_analysis; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_finding_analysis ON public.underpayment_finding USING btree (analysis_id);


--
-- Name: idx_underpayment_finding_assessment; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_finding_assessment ON public.underpayment_finding USING btree (assessment_id);


--
-- Name: idx_underpayment_finding_benchmark; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_underpayment_finding_benchmark ON public.underpayment_finding USING btree (benchmark_id);


--
-- Name: idx_user_organization_org_user; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX idx_user_organization_org_user ON public.user_organization USING btree (organization_id, user_id);


--
-- Name: ix_puf_benchmark_dataset_period; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_benchmark_dataset_period ON public.puf_benchmark_record USING btree (dataset_type, reporting_year, reporting_quarter);


--
-- Name: ix_puf_benchmark_dispute; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_benchmark_dispute ON public.puf_benchmark_record USING btree (dispute_identifier) WHERE (dispute_identifier IS NOT NULL);


--
-- Name: ix_puf_benchmark_line_item; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_benchmark_line_item ON public.puf_benchmark_record USING btree (line_item_identifier) WHERE (line_item_identifier IS NOT NULL);


--
-- Name: ix_puf_benchmark_validation; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_benchmark_validation ON public.puf_benchmark_record USING btree (validation_status);


--
-- Name: ix_puf_import_error_file_status; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_import_error_file_status ON public.puf_import_error USING btree (puf_source_file_id, resolution_status, severity);


--
-- Name: ix_puf_import_error_raw_record; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_import_error_raw_record ON public.puf_import_error USING btree (puf_raw_record_id) WHERE (puf_raw_record_id IS NOT NULL);


--
-- Name: ix_puf_import_error_row; Type: INDEX; Schema: public; Owner: postgres
--

CREATE INDEX ix_puf_import_error_row ON public.puf_import_error USING btree (puf_source_file_id, source_row_number) WHERE (source_row_number IS NOT NULL);


--
-- Name: uq_app_role_permission_active; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_app_role_permission_active ON public.app_role_permission USING btree (role_id, permission_id) WHERE (revoked_at IS NULL);


--
-- Name: uq_app_user_role_active; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_app_user_role_active ON public.app_user_role USING btree (user_id, role_id) WHERE (revoked_at IS NULL);


--
-- Name: uq_claim_analysis_latest_dispute; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE UNIQUE INDEX uq_claim_analysis_latest_dispute ON public.claim_analysis USING btree (dispute_claim_id) WHERE ((dispute_claim_id IS NOT NULL) AND (is_latest = true));


--
-- Name: uq_claim_analysis_latest_intake; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE UNIQUE INDEX uq_claim_analysis_latest_intake ON public.claim_analysis USING btree (intake_id) WHERE ((intake_id IS NOT NULL) AND (is_latest = true));


--
-- Name: uq_claim_analysis_version_dispute; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE UNIQUE INDEX uq_claim_analysis_version_dispute ON public.claim_analysis USING btree (dispute_claim_id, analysis_version) WHERE (dispute_claim_id IS NOT NULL);


--
-- Name: uq_claim_analysis_version_intake; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE UNIQUE INDEX uq_claim_analysis_version_intake ON public.claim_analysis USING btree (intake_id, analysis_version) WHERE (intake_id IS NOT NULL);


--
-- Name: uq_claim_line_analysis_line; Type: INDEX; Schema: public; Owner: preidr_admin
--

CREATE UNIQUE INDEX uq_claim_line_analysis_line ON public.claim_line_analysis USING btree (analysis_id, line_number);


--
-- Name: uq_document_org_checksum; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_document_org_checksum ON public.document USING btree (organization_id, content_sha256) WHERE (content_sha256 IS NOT NULL);


--
-- Name: uq_qbm_one_selected_per_line; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_qbm_one_selected_per_line ON public.qpa_benchmark_match USING btree (line_item_id) WHERE (is_selected = true);


--
-- Name: uq_underpayment_assessment_latest; Type: INDEX; Schema: public; Owner: postgres
--

CREATE UNIQUE INDEX uq_underpayment_assessment_latest ON public.underpayment_assessment USING btree (analysis_id) WHERE (is_latest = true);


--
-- Name: underpayment_assessment trg_bind_underpayment_analysis; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_bind_underpayment_analysis BEFORE INSERT OR UPDATE ON public.underpayment_assessment FOR EACH ROW EXECUTE FUNCTION public.fn_bind_underpayment_analysis();


--
-- Name: claim_analysis trg_enforce_completed_analysis_line_count; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE CONSTRAINT TRIGGER trg_enforce_completed_analysis_line_count AFTER INSERT OR UPDATE OF analysis_status ON public.claim_analysis DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.fn_enforce_completed_analysis_line_count();


--
-- Name: app_auth_audit_event trg_immutable_app_auth_audit_event; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_immutable_app_auth_audit_event BEFORE DELETE OR UPDATE ON public.app_auth_audit_event FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_app_auth_audit_mutation();


--
-- Name: canonical_claim trg_immutable_canonical_claim; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_immutable_canonical_claim BEFORE DELETE OR UPDATE ON public.canonical_claim FOR EACH ROW EXECUTE FUNCTION public.fn_protect_canonical_history();


--
-- Name: canonical_claim_analysis trg_immutable_canonical_claim_analysis; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_immutable_canonical_claim_analysis BEFORE DELETE OR UPDATE ON public.canonical_claim_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_protect_canonical_history();


--
-- Name: provider_preidr_remittance_adjudication trg_immutable_provider_preidr_remittance_adjudication; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_adjudication BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_adjudication FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_artifact trg_immutable_provider_preidr_remittance_artifact; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_artifact BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_artifact FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_batch trg_immutable_provider_preidr_remittance_batch; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_batch BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_batch FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_batch_review trg_immutable_provider_preidr_remittance_batch_review; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_batch_review BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_batch_review FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_match_decision trg_immutable_provider_preidr_remittance_match_decision; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_match_decision BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_match_decision FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_reconciliation trg_immutable_provider_preidr_remittance_reconciliation; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_reconciliation BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_reconciliation FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_resolution trg_immutable_provider_preidr_remittance_resolution; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_resolution BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_resolution FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: provider_preidr_remittance_transaction trg_immutable_provider_preidr_remittance_transaction; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_immutable_provider_preidr_remittance_transaction BEFORE DELETE OR UPDATE ON public.provider_preidr_remittance_transaction FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_remittance_evidence_mutation();


--
-- Name: claim_intake trg_no_truncate_a01_source_evidence; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_no_truncate_a01_source_evidence BEFORE TRUNCATE ON public.claim_intake FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a01_source_evidence();


--
-- Name: canonical_claim trg_no_truncate_canonical_claim; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_no_truncate_canonical_claim BEFORE TRUNCATE ON public.canonical_claim FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_canonical_history();


--
-- Name: canonical_claim_analysis trg_no_truncate_canonical_claim_analysis; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_no_truncate_canonical_claim_analysis BEFORE TRUNCATE ON public.canonical_claim_analysis FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_canonical_history();


--
-- Name: claim_analysis trg_prevent_claim_analysis_deletion; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_prevent_claim_analysis_deletion BEFORE DELETE ON public.claim_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_analysis_deletion();


--
-- Name: claim_analysis trg_prevent_claim_analysis_mutation; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_prevent_claim_analysis_mutation BEFORE UPDATE ON public.claim_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_analysis_mutation();


--
-- Name: claim_analysis trg_prevent_claim_analysis_truncate; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_prevent_claim_analysis_truncate BEFORE TRUNCATE ON public.claim_analysis FOR EACH STATEMENT EXECUTE FUNCTION public.fn_prevent_claim_analysis_truncate();


--
-- Name: claim_intake_line trg_prevent_claim_intake_line_reassignment; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_prevent_claim_intake_line_reassignment BEFORE UPDATE OF intake_id, line_number ON public.claim_intake_line FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_referenced_source_line_reassignment();


--
-- Name: claim_line_analysis trg_prevent_claim_line_analysis_truncate; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_prevent_claim_line_analysis_truncate BEFORE TRUNCATE ON public.claim_line_analysis FOR EACH STATEMENT EXECUTE FUNCTION public.fn_prevent_claim_analysis_truncate();


--
-- Name: claim_line_analysis trg_prevent_claim_line_mutation; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_prevent_claim_line_mutation BEFORE DELETE OR UPDATE ON public.claim_line_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_claim_line_mutation();


--
-- Name: dispute_line_item trg_prevent_dispute_line_reassignment; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_prevent_dispute_line_reassignment BEFORE UPDATE OF dispute_claim_id, dispute_id, line_number ON public.dispute_line_item FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_referenced_source_line_reassignment();


--
-- Name: claim_intake trg_protect_a01_source_evidence; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_protect_a01_source_evidence BEFORE DELETE OR UPDATE ON public.claim_intake FOR EACH ROW EXECUTE FUNCTION public.fn_protect_a01_source_evidence();


--
-- Name: canonical_claim trg_validate_canonical_revision; Type: TRIGGER; Schema: public; Owner: postgres
--

CREATE TRIGGER trg_validate_canonical_revision BEFORE INSERT ON public.canonical_claim FOR EACH ROW EXECUTE FUNCTION public.fn_validate_canonical_revision();


--
-- Name: claim_analysis trg_validate_claim_analysis_snapshot; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_validate_claim_analysis_snapshot BEFORE INSERT OR UPDATE ON public.claim_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_validate_claim_analysis_snapshot();


--
-- Name: claim_line_analysis trg_validate_claim_line_analysis_parent; Type: TRIGGER; Schema: public; Owner: preidr_admin
--

CREATE TRIGGER trg_validate_claim_line_analysis_parent BEFORE INSERT OR UPDATE ON public.claim_line_analysis FOR EACH ROW EXECUTE FUNCTION public.fn_validate_claim_line_analysis_parent();


--
-- Name: app_auth_audit_event app_auth_audit_event_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_auth_audit_event
    ADD CONSTRAINT app_auth_audit_event_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.app_user_session(session_id) ON DELETE RESTRICT;


--
-- Name: app_auth_audit_event app_auth_audit_event_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_auth_audit_event
    ADD CONSTRAINT app_auth_audit_event_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_role_permission app_role_permission_granted_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role_permission
    ADD CONSTRAINT app_role_permission_granted_by_user_id_fkey FOREIGN KEY (granted_by_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_role_permission app_role_permission_permission_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role_permission
    ADD CONSTRAINT app_role_permission_permission_id_fkey FOREIGN KEY (permission_id) REFERENCES public.app_permission(permission_id) ON DELETE RESTRICT;


--
-- Name: app_role_permission app_role_permission_revoked_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role_permission
    ADD CONSTRAINT app_role_permission_revoked_by_user_id_fkey FOREIGN KEY (revoked_by_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_role_permission app_role_permission_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_role_permission
    ADD CONSTRAINT app_role_permission_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.app_role(role_id) ON DELETE RESTRICT;


--
-- Name: app_user_role app_user_role_granted_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_role
    ADD CONSTRAINT app_user_role_granted_by_user_id_fkey FOREIGN KEY (granted_by_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_user_role app_user_role_revoked_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_role
    ADD CONSTRAINT app_user_role_revoked_by_user_id_fkey FOREIGN KEY (revoked_by_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_user_role app_user_role_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_role
    ADD CONSTRAINT app_user_role_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.app_role(role_id) ON DELETE RESTRICT;


--
-- Name: app_user_role app_user_role_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_role
    ADD CONSTRAINT app_user_role_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: app_user_session app_user_session_replaced_by_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_session
    ADD CONSTRAINT app_user_session_replaced_by_session_id_fkey FOREIGN KEY (replaced_by_session_id) REFERENCES public.app_user_session(session_id) ON DELETE RESTRICT;


--
-- Name: app_user_session app_user_session_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_user_session
    ADD CONSTRAINT app_user_session_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: audit_log audit_log_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.app_user(user_id);


--
-- Name: audit_log audit_log_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: audit_log audit_log_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: canonical_claim_analysis canonical_claim_analysis_canonical_claim_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim_analysis
    ADD CONSTRAINT canonical_claim_analysis_canonical_claim_id_fkey FOREIGN KEY (canonical_claim_id) REFERENCES public.canonical_claim(canonical_claim_id) ON DELETE RESTRICT;


--
-- Name: canonical_claim canonical_claim_provider_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT canonical_claim_provider_organization_id_fkey FOREIGN KEY (provider_organization_id) REFERENCES public.organization(organization_id) ON DELETE RESTRICT;


--
-- Name: canonical_claim canonical_claim_registered_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT canonical_claim_registered_by_user_id_fkey FOREIGN KEY (registered_by_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: clinical_condition clinical_condition_encounter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_condition
    ADD CONSTRAINT clinical_condition_encounter_id_fkey FOREIGN KEY (encounter_id) REFERENCES public.encounter(encounter_id);


--
-- Name: clinical_condition clinical_condition_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_condition
    ADD CONSTRAINT clinical_condition_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: clinical_observation clinical_observation_encounter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_observation
    ADD CONSTRAINT clinical_observation_encounter_id_fkey FOREIGN KEY (encounter_id) REFERENCES public.encounter(encounter_id);


--
-- Name: clinical_observation clinical_observation_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_observation
    ADD CONSTRAINT clinical_observation_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: clinical_procedure clinical_procedure_encounter_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_procedure
    ADD CONSTRAINT clinical_procedure_encounter_id_fkey FOREIGN KEY (encounter_id) REFERENCES public.encounter(encounter_id);


--
-- Name: clinical_procedure clinical_procedure_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.clinical_procedure
    ADD CONSTRAINT clinical_procedure_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: communication communication_contact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT communication_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES public.contact(contact_id);


--
-- Name: communication communication_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT communication_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(user_id);


--
-- Name: communication communication_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT communication_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: communication communication_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT communication_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: contact contact_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.contact
    ADD CONSTRAINT contact_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: dispute_case dispute_case_assigned_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_assigned_user_id_fkey FOREIGN KEY (assigned_user_id) REFERENCES public.app_user(user_id);


--
-- Name: dispute_case dispute_case_opposing_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_opposing_organization_id_fkey FOREIGN KEY (opposing_organization_id) REFERENCES public.organization(organization_id);


--
-- Name: dispute_case dispute_case_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT dispute_case_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: dispute_claim dispute_claim_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_claim
    ADD CONSTRAINT dispute_claim_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: dispute_eligibility dispute_eligibility_assessed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_eligibility
    ADD CONSTRAINT dispute_eligibility_assessed_by_fkey FOREIGN KEY (assessed_by) REFERENCES public.app_user(user_id);


--
-- Name: dispute_eligibility dispute_eligibility_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_eligibility
    ADD CONSTRAINT dispute_eligibility_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: dispute_line_item dispute_line_item_dispute_claim_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_line_item
    ADD CONSTRAINT dispute_line_item_dispute_claim_id_fkey FOREIGN KEY (dispute_claim_id) REFERENCES public.dispute_claim(dispute_claim_id);


--
-- Name: dispute_status_history dispute_status_history_changed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_status_history
    ADD CONSTRAINT dispute_status_history_changed_by_fkey FOREIGN KEY (changed_by) REFERENCES public.app_user(user_id);


--
-- Name: dispute_status_history dispute_status_history_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_status_history
    ADD CONSTRAINT dispute_status_history_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: document document_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT document_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: document document_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT document_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: document document_uploaded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT document_uploaded_by_fkey FOREIGN KEY (uploaded_by) REFERENCES public.app_user(user_id);


--
-- Name: document_version document_version_document_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document_version
    ADD CONSTRAINT document_version_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.document(document_id);


--
-- Name: document_version document_version_uploaded_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document_version
    ADD CONSTRAINT document_version_uploaded_by_user_id_fkey FOREIGN KEY (uploaded_by_user_id) REFERENCES public.app_user(user_id);


--
-- Name: encounter encounter_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.encounter
    ADD CONSTRAINT encounter_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: encounter encounter_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.encounter
    ADD CONSTRAINT encounter_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: encounter encounter_service_provider_org_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.encounter
    ADD CONSTRAINT encounter_service_provider_org_id_fkey FOREIGN KEY (service_provider_org_id) REFERENCES public.organization(organization_id);


--
-- Name: fhir_resource_link fhir_resource_link_fhir_resource_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource_link
    ADD CONSTRAINT fhir_resource_link_fhir_resource_id_fkey FOREIGN KEY (fhir_resource_id) REFERENCES public.fhir_resource(fhir_resource_id);


--
-- Name: fhir_resource fhir_resource_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.fhir_resource
    ADD CONSTRAINT fhir_resource_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: financial_component financial_component_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial_component
    ADD CONSTRAINT financial_component_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: financial_component financial_component_line_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial_component
    ADD CONSTRAINT financial_component_line_item_id_fkey FOREIGN KEY (line_item_id) REFERENCES public.dispute_line_item(line_item_id);


--
-- Name: app_auth_audit_event fk_app_auth_audit_organization; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.app_auth_audit_event
    ADD CONSTRAINT fk_app_auth_audit_organization FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id) ON DELETE RESTRICT;


--
-- Name: canonical_claim fk_canonical_claim_intake_owner; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT fk_canonical_claim_intake_owner FOREIGN KEY (intake_id, provider_organization_id) REFERENCES public.claim_intake(intake_id, provider_organization_id) ON DELETE RESTRICT;


--
-- Name: canonical_claim fk_canonical_claim_previous_revision; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.canonical_claim
    ADD CONSTRAINT fk_canonical_claim_previous_revision FOREIGN KEY (supersedes_canonical_claim_id) REFERENCES public.canonical_claim(canonical_claim_id) ON DELETE RESTRICT;


--
-- Name: claim_adjustment fk_claim_adjustment_claim; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_adjustment
    ADD CONSTRAINT fk_claim_adjustment_claim FOREIGN KEY (dispute_claim_id, dispute_id) REFERENCES public.dispute_claim(dispute_claim_id, dispute_id);


--
-- Name: claim_analysis fk_claim_analysis_dispute_claim; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_analysis
    ADD CONSTRAINT fk_claim_analysis_dispute_claim FOREIGN KEY (dispute_claim_id, dispute_id) REFERENCES public.dispute_claim(dispute_claim_id, dispute_id) ON DELETE RESTRICT;


--
-- Name: claim_analysis fk_claim_analysis_intake; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_analysis
    ADD CONSTRAINT fk_claim_analysis_intake FOREIGN KEY (intake_id) REFERENCES public.claim_intake(intake_id) ON DELETE RESTRICT;


--
-- Name: claim_intake_line fk_claim_intake_line_canonical; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake_line
    ADD CONSTRAINT fk_claim_intake_line_canonical FOREIGN KEY (linked_dispute_line_item_id) REFERENCES public.dispute_line_item(line_item_id);


--
-- Name: claim_intake_line fk_claim_intake_line_parent; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake_line
    ADD CONSTRAINT fk_claim_intake_line_parent FOREIGN KEY (intake_id) REFERENCES public.claim_intake(intake_id) ON DELETE CASCADE;


--
-- Name: claim_intake fk_claim_intake_linked_dispute_claim; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT fk_claim_intake_linked_dispute_claim FOREIGN KEY (linked_dispute_claim_id, linked_dispute_id) REFERENCES public.dispute_claim(dispute_claim_id, dispute_id);


--
-- Name: claim_intake fk_claim_intake_patient; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT fk_claim_intake_patient FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: claim_intake fk_claim_intake_payer; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT fk_claim_intake_payer FOREIGN KEY (payer_organization_id) REFERENCES public.organization(organization_id);


--
-- Name: claim_intake fk_claim_intake_provider; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.claim_intake
    ADD CONSTRAINT fk_claim_intake_provider FOREIGN KEY (provider_organization_id) REFERENCES public.organization(organization_id);


--
-- Name: claim_line_analysis fk_claim_line_analysis_dispute_line; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_line_analysis
    ADD CONSTRAINT fk_claim_line_analysis_dispute_line FOREIGN KEY (line_item_id) REFERENCES public.dispute_line_item(line_item_id) ON DELETE RESTRICT;


--
-- Name: claim_line_analysis fk_claim_line_analysis_intake_line; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_line_analysis
    ADD CONSTRAINT fk_claim_line_analysis_intake_line FOREIGN KEY (intake_line_id) REFERENCES public.claim_intake_line(intake_line_id) ON DELETE RESTRICT;


--
-- Name: claim_line_analysis fk_claim_line_analysis_parent; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.claim_line_analysis
    ADD CONSTRAINT fk_claim_line_analysis_parent FOREIGN KEY (analysis_id) REFERENCES public.claim_analysis(analysis_id) ON DELETE RESTRICT;


--
-- Name: communication fk_communication_dispute_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.communication
    ADD CONSTRAINT fk_communication_dispute_party FOREIGN KEY (dispute_id, organization_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: dispute_case fk_dispute_case_opposing_org_type; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT fk_dispute_case_opposing_org_type FOREIGN KEY (opposing_organization_id, opposing_organization_type) REFERENCES public.organization(organization_id, organization_type);


--
-- Name: dispute_case fk_dispute_case_primary_org_type; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_case
    ADD CONSTRAINT fk_dispute_case_primary_org_type FOREIGN KEY (organization_id, organization_type) REFERENCES public.organization(organization_id, organization_type);


--
-- Name: dispute_claim fk_dispute_claim_patient; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_claim
    ADD CONSTRAINT fk_dispute_claim_patient FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: dispute_party fk_dispute_party_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_party
    ADD CONSTRAINT fk_dispute_party_dispute FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: dispute_party fk_dispute_party_organization; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_party
    ADD CONSTRAINT fk_dispute_party_organization FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: document fk_document_dispute_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT fk_document_dispute_party FOREIGN KEY (dispute_id, organization_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: document fk_document_patient; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.document
    ADD CONSTRAINT fk_document_patient FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: evidence_readiness_review fk_evidence_review_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.evidence_readiness_review
    ADD CONSTRAINT fk_evidence_review_dispute FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id) ON DELETE RESTRICT;


--
-- Name: evidence_readiness_review fk_evidence_review_organization; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.evidence_readiness_review
    ADD CONSTRAINT fk_evidence_review_organization FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id) ON DELETE RESTRICT;


--
-- Name: evidence_readiness_review fk_evidence_review_user; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.evidence_readiness_review
    ADD CONSTRAINT fk_evidence_review_user FOREIGN KEY (reviewer_user_id) REFERENCES public.app_user(user_id) ON DELETE RESTRICT;


--
-- Name: financial_component fk_financial_component_line_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial_component
    ADD CONSTRAINT fk_financial_component_line_dispute FOREIGN KEY (line_item_id, dispute_id) REFERENCES public.dispute_line_item(line_item_id, dispute_id);


--
-- Name: idr_submission fk_idr_submission_dispute_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_submission
    ADD CONSTRAINT fk_idr_submission_dispute_party FOREIGN KEY (dispute_id, submitting_org_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: dispute_line_item fk_line_item_claim_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.dispute_line_item
    ADD CONSTRAINT fk_line_item_claim_dispute FOREIGN KEY (dispute_claim_id, dispute_id) REFERENCES public.dispute_claim(dispute_claim_id, dispute_id);


--
-- Name: open_negotiation fk_negotiation_document; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT fk_negotiation_document FOREIGN KEY (evidence_document_id) REFERENCES public.document(document_id);


--
-- Name: negotiation_event fk_negotiation_event_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT fk_negotiation_event_dispute FOREIGN KEY (negotiation_id, dispute_id) REFERENCES public.open_negotiation(negotiation_id, dispute_id);


--
-- Name: negotiation_event fk_negotiation_event_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT fk_negotiation_event_party FOREIGN KEY (dispute_id, organization_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: negotiation_event fk_negotiation_event_user; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT fk_negotiation_event_user FOREIGN KEY (performed_by_user_id, organization_id) REFERENCES public.user_organization(user_id, organization_id);


--
-- Name: open_negotiation fk_negotiation_initiator_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT fk_negotiation_initiator_party FOREIGN KEY (dispute_id, initiated_by_org_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: offer fk_offer_line_dispute; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT fk_offer_line_dispute FOREIGN KEY (line_item_id, dispute_id) REFERENCES public.dispute_line_item(line_item_id, dispute_id);


--
-- Name: offer fk_offer_organization_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT fk_offer_organization_party FOREIGN KEY (dispute_id, offered_by_org_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: puf_benchmark_record fk_puf_benchmark_raw_same_file; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_benchmark_record
    ADD CONSTRAINT fk_puf_benchmark_raw_same_file FOREIGN KEY (puf_raw_record_id, puf_source_file_id) REFERENCES public.puf_raw_record(puf_raw_record_id, puf_source_file_id) ON DELETE RESTRICT;


--
-- Name: puf_benchmark_record fk_puf_benchmark_source_file; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_benchmark_record
    ADD CONSTRAINT fk_puf_benchmark_source_file FOREIGN KEY (puf_source_file_id) REFERENCES public.puf_source_file(puf_source_file_id) ON DELETE RESTRICT;


--
-- Name: puf_import_error fk_puf_import_error_raw_record; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_import_error
    ADD CONSTRAINT fk_puf_import_error_raw_record FOREIGN KEY (puf_raw_record_id) REFERENCES public.puf_raw_record(puf_raw_record_id) ON DELETE SET NULL;


--
-- Name: puf_import_error fk_puf_import_error_source_file; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_import_error
    ADD CONSTRAINT fk_puf_import_error_source_file FOREIGN KEY (puf_source_file_id) REFERENCES public.puf_source_file(puf_source_file_id) ON DELETE RESTRICT;


--
-- Name: qpa_benchmark_match fk_qbm_benchmark; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_benchmark_match
    ADD CONSTRAINT fk_qbm_benchmark FOREIGN KEY (benchmark_record_id) REFERENCES public.puf_benchmark_record(benchmark_record_id) ON DELETE RESTRICT;


--
-- Name: qpa_benchmark_match fk_qbm_line_item; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_benchmark_match
    ADD CONSTRAINT fk_qbm_line_item FOREIGN KEY (line_item_id) REFERENCES public.dispute_line_item(line_item_id) ON DELETE CASCADE;


--
-- Name: task fk_task_assignee_organization; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT fk_task_assignee_organization FOREIGN KEY (assigned_to_user_id, organization_id) REFERENCES public.user_organization(user_id, organization_id);


--
-- Name: task fk_task_creator_organization; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT fk_task_creator_organization FOREIGN KEY (created_by_user_id, organization_id) REFERENCES public.user_organization(user_id, organization_id);


--
-- Name: task fk_task_dispute_party; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT fk_task_dispute_party FOREIGN KEY (dispute_id, organization_id) REFERENCES public.dispute_party(dispute_id, organization_id);


--
-- Name: underpayment_assessment fk_underpayment_assessment_analysis; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_assessment
    ADD CONSTRAINT fk_underpayment_assessment_analysis FOREIGN KEY (legacy_analysis_id) REFERENCES public.claim_analysis(analysis_id) ON DELETE RESTRICT;


--
-- Name: underpayment_assessment fk_underpayment_assessment_canonical_analysis; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_assessment
    ADD CONSTRAINT fk_underpayment_assessment_canonical_analysis FOREIGN KEY (canonical_analysis_id) REFERENCES public.canonical_claim_analysis(analysis_id) ON DELETE RESTRICT;


--
-- Name: underpayment_finding fk_underpayment_finding_assessment; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.underpayment_finding
    ADD CONSTRAINT fk_underpayment_finding_assessment FOREIGN KEY (assessment_id) REFERENCES public.underpayment_assessment(assessment_id) ON DELETE CASCADE;


--
-- Name: user_organization fk_user_org_role_type; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT fk_user_org_role_type FOREIGN KEY (role_id, organization_type) REFERENCES public.role(role_id, organization_type);


--
-- Name: user_organization fk_user_org_type; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT fk_user_org_type FOREIGN KEY (organization_id, organization_type) REFERENCES public.organization(organization_id, organization_type);


--
-- Name: idr_outcome idr_outcome_idr_submission_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_outcome
    ADD CONSTRAINT idr_outcome_idr_submission_id_fkey FOREIGN KEY (idr_submission_id) REFERENCES public.idr_submission(idr_submission_id);


--
-- Name: idr_submission idr_submission_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_submission
    ADD CONSTRAINT idr_submission_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: idr_submission idr_submission_submitting_org_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.idr_submission
    ADD CONSTRAINT idr_submission_submitting_org_id_fkey FOREIGN KEY (submitting_org_id) REFERENCES public.organization(organization_id);


--
-- Name: negotiation_event negotiation_event_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: negotiation_event negotiation_event_document_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_document_id_fkey FOREIGN KEY (document_id) REFERENCES public.document(document_id);


--
-- Name: negotiation_event negotiation_event_negotiation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_negotiation_id_fkey FOREIGN KEY (negotiation_id) REFERENCES public.open_negotiation(negotiation_id);


--
-- Name: negotiation_event negotiation_event_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: negotiation_event negotiation_event_performed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.negotiation_event
    ADD CONSTRAINT negotiation_event_performed_by_user_id_fkey FOREIGN KEY (performed_by_user_id) REFERENCES public.app_user(user_id);


--
-- Name: notification notification_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.notification
    ADD CONSTRAINT notification_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: notification notification_recipient_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.notification
    ADD CONSTRAINT notification_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES public.app_user(user_id);


--
-- Name: notification notification_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.notification
    ADD CONSTRAINT notification_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.task(task_id);


--
-- Name: offer offer_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT offer_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: offer offer_line_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT offer_line_item_id_fkey FOREIGN KEY (line_item_id) REFERENCES public.dispute_line_item(line_item_id);


--
-- Name: offer offer_offered_by_org_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.offer
    ADD CONSTRAINT offer_offered_by_org_id_fkey FOREIGN KEY (offered_by_org_id) REFERENCES public.organization(organization_id);


--
-- Name: open_negotiation open_negotiation_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT open_negotiation_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: open_negotiation open_negotiation_initiated_by_org_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.open_negotiation
    ADD CONSTRAINT open_negotiation_initiated_by_org_id_fkey FOREIGN KEY (initiated_by_org_id) REFERENCES public.organization(organization_id);


--
-- Name: patient_contact patient_contact_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_contact
    ADD CONSTRAINT patient_contact_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: patient_coverage patient_coverage_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_coverage
    ADD CONSTRAINT patient_coverage_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: patient_coverage patient_coverage_payer_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_coverage
    ADD CONSTRAINT patient_coverage_payer_organization_id_fkey FOREIGN KEY (payer_organization_id) REFERENCES public.organization(organization_id);


--
-- Name: patient_identifier patient_identifier_patient_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient_identifier
    ADD CONSTRAINT patient_identifier_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES public.patient(patient_id);


--
-- Name: patient patient_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.patient
    ADD CONSTRAINT patient_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: provider_preidr_remittance_adjudication provider_preidr_remittance_adjudication_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_adjudication
    ADD CONSTRAINT provider_preidr_remittance_adjudication_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.provider_preidr_remittance_batch(batch_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_adjudication provider_preidr_remittance_adjudication_transaction_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_adjudication
    ADD CONSTRAINT provider_preidr_remittance_adjudication_transaction_id_fkey FOREIGN KEY (transaction_id) REFERENCES public.provider_preidr_remittance_transaction(transaction_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_batch provider_preidr_remittance_batch_artifact_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch
    ADD CONSTRAINT provider_preidr_remittance_batch_artifact_id_fkey FOREIGN KEY (artifact_id) REFERENCES public.provider_preidr_remittance_artifact(artifact_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_batch_review provider_preidr_remittance_batch_review_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_batch_review
    ADD CONSTRAINT provider_preidr_remittance_batch_review_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.provider_preidr_remittance_batch(batch_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_match_decision provider_preidr_remittance_match_de_adjudication_record_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_match_decision
    ADD CONSTRAINT provider_preidr_remittance_match_de_adjudication_record_id_fkey FOREIGN KEY (adjudication_record_id) REFERENCES public.provider_preidr_remittance_adjudication(record_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_reconciliation provider_preidr_remittance_reconciliation_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_reconciliation
    ADD CONSTRAINT provider_preidr_remittance_reconciliation_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.provider_preidr_remittance_batch(batch_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_reconciliation provider_preidr_remittance_reconciliation_transaction_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_reconciliation
    ADD CONSTRAINT provider_preidr_remittance_reconciliation_transaction_id_fkey FOREIGN KEY (transaction_id) REFERENCES public.provider_preidr_remittance_transaction(transaction_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_resolution provider_preidr_remittance_resoluti_adjudication_record_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_resolution
    ADD CONSTRAINT provider_preidr_remittance_resoluti_adjudication_record_id_fkey FOREIGN KEY (adjudication_record_id) REFERENCES public.provider_preidr_remittance_adjudication(record_id) ON DELETE RESTRICT;


--
-- Name: provider_preidr_remittance_transaction provider_preidr_remittance_transaction_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: preidr_admin
--

ALTER TABLE ONLY public.provider_preidr_remittance_transaction
    ADD CONSTRAINT provider_preidr_remittance_transaction_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.provider_preidr_remittance_batch(batch_id) ON DELETE RESTRICT;


--
-- Name: puf_raw_record puf_raw_record_puf_source_file_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.puf_raw_record
    ADD CONSTRAINT puf_raw_record_puf_source_file_id_fkey FOREIGN KEY (puf_source_file_id) REFERENCES public.puf_source_file(puf_source_file_id);


--
-- Name: qpa_calculation qpa_calculation_line_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.qpa_calculation
    ADD CONSTRAINT qpa_calculation_line_item_id_fkey FOREIGN KEY (line_item_id) REFERENCES public.dispute_line_item(line_item_id);


--
-- Name: task task_assigned_to_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT task_assigned_to_user_id_fkey FOREIGN KEY (assigned_to_user_id) REFERENCES public.app_user(user_id);


--
-- Name: task task_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT task_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.app_user(user_id);


--
-- Name: task task_dispute_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT task_dispute_id_fkey FOREIGN KEY (dispute_id) REFERENCES public.dispute_case(dispute_id);


--
-- Name: task task_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.task
    ADD CONSTRAINT task_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: user_organization user_organization_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT user_organization_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organization(organization_id);


--
-- Name: user_organization user_organization_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT user_organization_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.role(role_id);


--
-- Name: user_organization user_organization_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.user_organization
    ADD CONSTRAINT user_organization_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(user_id);


--
-- Name: app_user; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.app_user ENABLE ROW LEVEL SECURITY;

--
-- Name: app_user app_user_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY app_user_select_policy ON public.app_user FOR SELECT TO healthcare_app USING (((user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: audit_log; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.audit_log ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_log audit_log_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY audit_log_insert_policy ON public.audit_log FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((actor_user_id IS NULL) OR (actor_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)) AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: audit_log audit_log_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY audit_log_select_policy ON public.audit_log FOR SELECT TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: clinical_condition; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.clinical_condition ENABLE ROW LEVEL SECURITY;

--
-- Name: clinical_condition clinical_condition_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_condition_insert_policy ON public.clinical_condition FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_condition clinical_condition_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_condition_select_policy ON public.clinical_condition FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_condition clinical_condition_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_condition_update_policy ON public.clinical_condition FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_observation; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.clinical_observation ENABLE ROW LEVEL SECURITY;

--
-- Name: clinical_observation clinical_observation_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_observation_insert_policy ON public.clinical_observation FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_observation clinical_observation_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_observation_select_policy ON public.clinical_observation FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_observation clinical_observation_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_observation_update_policy ON public.clinical_observation FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_procedure; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.clinical_procedure ENABLE ROW LEVEL SECURITY;

--
-- Name: clinical_procedure clinical_procedure_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_procedure_insert_policy ON public.clinical_procedure FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_procedure clinical_procedure_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_procedure_select_policy ON public.clinical_procedure FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: clinical_procedure clinical_procedure_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY clinical_procedure_update_policy ON public.clinical_procedure FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: communication; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.communication ENABLE ROW LEVEL SECURITY;

--
-- Name: communication communication_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY communication_insert_policy ON public.communication FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((created_by IS NULL) OR (created_by = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)) AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: communication communication_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY communication_select_policy ON public.communication FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND ((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) OR (((visibility)::text = 'SHARED'::text) AND (dispute_id IS NOT NULL) AND public.app_current_user_is_active_dispute_party(dispute_id)))));


--
-- Name: communication communication_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY communication_update_policy ON public.communication FOR UPDATE TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership())) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: contact; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.contact ENABLE ROW LEVEL SECURITY;

--
-- Name: contact contact_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY contact_insert_policy ON public.contact FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: contact contact_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY contact_select_policy ON public.contact FOR SELECT TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: contact contact_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY contact_update_policy ON public.contact FOR UPDATE TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership())) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: dispute_case; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_case ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_case dispute_case_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_case_insert_policy ON public.dispute_case FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: dispute_case dispute_case_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_case_select_policy ON public.dispute_case FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: dispute_case dispute_case_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_case_update_policy ON public.dispute_case FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_claim; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_claim ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_claim dispute_claim_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_claim_insert_policy ON public.dispute_claim FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_claim dispute_claim_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_claim_select_policy ON public.dispute_claim FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: dispute_claim dispute_claim_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_claim_update_policy ON public.dispute_claim FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_eligibility; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_eligibility ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_eligibility dispute_eligibility_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_eligibility_insert_policy ON public.dispute_eligibility FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_eligibility dispute_eligibility_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_eligibility_select_policy ON public.dispute_eligibility FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: dispute_eligibility dispute_eligibility_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_eligibility_update_policy ON public.dispute_eligibility FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_line_item; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_line_item ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_line_item dispute_line_item_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_line_item_insert_policy ON public.dispute_line_item FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_line_item dispute_line_item_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_line_item_select_policy ON public.dispute_line_item FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: dispute_line_item dispute_line_item_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_line_item_update_policy ON public.dispute_line_item FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: dispute_party; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_party ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_party dispute_party_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_party_insert_policy ON public.dispute_party FOR INSERT TO healthcare_app WITH CHECK ((public.app_current_user_can_manage_dispute_party(dispute_id, organization_id, (party_role)::text) AND (is_active = true)));


--
-- Name: dispute_party dispute_party_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_party_select_policy ON public.dispute_party FOR SELECT TO healthcare_app USING (((is_active = true) AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: dispute_party dispute_party_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_party_update_policy ON public.dispute_party FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_can_manage_dispute_party(dispute_id, organization_id, (party_role)::text));


--
-- Name: dispute_status_history; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.dispute_status_history ENABLE ROW LEVEL SECURITY;

--
-- Name: dispute_status_history dispute_status_history_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_status_history_insert_policy ON public.dispute_status_history FOR INSERT TO healthcare_app WITH CHECK ((public.app_current_user_owns_dispute(dispute_id) AND ((changed_by IS NULL) OR (changed_by = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid))));


--
-- Name: dispute_status_history dispute_status_history_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY dispute_status_history_select_policy ON public.dispute_status_history FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: document; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.document ENABLE ROW LEVEL SECURITY;

--
-- Name: document document_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY document_insert_policy ON public.document FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: document document_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY document_select_policy ON public.document FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND ((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) OR (((visibility)::text = 'SHARED'::text) AND public.app_current_user_is_active_dispute_party(dispute_id)))));


--
-- Name: document document_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY document_update_policy ON public.document FOR UPDATE TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership())) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: document_version; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.document_version ENABLE ROW LEVEL SECURITY;

--
-- Name: document_version document_version_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY document_version_insert_policy ON public.document_version FOR INSERT TO healthcare_app WITH CHECK ((public.app_current_user_owns_document(document_id) AND ((uploaded_by_user_id IS NULL) OR (uploaded_by_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid))));


--
-- Name: document_version document_version_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY document_version_select_policy ON public.document_version FOR SELECT TO healthcare_app USING (public.app_can_view_document(document_id));


--
-- Name: encounter; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.encounter ENABLE ROW LEVEL SECURITY;

--
-- Name: encounter encounter_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY encounter_insert_policy ON public.encounter FOR INSERT TO healthcare_app WITH CHECK ((public.app_current_user_owns_patient(patient_id) AND ((organization_id IS NULL) OR (organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: encounter encounter_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY encounter_select_policy ON public.encounter FOR SELECT TO healthcare_app USING ((public.app_current_user_owns_patient(patient_id) AND ((organization_id IS NULL) OR (organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: encounter encounter_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY encounter_update_policy ON public.encounter FOR UPDATE TO healthcare_app USING ((public.app_current_user_owns_patient(patient_id) AND ((organization_id IS NULL) OR (organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid)))) WITH CHECK ((public.app_current_user_owns_patient(patient_id) AND ((organization_id IS NULL) OR (organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: fhir_resource; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.fhir_resource ENABLE ROW LEVEL SECURITY;

--
-- Name: fhir_resource fhir_resource_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_insert_policy ON public.fhir_resource FOR INSERT TO healthcare_app WITH CHECK (((patient_id IS NOT NULL) AND public.app_current_user_owns_patient(patient_id)));


--
-- Name: fhir_resource_link; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.fhir_resource_link ENABLE ROW LEVEL SECURITY;

--
-- Name: fhir_resource_link fhir_resource_link_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_link_insert_policy ON public.fhir_resource_link FOR INSERT TO healthcare_app WITH CHECK ((EXISTS ( SELECT 1
   FROM public.fhir_resource fr
  WHERE (fr.fhir_resource_id = fhir_resource_link.fhir_resource_id))));


--
-- Name: fhir_resource_link fhir_resource_link_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_link_select_policy ON public.fhir_resource_link FOR SELECT TO healthcare_app USING ((EXISTS ( SELECT 1
   FROM public.fhir_resource fr
  WHERE (fr.fhir_resource_id = fhir_resource_link.fhir_resource_id))));


--
-- Name: fhir_resource_link fhir_resource_link_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_link_update_policy ON public.fhir_resource_link FOR UPDATE TO healthcare_app USING ((EXISTS ( SELECT 1
   FROM public.fhir_resource fr
  WHERE (fr.fhir_resource_id = fhir_resource_link.fhir_resource_id)))) WITH CHECK ((EXISTS ( SELECT 1
   FROM public.fhir_resource fr
  WHERE (fr.fhir_resource_id = fhir_resource_link.fhir_resource_id))));


--
-- Name: fhir_resource fhir_resource_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_select_policy ON public.fhir_resource FOR SELECT TO healthcare_app USING (((patient_id IS NOT NULL) AND public.app_current_user_owns_patient(patient_id)));


--
-- Name: fhir_resource fhir_resource_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY fhir_resource_update_policy ON public.fhir_resource FOR UPDATE TO healthcare_app USING (((patient_id IS NOT NULL) AND public.app_current_user_owns_patient(patient_id))) WITH CHECK (((patient_id IS NOT NULL) AND public.app_current_user_owns_patient(patient_id)));


--
-- Name: financial_component; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.financial_component ENABLE ROW LEVEL SECURITY;

--
-- Name: financial_component financial_component_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY financial_component_insert_policy ON public.financial_component FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: financial_component financial_component_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY financial_component_select_policy ON public.financial_component FOR SELECT TO healthcare_app USING (public.app_current_user_is_active_dispute_party(dispute_id));


--
-- Name: financial_component financial_component_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY financial_component_update_policy ON public.financial_component FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_dispute(dispute_id)) WITH CHECK (public.app_current_user_owns_dispute(dispute_id));


--
-- Name: idr_outcome; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.idr_outcome ENABLE ROW LEVEL SECURITY;

--
-- Name: idr_outcome idr_outcome_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY idr_outcome_select_policy ON public.idr_outcome FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND (EXISTS ( SELECT 1
   FROM public.idr_submission s
  WHERE ((s.idr_submission_id = idr_outcome.idr_submission_id) AND public.app_current_user_is_active_dispute_party(s.dispute_id))))));


--
-- Name: idr_submission; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.idr_submission ENABLE ROW LEVEL SECURITY;

--
-- Name: idr_submission idr_submission_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY idr_submission_insert_policy ON public.idr_submission FOR INSERT TO healthcare_app WITH CHECK (((submitting_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: idr_submission idr_submission_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY idr_submission_select_policy ON public.idr_submission FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: idr_submission idr_submission_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY idr_submission_update_policy ON public.idr_submission FOR UPDATE TO healthcare_app USING (((submitting_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id))) WITH CHECK (((submitting_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: negotiation_event; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.negotiation_event ENABLE ROW LEVEL SECURITY;

--
-- Name: negotiation_event negotiation_event_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY negotiation_event_insert_policy ON public.negotiation_event FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id) AND ((performed_by_user_id IS NULL) OR (performed_by_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid))));


--
-- Name: negotiation_event negotiation_event_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY negotiation_event_select_policy ON public.negotiation_event FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id) AND (((visibility)::text = 'SHARED'::text) OR (organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: negotiation_event negotiation_event_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY negotiation_event_update_policy ON public.negotiation_event FOR UPDATE TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id))) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: notification; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.notification ENABLE ROW LEVEL SECURITY;

--
-- Name: notification notification_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY notification_select_policy ON public.notification FOR SELECT TO healthcare_app USING (((recipient_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: notification notification_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY notification_update_policy ON public.notification FOR UPDATE TO healthcare_app USING (((recipient_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership())) WITH CHECK (((recipient_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: offer; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.offer ENABLE ROW LEVEL SECURITY;

--
-- Name: offer offer_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY offer_insert_policy ON public.offer FOR INSERT TO healthcare_app WITH CHECK (((offered_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: offer offer_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY offer_select_policy ON public.offer FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id) AND (((visibility)::text = 'SHARED'::text) OR (offered_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: offer offer_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY offer_update_policy ON public.offer FOR UPDATE TO healthcare_app USING (((offered_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id))) WITH CHECK (((offered_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id)));


--
-- Name: open_negotiation; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.open_negotiation ENABLE ROW LEVEL SECURITY;

--
-- Name: open_negotiation open_negotiation_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY open_negotiation_insert_policy ON public.open_negotiation FOR INSERT TO healthcare_app WITH CHECK (((initiated_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_owns_dispute(dispute_id)));


--
-- Name: open_negotiation open_negotiation_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY open_negotiation_select_policy ON public.open_negotiation FOR SELECT TO healthcare_app USING ((public.app_current_user_has_active_membership() AND public.app_current_user_is_active_dispute_party(dispute_id) AND (((visibility)::text = 'SHARED'::text) OR (initiated_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid))));


--
-- Name: open_negotiation open_negotiation_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY open_negotiation_update_policy ON public.open_negotiation FOR UPDATE TO healthcare_app USING (((initiated_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_owns_dispute(dispute_id))) WITH CHECK (((initiated_by_org_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND public.app_current_user_owns_dispute(dispute_id)));


--
-- Name: organization; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.organization ENABLE ROW LEVEL SECURITY;

--
-- Name: organization organization_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY organization_select_policy ON public.organization FOR SELECT TO healthcare_app USING (public.app_current_user_can_view_organization(organization_id));


--
-- Name: patient; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.patient ENABLE ROW LEVEL SECURITY;

--
-- Name: patient_contact; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.patient_contact ENABLE ROW LEVEL SECURITY;

--
-- Name: patient_contact patient_contact_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_contact_insert_policy ON public.patient_contact FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_contact patient_contact_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_contact_select_policy ON public.patient_contact FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_contact patient_contact_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_contact_update_policy ON public.patient_contact FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_coverage; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.patient_coverage ENABLE ROW LEVEL SECURITY;

--
-- Name: patient_coverage patient_coverage_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_coverage_insert_policy ON public.patient_coverage FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_coverage patient_coverage_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_coverage_select_policy ON public.patient_coverage FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_coverage patient_coverage_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_coverage_update_policy ON public.patient_coverage FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_identifier; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.patient_identifier ENABLE ROW LEVEL SECURITY;

--
-- Name: patient_identifier patient_identifier_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_identifier_insert_policy ON public.patient_identifier FOR INSERT TO healthcare_app WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_identifier patient_identifier_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_identifier_select_policy ON public.patient_identifier FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient_identifier patient_identifier_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_identifier_update_policy ON public.patient_identifier FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient patient_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_insert_policy ON public.patient FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: patient patient_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_select_policy ON public.patient FOR SELECT TO healthcare_app USING (public.app_current_user_owns_patient(patient_id));


--
-- Name: patient patient_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY patient_update_policy ON public.patient FOR UPDATE TO healthcare_app USING (public.app_current_user_owns_patient(patient_id)) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: puf_raw_record; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.puf_raw_record ENABLE ROW LEVEL SECURITY;

--
-- Name: puf_source_file; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.puf_source_file ENABLE ROW LEVEL SECURITY;

--
-- Name: qpa_calculation; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.qpa_calculation ENABLE ROW LEVEL SECURITY;

--
-- Name: qpa_calculation qpa_calculation_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY qpa_calculation_select_policy ON public.qpa_calculation FOR SELECT TO healthcare_app USING ((EXISTS ( SELECT 1
   FROM public.dispute_line_item li
  WHERE ((li.line_item_id = qpa_calculation.line_item_id) AND public.app_current_user_is_active_dispute_party(li.dispute_id)))));


--
-- Name: role; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.role ENABLE ROW LEVEL SECURITY;

--
-- Name: role role_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY role_select_policy ON public.role FOR SELECT TO healthcare_app USING (public.app_current_user_has_active_membership());


--
-- Name: task; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.task ENABLE ROW LEVEL SECURITY;

--
-- Name: task task_insert_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY task_insert_policy ON public.task FOR INSERT TO healthcare_app WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id)) AND ((created_by_user_id IS NULL) OR (created_by_user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid))));


--
-- Name: task task_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY task_select_policy ON public.task FOR SELECT TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: task task_update_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY task_update_policy ON public.task FOR UPDATE TO healthcare_app USING (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership())) WITH CHECK (((organization_id = (NULLIF(current_setting('app.organization_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership() AND ((dispute_id IS NULL) OR public.app_current_user_is_active_dispute_party(dispute_id))));


--
-- Name: user_organization; Type: ROW SECURITY; Schema: public; Owner: postgres
--

ALTER TABLE public.user_organization ENABLE ROW LEVEL SECURITY;

--
-- Name: user_organization user_organization_select_policy; Type: POLICY; Schema: public; Owner: postgres
--

CREATE POLICY user_organization_select_policy ON public.user_organization FOR SELECT TO healthcare_app USING (((user_id = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid) AND public.app_current_user_has_active_membership()));


--
-- Name: SCHEMA public; Type: ACL; Schema: -; Owner: pg_database_owner
--

GRANT USAGE ON SCHEMA public TO healthcare_app;
GRANT ALL ON SCHEMA public TO preidr_admin;


--
-- Name: FUNCTION app_authenticate_user_lookup(p_email text); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_authenticate_user_lookup(p_email text) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_authenticate_user_lookup(p_email text) TO healthcare_app;


--
-- Name: FUNCTION app_authenticate_user_memberships(p_user_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_authenticate_user_memberships(p_user_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_authenticate_user_memberships(p_user_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_can_view_document(p_document_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_can_view_document(p_document_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_can_view_document(p_document_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_can_manage_dispute_party(p_dispute_id uuid, p_party_organization_id uuid, p_party_role text); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_can_manage_dispute_party(p_dispute_id uuid, p_party_organization_id uuid, p_party_role text) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_can_manage_dispute_party(p_dispute_id uuid, p_party_organization_id uuid, p_party_role text) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_can_view_organization(p_target_organization_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_can_view_organization(p_target_organization_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_can_view_organization(p_target_organization_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_has_active_membership(); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_has_active_membership() FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_has_active_membership() TO healthcare_app;


--
-- Name: FUNCTION app_current_user_is_active_dispute_party(p_dispute_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_is_active_dispute_party(p_dispute_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_is_active_dispute_party(p_dispute_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_owns_dispute(p_dispute_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_owns_dispute(p_dispute_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_owns_dispute(p_dispute_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_owns_document(p_document_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_owns_document(p_document_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_owns_document(p_document_id uuid) TO healthcare_app;


--
-- Name: FUNCTION app_current_user_owns_patient(p_patient_id uuid); Type: ACL; Schema: public; Owner: postgres
--

REVOKE ALL ON FUNCTION public.app_current_user_owns_patient(p_patient_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_current_user_owns_patient(p_patient_id uuid) TO healthcare_app;


--
-- Name: FUNCTION fn_derive_claim_lock_key(p_namespace integer, p_claim_id uuid); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_derive_claim_lock_key(p_namespace integer, p_claim_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.fn_derive_claim_lock_key(p_namespace integer, p_claim_id uuid) TO role_preidr_engine;


--
-- Name: FUNCTION fn_enforce_completed_analysis_line_count(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_enforce_completed_analysis_line_count() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_claim_analysis_deletion(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_deletion() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_claim_analysis_mutation(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_mutation() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_claim_analysis_truncate(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_claim_analysis_truncate() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_claim_line_mutation(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_claim_line_mutation() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_referenced_source_line_reassignment(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_referenced_source_line_reassignment() FROM PUBLIC;


--
-- Name: FUNCTION fn_prevent_remittance_evidence_mutation(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_prevent_remittance_evidence_mutation() FROM PUBLIC;


--
-- Name: FUNCTION fn_validate_claim_analysis_snapshot(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_validate_claim_analysis_snapshot() FROM PUBLIC;


--
-- Name: FUNCTION fn_validate_claim_line_analysis_parent(); Type: ACL; Schema: public; Owner: preidr_admin
--

REVOKE ALL ON FUNCTION public.fn_validate_claim_line_analysis_parent() FROM PUBLIC;


--
-- Name: TABLE a02_script00_state_ledger; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.a02_script00_state_ledger TO healthcare_app;


--
-- Name: TABLE alembic_version; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.alembic_version TO healthcare_app;


--
-- Name: TABLE app_auth_audit_event; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_auth_audit_event TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.app_auth_audit_event TO role_preidr_engine;


--
-- Name: TABLE app_permission; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_permission TO healthcare_app;
GRANT SELECT ON TABLE public.app_permission TO role_preidr_engine;


--
-- Name: TABLE app_role; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_role TO healthcare_app;
GRANT SELECT ON TABLE public.app_role TO role_preidr_engine;


--
-- Name: TABLE app_role_permission; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_role_permission TO healthcare_app;
GRANT SELECT ON TABLE public.app_role_permission TO role_preidr_engine;


--
-- Name: TABLE app_user; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.app_user TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.app_user TO role_preidr_engine;


--
-- Name: COLUMN app_user.last_login_at; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(last_login_at) ON TABLE public.app_user TO role_preidr_engine;


--
-- Name: TABLE app_user_role; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_user_role TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.app_user_role TO role_preidr_engine;


--
-- Name: COLUMN app_user_role.revoked_by_user_id; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(revoked_by_user_id) ON TABLE public.app_user_role TO role_preidr_engine;


--
-- Name: COLUMN app_user_role.revoked_at; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(revoked_at) ON TABLE public.app_user_role TO role_preidr_engine;


--
-- Name: TABLE app_user_session; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.app_user_session TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.app_user_session TO role_preidr_engine;


--
-- Name: COLUMN app_user_session.revoked_at; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(revoked_at) ON TABLE public.app_user_session TO role_preidr_engine;


--
-- Name: COLUMN app_user_session.replaced_by_session_id; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(replaced_by_session_id) ON TABLE public.app_user_session TO role_preidr_engine;


--
-- Name: TABLE audit_log; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT ON TABLE public.audit_log TO healthcare_app;


--
-- Name: TABLE canonical_claim; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.canonical_claim TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.canonical_claim TO role_preidr_engine;


--
-- Name: TABLE canonical_claim_analysis; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.canonical_claim_analysis TO healthcare_app;
GRANT SELECT,INSERT ON TABLE public.canonical_claim_analysis TO role_preidr_engine;


--
-- Name: TABLE claim_adjustment; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.claim_adjustment TO healthcare_app;


--
-- Name: TABLE claim_analysis; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.claim_analysis TO role_preidr_engine;
GRANT SELECT ON TABLE public.claim_analysis TO role_analyst;
GRANT SELECT ON TABLE public.claim_analysis TO role_app_readonly;


--
-- Name: COLUMN claim_analysis.is_latest; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT UPDATE(is_latest) ON TABLE public.claim_analysis TO role_preidr_engine;


--
-- Name: TABLE claim_intake; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.claim_intake TO healthcare_app;
GRANT REFERENCES ON TABLE public.claim_intake TO preidr_admin;


--
-- Name: TABLE claim_intake_line; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.claim_intake_line TO healthcare_app;
GRANT REFERENCES ON TABLE public.claim_intake_line TO preidr_admin;


--
-- Name: TABLE claim_line_analysis; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.claim_line_analysis TO role_preidr_engine;
GRANT SELECT ON TABLE public.claim_line_analysis TO role_analyst;
GRANT SELECT ON TABLE public.claim_line_analysis TO role_app_readonly;


--
-- Name: TABLE clinical_condition; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.clinical_condition TO healthcare_app;


--
-- Name: TABLE clinical_observation; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.clinical_observation TO healthcare_app;


--
-- Name: TABLE clinical_procedure; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.clinical_procedure TO healthcare_app;


--
-- Name: TABLE communication; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.communication TO healthcare_app;


--
-- Name: TABLE contact; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.contact TO healthcare_app;


--
-- Name: TABLE contractual_benchmark; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.contractual_benchmark TO healthcare_app;


--
-- Name: TABLE dispute_case; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.title; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(title) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.description; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(description) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.status; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(status) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.priority; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(priority) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.assigned_user_id; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(assigned_user_id) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.date_of_service_start; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(date_of_service_start) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.date_of_service_end; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(date_of_service_end) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.date_of_initiation; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(date_of_initiation) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.currency; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(currency) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.external_reference; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(external_reference) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: COLUMN dispute_case.updated_at; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(updated_at) ON TABLE public.dispute_case TO healthcare_app;


--
-- Name: TABLE dispute_claim; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.dispute_claim TO healthcare_app;
GRANT REFERENCES ON TABLE public.dispute_claim TO preidr_admin;


--
-- Name: TABLE dispute_eligibility; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.dispute_eligibility TO healthcare_app;


--
-- Name: TABLE dispute_line_item; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.dispute_line_item TO healthcare_app;
GRANT REFERENCES ON TABLE public.dispute_line_item TO preidr_admin;


--
-- Name: TABLE dispute_party; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.dispute_party TO healthcare_app;


--
-- Name: TABLE dispute_status_history; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT ON TABLE public.dispute_status_history TO healthcare_app;


--
-- Name: TABLE document; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.document TO healthcare_app;


--
-- Name: TABLE document_version; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT ON TABLE public.document_version TO healthcare_app;


--
-- Name: TABLE encounter; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.encounter TO healthcare_app;


--
-- Name: TABLE evidence_readiness_review; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.evidence_readiness_review TO healthcare_app;


--
-- Name: TABLE fhir_resource; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.fhir_resource TO healthcare_app;


--
-- Name: TABLE fhir_resource_link; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.fhir_resource_link TO healthcare_app;


--
-- Name: TABLE financial_component; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.financial_component TO healthcare_app;


--
-- Name: TABLE idr_outcome; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.idr_outcome TO healthcare_app;


--
-- Name: TABLE idr_submission; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.idr_submission TO healthcare_app;


--
-- Name: TABLE negotiation_event; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.negotiation_event TO healthcare_app;


--
-- Name: TABLE notification; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.notification TO healthcare_app;


--
-- Name: COLUMN notification.notification_status; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(notification_status) ON TABLE public.notification TO healthcare_app;


--
-- Name: COLUMN notification.read_at; Type: ACL; Schema: public; Owner: postgres
--

GRANT UPDATE(read_at) ON TABLE public.notification TO healthcare_app;


--
-- Name: TABLE offer; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.offer TO healthcare_app;


--
-- Name: TABLE open_negotiation; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.open_negotiation TO healthcare_app;


--
-- Name: TABLE organization; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.organization TO healthcare_app;


--
-- Name: TABLE patient; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.patient TO healthcare_app;


--
-- Name: TABLE patient_contact; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.patient_contact TO healthcare_app;


--
-- Name: TABLE patient_coverage; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.patient_coverage TO healthcare_app;


--
-- Name: TABLE patient_identifier; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.patient_identifier TO healthcare_app;


--
-- Name: TABLE provider_preidr_remittance_adjudication; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_adjudication TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_artifact; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_artifact TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_batch; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_batch TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_batch_review; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_batch_review TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_match_decision; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_match_decision TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_reconciliation; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_reconciliation TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_resolution; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_resolution TO role_preidr_engine;


--
-- Name: TABLE provider_preidr_remittance_transaction; Type: ACL; Schema: public; Owner: preidr_admin
--

GRANT SELECT,INSERT ON TABLE public.provider_preidr_remittance_transaction TO role_preidr_engine;


--
-- Name: TABLE puf_benchmark_record; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.puf_benchmark_record TO healthcare_app;


--
-- Name: SEQUENCE puf_benchmark_record_benchmark_record_id_seq; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,USAGE ON SEQUENCE public.puf_benchmark_record_benchmark_record_id_seq TO healthcare_app;


--
-- Name: TABLE puf_import_error; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.puf_import_error TO healthcare_app;


--
-- Name: SEQUENCE puf_import_error_puf_import_error_id_seq; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,USAGE ON SEQUENCE public.puf_import_error_puf_import_error_id_seq TO healthcare_app;


--
-- Name: SEQUENCE puf_raw_record_puf_raw_record_id_seq; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,USAGE ON SEQUENCE public.puf_raw_record_puf_raw_record_id_seq TO healthcare_app;


--
-- Name: TABLE qpa_benchmark_match; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.qpa_benchmark_match TO healthcare_app;


--
-- Name: TABLE service_code_normalization; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.service_code_normalization TO healthcare_app;


--
-- Name: TABLE qpa_benchmark_review; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.qpa_benchmark_review TO healthcare_app;


--
-- Name: TABLE qpa_calculation; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.qpa_calculation TO healthcare_app;


--
-- Name: TABLE role; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.role TO healthcare_app;


--
-- Name: TABLE task; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.task TO healthcare_app;


--
-- Name: TABLE underpayment_assessment; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.underpayment_assessment TO healthcare_app;


--
-- Name: TABLE underpayment_finding; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.underpayment_finding TO healthcare_app;


--
-- Name: TABLE user_organization; Type: ACL; Schema: public; Owner: postgres
--

GRANT SELECT ON TABLE public.user_organization TO healthcare_app;


--
-- Name: DEFAULT PRIVILEGES FOR SEQUENCES; Type: DEFAULT ACL; Schema: public; Owner: postgres
--

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT,USAGE ON SEQUENCES TO healthcare_app;


--
-- Name: DEFAULT PRIVILEGES FOR TABLES; Type: DEFAULT ACL; Schema: public; Owner: postgres
--

ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT,INSERT,DELETE,UPDATE ON TABLES TO healthcare_app;


--
-- PostgreSQL database dump complete
--

\unrestrict 1iAL5epZRZFY9CihacB6CH96VihZUcptNwT9M2Ml2B5Be8ao9UqbW6yyNjxHAzw

