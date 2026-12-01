-- Apply AFTER the canonical migration, as approved object/database owner.
-- psql -X -v ON_ERROR_STOP=1 -v target_db=<approved database> -f runtime_access.sql
\if :{?target_db}
\else
  \quit 3
\endif
SELECT current_database() = :'target_db' AS correct_target \gset
\if :correct_target
\else
  \quit 3
\endif
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='pre_idr_payer' AND c.relkind IN ('r','p','v','m','S','f')
      AND c.relname NOT IN ('py07_access_grants','py07_assessments','py07_candidate_results',
        'py07_assessment_heads','py07_reviews','py07_review_revisions','py07_audit_events','py07_idempotency','py07_grant_audit_events'))
    OR EXISTS (SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname='pre_idr_payer' AND p.proname NOT IN ('py07_immutable_row','py07_lock_grant_change')) THEN
    RAISE EXCEPTION 'Shared schema contains unrelated objects; ownership transfer requires review';
  END IF;
END $$;
SELECT set_config('py07_admin.target_database', :'target_db', true);
\ir grant_lock.sql
DO $$
DECLARE item text;
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname IN ('py07_owner','py07_runtime','py07_grant_admin')
      AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
     OR EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member
                WHERE r.rolname IN ('py07_owner','py07_runtime','py07_grant_admin')) THEN
    RAISE EXCEPTION 'Unsafe role attributes or memberships; owner review required';
  END IF;
  FOREACH item IN ARRAY ARRAY['py07_access_grants','py07_assessments','py07_candidate_results',
    'py07_assessment_heads','py07_reviews','py07_review_revisions','py07_audit_events','py07_idempotency','py07_grant_audit_events'] LOOP
    EXECUTE format('ALTER TABLE pre_idr_payer.%I OWNER TO py07_owner', item);
  END LOOP;
  FOREACH item IN ARRAY ARRAY['pre_idr_payer.py07_assessments','pre_idr_payer.py07_candidate_results',
                              'pre_idr_payer.py07_review_revisions','pre_idr_payer.py07_audit_events'] LOOP
    IF has_table_privilege('py07_runtime',item,'UPDATE,DELETE,TRUNCATE,TRIGGER')
       OR has_any_column_privilege('py07_runtime',item,'UPDATE') THEN
      RAISE EXCEPTION 'Unexpected immutable-record modification privileges: %',item;
    END IF;
  END LOOP;
END $$;
ALTER FUNCTION pre_idr_payer.py07_immutable_row() OWNER TO py07_owner;
ALTER FUNCTION pre_idr_payer.py07_lock_grant_change() OWNER TO py07_owner;
ALTER TABLE public.py07_canonical_alembic_version OWNER TO py07_owner;
ALTER SCHEMA pre_idr_payer OWNER TO py07_owner;

GRANT USAGE ON SCHEMA public, pre_idr_payer TO py07_runtime, py07_grant_admin;
GRANT SELECT (dispute_id, organization_id, opposing_organization_id, organization_type,
              opposing_organization_type, workflow_side, source_system)
  ON public.dispute_case TO py07_runtime;
GRANT SELECT (dispute_claim_id, dispute_id, claim_number, source_system)
  ON public.dispute_claim TO py07_runtime;
GRANT SELECT (line_item_id, dispute_claim_id, dispute_id, line_number, service_date,
              service_code, service_code_system, place_of_service, paid_amount, currency, source_system)
  ON public.dispute_line_item TO py07_runtime;
GRANT SELECT (organization_id, organization_name, organization_type, is_active)
  ON public.organization TO py07_runtime;
GRANT SELECT (document_id, dispute_id, organization_id, visibility)
  ON public.document TO py07_runtime;

REVOKE ALL ON pre_idr_payer.py07_access_grants, pre_idr_payer.py07_assessments,
  pre_idr_payer.py07_candidate_results, pre_idr_payer.py07_assessment_heads,
  pre_idr_payer.py07_reviews, pre_idr_payer.py07_review_revisions,
  pre_idr_payer.py07_audit_events, pre_idr_payer.py07_idempotency, pre_idr_payer.py07_grant_audit_events
  FROM py07_runtime, py07_grant_admin;
