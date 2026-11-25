# PY-08 development completion — Stage 6

Verification date: 2026-11-25 (Asia/Calcutta). Scope: development verification
and closure only. Production rules remain inactive. No production integration,
shared database change, deployment, staging, commit or push is authorized or
performed by this stage.

**Development milestone: GO for the planned scope.** Production activation and
deployment remain separate, unapproved work dependent on the prerequisites below.

## Implemented workflow and contracts

1. `prepare_deadline_events` validates canonical payer dispute/claim/selected-line
   ownership and explicit negotiation-cycle scopes. Typed negotiation/payment
   snapshots and source-completeness attestations supply actual milestones;
   amounts, status labels and missing sources never manufacture events. Separate
   cycles retain separate events, adjustments and request envelopes.
2. The existing deterministic service and LangGraph calculate only configured
   executable rules. Chronology conflicts, missing controlling events, duplicate
   rule conflicts, invalid calendars and execution failures fail closed with
   UNKNOWN/CONFLICT and human review. Adjustments are order independent,
   deduplicated, overlap-aware and bounded; irrelevant future pauses are excluded.
3. `run_governed_py08` validates versioned rule bundles and calendars against
   trusted approvals, effective/applicability facts, exact release digests and
   reviewed source evidence. Calendar coverage and governing timezone are
   explicit. Its immutable evaluation snapshot retains inputs, adjustments,
   selection evidence and results. Production rule/calendar registries are empty.
4. Lifecycle evaluation separates PENDING, MET, MISSED, UNKNOWN and CONFLICT from
   deadline urgency. Completion requires an actual evidenced milestone; absence
   can establish a miss only with sufficiently current, complete source coverage.
5. Protected assessment/read/monitor endpoints use trusted JWT validation and
   independent, current, exact-scope PY-08 grants. The seven owned tables retain
   assessments, results, preparation/lifecycle snapshots, heads, grants,
   idempotency records and immutable audit events. Atomic writes, current-head
   CAS, retries, evidence visibility rechecks and revocation are implemented.
6. Monitoring projects UPCOMING, DUE, OVERDUE, COMPLETED, UNKNOWN and CONFLICT from
   the current retained scope head in its governing timezone. Reads perform no
   writes or implicit reassessment. `requires_refresh` identifies stale snapshots;
   clock passage alone never rewrites lifecycle history or infers completion.

The legacy calculation contract supports APPROACHING only with an explicitly
configured `approaching_within_days` threshold, covered by its existing tests.
Protected monitoring exposes UPCOMING rather than a separately configurable
approaching window; no alert threshold or notification policy is inferred.

The protected surface remains POST `/api/v1/py08/disputes/{id}/assessments`,
GET `/api/v1/py08/assessments/{id}` and
GET `/api/v1/py08/disputes/{id}/deadlines`. Assessment input requires claim/cycle
scope, optional line/correlation/head digest, and an idempotency header. HTTP
clients cannot supply trusted events, approvals, clocks or fixture authority.
Historical reads preserve the original response; monitoring returns rule/calendar
lineage, evidence references, head/governance digests and source freshness.

## End-to-end and downstream verification

Stage 6 adds 20 synthetic scenarios using the existing migrated SQLite fixture:
normal pending negotiation; absent, contradictory and impossible events; actual
on-time/late completion and evidenced missed milestones; inactive, unapproved,
unreleased or source-unverified policy; incomplete calendars; timezone midnight
boundaries; duplicate/overlapping/future pauses with a synthetic holiday; distinct
cycle heads; stale monitoring followed by CAS reassessment; and historical audit
immutability. Fixture periods, holiday dates, approvers and evidence are explicitly
synthetic arithmetic examples and establish no federal/state legal requirements.

Persisted `DeadlineAssessmentResponse` values are accepted unchanged through the
existing orchestrator interfaces alongside PY-07 and into PY-13 triage, PY-15
negotiation strategy and PY-16 readiness. Normal, UNKNOWN, CONFLICT and overdue
results preserve identity, review flags and response content. No submission or
legal authorization is produced. The compatibility tests use an explicit test
adapter at the existing PY-08 dispatch boundary; they do not add a production
persistence-to-orchestrator integration.

Governance/persistence are additive: the legacy orchestrator still calls
`run_py08` with its existing contracts. Governed callers forward `.assessment` to
legacy consumers. The protected API's scoped source/policy provider path is
separate. The legacy dashboard endpoint remains separate and has not been
converted to the protected PY-08 monitoring flow.

## Verification evidence

