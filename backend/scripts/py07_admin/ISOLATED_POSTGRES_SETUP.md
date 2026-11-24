# PY-07 Stage 8E-5A: operator-reviewed isolated PostgreSQL setup

Stage 8E-5A status: preparation complete; the commands below originally required
operator approval. Approval was subsequently confirmed for Stage 8E-5B, including
temporary credentials, role provisioning, security testing and cleanup. That
attempt started a new PostgreSQL 18.6 cluster on 127.0.0.1:5433, then stopped
before database creation or role provisioning because the shared system
identifier was unavailable for the required comparison. The new cluster and
temporary credential file were removed. No shared database connections, service
changes, `.env` edits or production routing changes were performed. See
`docs/PY07_DEVELOPMENT_COMPLETION.md` for current acceptance and handoff status.

## Findings and root cause

Inspection on 2026-11-24 found PostgreSQL **18.6** at
`C:\Program Files\PostgreSQL\18\bin`. Windows service `postgresql-x64-18`
is running automatically as `NT AUTHORITY\NetworkService`, using
`C:\Program Files\PostgreSQL\18\data`. Its command is `pg_ctl.exe runservice
-N postgresql-x64-18 -D <that data directory> -w`. Port 5432 is occupied by
PostgreSQL PID 9064 at inspection time; no listener on 5433 was observed.
PIDs and port availability must be rechecked by the operator.

Only that PostgreSQL service was found through read-only service enumeration.
Other independently managed clusters have not been established; the visible
postgres processes alone cannot prove separate clusters. CIM service/process
details were denied, but `sc.exe qc` provided the service configuration above.

The existing `isolated_postgres` fixture in
`backend/tests/test_py07_canonical_migrations.py` initializes a fresh temporary
cluster, binds a random loopback port and uses `pg_ctl` with a regular log file
to avoid Windows inherited-pipe hangs. The earlier preflight reached its
restricted-token failure branch. That failure precedes SQL role provisioning;
it is not a database ACL or migration failure.