-- Clear earlier column-level grants as well as table-level privileges.
DO $$
DECLARE item record;
BEGIN
  FOR item IN SELECT c.relname,a.attname FROM pg_class c
    JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
    WHERE n.nspname='pre_idr_payer' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
      AND c.relname IN ('py07_access_grants','py07_assessments','py07_candidate_results',
        'py07_assessment_heads','py07_reviews','py07_review_revisions','py07_audit_events','py07_idempotency','py07_grant_audit_events') LOOP
    EXECUTE format('REVOKE ALL (%I) ON pre_idr_payer.%I FROM py07_runtime,py07_grant_admin', item.attname,item.relname);
  END LOOP;
END $$;
GRANT SELECT ON pre_idr_payer.py07_access_grants TO py07_runtime;
GRANT SELECT, INSERT ON pre_idr_payer.py07_assessments, pre_idr_payer.py07_candidate_results,
  pre_idr_payer.py07_review_revisions, pre_idr_payer.py07_audit_events,
  pre_idr_payer.py07_assessment_heads, pre_idr_payer.py07_reviews,
  pre_idr_payer.py07_idempotency TO py07_runtime;
GRANT UPDATE (assessment_id, assessment_digest) ON pre_idr_payer.py07_assessment_heads TO py07_runtime;
GRANT UPDATE (revision, package_digest, state) ON pre_idr_payer.py07_reviews TO py07_runtime;
GRANT UPDATE (response_snapshot) ON pre_idr_payer.py07_idempotency TO py07_runtime;
GRANT SELECT, INSERT ON pre_idr_payer.py07_access_grants TO py07_grant_admin;
GRANT SELECT (dispute_id) ON public.dispute_case TO py07_grant_admin;
GRANT SELECT, INSERT ON pre_idr_payer.py07_grant_audit_events TO py07_grant_admin;
GRANT UPDATE (role, policy_reference, valid_until, active)
  ON pre_idr_payer.py07_access_grants TO py07_grant_admin;

-- Reject dangerous effective privileges, including those inherited from PUBLIC.
DO $$
DECLARE item text;
BEGIN
  IF has_database_privilege('py07_runtime',current_database(),'CREATE')
     OR has_schema_privilege('py07_runtime','public','CREATE')
     OR has_schema_privilege('py07_runtime','pre_idr_payer','CREATE') THEN
    RAISE EXCEPTION 'Unexpected runtime DDL privileges; owner review required';
  END IF;
  IF has_table_privilege('py07_grant_admin','pre_idr_payer.py07_grant_audit_events','UPDATE,DELETE,TRUNCATE,TRIGGER')
     OR has_any_column_privilege('py07_grant_admin','pre_idr_payer.py07_grant_audit_events','UPDATE') THEN
    RAISE EXCEPTION 'Grant audit mutation privileges are forbidden';
  END IF;
  FOREACH item IN ARRAY ARRAY['public.dispute_case','public.dispute_claim','public.dispute_line_item',
                              'public.organization','public.document','pre_idr_payer.py07_access_grants'] LOOP
    IF has_table_privilege('py07_runtime',item,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
       OR has_any_column_privilege('py07_runtime',item,'UPDATE') THEN
      RAISE EXCEPTION 'Unexpected runtime source/grant write privileges: %',item;
    END IF;
  END LOOP;
  IF EXISTS (
    SELECT FROM (VALUES
      ('dispute_case',ARRAY['dispute_id','organization_id','opposing_organization_id','organization_type','opposing_organization_type','workflow_side','source_system']),
      ('dispute_claim',ARRAY['dispute_claim_id','dispute_id','claim_number','source_system']),
      ('dispute_line_item',ARRAY['line_item_id','dispute_claim_id','dispute_id','line_number','service_date','service_code','service_code_system','place_of_service','paid_amount','currency','source_system']),
      ('organization',ARRAY['organization_id','organization_name','organization_type','is_active']),
      ('document',ARRAY['document_id','dispute_id','organization_id','visibility'])
    ) AS allowed(table_name,columns)
    JOIN pg_class c ON c.relname=allowed.table_name JOIN pg_namespace n ON n.oid=c.relnamespace
    JOIN pg_attribute a ON a.attrelid=c.oid
    WHERE n.nspname='public' AND a.attnum>0 AND NOT a.attisdropped
      AND NOT a.attname=ANY(allowed.columns)
      AND has_column_privilege('py07_runtime',c.oid,a.attname,'SELECT')
  ) THEN
    RAISE EXCEPTION 'Unexpected runtime source-column reads; owner review required';
  END IF;
END $$;
REVOKE CREATE ON DATABASE :"target_db" FROM py07_owner;
REVOKE CREATE ON SCHEMA public FROM py07_owner;
REVOKE py07_owner FROM py07_migrator;
COMMIT;
