# Payer Pre-IDR workflow operations

## Database rollout

The workflow state changes are additive. Apply the migration files in order with a
database role that can create tables, indexes, and columns:

1. `backend/migrations/001_create_dispute_tables.sql` — initial dispute schema;
   apply only when the dispute tables do not already exist.
2. `backend/migrations/002_create_workflow_executions.sql` — execution,
   idempotency, lease, event-history, and dispute-link tables/columns.
3. `backend/migrations/003_add_workflow_observability.sql` — trace ID and
   per-stage duration columns.
4. `backend/migrations/004_add_authentication_and_tenants.sql` — organization
   and membership tables, organization ownership columns, and tenant-scoped
   workflow idempotency.

Use the deployment's migration runner or `psql` with `ON_ERROR_STOP=1`, and
verify the target database and backups before applying. Do not rerun migration
001 against an initialized database, or rerun already-applied migrations.
Migration 004 is additive but changes workflow idempotency uniqueness from
global to organization-scoped. It does not assign existing disputes or
executions to an organization: those rows remain inaccessible until an
authorized, reviewed tenant-mapping procedure assigns ownership. `/ready`
reports unavailable until migrations 002–004 are present.

The application uses a thread-safe PostgreSQL connection pool. Its defaults are
1–10 connections per application process (`DB_POOL_MIN`, `DB_POOL_MAX`); total
connections must be budgeted across all server workers and other database
clients. Database transactions are rolled back before pooled connections are
returned.

## Workflow behavior

`POST /api/payer-preidr/workflows/run` accepts an optional `Idempotency-Key`.
Without one, it derives a stable key from the canonical intake payload, file
names, extensions, and bytes. The multipart request requires `file` and accepts
additional documents as repeated `files` fields, up to 10 documents and 10 MiB
combined. Reusing a key with different content or document order returns 409.
An identical in-progress request returns 202; a completed replay returns the
stored result without running agents again.

Workflow inputs and checkpoints are Fernet-encrypted at rest using
`WORKFLOW_ENCRYPTION_KEY`. Generate this key through the deployment secret
manager, store/backup it separately from PostgreSQL, and restrict access. Loss
of the key makes saved workflows unrecoverable; key rotation requires a
versioned re-encryption procedure that is not yet implemented.

Agent outputs are checkpointed after each stage. PY-01 writes include the
workflow execution ID in the dispute transaction. If a process stops after the
dispute transaction but before its checkpoint, recovery queries that link and
continues without inserting another dispute. Retry a retryable failure by
resubmitting the exact request with the same idempotency key after the current
lease expires. At most three recovery retries are allowed; permanent failures
and exhausted retryable failures are blocked. Status and event history are
available at `GET /api/payer-preidr/workflows/{workflow_id}` and
`GET /api/payer-preidr/workflows/{workflow_id}/history`. Persisted agent
outputs are retrieved from
`GET /api/payer-preidr/workflows/{workflow_id}/result`; it returns only the
organization-scoped workflow state exposed by the response contract, not the
stored intake or document blobs. Incomplete, partial, and failed executions
retain their recorded workflow and agent statuses.

If any PY-01 duplicate identity field (claim ID, provider, member, or service
date) is missing, intake may still be registered as incomplete, but the
duplicate check is `INDETERMINATE` and requires review; it is not reported as a
completed no-match.

PY-02 runs in a separate process with a 30-second deadline, termination on
timeout/cancellation, at most two concurrent document workers, a 10 MiB
combined upload limit, and a 50 MiB expanded DOCX limit per document. PY-03,
PY-04, and PY-06 retain their primary-document inputs; PY-09 evaluates the full
PY-02 document collection. Configure the ingress proxy/web server to enforce an
equivalent request-body limit; application-level multipart limits cannot
protect bandwidth or buffering that occurs before ASGI receives a request. Hard
per-process OS memory/CPU quotas must also be configured in the deployment
runtime (for example a container/cgroup or Windows Job Object).

## Financial API values and validation output

The standalone PY-01, PY-03, and PY-04 endpoints parse fractional JSON numbers
as decimals; PY-02 extracts financial amounts into decimals. All four serialize
financial Decimal values as fixed-point JSON strings (for example,
`"1500.00"`). Clients should treat monetary response values as decimal strings
rather than binary floating-point numbers.

