# PY-11 protected operational workflow — Stage 5B

**Current status (2026-11-30): Stage 5C live PostgreSQL verification is DEFERRED,
not PASSED.** Implementation and security checks remain intact. Full development
closure and production readiness are not claimed. See
`PY11_DEVELOPMENT_HANDOFF.md`; 35 prepared live cases remain unexecuted.

This additive development surface retains governed batching proposals and human
review. It does not authorize filing, approve regulations, change automated
findings, or activate production rules. Legacy `run_py11`, orchestrator execution,
and PY-13/PY-15/PY-16 response contracts remain unchanged.

## HTTP surface

Mounted at `/api/v1/py11`:

| Method | Path | Capability |
| --- | --- | --- |
| POST | `/disputes/{id}/assessments` | `assessment.execute` |
| GET | `/disputes/{id}/assessments` | `assessment.read` on every retained member |
| GET | `/assessments/{id}` | `assessment.read` |
| POST | `/assessments/{id}/reviews` | `review.create` |
| GET | `/reviews/{id}` | `review.read` |
| POST | `/reviews/{id}/transitions` | capability corresponding to the action |

All mutations require `Idempotency-Key`; the authenticated actor, operation, key
and canonical request digest identify a retry. A key with different input is a
409. Retries recheck current grants and evidence; they return the retained
response rather than running a different assessment. Historical replay does not
establish that an old policy remains current.

Assessment input is a bounded tuple of canonical claim/line/cycle selections,
correlation ID, expected head revision and digest. Ordering of selected lines is
canonicalized. First assessment expects revision zero and no digest. Subsequent
assessments require both current values. Each exact member set has an independent
head. The existing 200-line bound is a technical safeguard, not a batching rule.

Responses wrap the existing `BatchAssessmentResponse` with scope, revision,
assessment digest, governance digest and runtime fingerprint. Full internal
governance snapshots are never returned or logged by the API.

## Trusted dependencies

Authentication uses the existing mandatory trusted JWT verifier. PY-07 and PY-08
grants do not confer PY-11 access. PY-11 database grants bind an authenticated
subject, exact dispute/claim/line/cycle, capability, role, policy and expiry.
Every requested member must be authorized. An optional server grant policy can
further restrict access; it cannot bypass database grants.

`BatchRuntimeProvider` supplies typed current upstream assessment envelopes and
pins, scoped matching facts, the released registry, governing zone, approval
identities and reviewed source evidence. It must authorize source reads for the
subject. It is called before calculation and again before writes, with a fixed
evaluation timestamp and a fresh `checked_at` timestamp. Providers must reread
current authority, verify source bytes/archive attestations, enforce freshness
and detect revocation; a cached caller-supplied manifest is not authority.
Exact fingerprints must agree. Pins, applicability fact validity and released
policy review expiry are checked again. New review mutations require the retained
runtime fingerprint still to match current trusted providers.

`BatchEvidenceProvider` must authorize every retained evidence/source reference,
including opaque references and canonical fact references. Missing providers deny
nonempty evidence sets. Canonical document references also require a matching
dispute and SHARED visibility when a document record exists. Evidence is checked
on reads, retries and new transitions, including all earlier review observations.
The provider must apply organization/tenant and source-specific access policies;
it must not return True merely because a string looks like a public URL or UUID.

Providers are server dependencies, not request-body options. They must be
read-only and must not commit, flush, alter isolation or mutate their Session.
The service rejects pending writes. Unavailable providers and storage fail
closed with sanitized errors. No evidence or credentials are echoed in errors.

With no runtime provider, execution still explicitly invokes `run_governed_py11`
against the empty production registry and returns UNKNOWN/review, never legacy
grouping. Persistence/read access can additionally be blocked until evidence
authorization is configured. No production release is seeded by this change.

## Transaction and review invariants

Canonical ownership is validated before calling runtime providers. Both original
and final canonical snapshots are freshly read before any pending ORM writes.
The governed engine alone selects approved rules and proposes groups.
Assessment, membership, head CAS, audit and idempotency write atomically.

PostgreSQL writes require READ COMMITTED, origin trigger execution and the
installed PY-11 grant-lock trigger. A bounded dispute advisory lock coordinates
mutations and grant revocation. Grant TRUNCATE is rejected. SQLite tests use
`BEGIN IMMEDIATE` to serialize writers. Head/review revision and digest CAS
provide stale-request detection independently of serialization.

These locks are PY-11-specific. They do not lock PY-07/PY-08 source histories or
external releases globally. Trusted providers must provide reliable current
head/revocation checks; revalidation detects observed changes, not arbitrary
changes occurring after the final check. A deployment needing stronger
cross-agent atomicity requires an explicitly agreed provider/transaction protocol.

Reviews start PENDING. Authorized actions are START, OBSERVE,
REQUEST_INFORMATION, COMPLETE and CANCEL. Terminal reviews cannot transition.
Every action requires nonblank rationale and visible evidence; actor identity is
server supplied. Group dispositions reference only groups in the bound assessment
and retain its ID and digest. PROPOSAL_ACCEPTED records a human opinion, not
submission authorization. Automated UNKNOWN/CONFLICT/PASS findings never change.
New facts or changed authority require a new governed assessment.

Review revisions and audit events retain full history. Reads validate immutable
revision continuity, assessment bindings, package digests and audit links; a
review head rolled back to an earlier revision is rejected. Technical history
bounds are 1,000 transitions and a 1 MB package; exceeding either requires an
operational archival decision, not silent truncation.

## Storage and migration boundary

Eight dedicated tables live in `pre_idr_payer`: `py11_access_grants`,
`py11_assessments`, `py11_scope_members`, `py11_assessment_heads`, `py11_reviews`,
`py11_review_revisions`, `py11_audit_events`, and `py11_idempotency`.

The migration references existing public canonical parents and does not create or
alter them, legacy case records, or other agents' tables. Composite foreign keys
and member-ownership triggers reject claim/line/dispute mismatches. Assessments,
scope members, review revisions, audit events and idempotency records reject
UPDATE/DELETE; PostgreSQL also rejects TRUNCATE on these tables.

`alembic_py11.ini` owns a separate `py11_alembic_version` ledger. Stage 5B permits
PostgreSQL offline SQL compilation and injected disposable SQLite migration,
drift and downgrade/re-upgrade testing only. Stage 5C tooling now permits online
PostgreSQL only through an explicitly verified isolated connection and separate
operator approval. See `docs/PY11_STAGE5C_VERIFICATION.md`; tooling preparation
does not authorize execution.
It never creates an engine from `.env` or a migration URL.

Runtime routing has a new optional `py11_database_url` setting, unset by default.
It follows the existing explicit local-target guard without changing PY-07/PY-08
routing or `.env`. There is no legacy fallback or automatic schema creation.
No actual database connection or deployment configuration is established here.

## Remaining production prerequisites

- Approved isolated PostgreSQL migration/runtime verification, including actual
  trigger, permission, locking, concurrency and canonical-data preservation tests.
- Reviewed least-privilege runtime/migration/grant administration roles. Existing
  PY-07 role scripts are agent-specific and must not be assumed to authorize PY-11.
- Trusted IdP configuration, scoped grants and an audited grant administration
  procedure. Stage 5B adds no public grant-management endpoint.
- Approved batching interpretations, authenticated release manifests, source
  archives, applicability facts and current authorized upstream/evidence feeds.
- Retention, archival, monitoring, backup/restore and deployment review.
- Explicit adoption by operational callers; automatic governed orchestrator
  adoption and downstream review-disposition contracts are outside this stage.
