# PY-12 Stage 6 development verification and handoff

Date: 1 December 2026. Scope: synthetic application verification through Stage 5B.
Live PostgreSQL Stage 5C is **DEFERRED**, not passed. No production rollout,
shared database operation, production rule activation, commit or push is included.

## Decision

Development decision: **GO for the verified PY-12 development scope**. No
confirmed application defect remains after the Stage 6 correction. This decision covers
the deterministic financial agent and opt-in protected workflow. It does not mean
full delivery of the payer PRD or production readiness. Production is **NO-GO**
until the prerequisites below are satisfied.

## Verified execution path

1. The protected `/api/v1/py12` application authenticates JWTs and checks current
   payer/dispute/claim/line/cycle grants. Authorization precedes canonical reads
   and evaluation; unauthorized assessment/review history remains concealed.
2. `canonical_adapter.read_canonical_financial_records` performs SELECT-only
   ownership and reconciliation reads. `_default_request_from_canonical` retains
   aggregate `paid_amount` as a summary, never as an initial-payment event.
3. A server-owned `FinancialRuntimeProvider` supplies payment-event evidence,
   typed PY-05/PY-07/PY-08/PY-11 assessments, identity/version/digest/freshness
   pins, rule releases, source attestations and applicability evidence. HTTP
   request bodies cannot supply this authority.
4. `assess_financial_exposure_op` invokes `run_governed_py12` after authorization
   and ownership validation. It rechecks runtime, canonical data, grants and
   evidence before writing. Missing rules produce UNKNOWN; stale upstream pins
   are rejected; unresolved or contradictory upstream evidence cannot approve a
   calculation or an action.
5. Decimal calculations retain payment differences, signed adjustments,
   incremental/lifetime exposure, settlement, IDR, reprocessing and closure
   scenarios, explicit costs and governed interest assumptions. Missing fees,
   rates or events remain unavailable; omission never means zero.
6. A transaction retains the assessment, members, pins, selected bundle/release,
   immutable replayable evaluation snapshot, assessment head, idempotency record
   and audit event. `prepare_review=True` returns a stable `review_id`.
7. Independent reviewers use bound assessment/snapshot identities and CAS
   revisions. `mutate_review_op` validates stored snapshots and current evidence
   again at the final transition boundary. Completion records a disposition;
   it cannot change financial results, approve a rule or authorize a payment.
8. The persisted `FinancialAssessmentView.assessment` validates as the actual
   `FinancialAssessmentResponse` consumed by PY-13, PY-15 and PY-16. The new
   integration test passes that object to all three agents unchanged.

The six routes remain assessment create/list/read and review create/read/
transition. The twelve `pre_idr_payer.py12_*` tables remain access grants, rule
bundles, release records, assessments, scope members, assessment pins, evaluation
snapshots, assessment heads, reviews, review revisions, audit events and
idempotency. No new route, table or migration was needed in Stage 6.

## Confirmed defect corrected in Stage 6

`canonical_adapter.prepare_canonical_financials` compared aggregate canonical
paid amounts with gross payment entries while exposure evaluation used payment
entries plus signed adjustments. Three regressions first reproduced the defect:

- Initial 200 + supplement 20 - reversal 20 should reconcile to canonical 200.
- Initial 180 + increase 20 should reconcile to canonical 200.
- Initial 200 - reversal 20 must conflict with canonical 200.

The comparison now uses the same signed net history as financial exposure.
Canonical claim-adjustment summaries are still separate; they are never converted
to payment events. Adjustment-only histories still cannot establish payment.
Existing no-adjustment histories and public contracts are preserved.

The unfinished Stage 6 test had incorrect imports and attempted to acknowledge a
scenario absent from an UNKNOWN assessment. These were test-construction issues,
not application defects; tests now bind only scenarios retained in the result.

## Orchestrator trust boundary

`graph/orchestrator.py::build_payer_orchestrator_graph` intentionally runs PY-05,
PY-07, PY-08, PY-11 and legacy PY-12 in parallel, then supplies their typed outputs
to PY-13 -> PY-15 -> PY-16. PY-12 therefore does **not** automatically consume
the upstream results produced by that same fan-out. Legacy input dictionaries
are not protected assessment envelopes or trusted pins.

This is a documented operational limitation, not a failed promise of the opt-in
governed contract. Stage 3/5B explicitly preserve legacy orchestration and prohibit
automatic governed adoption. The tested protected provider path supplies current
stored upstream context independently. Reordering legacy nodes alone would not
provide authentication, canonical ownership, evidence visibility or trusted
release bindings. No orchestrator change was necessary for this development
scope, and its trust model and outputs were preserved.

