-- SCRIPT ONLY: roles are cluster-wide. Requires explicit database-owner approval.
-- psql -X -v ON_ERROR_STOP=1 -v target_db=<approved database> -f roles.sql
\if :{?target_db}
\else
  \echo 'STOP: target_db is required'
  \quit 3
\endif
SELECT current_database() = :'target_db' AS correct_target \gset
\if :correct_target
\else
  \echo 'STOP: wrong database'
  \quit 3
\endif
BEGIN;
DO $$
DECLARE role_name text;
BEGIN
  FOREACH role_name IN ARRAY ARRAY['py07_owner','py07_migrator','py07_runtime','py07_grant_admin'] LOOP
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname=role_name) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', role_name);
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname=role_name
       AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR rolinherit))
       OR EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
      RAISE EXCEPTION 'Existing role has incompatible attributes or memberships: %', role_name;
    END IF;
  END LOOP;
END $$;
-- No credentials, login memberships, or privilege escalation are provisioned.
GRANT CONNECT ON DATABASE :"target_db" TO py07_migrator, py07_runtime, py07_grant_admin;
COMMIT;
