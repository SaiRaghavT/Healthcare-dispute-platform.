# PY-08 Stage 5B: protected persistence and deadline monitoring

The current Stage 2 calculation, Stage 3 governance and Stage 4 event/lifecycle
contracts are reused unchanged. No production timing rules are activated. Source
events and lifecycle completion are never derived from payment amounts, status
labels, calculated dates or absence from an unavailable source.

## Protected additive routes

All paths below are mounted under `/api/v1/py08` and require the existing trusted
issuer/audience/key validation used by PY-07, plus independent PY-08 database
grants. A valid token, JWT role claim or PY-07 grant alone grants no PY-08 access.

| Method/path | Capability | Behavior |
|---|---|---|
| POST `/disputes/{dispute_id}/assessments` | `deadline.assess` | Atomic assessment; requires `Idempotency-Key` |
| GET `/assessments/{assessment_id}` | `deadline.read` | Authorized immutable historical response |
| GET `/disputes/{dispute_id}/deadlines` | `deadline.monitor` | Read-only latest-head monitoring for an explicit scope |

Assessment input requires canonical `claim_id` and explicit
`negotiation_cycle_id`, optional `line_id`, correlation metadata and
`expected_head_digest`. Claim numbers are read from canonical records. No actor,
events, approvals, source coverage, clock, legal rules or fixture flags are
accepted in HTTP input. Query monitoring takes the same explicit claim/line/cycle
scope, optional status and bounded pagination (`limit` 1..100, nonnegative offset).

Scopes are bound to the canonical payer dispute and claim, and a selected line
must belong to both. No single-line or cycle selection is inferred. There is no
canonical negotiation-cycle table: existence and source ownership of that cycle
remain the trusted source provider's responsibility. Every returned source record
and adjustment must match the exact requested dispute/claim/line/cycle scope.

`py08_access_grants` binds a subject and capability to an exact scope digest plus
explicit canonical claim/line/cycle columns, role, active flag, policy reference
and expiry. ASSESSOR/SUPERVISOR allow the three listed capabilities; REVIEWER
allows read/monitor only. Grants must be bootstrapped through approved operations;
there is no role/grant provisioning endpoint or automatic login membership.
Authorization is rechecked on retries and before commit. Unauthorized assessment
reads return a concealed 404; assessment/monitor capability denial returns 403.

## Storage and transactions

Seven tables in `pre_idr_payer` are owned exclusively by PY-08:

- `py08_access_grants`: scoped application capabilities.
- `py08_assessments`: immutable response and governed evaluation snapshots.
- `py08_deadline_results`: immutable rule/milestone results and calendar lineage.
- `py08_event_snapshots`: immutable scoped preparation and lifecycle snapshots.
- `py08_assessment_heads`: one current pointer/revision per dispute and scope.
- `py08_audit_events`: immutable actor/time/operation/before-after integrity history.
- `py08_idempotency`: actor/operation/key reservation and historical response.

Foreign keys reference existing `public.dispute_case`, `public.dispute_claim` and
`public.dispute_line_item`; canonical parents and legacy `disputes` are never
created, altered or written by PY-08. Head foreign keys bind assessment, dispute
and scope together. Separate metadata leaves existing PY-07 migration drift
checks and legacy creation helpers unchanged.

All assessment/results/events/head/audit/idempotency writes commit together.
Failures roll the transaction back. Identical retries return the original
response; changed input under a key returns 409. Reassessment requires the
current digest, and competing CAS updates have one winner. Historical snapshots
remain unchanged when the head advances.

PostgreSQL writes use a transaction advisory lock in `py08/dispute/<uuid>` and
require READ COMMITTED plus the enabled, origin-mode PY-08 access-grant trigger.
The grant trigger uses the same namespace, serializing revocation with writers.
Canonical rows are not locked for update. SQLite test writes reserve its single
writer before reading; these tests do not prove PostgreSQL role privileges or
live advisory-lock behavior. PostgreSQL immutability triggers reject row UPDATE/
DELETE and table TRUNCATE on the four snapshot/audit tables. Privileged owners
can disable triggers; administrative audit/retention must be provided externally.

