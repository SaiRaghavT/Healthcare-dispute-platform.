# PY-15 development handoff

Branch: `feature/pre-idr-payer-engine`. Verification date: 2026-12-02.

Development is GO for the verified PY-15 scope through Stage 6. Stage 5B has 53 distinct passing
cases, and all 12 Stage 6 end-to-end cases pass after commit-clock and replay hardening.
The complete disjoint backend result is 2,364 passed, 133 skipped, zero failures and zero errors.
Production is NO-GO: production negotiation registries remain empty, deployment providers
and operational approvals are external prerequisites, and live PostgreSQL enforcement is unverified.
This is not a claim of complete platform PRD conformance.

## Completed functionality

`run_py15` and the existing orchestrator retain their legacy contracts. Additive opt-in paths provide:

- `run_scoped_py15`: SELECT-only canonical active payer/provider ownership, dispute and composite
  claim/line/cycle scope; six authenticated upstream envelopes for PY-05/07/08/11/12/13;
  current provider identity, evidence visibility, freshness, versions, snapshot integrity and currency checks.
  The governed PY-13 handling tier must agree with its retained snapshot and the same five upstream
  assessments supplied to PY-15. Provider and evidence authority are checked again after evaluation.
- `run_governed_py15`: DRAFT, PENDING_APPROVAL, APPROVED and RETIRED bundles; separate owner,
  checker and releaser; reviewed HTTPS source hashes; effective dates and timezone; payer,
  plan/jurisdiction and handling-tier applicability; overlap, supersession and retirement controls.
  Immutable tagged evaluation snapshots support digest validation and deterministic calculation replay.
- Protected `/api/v1/py15` assessment, session, round, offer, counteroffer, concession, independent human
  decision, communication-reference, outcome and audit endpoints, including typed history filters.
  JWT verification reuses the existing strict protected-agent issuer/audience/key/algorithm verifier.
  Actual capabilities come from current PY-15 payer/member/cycle grants, never JWT role claims.
- Eleven additive PY-15-owned tables: grants, policy bundles, releases, assessments, scope members,
  evaluation snapshots, assessment heads, negotiation sessions, negotiation events, idempotency and audit.
  Money remains exact Decimal in tagged snapshots and JSON strings; no fixed-scale database column truncates it.
- Current financial authority and evidence are revalidated before human approval and at commit boundaries.
  Each session event retains its fresh authority evaluation. Independent decisions bind the exact target
  event and current revision. CAS and idempotency prevent stale or duplicate writes; transaction failure
  rolls back events, heads, evaluation snapshots, receipts and audit together.

Communication events describe drafts or human-reported activity. Outcomes describe human observations.
Neither submits an offer, sends a message, settles a dispute, transfers payment or initiates IDR.
Legacy response flags and operational event flags continue to deny autonomous execution.

## Stage verification record

| Stage | Decision and actual focused results |
| --- | --- |
| 2 | Existing safety remediation preserved; all 105 existing PY-15 cases pass in the current compatibility partition. |
| 3 | GO. Initial 40 integration cases passed before Stage 4. Provider-role and reattested PY-13 hardening increased the final verified count to 45. |
| 4 | GO. Initial 17 governance cases passed before Stage 5A. Final supersession and rewritten-output replay regression increases the verified count to 18. |
| 5A | GO. 15 offline API-contract, independent-role, paired-CAS and exact-money cases passed before Stage 5B. |
| 5B | GO. 42 protected API cases and 11 disposable SQLite/offline PostgreSQL migration cases passed, zero remaining failures. |
| 5C | DEFERRED. No PostgreSQL cluster was started or modified and no live migration was executed. |
| 6 | GO for the verified journey and adversarial scope. All 12 cases passed again after commit-clock and replay hardening. |

Confirmed implementation defects corrected during development include session/event parent insertion
ordering, flushing transactional PY-15 writes before the SELECT-only evidence recheck, registry-history
replay digest reconstruction, and attempted redefinition of an already published approved policy version.
The published-version regression permits normal reuse and verifies complete rollback of a changed version.
Late expiry regressions exposed reuse of the initial request clock at commit and an assessment-replay
path that could return an old strategy after upstream expiry. Both were corrected: commit/replay checks
use a current trusted clock, current grants/evidence/policy/providers, pin and applicability expiry,
and the policy date boundary; read results reauthorize after verification. Assessment replay also
requires unchanged authoritative scope, selected policy, canonical records and upstream assessments,
and rechecks access to the original evidence. Four additional regression cases pass.
Synthetic fixture shape/digest issues were also corrected; none were treated as production policy approval.

