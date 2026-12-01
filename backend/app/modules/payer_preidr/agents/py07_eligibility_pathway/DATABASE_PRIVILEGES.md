# Stage 8E-2: least privilege and safe locking

Shared rollout remains unapproved. No role or membership is provisioned by the
application. PostgreSQL roles are cluster-wide, even when permissions are scoped
to one database. Role scripts have not been executed on the cluster hosting
development and its clone.

## Locking contract

Every PostgreSQL PY-07 write first takes a transaction advisory lock whose key
is `hashtextextended('py07/dispute/' || canonical_uuid, 0)`. The same lock is taken
by the prepared BEFORE INSERT/UPDATE/DELETE grant trigger. Runtime therefore needs
only SELECT on access grants and canonical source columns. No canonical SELECT
FOR UPDATE remains. Ordinary review-row locks and revision/digest CAS remain on
PY-07-owned mutable tables. Grant records are refreshed after the lock is obtained.

READ COMMITTED is required: repeatable-read snapshots could preserve stale grant
values while waiting for revocation. Missing/disabled grant locking or unsupported
isolation fails closed with 503. Runtime lock waits are bounded to five seconds;
transaction errors roll back instead of continuing. Commit/rollback releases the
lock, including successful idempotent retries when the session closes.

Grant updates are ordered with runtime operations. If runtime holds the lock,
its authorized transaction may finish before revocation. If revocation commits
first, the waiting runtime sees the revoked grant. Privileged owners must not
disable the trigger, use replica mode, or TRUNCATE grants during normal operation.
Bulk administrators should operate on one dispute per transaction, or acquire
locks in sorted dispute order. Deadlocks/timeouts require transaction rollback.

This protocol coordinates PY-07 writes, not canonical writers in other agents.
Assessment source values remain observations captured during processing; the
protocol does not certify that upstream facts cannot subsequently change.

## Prepared administration scripts

Use PostgreSQL 18 `psql -X -v ON_ERROR_STOP=1` with an explicitly approved connection
and `-v target_db=<independently verified database name>`. Obtain authentication
through the existing approved mechanism; never put passwords in commands or Git.
All scripts assert the actual database name and use transactions. Example paths:

1. `backend/scripts/py07_admin/roles.sql`: creates absent, restricted NOLOGIN group
   roles; rejects conflicting attributes/memberships instead of rewriting them.
2. `migration_access.sql`: temporarily grants schema/ledger creation and only the
   required canonical REFERENCES columns to `py07_owner`. Grants owner-role access
   to `py07_migrator`; an approved operator explicitly SET ROLEs to owner for the
   separately approved canonical migration. Neither role owns canonical tables.
3. `runtime_access.sql`: installs `grant_lock.sql`, transfers only the eight PY-07
   tables, functions, schema and dedicated ledger to owner; applies runtime/admin
   grants; revokes temporary database/public-schema creation and migrator access.
   Existing PUBLIC privileges are checked, never globally revoked. No unrelated
   table ownership or grants are changed. Rerunning scripts preserves records.
4. `revoke_runtime.sql`: removes runtime table/column capabilities and temporary
   migration membership without deleting assessments or audits.

The owner must approve login-to-group memberships separately. No script creates
logins, passwords, database-owner roles, superuser, CREATEDB, CREATEROLE, replication
or BYPASSRLS rights. Do not attach owner/migrator capabilities to application logins.
Audit administrative commands, actor, policy reference and approval ticket through
the approved external administration process; a grant's policy reference alone is
not a complete immutable administrative audit log.

## Permission matrix

| Role | Scope |
|---|---|
| py07_owner | NOLOGIN owner of PY-07 objects; REFERENCES on canonical FK columns; temporary database/public-schema CREATE rights, with persistent CREATE on its owned PY-07 schema |
| py07_migrator | NOLOGIN migration capability; temporary SET ROLE access to owner; no permanent owner access |
| py07_runtime | SELECT on mapped source columns and access grants; SELECT/INSERT on snapshots, reviews, heads, revisions, audits and idempotency; UPDATE only head assessment/digest, review revision/digest/state, idempotency response |
| py07_grant_admin | SELECT/INSERT grants; UPDATE only role, policy reference, expiry and active flag; no assessment/review decision writes |

Runtime has no canonical/grant UPDATE, INSERT, DELETE, TRUNCATE, REFERENCES or
TRIGGER privileges and no mutable access to immutable snapshots/audits. No sequence
grants are needed because IDs are application-generated UUIDs. Source column grants
exclude document bodies and unrelated patient fields. Existing application checks
still reject private/foreign documents; grants do not establish trusted identity.

