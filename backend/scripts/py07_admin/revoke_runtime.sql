-- Owner-approved emergency capability revocation; no records or roles deleted.
-- psql -X -v ON_ERROR_STOP=1 -v target_db=<approved database> -f revoke_runtime.sql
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
DO $$
DECLARE item record;
BEGIN
  FOR item IN SELECT c.relname,a.attname FROM pg_class c
    JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
    WHERE n.nspname='pre_idr_payer' AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped
      AND c.relname IN ('py07_access_grants','py07_assessments','py07_candidate_results',
        'py07_assessment_heads','py07_reviews','py07_review_revisions','py07_audit_events','py07_idempotency','py07_grant_audit_events') LOOP
    EXECUTE format('REVOKE ALL (%I) ON pre_idr_payer.%I FROM py07_runtime',item.attname,item.relname);
    EXECUTE format('REVOKE ALL ON pre_idr_payer.%I FROM py07_runtime',item.relname);
  END LOOP;
END $$;
DO $$
DECLARE item record;
BEGIN
  FOR item IN SELECT c.relname,a.attname FROM pg_class c
    JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
    WHERE n.nspname='public' AND c.relname IN ('dispute_case','dispute_claim','dispute_line_item','organization','document')
      AND a.attnum>0 AND NOT a.attisdropped LOOP
    EXECUTE format('REVOKE ALL (%I) ON public.%I FROM py07_runtime',item.attname,item.relname);
    EXECUTE format('REVOKE ALL ON public.%I FROM py07_runtime',item.relname);
  END LOOP;
END $$;
REVOKE py07_owner FROM py07_migrator;
COMMIT;
-- The owner must separately revoke approved login memberships and rotate/revoke
-- credentials through the existing trusted process. Do not stop team services.
