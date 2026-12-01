# PY-11 Stage 5C tooling — execution requires separate approval

**Status (2026-11-30): Stage 5C DEFERRED, not PASSED.** The operator postponed
live verification because final administrator-access process-identity evidence is
unavailable. All 35 prepared live tests remain outstanding. No test cluster was
initialized. Do not execute the commands below while this deferral is in effect.
See `PY11_DEVELOPMENT_HANDOFF.md` for retained work and the exact resume blocker.

Tooling preparation creates no cluster, credentials, roles or database objects.
The fixed target is PostgreSQL 18.6, `127.0.0.1:5434`, `py11_stage5c_test`,
`%LOCALAPPDATA%\PY11\Stage5C\data`. The entire root must be new. No existing
service, PY-08 cluster, `.env` or production routing is changed.

## Operator approval and evidence

Supply an operator-controlled JSON approval file outside the repository. It is a
local authorization record, not a cryptographic signature or regulatory approval.
Replace every placeholder with actual operator evidence before future execution:

```json
{
  "stage": "PY11-5C",
  "reference": "<operator approval reference>",
  "approved_at": "<aware UTC timestamp>",
  "operations": ["setup", "provision", "migrate", "verify", "runtime", "cycle", "cleanup"],
  "host": "127.0.0.1",
  "port": 5434,
  "database": "py11_stage5c_test",
  "data_directory": "<expanded LOCALAPPDATA>/PY11/Stage5C/data",
  "shared": {
    "database": "healthcare_dispute_db_1",
    "address": "::1",
    "port": 5432,
    "data_directory": "C:/Program Files/PostgreSQL/18/data",
    "system_identifier": "7681624301447879204",
    "postmaster_pid": 0,
    "captured_at": "<aware UTC timestamp>"
  }
}
```

PID zero deliberately fails validation. Refresh read-only pgAdmin identity and
listener/process evidence; the scripts need no shared credentials and never read
the shared data directory. Evidence older than 24 hours, future timestamps,
changed shared identity and missing operation approvals stop execution. The
24-hour bound is a test safeguard. If retained resources outlive it, obtain
operator cleanup review; do not rewrite old evidence to appear newly approved.
`verify` alone cannot authorize migrations.

Approval must explicitly cover startup/database creation, temporary authentication
and roles, synthetic canonical/PY-07/PY-08 schema installation, migrations,
deliberate denied operations, downgrade/re-upgrade, tests and cleanup.

## Future approved execution sequence

Use the existing virtual-environment Python from the repository root, setting
`PYTHONPATH=backend` only in that operator process. None of these commands was run
during preparation:

1. `python -m scripts.py11_stage5c_setup --approval <approval.json>`
2. `python -m scripts.py11_stage5c_verify provision --approval <approval.json>`
3. `python -m scripts.py11_stage5c_verify migrate --approval <approval.json>`
4. `python -m scripts.py11_stage5c_verify grants --approval <approval.json>`
5. `python -m scripts.py11_stage5c_verify verify --approval <approval.json>`
6. Run the opt-in live tests described below.
7. `python -m scripts.py11_stage5c_verify cycle --approval <approval.json>`
8. Reapply `grants` and verify/run a runtime smoke test after object recreation.
9. Export sanitized results outside the root, dispose test connections, then
   `python -m scripts.py11_stage5c_cleanup --approval <approval.json>`.

Setup uses SCRAM, an ACL-restricted new directory and the ordinary PostgreSQL
launcher. It records a creation marker/run UUID and `isolation.json` containing
actual system identifier, PID, start timestamp, directory, database, port and
version. Control data and SQL identity must agree before database creation.
Startup failure stops: no alternate launcher, elevation, security-policy changes
or restricted-token bypass. Partial setup without a manifest requires manual
operator identity/cleanup review; automatic cleanup intentionally refuses it.

## Least privilege and routing

Provisioning creates non-login `py11_stage5c_owner` and separate migrator, runtime
and grant-admin logins prefixed `py11_stage5c_`. Logins are NOSUPERUSER,
NOCREATEDB, NOCREATEROLE, NOREPLICATION and NOBYPASSRLS. Only migrator can assume
the owner. Runtime has canonical SELECT, owned-table SELECT/INSERT and specific
head/review UPDATE columns. It cannot write grants/canonical/upstream data,
perform DDL or grant roles. Grant administration uses a separate login.
No broad runtime `ALL TABLES`, immutable UPDATE or WITH GRANT OPTION is granted.
Identity-function EXECUTE is explicit; denied identity reads stop verification
rather than silently skipping checks or adding broad monitoring privileges.

Passwords are generated only in approved execution, inherit the protected root
ACL and never appear in manifests, `.env`, repository files or output. Existing
roles/files cause refusal. The verification CLI sanitizes errors that might
contain role-creation SQL. Libpq host/service/password/options overrides are
rejected. Do not enable shell tracing around credential handling.

Alembic PostgreSQL requires an injected connection plus explicit
`py11_isolation_manifest`, `py11_operator_approval`, `py11_operation` attributes.
Real manifest/marker/PID/SQL checks are mandatory; a boolean flag grants nothing.
PostgreSQL metadata preserves both schemas; only SQLite metadata is flattened.
The test-only dependency override validates the engine before opening a socket
and SQL identity on each session. Application routing is unchanged and the
override is never automatically installed.

## Verification and cleanup

The schema verifier checks eight tables, canonical/composite FKs with schema
normalization, PK/unique/check constraints, indexes, fourteen enabled triggers,
four invoker trigger functions, the separate `public.py11_alembic_version`
ledger and model drift. Preservation fingerprints include canonical and both
upstream agents' rows, columns, constraints, indexes, triggers and ledgers.
Downgrade intentionally removes PY-11 test records, never upstream data.

The live module requires all of these process-only variables after approval:

```powershell
$env:PY11_STAGE5C_EXECUTE = '1'
$env:PY11_STAGE5C_APPROVAL = '<operator approval file>'
$env:PY11_STAGE5C_MANIFEST = Join-Path $env:LOCALAPPDATA 'PY11\Stage5C\isolation.json'
python -m pytest backend/tests/test_py11_postgres_runtime.py -q -p no:cacheprovider
```

Tests use synthetic JWTs, restricted credentials and unique appended scopes.
They cover authorization, replay/CAS/concurrency, audit-write rollback,
immutability, grant locking/revocation, evidence visibility, review transitions,
UNKNOWN rules and coexistence. Immutable rows are never reset. Owner tests cover
normal DML; owners/superusers remain trusted administrators able to change DDL.
Do not infer a live PASS from offline compilation or skipped tests.

Cleanup verifies the exact creation marker, approval, control ID, listener/PID
ownership and live SQL identity before stopping. It rejects junctions/symlinks,
unknown top-level files, failed shutdown or an occupied port. Only the exact
recorded new root is removed; `--retain` stops it while keeping the directory.
Cluster destruction removes test roles without shared-server role-drop SQL.

Preparation tests mock process/SQL boundaries, inspect metadata and compile DDL
without executing it. Existing SQLite migration/API tests and full backend tests
are deliberately excluded from tooling-only validation because they execute DDL.
