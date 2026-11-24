# PY-07 Stage 6B secure API and persistence

Historical Stage 6B description: current canonical persistence and dedicated
identity/connection settings supersede the legacy key and migration details
below. Use `CANONICAL_DATABASE.md`, `DATABASE_ROUTING.md` and
`TRUSTED_AUTHENTICATION.md` together with `docs/PY07_DEVELOPMENT_COMPLETION.md`
for the current integration boundary. Retain the original migration chain only
for legacy compatibility tests; it is not the canonical rollout entry point.

The existing payer application mounts an isolated FastAPI sub-application at
`/api/v1/py07`. Its OpenAPI schema is `/api/v1/py07/openapi.json`. Existing dispute
routes, public schemas, graph/orchestrator order and downstream agent contracts are
unchanged. No migration is run automatically at application startup.

## Protected endpoints

| Method | Path relative to /api/v1/py07 | Required capabilities |
|---|---|---|
| POST | /disputes/{dispute_id}/assessments | assessment.execute + assessment.read |
| GET | /assessments/{assessment_id} | assessment.read |
| POST | /assessments/{assessment_id}/reviews | assessment.read + review.create + review.read |
| GET | /reviews/{review_id} | review.read |
| POST | /reviews/{review_id}/transitions | review.read + action-specific review capability |

All state-changing calls require a nonblank Idempotency-Key of at most 128 characters.
Execution accepts optional sourced fact assertions and a correlation ID. Claim/dispute
scope comes from the authorized database record, not a caller-supplied identity.
Submitted assertions are labeled authenticated_submission and remain unverified.
Line-specific execution is not exposed because the database has no authoritative line
source. Review creation accepts an empty body. Transition bodies contain expected
revision/package/assessment digests, action, rationale, disposition, references and
observations. They cannot contain actor, occurrence time, grants or verification receipts.

## Identity and authorization

New routes do not rely on get_optional_subject. They require a valid HS256 JWT using
the existing JWT_SECRET, a nonblank subject and a mandatory numeric expiration claim.
The configured secret must contain at least 32 UTF-8 bytes or authentication is unavailable.
JWT role/permission claims are not authorization. No token issuance endpoint is added.

py07_access_grants is a trusted, server-managed dispute-scoped capability source.
Each grant has subject, dispute, role, permission, policy reference, active state and
expiry. ASSESSOR, REVIEWER and SUPERVISOR roles bound which explicitly granted
capabilities can be used. Unknown roles, inactive/expired grants or missing capabilities
deny access. There is no HTTP grant-management or implicit administrator bypass.
Provision grants only through trusted administration. Display payer/provider names
do not establish ownership; an explicit dispute grant does. Inaccessible assessment/
review reads return generic 404 responses, avoiding cross-scope snapshot disclosure.

Server-derived subject and current grants construct Stage 6A TrustedReviewContext.
Body identity cannot override the authenticated actor. Evidence completion requires a
trusted server-installed get_py07_evidence_provider dependency returning typed,
assessment-bound verification/resolution attestations. Default provider is unavailable;
completion fails closed. Receipts/grants are never accepted from HTTP input.

## Assessment and rule boundaries

The API calls Stage 3B preparation and Stage 5 governed execution, with empty production
registries and empty release permissions. Requests cannot submit rules, releases,
approval identities or fixture-execution flags. Results remain UNKNOWN/review-required
until an independently approved production integration exists. Stage 4 candidate
screening is retained separately, including an UNDETERMINED companion when governed
execution has no candidate outcome. Stage 6A validates that supplemental screening
is bound to the exact same prepared governed input. Original governance audit output
is not rewritten to incorporate supplemental screening.

The API stores canonical typed snapshots, Decimal precision, source lineage, ruleset
versions and assessment digests. Its 24-hour assessment validity is operational review
freshness policy, not an IDR deadline. The latest committed assessment head invalidates
new actions on older assessments. Historical authorized reads remain available.
Original automated results never change when review state changes.

## Transactions, CAS and idempotency

Assessment snapshots, candidate results, head updates, audit and idempotency records
commit together. Review creation and every transition atomically persist the head,
immutable revision, audit event and idempotent response. Any failure rolls back all
changes. PostgreSQL row locks serialize dispute-scoped writers; the SQL UPDATE also
compares expected review revision and digest and requires exactly one affected row.
Stale revisions/assessments and reused keys with changed payloads return HTTP 409.

Idempotency is scoped to authenticated actor + operation + key. The request digest
includes target identity and body. A unique transactional reservation handles concurrent
retries. Exact retries return the originally committed response, after current access
checks, without another revision/event. Clients should GET current state if a later
revision may exist. Stage 6A request IDs use a server hash of the scoped API key to
avoid collisions between different authorized actors. No successful response is sent
before commit. Evidence providers must perform read-only verification; they must not
commit, roll back or mutate the caller-owned transaction.

## Migration and storage

Alembic was a dependency but had no configured revision environment. The dedicated
backend/alembic.ini chain now tracks py07_alembic_version. Revision 20261118_01_py07
adds eight tables in pre_idr_payer: access grants, assessments, candidate results,
assessment heads, reviews, review revisions, audit events and idempotency records.
It expects the existing disputes table from the legacy baseline; it does not recreate
or alter that table. Downgrade removes only these PY-07 tables/function.

PostgreSQL and SQLite database triggers reject UPDATE/DELETE on assessment snapshots,
candidate results, review revisions and audit events. Mutable heads provide CAS pointers;
snapshots are never overwritten. Separate SQLAlchemy metadata prevents legacy table
creation helpers from creating the new tables implicitly. The Alembic environment uses
existing DATABASE_URL only for an explicitly invoked online migration; tests inject an
isolated connection. No new environment variables, credentials or external APIs.

## Errors and remaining deployment work

Errors expose static codes/messages, not submitted values, SQL, credentials, validation
inputs or stack traces. Missing/invalid authentication is 401, capability denial 403,
hidden/missing resources 404, stale/concurrent/idempotency conflicts 409, invalid
commands/facts 422, and unavailable database/evidence services 503.

Existing legacy dispute endpoints remain unchanged and are still not protected by this
new capability layer. Platform-wide authorization hardening is separate work. Trusted
token issuance, grant provisioning, current regulatory approval/release integration,
evidence verification/resolution providers, retention/access operations and production
PostgreSQL validation remain operational requirements. Hashes are consistency checks,
not signatures or a tamper-proof external audit archive. No deployment or production
rule activation is performed by this stage.
