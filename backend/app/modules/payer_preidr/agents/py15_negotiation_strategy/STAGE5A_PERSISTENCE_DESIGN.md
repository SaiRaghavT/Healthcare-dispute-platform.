# PY-15 operational persistence and security design

The protected service records decision support and authenticated human observations.
It never submits offers, settles disputes, transfers money, sends communications or initiates IDR.
Production policy registries stay empty. Existing standalone entry points remain unchanged.

## Ownership and storage

All additive tables use `pre_idr_payer.py15_*`. Existing public canonical objects are SELECT-only.
PY-11/PY-12/PY-13 tables, grants and migration chains are not changed.

| Owned table | Responsibility |
| --- | --- |
| access_grants | Current role/permission, subject, payer, dispute, exact claim/line/cycle and expiry |
| policy_bundles | Immutable reviewed bundle snapshots and versioned approval states |
| release_records | Immutable independent release snapshot and bundle binding |
| assessments | Immutable governed evaluation, explanation, canonical/upstream provenance and digests |
| evaluation_snapshots | Fresh immutable authority/evidence evaluations bound to the original assessment for each session event |
| scope_members | Immutable assessment member bindings with canonical composite foreign keys |
| assessment_heads | CAS projection of current assessment revision and digest per scope |
| negotiation_sessions | CAS head for a session bound to one immutable assessment |
| negotiation_events | Typed immutable hash chain for sessions, rounds, offers, counteroffers, concessions, authority decisions, human decisions, communication observations and outcomes |
| idempotency | Subject, scope, operation, key, request digest and immutable response snapshot |
| audit_events | Immutable actor/operation/resource snapshot; only authorized audit readers |

Money remains Decimal in canonical tagged snapshots; no SQLite/float conversion or PostgreSQL
fixed-scale column may truncate accepted 40-digit inputs. Typed event records distinguish original
observations, configured limits, recommendations and human decisions. Every approved amount binds
an immutable target event, currency, assessment and round. Communication events store references,
not an external send command. Outcomes are human-reported observations, not execution authorizations.

## Authentication and authorization

Use a dedicated PY-15 database URL with no fallback, and the existing verified issuer/audience,
algorithm and key-pinned JWT verifier used by the protected agent APIs. JWT role claims confer
no permissions. Current PY-15 grants must cover every exact member and cycle, and match the current
active canonical payer. Cross-payer and unauthorized reads return concealed 404 responses.
Missing trusted runtime, evidence, policy or source providers fail closed. The API accepts scope,
observations, CAS tokens and rationale; actors, canonical records, policies and releases are server-loaded.

Roles and request contracts are executable in `py15_api_schemas.py`. Assessors record proposals;
reviewers or supervisors make independent decisions. Grant administrators cannot create financial
decisions. Makers cannot approve their own assessment or target event. A checker cannot approve
an already-decided event, a counteroffer observation, a communication or an outcome.

## HTTP contracts

Under `/api/v1/py15`: POST/GET `/disputes/{id}/assessments`, GET `/assessments/{id}`,
POST `/disputes/{id}/sessions`, GET `/sessions/{id}` and `/sessions/{id}/history`,
POST `/sessions/{id}/rounds`, `/offers`, `/counteroffers`, `/concessions`, `/decisions`,
`/communications`, `/outcomes`, and GET `/disputes/{id}/audit-events`.
Writes require an Idempotency-Key. Every session mutation binds revision, digest and assessment digest.
Offer and concession decisions require a matching recorded open round. Amounts and currencies are
rechecked against a fresh governed assessment and current financial authority before approval.

## Transaction protocol

1. Authenticate and resolve canonical payer/scope; check all current grants.
2. Lock the dispute. SQLite uses BEGIN IMMEDIATE; PostgreSQL requires read committed isolation,
   verified PY-15 grant-lock trigger and a matching advisory transaction lock namespace.
3. Revalidate canonical ownership, full history snapshots against indexed columns, current providers,
   policy release, evidence access, freshness, currency and immutable assessment integrity.
4. Validate idempotency replay under current authorization and evidence. Divergent payload/key is 409.
5. Check revision/digest CAS. Enforce round chronology, terminal outcome state and maker-checker.
6. Append the event and audit; update only the head with an expected revision/digest predicate;
   append the idempotency receipt. Recheck current grants/evidence before the transaction commits.
7. Roll back the entire transaction on any failure, including audit/receipt/CAS failures.

Migration triggers reject UPDATE, DELETE and PostgreSQL TRUNCATE on immutable histories, receipts,
bundles and releases. Mutable heads allow only revision/digest changes; grant changes share the
dispute advisory lock. Canonical payer changes invalidate operations at the next authorization check.

## Verification gates

Stage 5A requires offline request/permission/precision tests before persistence implementation.
Stage 5B requires disposable SQLite upgrade/downgrade, immutable trigger and rollback tests,
protected API identity/isolation/CAS/idempotency/maker-checker tests, and PostgreSQL offline DDL.
Live PostgreSQL Stage 5C is DEFERRED by instruction: no cluster or live migration may be executed.
Stage 6 uses the subsequently supplied synthetic payer journey, hostile-transition, downstream
PY-16/orchestrator and PRD traceability requirements; results and remaining acceptance gaps are
recorded in `docs/PY15_DEVELOPMENT_HANDOFF.md`.