A future operational orchestrator integration must explicitly select the
protected/governed path with a server-owned authenticated context, obtain pinned
upstream assessments, enforce authorization, and retain the protected response.
It must never promote raw legacy results into approved financial evidence.

## PRD traceability

Source: **Pre_IDR_Engine_for_Payer_Editable_PRD (1).docx**, version 1.0,
30 October 2026. The operator supplied the exact requirements in the Stage 6
conversation; the original document is not present in this checkout. These are
product requirements, not independent legal or regulatory authority.

Statuses describe the full quoted criterion, distinguishing PY-12 contributions
from cross-agent/platform work. Related code alone is not full compliance.

| Requirement and exact supplied wording | Status | Evidence and remaining scope |
|---|---|---|
| **FR-027 — Must:** Calculate scenario exposure including payment difference, settlement, fees, operating cost, timing and applicable interest/penalty. | **Implemented** for deterministic PY-12 calculation capability | `service.assess_financial_exposure`, `ScenarioInput`, `governance_service.run_governed_py12`; safety/governance/E2E tests verify arithmetic, payment evidence and unavailable assumptions. Approved source-backed fees/rates and actual operating/timing inputs remain external prerequisites; no predictive timing model or regulatory rates are invented. |
| **FR-028 — Should:** Estimate win/loss probability and award range only for model-eligible cases. | **Externally Blocked** | `PredictionInput` and `service.assess_financial_exposure` retain externally supplied eligible/approved predictions with review. There is no deployed or authenticated eligible predictive model, model validation dataset or inference integration. Caller labels in the legacy calculator are not model approval authority. |
| **FR-029 — Must:** Show confidence/interval, top factors, similar cases, completeness, model version and limitations. | **Partially Implemented** | `PredictionInput` retains interval/factors/similar-case references/model version/limitations; results retain missing information, traces and limitations. No model-derived values, calibrated intervals, similar-case retrieval or full model-quality/completeness presentation is delivered. Trusted model governance and a consuming presentation layer remain required. |
| **FR-031 — Must:** Prohibit auto-denial, auto-settlement, auto-submission or auto-payment based solely on prediction. | **Implemented** within PY-12 | Calculation/review responses explicitly deny action authorization; protected APIs have no settlement, payment, denial or submission operation. E2E tests retain these boundaries through review and downstream consumption. Platform-wide action authorization remains the responsibility of action services. |
| **FR-034 — Must:** Track administrative and IDRE fees, invoices, due dates, payment and proof. | **Partially Implemented** | Governed administrative/IDRE fee calculation, allocation, references and immutable retention exist. Invoice lifecycle, fee due-date monitoring, payment execution and payment-proof collection/reconciliation are not implemented by PY-12. Require authoritative fee/invoice/payment services and deadline integration. |
| **FR-037 — Must:** Reconcile award, prior payment, additional payment/recoupment, fee, due date and closure. | **Partially Implemented** | Canonical award/payment-status context, signed event reconciliation, reprocessing/recoupment and scenario fee calculations exist (`canonical_adapter`, `service`, scoped tests). Aggregate paid values cannot stand in for event evidence. Authoritative award/payment feeds, operational due-date reconciliation, actual closure workflow and settlement accounting remain external/cross-agent work. |
| **FR-043 — Must:** Maintain effective-dated rules, forms, fees, calendars, batching, authority, thresholds, queues and playbooks. | **Partially Implemented** | PY-12 owns versioned financial bundles, fee/rate scope and effective dates. PY-07/PY-08/PY-11 provide separate eligibility/deadline/calendar/batching contracts; integration does not establish a complete common registry. Forms, authority, operational queues and playbooks are outside this agent's delivered scope. |
| **FR-044 — Must:** Require maker-checker approval, tests, source citation, effective date and rollback for configuration changes. | **Partially Implemented** | Financial bundle lifecycle, separate owner/approver/releaser checks, source hashes, effective dates, supersession/retirement and automated governance tests exist. Human assessment review is separate from configuration approval. A production configuration change service binding signed test evidence and a reviewed configuration rollback/release procedure is not delivered; migration downgrade is not configuration rollback approval. |
| **FR-047 — Must:** Maintain immutable evidence, rule, model, decision, communication, submission and payment audit. | **Partially Implemented** | Immutable financial assessment/evaluation/rule/release/pin/review history and grant-change audit are implemented and SQLite-tested. This does not deliver immutable external source storage or platform-wide model, communication, submission and executed-payment audit. PostgreSQL enforcement, retention and operational tamper controls remain unverified. |

## Verification evidence

