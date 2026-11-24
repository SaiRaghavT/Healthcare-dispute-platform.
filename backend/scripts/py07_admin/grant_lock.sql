-- Run only by the approved PY-07 object owner, in an explicit transaction.
-- Set LOCAL py07_admin.target_database to the independently verified target.
DO $$
BEGIN
  IF current_setting('py07_admin.target_database', true) IS DISTINCT FROM current_database() THEN
    RAISE EXCEPTION 'Explicit PY07 target database verification required';
  END IF;
  IF to_regclass('pre_idr_payer.py07_access_grants') IS NULL THEN
    RAISE EXCEPTION 'Canonical PY07 migration must be installed first';
  END IF;
END $$;

CREATE OR REPLACE FUNCTION pre_idr_payer.py07_lock_grant_change()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
DECLARE target uuid;
BEGIN
  IF TG_OP='UPDATE' AND (NEW.dispute_id IS DISTINCT FROM OLD.dispute_id
      OR NEW.subject_reference IS DISTINCT FROM OLD.subject_reference
      OR NEW.permission IS DISTINCT FROM OLD.permission) THEN
    RAISE EXCEPTION 'Grant identity is immutable; revoke and insert explicitly';
  END IF;
  IF TG_OP='DELETE' THEN target := OLD.dispute_id; ELSE target := NEW.dispute_id; END IF;
  PERFORM pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('py07/dispute/' || target::text, 0));
  IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$;
REVOKE ALL ON FUNCTION pre_idr_payer.py07_lock_grant_change() FROM PUBLIC;
DROP TRIGGER IF EXISTS py07_access_grants_lock ON pre_idr_payer.py07_access_grants;
CREATE TRIGGER py07_access_grants_lock BEFORE INSERT OR UPDATE OR DELETE
ON pre_idr_payer.py07_access_grants FOR EACH ROW
EXECUTE FUNCTION pre_idr_payer.py07_lock_grant_change();