In PostgreSQL's Windows launcher, the message `could not create restricted token`
is emitted when `CreateRestrictedToken` fails. See the
[PostgreSQL 18.6 launcher source](https://github.com/postgres/postgres/blob/REL_18_6/src/bin/pg_ctl/pg_ctl.c#L1708-L1724).
The available preflight summary did not preserve the numeric Windows error or
full launcher logs. The precise Windows policy/product responsible is therefore
**unconfirmed**. The restricted execution context is a likely contributor,
supported by denied CIM/WSL inspection, but that is an inference. An operator
should capture `pg_ctl` output and `server.log` in an approved ordinary user
session. Do not disable security controls, alter token policy, set token-bypass
variables, or launch PostgreSQL by a route intended to bypass token restrictions.

Docker Desktop exists at
`C:\Users\i-mamatha.yellaboina\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe`;
the CLI reports 29.7.2. Context `desktop-linux` references
`npipe:////./pipe/dockerDesktopLinuxEngine`, whose pipe is absent. WSL status
inspection returns `E_ACCESSDENIED`. Installation is established; daemon startup
eligibility, organization approval and backend health remain unverified. No
Docker Desktop or service was started during this stage.

## Recommended target and approval boundary

Prefer an operator-managed native PostgreSQL 18.6 cluster in a **new** local
data directory, bound only to **127.0.0.1:5433**, database
**py07_stage8e5_test**. Use synthetic source fixtures. Never restore or migrate
`healthcare_dispute_db_1`, reuse its data directory, or attach a second database
to its cluster for role tests: roles are cluster-wide.

The operator must explicitly approve initialization, startup, test-only bootstrap
authentication, the target directory/port/database, retention and cleanup before
executing the following commands. They are instructions, not an executed script.
Run in an approved ordinary user PowerShell session, outside the restricted
agent session. Use an identity already permitted to launch PostgreSQL; this is
not authorization to change OS policy or elevate privileges.

```powershell
$ErrorActionPreference = 'Stop'
$py07Bin = 'C:\Program Files\PostgreSQL\18\bin'
$py07Root = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'PY07\Stage8E5A'))
$py07Data = Join-Path $py07Root 'data'
$py07Db = 'py07_stage8e5_test'

# Read-only checks. STOP if 5433 has any listener or this directory already exists.
& "$py07Bin\postgres.exe" --version
if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL binary check failed' }
$py07Listeners = Get-NetTCPConnection -State Listen -ErrorAction Stop
if ($py07Listeners | Where-Object { $_.LocalPort -eq 5433 }) {
    throw 'Port 5433 is occupied; do not stop its owner'
}
# If listener enumeration is denied, STOP and obtain operator verification.
if (Test-Path -LiteralPath $py07Root) { throw 'Target directory must be new' }

# INFRASTRUCTURE CHANGES START HERE: execute only after operator approval.
New-Item -ItemType Directory -Path $py07Root | Out-Null
# Interactive password prompt: no password in commands, environment files or Git.
& "$py07Bin\initdb.exe" -D $py07Data -U py07_test_bootstrap `
    --auth=scram-sha-256 --pwprompt --no-locale -E UTF8
if ($LASTEXITCODE -ne 0) { throw 'Initialization failed; retain diagnostic output' }
& "$py07Bin\pg_ctl.exe" -D $py07Data -l (Join-Path $py07Root 'server.log') `
    -o '-h 127.0.0.1 -p 5433' -w -t 30 start
if ($LASTEXITCODE -ne 0) { throw 'Startup failed; retain logs and STOP' }

# Independently record the new data directory and system identifier.
& "$py07Bin\pg_controldata.exe" -D $py07Data
if ($LASTEXITCODE -ne 0) { throw 'Cluster identity inspection failed' }
& "$py07Bin\psql.exe" -X -W -h 127.0.0.1 -p 5433 -U py07_test_bootstrap `
    -d postgres -v ON_ERROR_STOP=1 -c "SELECT current_database(), inet_server_addr(), inet_server_port(), current_setting('data_directory'), system_identifier FROM pg_control_system();"
if ($LASTEXITCODE -ne 0) { throw 'Cluster identity query failed' }
```

Before any database or role provisioning, confirm the server data directory
matches `$py07Data`, SQL and `pg_controldata` report the same new system identifier,
and that identifier differs from the shared cluster's operator-held identity.
Obtain the shared identity through the team's existing authorized inventory or
read-only administration process; this procedure does not authorize connecting
to or changing that server. Record approved host, port, database, data directory,
system identifier, PostgreSQL version and operator ticket outside Git.
A separate port or a URL allowlist alone does not establish isolation.

After this evidence is reviewed, the approved operator may create only the
synthetic database on the new cluster:

```powershell
& "$py07Bin\createdb.exe" -W -h 127.0.0.1 -p 5433 -U py07_test_bootstrap $py07Db
if ($LASTEXITCODE -ne 0) { throw 'Synthetic database creation failed' }
```

If native startup still fails, retain the full error including Windows error
code and request an independently managed test cluster. As an alternative,
an operator may approve starting the **existing** Docker Desktop installation:

```powershell
# Requires separate approval; do not run during infrastructure preparation.
Start-Process -FilePath 'C:\Users\i-mamatha.yellaboina\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe' -WindowStyle Hidden
docker --context desktop-linux version
docker --context desktop-linux info
```

Both Docker calls must show a working server before considering containers.
If startup requires installation, WSL enablement, a reboot or policy changes,
STOP and refer to the platform owner. Container/image acquisition, mounts,
authentication and lifecycle require a separately approved plan; no container
creation command is authorized by this document. An approved container would
still require a new data volume and host binding `127.0.0.1:5433` plus the same
cluster-identity evidence. Do not use repository compose services for this task.

## Test-only routing

`backend/tests/py07_isolated_routing.py` is an explicit test harness; application
modules and settings never import it. It accepts only the tuple
`127.0.0.1`, explicit port `5433`, database `py07_stage8e5_test`, with an explicit
username, PostgreSQL/psycopg driver and no URL query overrides. It does not read
`DATABASE_URL`, `PY07_DATABASE_URL`, admin URLs or `.env`, and it does not alter
the production routing cache, constants or guards.

Create separate `IsolatedSessionFactory` objects from operator-supplied runtime
and grant-admin URLs in a dedicated test process after identity approval. URLs
must use separately approved restricted test logins, never bootstrap/owner
credentials. Supply secrets through the approved interactive/secret mechanism;
do not persist them in source, manifests, shell history or `.env`.

Each opened session verifies actual database, server address/port, current user
and session user, and rejects superuser, CREATEDB, CREATEROLE, replication or
BYPASSRLS identities. Failure closes the session and returns a sanitized error.
These checks do not prove cluster isolation or comprehensive effective ACLs;
the operator identity check and Stage 8E-5 four-role tests remain mandatory.

Use the existing trusted factory-injection interfaces in the test process:

```python
# runtime_url and admin_url are approved, privately supplied URL objects/values.
from py07_isolated_routing import IsolatedSessionFactory
from app.modules.payer_preidr.py07_api import py07_app
from app.modules.payer_preidr.py07_db import get_py07_db, get_py07_admin_db
from app.modules.payer_preidr.py07_execution_service import PY07ExecutionContext

runtime = IsolatedSessionFactory(runtime_url)
admin = IsolatedSessionFactory(admin_url)
def runtime_dependency():
    with runtime() as session:
        yield session
def admin_dependency():
    with admin() as session:
        yield session

previous = dict(py07_app.dependency_overrides)
try:
    py07_app.dependency_overrides[get_py07_db] = runtime_dependency
    py07_app.dependency_overrides[get_py07_admin_db] = admin_dependency
    context = PY07ExecutionContext(token=test_token, session_factory=runtime)
    # Run the separately approved restricted-role API/governed test suite here.
finally:
    py07_app.dependency_overrides.clear()
    py07_app.dependency_overrides.update(previous)
    runtime.dispose()
    admin.dispose()
```

There is deliberately no production test-mode setting or environment switch.
Calling production `open_py07_session` with this isolated URL still returns 503.
This design verifies explicit trusted test injection; it does not claim a live
test of the production default factory against the isolated target.

## Later Stage 8E-5 actions requiring approval

After isolation is verified, reuse `roles.sql`, `migration_access.sql`,
`runtime_access.sql`, `grant_lock.sql` and `revoke_runtime.sql` with PostgreSQL 18
`psql -X -v ON_ERROR_STOP=1 -v target_db=py07_stage8e5_test`, explicit host
`127.0.0.1`, port `5433` and database `py07_stage8e5_test`. The target-name check
in those scripts is not a cluster-isolation check. Do not run them yet.

Review role provisioning and separate restricted-login memberships, initialize
synthetic canonical fixtures and apply the existing canonical migrations under
the approved owner/migrator arrangement. Reuse existing workflow/authorization
tests where applicable; Stage 8E-4 clone-owner tests alone are not a four-role
matrix. The four proposed NOLOGIN roles cannot themselves authenticate; their
SET ROLE tests and dedicated restricted-login routing are separate checks.

## Approved cleanup procedure

Retain test results and identity evidence first. Revoke test runtime access using
the existing revocation script while the **new** cluster is still running;
verify preservation of synthetic canonical rows and immutable audit history.
Dispose all test factories. Destroying the whole dedicated cluster removes
its test-only roles/resources without issuing cluster-wide role drops against
any shared server. Retain data instead if audit retention is required.

The following cleanup is destructive and needs explicit operator approval. It
targets only the reviewed new directory; never substitute a shared directory.
Use the same approved operator session and recorded system identifier:

```powershell
$py07ExpectedRoot = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'PY07\Stage8E5A'))
if ([IO.Path]::GetFullPath($py07Root) -ne $py07ExpectedRoot) { throw 'Unexpected root' }
$py07ResolvedRoot = (Resolve-Path -LiteralPath $py07Root).Path
if ($py07ResolvedRoot -ne $py07ExpectedRoot) { throw 'Resolved root mismatch' }
if ((Get-Item -LiteralPath $py07Root).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Reparse-point root is forbidden'
}
if ([IO.Path]::GetFullPath($py07Data) -ne (Join-Path $py07ExpectedRoot 'data')) {
    throw 'Unexpected data directory'
}
if (Get-ChildItem -LiteralPath $py07Root -Force -Recurse | Where-Object {
    $_.Attributes -band [IO.FileAttributes]::ReparsePoint
}) { throw 'Reparse points are forbidden in cleanup target' }
# Compare pg_controldata system identifier with the recorded test ID before stop.
& "$py07Bin\pg_controldata.exe" -D $py07Data
if ($LASTEXITCODE -ne 0) { throw 'Cannot verify cluster identity' }
# STOP here unless the operator confirms the identifier is the approved test ID.
& "$py07Bin\pg_ctl.exe" -D $py07Data -m fast -w -t 30 stop
if ($LASTEXITCODE -ne 0) { throw 'Shutdown failed; retain directory' }
if (Test-Path -LiteralPath (Join-Path $py07Data 'postmaster.pid')) {
    throw 'Server PID file remains; do not delete data'
}
# Only after approved retention/export and successful verified shutdown:
Remove-Item -LiteralPath $py07ResolvedRoot -Recurse
```

If startup failed earlier, retain diagnostics and have the operator verify no
server uses the directory before approving removal. Never stop the existing
`postgresql-x64-18` service, kill postgres processes by name, or remove shared
data. Starting Docker Desktop does not authorize stopping it during cleanup;
other workloads may depend on it.

## Validation and remaining blockers

Offline focused command (no cluster fixture or startup):

```powershell
$env:PYTHONPATH = 'backend;backend/tests'
& .venv311/Scripts/python.exe -m pytest backend/tests/test_py07_isolated_routing.py backend/tests/test_py07_database_routing.py -q -p no:cacheprovider
git diff --check
```

Routing validation: **61 passed** (35 new isolated-routing cases plus 26 existing
dedicated-routing cases), no failures/skips, one existing Starlette/AnyIO
deprecation warning. These use mocks/isolated SQLite, not live PostgreSQL.
`git diff --check` and explicit whitespace checks on all three new files passed;
Git emitted only line-ending conversion warnings.

Still required: independent cluster identity evidence; synthetic database/fixtures;
actual restricted-login and four-role verification; live permissions, locking,
concurrent transitions, idempotency, rollback, revocation, preservation and cleanup
verification. Operator approval was confirmed and startup succeeded during the
later Stage 8E-5B attempt; neither is the current recorded blocker. A future run
must keep its approved ephemeral bootstrap credential available through SQL
identity verification and remove it during cleanup. Recommendation:
**GO for operator review of this plan; NO-GO for Stage 8E-5 completion or rollout.**