- New Stage 6 E2E/regression tests: **12 passed**, zero failures.
- Focused PY-12/upstream/downstream/protected API/orchestrator suite: **589 passed**,
  zero failures or skips. This overlaps the E2E and full backend suites; counts
  must not be added together.
- Available backend suite: **2,027 passed, 133 skipped, zero failures**. No modules
  were excluded and no tests were deselected. The existing Starlette/AnyIO
  deprecation warning remains (one warning).
- Offline migration validation: part of `test_py12_storage_migrations.py`; checks
  SQLite upgrade/downgrade/re-upgrade, model drift, canonical preservation and
  PostgreSQL SQL generation. No online PostgreSQL connection is allowed by the
  current migration environment.
- `git diff --check`: passed; Stage 6 untracked-file whitespace and handoff link
  checks also passed after completing this report.

The E2E tests add typed provider-to-API persistence coverage, synthetic payment
and recoupment reconciliation, stable automatic review/retry, downstream response
compatibility, missing/stale/conflicting pins, payment-evidence revocation across
read/retry/completion, and immutable UNKNOWN findings after acknowledgement.
Existing regressions cover cross-dispute ownership, JWT/capability denial,
grant create/modify/revoke/expiry audit, immutable SQL rows, corrupt snapshot
rejection, maker-checker separation, concurrent CAS/idempotency and injected
assessment/audit/review/commit failures with atomic rollback.

All data and approval/release fixtures are synthetic. Production rule registries
and default rules remain empty. Test-process opt-in PostgreSQL manifests are
removed and the legacy auto-start fixture is directed to a nonexistent binary
directory. These process-local test guards do not edit `.env` or production
routing. Skips are not passes and are not live database verification.

To reproduce the available backend run from the repository root in PowerShell:

```powershell
$env:PYTHONPATH = 'backend'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PY07_TEST_PG_BIN = 'C:\__PY07_POSTGRES_DISABLED_FOR_OFFLINE_TESTS__'
if (Test-Path -LiteralPath $env:PY07_TEST_PG_BIN) { throw 'Offline guard path exists' }
Remove-Item Env:PY08_STAGE5C_MANIFEST,Env:PY11_STAGE5C_EXECUTE,Env:PY07_RESTORED_CLONE_MANIFEST,Env:PY07_AUTHZ_CLONE_MANIFEST -ErrorAction SilentlyContinue
& .venv311/Scripts/python.exe -m pytest backend/tests -q -p no:cacheprovider --tb=short
```

The focused 589-test selection comprises all `test_py12*.py` modules plus
PY-13/PY-15/PY-16, the payer orchestrator, PY-07/PY-08/PY-11 protected APIs,
PY-07 source adapters, PY-08 event lifecycle, PY-11 scoped integration and
PY-05 QPA result assembly.

## Deferred PostgreSQL verification

Stage 5C remains **DEFERRED**. SQLite and offline DDL do not establish PostgreSQL
runtime safety. A separately authorized isolated target and verified isolation
evidence are required before preparing/enabling a verified online migration path.
Do not use the shared database or PY-11's deferred evidence as a substitute.

Outstanding checks include twelve-table migration execution, canonical composite
FKs/indexes/constraints and separate Alembic ledger; PostgreSQL trigger/function
execution and restricted-role privileges; READ COMMITTED/advisory-lock behavior;
concurrent head/review/grant changes; raw SQL immutability/truncate denial; atomic
rollback and audit integrity; downgrade/re-upgrade, model drift and canonical/
PY-07/PY-08/PY-11 data preservation. No live PY-12 runtime test count is claimed.

## Production NO-GO conditions and next-agent starting point

- No verified live PostgreSQL migration/least-privilege/locking/concurrency proof.
- No activated, source-backed financial rule releases, authoritative fee/rate
  sources or applicable jurisdiction/plan attestations. Empty registries must
  continue to fail closed.
- No production runtime/evidence providers, authenticated event feeds, current
  upstream assessment pins, evidence-visibility/revocation service or IdP/grant
  operational provisioning has been verified here.
- No approved eligible prediction model, calibration/explainability validation,
  full invoice/payment-proof workflow, or full cross-agent PRD delivery.
- No approved production migration, retention/backup/monitoring, configuration
  rollback or deployment/security review. Human review is not release approval.

Next agent: start with this handoff and `STAGE5A_PERSISTENCE_DESIGN.md`; retain the
Stage 5B remediation and Stage 6 regressions. Advance other payer development or
an explicitly scoped missing product capability. Resume Stage 5C only with
separate authorization and isolation evidence. Do not repeat earlier stages,
activate rules, infer financial events or silently adopt governed orchestration.
