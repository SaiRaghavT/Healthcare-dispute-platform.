# Application human authentication foundation

This application identity system is separate from the PostgreSQL roles `preidr_admin`, `role_preidr_engine`, `role_analyst`, and `role_app_readonly`. It does not grant a human role merely because of a database role.

## Configuration

Set these variables in a protected environment, not in source control:

- `AUTH_JWT_SECRET`: cryptographically random secret, at least 32 bytes.
- `AUTH_JWT_ISSUER`: expected token issuer; defaults to `provider-preidr`.
- `AUTH_ACCESS_TOKEN_TTL_SECONDS`: 60–3600 seconds; defaults to 600.
- `AUTH_REFRESH_TOKEN_TTL_DAYS`: 1–90 days; defaults to 14.
- `APP_ENV`: use `production` in production.
- `AUTH_COOKIE_SECURE`: production requires `true`; local localhost development may use `false`.
- `AUTH_COOKIE_SAMESITE`: `lax` by default. `none` requires secure cookies.

Production should serve the SPA and API on the same site. Cross-site deployments need an explicit credentialed CORS and CSRF review before use. The access JWT and refresh token are HttpOnly cookies; the CSRF cookie is readable by the same-origin SPA and must accompany unsafe requests in `X-CSRF-Token`. No token is returned in JSON or stored in browser storage.

## Apply and provision

Review the migration chain and target database separately. After an operator has verified the intended environment and authorized the migration, apply the migration. The migration only creates application auth tables, seeds the initial application roles/permissions, grants the existing engine role scoped access to those new tables, and installs an append-only audit trigger; it does not change PostgreSQL role definitions or grants on existing tables.

Provision the first administrator only through an explicitly invoked, controlled operator shell:

```text
python -m backend.app.auth.bootstrap_admin
```

Run it only after confirming the effective DB target and migration state. Supply the user email/display name interactively and enter the password at the hidden prompt. The command refuses if an active ADMIN assignment already exists, acquires a transaction-scoped advisory lock, stores only an Argon2id hash, and records `INITIAL_ADMIN_BOOTSTRAP`. It is not called at application startup and has no default credentials. Keep the terminal and environment access restricted; do not capture the password in shell history or logs.

The bootstrap command has not been run as part of this implementation. There is no public registration endpoint. This foundation also does not yet provide administrator UI/API for creating users; add that in a separately reviewed provisioning task.

## Database-free test strategy

Password hashing, JWT validation, CSRF comparison, role/permission resolution, refresh rotation/reuse, and bootstrap preconditions should be tested with isolated fake sessions and fixed test secrets. Do not use the repository `.env`, `get_engine()`, or `get_session_factory()` from tests. Integration verification needs a separately authorized disposable database.

## Current security boundary

The authentication router protects only its own `/api/v1/auth` profile routes. Existing A01, A02, and remittance business endpoints have not yet been wired to human dependencies and do not enforce provider ownership. Do not interpret portal login as backend record-level access control. The batch review route remains fail-closed until the next reviewer integration phase.