Stage 5C previously completed isolated PostgreSQL 18.6 verification: seven
tables, canonical/composite foreign keys, indexes/constraints, nine triggers,
migration ledger and no model drift; downgrade/re-upgrade preserved canonical
and PY-07 data/schema. Actual restricted-credential runtime tests: **46 passed**.
That stage's backend run: **1,606 passed, 24 skipped, 1 deselected**. Its temporary
cluster, credentials and database were cleaned up. Stage 6 does not recreate it.

Stage 6 final verification:

| Selection | Passed | Failed | Skipped | Deselected |
|---|---:|---:|---:|---:|
| New end-to-end scenarios | 20 | 0 | 0 | 0 |
| Focused PY-08, PY-07 adapters, orchestrator, PY-13/PY-15/PY-16 | 475 | 0 | 46 | 0 |
| Backend regression selection below | 1,580 | 0 | 70 | 1 |

These selections overlap; their counts must not be added. The backend result
comprises the existing 1,560 non-PostgreSQL passes plus 20 new passes. The 46
PostgreSQL runtime tests passed in Stage 5C and are intentionally skipped here.
Each run reported the existing Starlette/AnyIO deprecation warning. No confirmed
PY-08 product defect, test failure or collection error remains. `git diff --check`
and whitespace checks of the two new Stage 6 files pass.

Reproduce the backend regression selection from the repository root:

```powershell
$env:PYTHONPATH = 'backend'
Remove-Item Env:PY08_STAGE5C_MANIFEST -ErrorAction SilentlyContinue
& .venv311/Scripts/python.exe -m pytest backend/tests -q -p no:cacheprovider --ignore=backend/tests/test_py07_restored_clone.py --ignore=backend/tests/test_py07_postgres_authorization.py -k 'not test_live_isolated_postgres_migrations_runtime_and_immutability'
git diff --check
```

The two unrelated live PY-07 modules are excluded and the separate PostgreSQL
cluster-launching test is deselected. Stage 6 intentionally skips the 46 opt-in
PY-08 PostgreSQL tests without an approved live manifest, in addition to the 24
existing skips. This is a verification-environment difference from Stage 5C,
not a replacement of its actual PostgreSQL evidence with SQLite results.

## External dependencies and production prerequisites

- Trusted event providers must authenticate negotiation/payment source identity,
  exact cycle/claim/line ownership, evidence access, reversal/correction handling
  and current source-completeness attestations. There is no canonical negotiation
  or payment event feed implemented by PY-08 and no cycle existence inferred from
  an arbitrary requested cycle identifier.
- Regulatory owners must approve applicable rules, event/effective-date bases,
  exceptions, jurisdiction/scope and versions. Trusted approvers/reviewers,
  reviewed archived source bytes/hashes and authenticated release manifests must
  be supplied externally. Code approval metadata alone is insufficient. No rule
  in a synthetic test is authorized for production.
- Calendar owners must verify holiday/weekend definitions, jurisdiction, complete
  effective coverage, timezone and version; supply reviewed provenance and renew
  coverage/releases. Timezone database distribution is an operational dependency.
- Deployment requires an approved target and migration plan, independently
  managed runtime credentials/grants, trusted IdP configuration, schema ownership
  and least-privilege review coordinated with PY-07. Existing PY-07 role-script
  guards must not be weakened. Current PY-08 online migration tooling refuses the
  shared development database; this stage does not implement a rollout exception.
- Consumers must explicitly adopt governed assessments, protected monitoring and
  scope-aware providers. Automatic source refresh, reassessment scheduling,
  notifications and frontend adoption remain production integrations. Read-only
  monitoring is not evidence of continuing compliance after its retained snapshot.
- Operations must provide review ownership/escalation, access/retention controls,
  sensitive-data-safe logging and external administrative audit. Digests prove
  snapshot consistency, not signatures or external source authenticity. Privileged
  database owners can disable triggers; external controls remain necessary.

## Change scope and handoff

Stage 6 adds `backend/tests/test_py08_end_to_end.py` and this report. Existing
uncommitted PY-07/PY-08 work is preserved. No agent, endpoint, schema, migration,
production configuration or infrastructure changes are needed for these scenarios.
No confirmed PY-08 product defect was found by the new end-to-end tests.

Next agent: begin an explicitly scoped production-readiness/dependency review
with regulatory, source-data, calendar and deployment owners. Use the current
repository contracts and Stage 5C evidence; do not restart infrastructure or
activate rules as part of development closure. Git staging/commit and deployment
each require their own explicit user authorization.