## Trusted integrations and evidence

`get_py08_source_provider` supplies a read-only callable returning a typed
`DeadlineSourceSnapshot`. It must authenticate source identity, verify exact
cycle/line ownership, evidence access and source coverage. Canonical service facts
come from actual selected records. Payment/negotiation facts come only from
explicit typed provider snapshots. Missing providers leave those sources unknown.
Providers must not commit, roll back or mutate the caller-owned transaction.

Known canonical-document evidence must be SHARED and belong to the dispute.
Those visibility/ownership checks are repeated for reads, idempotent retries and
monitoring, so an old snapshot does not bypass subsequent document restrictions.
`canonical_document_ids` explicitly declares internal documents, including IDs
whose absence must be rejected. An opaque external UUID is not assumed to be a
canonical document merely because of its format; the trusted provider owns its
authorization/verification. No external resource is fetched by these endpoints.

`get_py08_policy_provider` supplies `DeadlineRuntimePolicy`: trusted current clock
context, approved rule/calendar registries and explicit milestone mappings. The
context time must match the server clock. The existing governance engine checks
exact released digests, approval/source integrity and calendar coverage. The
default has empty registries and no milestones, so it persists UNKNOWN rather
than fabricating a deadline or completion. Full governance inputs are retained
internally; HTTP responses expose their digest and the existing assessment and
lifecycle contracts rather than the trusted policy snapshot.

## Monitoring semantics

Monitoring uses only the current scope head. UPCOMING/DUE/OVERDUE are projections
of retained pending/missed lifecycle evidence against the stored governing
timezone. COMPLETED requires an actual evidenced completion; late completion
retains lifecycle MISSED and human review. Missing/incomplete or conflicting
facts remain UNKNOWN/CONFLICT. A monitor read creates no audit/event/assessment
and never changes stored lifecycle PENDING into a newly inferred MISSED event.

Results include rule/ruleset versions, exact calendar versions, governance/head
digests, source/evidence references and the source snapshot/evaluation times.
`requires_refresh` is conservatively true after the retained assessment instant:
the monitor is a view of stored facts, not a fresh verification that no subsequent
completion, source change or policy retirement occurred. Updating those facts
requires an authorized new assessment with fresh providers and CAS. No polling,
notification scheduler or automatic rule refresh is introduced.

The existing `/api/v1/dashboard/deadlines` remains the independent legacy endpoint;
its access behavior and legacy `Dispute.deadline` data are not repurposed or
weakened. Frontends must opt into the new protected scope-aware route explicitly.

## Routing, migration validation and deployment boundary

`PY08_DATABASE_URL` is an optional redacted dedicated runtime setting. It has no
legacy/PY-07 fallback and follows the current named-local-target routing boundary
(loopback, PostgreSQL/psycopg, port 5432, `healthcare_dispute_db_1`, explicit user,
no query overrides). No URL, credential or `.env` value is supplied or changed.
The engine is lazy, verifies the actual database name and never runs DDL.
Isolated tests inject their own session factory instead.

`backend/alembic_py08.ini` is an independent revision chain and
`py08_alembic_version` ledger. Online execution requires an injected connection
and refuses `healthcare_dispute_db_1`; there is no configured-engine fallback.
The prepared revision is `20261125_01_py08_storage`. Validation runs only on
temporary synthetic SQLite databases; PostgreSQL DDL is compiled offline. There
is no shared database migration, role provisioning, production grant execution
or deployment in Stage 5B. PostgreSQL target-specific migration/ACL/locking tests,
approved runtime credentials/grants and operator-reviewed rollout remain pending.
The existing PY-07 role scripts deliberately reject unrelated objects in the
shared schema; adding PY-08 therefore also requires coordinated schema-ownership
and privilege review. Do not relax those guards or transfer unrelated objects.

Snapshots may retain sensitive facts. Apply consuming-system access and retention
controls and never log complete payloads, SQL parameters or source evidence.
Checksums validate consistency, not a cryptographic signature or external audit
archive. IdP trust/audience coverage, legal approvals, calendars, cycle/event
providers, verified evidence and operational refresh remain deployment dependencies.