PY-04 includes `rule_details`, with a stable `rule_id` and outcome for each
evaluated or skipped rule. Existing summary counters and `rule_results` outcome
semantics are unchanged. It validates dispute identifier types, extracted
document dates and monetary formats, and sends unknown reconciliation statuses
to review. PY-06 also gates its payment outcome on the aggregate PY-03 and PY-04
statuses, not only individual financial comparisons. PY-02 Logistic Regression
confidence/probability values are uncalibrated model scores; uncertain or
unknown classifications continue to use keyword fallback and manual review.
The in-repository classifier corpus is small and self-curated; cross-validation
metrics on it are not a substitute for independent production evaluation.

## Authentication, authorization, and tenant onboarding

The API integrates with an external OIDC identity provider; it does not issue
credentials or implement password storage. Configure `OIDC_ISSUER`,
`OIDC_AUDIENCE`, and `OIDC_JWKS_URL`. The provider must issue signed RS256
access tokens with `iss`, `sub`, `aud`, `iat`, and `exp`; its issuer and JWKS
endpoint must use HTTPS in production. Tokens must have a lifetime no longer
than one hour. The API validates signatures, issuer, audience, and expiry on
each request. Membership activation in PostgreSQL provides request-level
revocation. No role, permission, or tenant claim from a token or request body
is used for authorization.

After migration 004, create active organization records and assign an initial
`PAYER_ADMINISTRATOR` membership using a controlled deployment/bootstrap
procedure. The exact issuer and subject must match the provider's `iss` and
`sub`. There is intentionally no self-service route for creating organizations
or granting administrator privileges. A tenant administrator can provision
memberships for analysts, reviewers, and auditors within their own organization
through `POST /api/admin/memberships`, but cannot grant another administrator.
The request body contains the identity's exact OIDC `subject` and one of
`DISPUTE_ANALYST`, `REVIEWER`, or `READ_ONLY_AUDITOR`; the server derives the
issuer and organization from the authenticated administrator, not from
caller-supplied tenant fields. Losing the initial administrator requires a
privileged, audited database bootstrap procedure. Never bootstrap membership
from an unverified request or grant a user access automatically.

The server-side permissions are:

| Role | Permissions |
|---|---|
| Payer Administrator | All listed operations, including tenant membership administration |
| Dispute Analyst | Dispute intake, document analysis, reconciliation, validation, workflow execution and read/status/result/history |
| Reviewer | Document analysis, reconciliation, validation, workflow read/status/result/history |
| Read-only Auditor | Workflow status, result, and history read |

Every `/api/` operation requires a valid bearer token and active organization
membership. `X-Organization-ID` is only a tenant selector; the API verifies
membership in that organization and resolves the role from the database.
Disputes, workflow executions, idempotency, status, and history queries are
organization-scoped. Cross-tenant and legacy unassigned records return the
same not-found behavior. Standalone agent endpoints are permission-gated; the
unpersisted reconciliation/validation inputs remain the caller's responsibility
to associate with an authorized workflow.

Authentication configuration or membership lookup failures deny access. Apply
migration 004 and seed tenant ownership before enabling protected routes in a
deployment. Until an approved OIDC provider is configured, the protected API
intentionally fails closed. CORS is not authentication.

## Remaining security and production blockers

- Set `CORS_ALLOWED_ORIGINS` to explicit trusted origins; wildcard origins and
  credentialed CORS are not enabled. Interactive API docs are disabled when
  `APP_ENV=production`.
- Supply database credentials and the workflow encryption key from the
  deployment secret manager or an uncommitted environment file. Do not commit
  `.env` or real keys. Also supply OIDC settings; `.env.example` contains only
  empty placeholders.
- Agent and workflow logs include IDs, stage, status, duration, and safe error
  codes only. Do not add request bodies, extracted text, filenames, or database
  exception strings to logs.
- `/health` is a liveness check; `/ready` checks PostgreSQL and required
  workflow/authentication migrations. Configure orchestration probes to use
  the appropriate endpoint.
- A production backup schedule, tested restore procedure, retention policy,
  encryption-key escrow/rotation policy, database TLS configuration, and
  migration deployment automation remain deployment responsibilities and have
  not been verified here.
