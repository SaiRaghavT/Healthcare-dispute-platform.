# PY-07 dedicated database routing

`PY07_DATABASE_URL` is the only database setting used by the default PY-07
API/session dependency and governed execution context. Set it through approved
server configuration; no value is supplied by the repository and no `.env` is
changed automatically. It is stored as a redacted secret setting.

The current rollout permits only PostgreSQL on `localhost`, `127.0.0.1`, or
`::1`, port 5432, database `healthcare_dispute_db_1`. An explicit username is
required. URL query overrides and other drivers/targets are rejected. The
`postgresql` scheme is normalized to the existing `psycopg` driver. Expanding
this boundary requires a reviewed configuration/code change.

`DATABASE_URL` continues to configure legacy payer endpoints. It is never a
fallback for PY-07. Do not change it to activate PY-07. The dedicated engine is
lazy and separate; every default PY-07 session verifies `current_database()`
before business processing. Missing/invalid configuration, identity mismatches
and SQLAlchemy connection failures produce a sanitized HTTP 503. No migrations,
schema creation or credential provisioning run during session creation.

`PY07ExecutionContext(token=..., clock=...)` defaults to this dedicated factory.
Existing explicit `session_factory` injection remains supported for trusted
server integrations and isolated tests; it is not an HTTP/graph payload option.
Those integrations must provide their approved dedicated sessions, never the
legacy SessionLocal. Sessions are closed after API requests and governed runs,
including failures. Each governed node opens its own session.

Legacy endpoints retain their existing `JWT_SECRET` configuration. Protected
PY-07 routes require the separate trusted issuer/audience/verification settings
in `TRUSTED_AUTHENTICATION.md` and database-managed dispute grants. Database URL
validation does not authorize a reviewer or establish least database privileges.

Before activation: provision approved runtime credentials/grants, verify the
advisory-lock protocol and restricted-role privileges on the approved isolated
target, apply the canonical and authorization migrations through the separately
approved rollout, and install trusted evidence verification as needed.
Production regulatory registries remain inactive. Restart the relevant
application process after approved configuration changes so cached pools are
replaced; changing a running shell does not retarget existing sessions.
