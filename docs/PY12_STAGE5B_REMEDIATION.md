# PY-12 Stage 5B security and correctness remediation

Scope: the five closure-audit defects, transaction failure injection and deterministic
CAS/concurrency coverage. No Stage 5C execution, shared database connection, `.env`
change, production rule activation, new public endpoint or PY-11 change is included.

## Corrected behavior

1. `_default_request_from_canonical` no longer creates `CANONICAL-PAID` or any
   payment event from aggregate `paid_amount`. Aggregates stay in scoped summaries;
   missing verified event records keep event-dependent results UNKNOWN/review.
2. `validated_evaluation_snapshot` decodes and replay-validates the retained
   snapshot and component digests. `mutate_review_op` rereads it and reauthorizes
   assessment evidence at the final transition boundary, independently of review
   observation evidence. Malformed, changed or private evidence fails closed.
3. `assess_financial_exposure_op`, `_read`, `read_review_op`,
   `mutate_review_op`, and `list_assessments_op` enforce the Stage 5A capability
   combinations. Individual grant revocation cannot be bypassed by the actor's
   role label. Unauthorized history is concealed with 404.
4. Prepared reviews return an additive immutable `review_id`; assessment retry
   returns the same reference. Duplicate creation reports the existing review ID
   only after assessment/review permission and evidence checks. Historical response
   digests remain validated using their stored field sets.
5. Assessment-independent `grant.*` audit rows are supported by a guarded nullable
   assessment FK. Database triggers audit raw grant changes; the internal grant
   service adds authenticated actor/target/scope, before/after state, CAS and retry
   records. Grant administrators cannot self-provision or act as assessors/reviewers
   using grant administration capabilities. Passive expiry denies access; explicit
   expiry reconciliation is audited without autonomous background writes.

The initial unapplied PY-12 migration still owns twelve operational tables. It
adds an audit binding constraint and grant-change triggers/functions only to
PY-12-owned objects. Canonical tables and other agents' schemas are untouched.
PostgreSQL audit uses native JSON/SHA-256; SQLite functions are installed solely
for injected test engines. Neither path fabricates a human database identity.

## Verification

Six failures were reproduced in the initial regression run before fixes. New
regressions cover all five findings, raw/authorized grant lifecycle and expiry,
audit corruption, missing capability combinations, private/revoked evidence,
automatic-review discovery/replay, failure rollback and concurrent CAS/retry.

Verification: new defect regressions **40 passed**; remediation/API/migration
suite **46 passed**; focused PY-12/downstream/orchestrator and shared protected
API suite **385 passed**; available backend **2,015 passed, 133 skipped**, zero
failures. The existing Starlette/AnyIO deprecation warning remains. Offline DDL,
SQLite upgrade/downgrade/model drift and whitespace checks passed.
After final audit-action binding and UTC grant-expiry normalization, the
grant-focused check passed **14 tests, 26 deselected**. Offset timestamps retain
the same expiry instant and grant digest across SQLite and PostgreSQL contracts.

Live PostgreSQL opt-in
manifests are removed only from test-process environments and the legacy auto-start
fixture is pointed at an absent binary directory, so the available backend suite
cannot initialize or access PostgreSQL. SQLite databases contain synthetic data.
The additional skipped legacy auto-start case is intentional; no PostgreSQL
initialization was attempted.

**Stage 5B development: GO for the remediated scope.** Production readiness and
Stage 5C remain deferred and are not implied by this result.

## Remaining PostgreSQL-only verification

Actual restricted-role privileges, invoker ownership checks, grant-trigger audit
INSERT permissions, advisory-lock/revocation serialization, simultaneous PostgreSQL
transactions, immutable UPDATE/DELETE/TRUNCATE rejection, live schema/model drift
and downgrade/re-upgrade preservation require separately approved isolation.
Prepared DDL and SQLite results do not establish those PostgreSQL properties.

Production rule registries remain empty. Trusted payment/source integrations,
approved policy releases, IdP/grant administration, retention and deployment review
remain external prerequisites. Stage 5B development verification is distinct from
production readiness and does not resume Stage 5C or PY-11 live verification.