PUBLIC database TEMP permission may still allow temporary objects; do not revoke
PUBLIC permissions affecting other agents without owner approval. Named roles
must not acquire broader memberships or PUBLIC-derived persistent write rights.
The runtime script fails on detected dangerous effective privileges. Owner grants
and migration execution must also be tested under restricted roles before rollout.
The hardening adds one grant trigger to the four original immutable-row triggers:
expect five triggers after hardening, with the canonical revision unchanged.
Historical Stage 8D-1 four-trigger checks apply before this extension is installed.

## Stage 8E-5 isolated role verification

Milestone acceptance status (2026-11-24): the historical exploratory results
below do not close Stage 8E-5. The approved Stage 8E-5B attempt initialized and
started a separate PostgreSQL 18.6 cluster on 127.0.0.1:5433, but stopped before
database creation, migrations or role provisioning because the shared cluster's
system identifier could not be obtained for the required independent comparison.
Only the newly created cluster was stopped and removed. The current four-role
matrix, restricted-login routing and live concurrency/immutability verification
remain deployment/security blockers. See `docs/PY07_DEVELOPMENT_COMPLETION.md`.

The scripts were exercised on a newly initialized temporary PostgreSQL 18
cluster bound to a random loopback port and a synthetic database. The four
NOLOGIN roles were tested with `SET ROLE`; no login roles or credentials were
created. The cluster was stopped and its temporary data directory removed.

| Role | Verification result |
|---|---|
| py07_owner | Owned all nine PY-07 tables; migrations succeeded after `py07_migrator` explicitly assumed this role; canonical reads/writes were denied. Database and public-schema CREATE were revoked. As owner of `pre_idr_payer`, it retains CREATE within that schema. |
| py07_migrator | Temporary owner membership supported migration, then was revoked; database/schema creation and PY-07 table reads were denied afterward. |
| py07_runtime | Approved canonical columns were readable; synthetic private columns and canonical/grant writes were denied. Assessment/review workflows, idempotency, and permitted column updates succeeded; disallowed column updates and DDL were denied. |
| py07_grant_admin | Grant provision/list/revoke succeeded; grant idempotency and concurrent CAS produced one winner. Canonical reads/writes beyond the approved dispute key, assessment writes, identity-column changes, audit mutation, and DDL were denied. |

Advisory-lock exclusion was observed between restricted runtime transactions.
Grant-audit mutation raised the immutable-trigger error for the owner and was
denied by ACLs for grant administrators. Runtime privilege revocation succeeded
without deleting test records. Injected grant-audit and workflow-audit failures
rolled back all associated grant/assessment/idempotency writes; synthetic public
source rows and their hashes remained unchanged.

The 26 dedicated routing tests passed. A live `open_py07_session` connection
under the restricted role was not attempted: `py07_db` accepts only the default
PostgreSQL port (5432), which was already occupied by the existing server.
Connecting to it or weakening the routing guard to reach the random-port test
cluster would violate the isolation boundary.

This verifies the supplied scripts against a fresh isolated PostgreSQL 18
cluster, not the effective PUBLIC privileges, memberships, or schema state of
the shared development cluster. Do not treat it as approval to provision roles
on that cluster. Live dedicated routing and deployment still require an
authorized target-specific isolated instance and review.

## Verification and recovery

Clone tests use the existing pg_read_all_data role for SELECT-only authorization
and denial checks, and the existing clone owner for workflow writes/concurrency.
They create no roles or memberships and do not execute role-provisioning scripts.
They install the grant hook transiently on the disposable clone, verify public
schema/write counters, then remove only that test hook. Canonical records and
the original canonical migration files remain unchanged.

The four-role matrix and migration access/revocation were exercised on the
isolated cluster above. Shared-cluster provisioning, login memberships, and
target-specific effective privileges remain outside that verification. The
Stage 8E-4 owner-context clone tests alone do not establish restricted-role
compatibility.

For revocation, deactivate a grant through trusted administration; the trigger
serializes with in-flight writes. For incident recovery, disable further PY-07
activation through approved operations, retain immutable records, and investigate.
Do not downgrade while live data exists or remove the grant hook while writers
are active. Existing hooks fail closed if removed. Restore approved backups into
a separate recovery database; never overwrite shared canonical data. Reprovision
only reviewed privileges and re-run restricted-role tests before reactivation.

`PY07_DATABASE_URL` and existing `DATABASE_URL` routing remain separate. No `.env`
changes, automatic migrations, grants, token issuance or production-rule activation
are introduced. Existing JWT/grant/evidence-verification blockers still apply.