## Exact test accounting

Counts use distinct pytest node IDs. Repeated storage checks and targeted recovery runs are counted once.
The earlier unavailable task IDs are not used as verification evidence.

| Disjoint partition | Passed | Skipped | Failed | Errors |
| --- | ---: | ---: | ---: | ---: |
| Legacy PY-15, PY-16 and orchestrator | 148 | 0 | 0 | 0 |
| PY-15 scoped integration and governance | 63 | 0 | 0 | 0 |
| Stage 5A contracts | 15 | 0 | 0 | 0 |
| Stage 5B API and storage | 53 | 0 | 0 | 0 |
| Stage 6 journey and adversarial cases | 12 | 0 | 0 | 0 |
| Remaining backend | 2,073 | 133 | 0 | 0 |
| **Total** | **2,364** | **133** | **0** | **0** |

The final collection contains 2,497 cases across 77 files. Stage 5B's final API report contains
40 cases, supplemented by the isolated read-expiry and assessment-replay regressions, plus 11
storage cases. Repeated positive replay and policy-version cases are counted once. Stage 6's
final complete 12-case report supersedes the earlier 9-case and 3-case reports.
Collection-only manifest generation did not rerun successful suites. Generated UUID literals in
parameter IDs were normalized for coverage matching, preserving case multiplicity.

[PY15_VERIFICATION_RESULTS.json](PY15_VERIFICATION_RESULTS.json) retains report hashes, source-file
hashes, observed focused summaries, per-file counts, coverage reconciliation and every skipped test ID.
The aggregate covers the full collection; two repeated XML cases were excluded from the total.

All skips are live PostgreSQL cases deferred by instruction:

| Module | Skipped |
| --- | ---: |
| test_py07_canonical_migrations | 1 |
| test_py07_postgres_authorization | 15 |
| test_py07_restored_clone | 12 |
| test_py07_safe_locking | 24 |
| test_py08_postgres_runtime | 46 |
| test_py11_postgres_runtime | 35 |
| **Total** | **133** |

Observed warnings are dependency deprecation and serializer warnings in intentional tamper tests;
none are a failing test or collection error. Earlier reproduction failures were fixed and the
affected cases rerun; they are not counted as unresolved failures.

Stage 6 verifies canonical and all six upstream inputs, strategy and financial authority, protected
session/round creation, exact offers and counteroffers, concession limits, two independent approvals,
communication history, human-reported outcome, audit retrieval and downstream PY-16. Adversarial
checks cover other-payer grants, stale approval revisions, duplicate idempotency keys, concurrent
checkers, missing/revoked/expired authority, API precision, audit tampering, rollback and same-key recovery.
The protected API suite additionally verifies expired and insufficient financial authority, role/member/cycle
isolation, immutable SQL guards and tampering after removal of database guards.

## PRD traceability

The original editable PRD is not present in the checkout, source archive or connected document sessions.
Mappings below use existing repository requirement excerpts in
[the PY-12 handoff](PY12_DEVELOPMENT_HANDOFF.md), [the PY-13 handoff](PY13_DEVELOPMENT_HANDOFF.md)
and PY-15 README. The exact wording of FR-023 and FR-024 was requested but is unavailable.
Related functionality is not sufficient evidence to mark an unknown requirement fulfilled.

| Requirement | Verification and status |
| --- | --- |
| FR-023 | UNVERIFIED. Exact requirement wording is unavailable; no coverage or compliance claim is made. |
| FR-024 | UNVERIFIED. Exact requirement wording is unavailable; no coverage or compliance claim is made. |
| FR-026 | Implemented as PY-15 integration: authenticated governed PY-13 HandlingTier is consumed without equating it with urgency. Scope, digest, upstream dependency and tier-tampering tests pass. Tier computation and actual approved tier policies remain owned by PY-13. |
| FR-027 | Integrated: protected PY-12 exposure and scenario outputs are preserved without recalculation, and exact offer/concession bounds use approved authority and exposure. PY-12 owns calculation correctness; approved real-world financial inputs remain external prerequisites. |
| FR-028 | Externally blocked for production prediction delivery. Only approved/model-eligible PY-12 prediction metadata can be retained; no probability or award model is implemented or activated here. End-to-end tests verify explicit UNAVAILABLE when absent. |
| FR-029 | Partial. Existing prediction confidence/interval, factors, similar-case references, completeness-related findings, version and limitations are retained when supplied. No fabricated predictions, similar-case retrieval, model validation or presentation layer is delivered. |
| FR-030 | Implemented within PY-15: governed strategy, authority-bounded offers, counteroffers, concessions, human decisions, communications and outcomes. Tests enforce independent approval and no automatic execution. Actual production policies remain inactive. |
| FR-031 | Implemented within PY-15: no autonomous offer submission, denial, settlement, payment or IDR filing. Human approval and human-reported outcomes do not authorize downstream submission; the PY-16 journey test verifies this boundary. |
| FR-043 | Partial platform coverage. PY-15 supplies versioned effective-dated strategy, counteroffer, concession and authority policies and handling-tier applicability. It does not deliver the platform-wide forms, fees, calendars, queues or playbook registry. |
| FR-044 | Partial platform coverage. Independent maker/checker/releaser, source hashes/citations, effective dates, version immutability, supersession and tests are implemented. Signed test-evidence/change-control workflow and an approved production rollback/release procedure remain operational prerequisites; migration downgrade is not configuration rollback approval. |
| FR-047 | Partial platform coverage. Negotiation evaluations, policies, releases, decisions, communication observations, outcomes, receipts and audit are immutable and SQLite-tested. Actual evidence WORM storage, model/executed submission/payment audit, grant-provisioning audit outside this API, retention policy and live PostgreSQL enforcement remain external or unverified. |

