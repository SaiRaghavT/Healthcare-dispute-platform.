# Stage 8E-3: trusted identity and grant administration

No identity provider, token-issuance endpoint, database role, or production rule is
created. PY-07 no longer accepts tokens solely because they match legacy
`JWT_SECRET`. Legacy endpoints and their configuration remain unchanged.

## Required server configuration

| Variable | Purpose |
|---|---|
| PY07_JWT_ISSUER | Exact approved HTTPS issuer, no embedded credentials/query/fragment |
| PY07_JWT_AUDIENCE | Exact PY-07 resource audience |
| PY07_JWT_ALGORITHMS | JSON array containing one approved algorithm: RS256 or HS256; mixed families rejected |
| PY07_JWT_VERIFICATION_KEY | Approved RSA public PEM (at least 2048 bits), or dedicated HS256 shared verification secret (at least 32 bytes); redacted setting |
| PY07_JWT_KEY_ID | Optional pinned key ID; no token-supplied key URL or inline JWK is followed |
| PY07_DATABASE_URL | Existing dedicated runtime database routing |
| PY07_GRANT_ADMIN_DATABASE_URL | Separate approved grant-administrator database connection; no runtime/legacy fallback |

All trust settings default to unavailable. Missing/invalid trust returns 503;
missing/invalid tokens return 401 when validation is available. Signed tokens
require issuer, audience, subject, expiry and issued-at. Subject is an opaque,
nonblank identifier, preserved exactly; numeric date claims must be finite and
valid. Future issued-at/not-before and expired tokens are rejected. JWT role and
permission claims never grant database permissions. No HMAC/RSA key-family mixing
is permitted. Prefer IdP-signed asymmetric tokens so verifiers cannot mint tokens.

Obtain keys from the approved IdP through trusted operations; no external JWKS
fetch or discovery is added. Rotate keys/configuration through approved process
and restart workers. Provider integration must establish issuer/audience, key
provenance, rotation and revocation policy. JWTs are otherwise valid until expiry;
database grant revocation is checked on subsequent operations, including retries.

There is no existing authoritative application user mapping reused automatically.
Database subject references must be approved mappings to this single issuer's
opaque subjects, not emails/names. Reconcile legacy grants before activation;
changing issuer requires reauthorization, not reuse of similarly named subjects.
Self-issued signing helpers now live only under tests and are not production
dependencies. The legacy OAuth documentation placeholder is not an implemented
token issuer; obtain credentials from the approved IdP outside this application.

## Protected additive endpoints

Relative to `/api/v1/py07`:

- GET `/disputes/{dispute_id}/grants`: requires `grant.list`; bounded pagination.
- POST `/disputes/{dispute_id}/grants`: requires `grant.provision` and an Idempotency-Key.
- POST `/disputes/{dispute_id}/grants/revoke`: requires `grant.revoke` and an Idempotency-Key.

Administrators need active, unexpired, policy-referenced `GRANT_ADMIN` grants for
the exact dispute. Bootstrap these only through approved out-of-band owner
administration. JWT claims, supervisor/reviewer roles and caller-supplied actor
fields are insufficient. API bodies forbid extra actor/trust fields. The actor is
always derived from the verified token. Self-administration and API delegation of
administrator capabilities are denied. Only existing assessor/reviewer/supervisor
permissions can be provisioned, no longer than the administrator's authorization.

Provisioning additionally requires a trusted server-installed
`get_py07_grant_recipient_verifier` dependency returning `VerifiedGrantRecipient`:
exact subject/issuer, active identity and a current, timezone-aware verification
window. No implementation is fabricated; absent/failed verification returns 503.
Revocation does not require an active recipient-directory lookup.

Access is dispute-scoped. No grant implies private document, negotiation, another
dispute, or external evidence access. Existing foreign/private document checks
remain enforced. These endpoints expose grant metadata only; they do not fetch
documents or negotiation contents. There is no new trusted negotiation adapter.

## Persistence, deployment and limitations

Prepared additive revision `20261124_01_py07_authz` adds
`py07_grant_audit_events`, with canonical dispute FK, unique per-grant revision,
unique actor/operation/idempotency key and immutable-row triggers. The old
canonical migration is unchanged. No migration is executed on shared PostgreSQL.
After this migration and the Stage 8E-2 grant-lock hook, expect nine PY-07 tables
and six PostgreSQL triggers (five immutable tables and the grant-lock trigger).
Historical eight-table/four-trigger clone checks need the appropriate revision
and metadata baseline; their original verification does not validate this change.

Every grant change uses the existing dispute transaction lock. Required current
administrator grants are checked again on retries. Expected grant digest/revision
provides CAS; only newly created grants accept a null expected digest. Grant,
audit and complete response snapshot commit atomically; errors roll back all.
Audit snapshots include original/new values, authenticated actor, server timestamp,
operation, rationale, revision, request key and integrity digest. Immutable audit
records also provide idempotent responses, so grant administration never needs
assessment/review idempotency-table access. A replay returns its original command
result, which may differ from current grant state; listing returns current state.

Prepared role scripts add only grant-audit SELECT/INSERT and canonical dispute-ID
read to the separate administrator role. No roles/scripts are executed here.
Direct privileged SQL administration is outside the API audit boundary and must
use approved external administrative auditing; table owners can bypass triggers.
Login membership, administrative bootstrap, database privileges, trusted directory
verification and IdP integration still require approval and isolated PostgreSQL
validation before rollout. Missing schema/privileges fail closed. No live IdP or
new PostgreSQL migration/grant matrix is certified by SQLite tests.