## Files in the overall working tree

PY-15 agent directory `backend/app/modules/payer_preidr/agents/py15_negotiation_strategy/`:
`__init__.py`, `canonical_adapter.py`, `integration_schemas.py`, `scoped_integration.py`,
`governance_schemas.py`, `governance_service.py`, `README.md`, and `STAGE5A_PERSISTENCE_DESIGN.md`.
Earlier Stage 2 changes in `graph.py`, `rules.py`, `schemas.py` and `service.py` are preserved.

Protected application files under `backend/app/modules/payer_preidr/`:
`py15_api.py`, `py15_api_schemas.py`, `py15_db.py`, `py15_security.py`, `py15_providers.py`,
`py15_persistence_models.py`, `py15_persistence_service.py`; additive changes to `config.py`
and `main.py` register the optional dedicated URL and protected app mount.

Migration files: `backend/alembic_py15.ini`, `backend/migrations_py15/env.py`,
`backend/migrations_py15/versions/20261202_01_py15_storage.py`.

Tests under `backend/tests/`: `test_py15_scoped_integration.py`, `test_py15_rule_governance.py`,
`test_py15_stage5a_contracts.py`, `test_py15_storage_migrations.py`, `test_py15_protected_api.py`,
`test_py15_end_to_end.py`. Earlier `test_py15_safety_remediation.py` is preserved; the existing
`test_py15_negotiation_strategy.py` is exercised without changes.
Verification artifacts: `docs/PY15_DEVELOPMENT_HANDOFF.md` and `docs/PY15_VERIFICATION_RESULTS.json`.

No PY-11/PY-12/PY-13 implementation, migration or existing handoff was changed by this work.
Other uncommitted files, source archive, database dump and earlier verification artifacts were preserved.

## Deferred verification and operational approvals

Live PostgreSQL Stage 5C is DEFERRED. Offline compilation and disposable SQLite tests do not establish
PostgreSQL trigger behavior, privileges, advisory locks, concurrency or deployment readiness.
The migration entry point refuses online PostgreSQL execution. Verification explicitly skips live
PostgreSQL fixtures and blocks SQLAlchemy PostgreSQL connections.

Production prerequisites are independent business/regulatory approval of negotiation rules and financial
authority, reviewed sources, authorized payer/plan/jurisdiction and tier applicability, independent
release authority, approved JWT/key management, least-privilege database roles and grant provisioning,
real current canonical/upstream/evidence/policy providers, retention/backup controls, and separately
authorized isolated PostgreSQL verification. Prediction use additionally requires an approved eligible
model and validation evidence. Missing providers and missing dedicated PY-15 storage fail closed.
Current grants require trusted operational provisioning; no client-facing grant-management endpoint
is supplied here. Human decisions remain in protected session history and do not mutate the legacy
assessment or automatically satisfy PY-16 evidence/approval dimensions. The consuming workflow must
explicitly resolve those current decisions; the orchestrator does not automatically adopt the opt-in path.

No changes were made to `backend/.env` or shared PostgreSQL. No commit, push or deployment occurred.
Final `git diff --check` passed. Static parsing and whitespace checks also passed for new task files,
which ordinary `git diff --check` does not include while they remain untracked.

Development decision: GO for the verified PY-15 implementation scope through Stage 6.
Full PRD acceptance remains pending FR-023/FR-024 wording and the explicit partial/external requirements above.
Production decision: NO-GO.
