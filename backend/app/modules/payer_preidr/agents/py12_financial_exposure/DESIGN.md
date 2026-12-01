# PY-12 design

## Architecture and workflow

`run_py12` invokes a side-effect-free LangGraph: validate request/configuration → calculate and construct response. The service is independently callable and contains no LLM arithmetic, database writes, or external calls. A compact graph is used because request validation and deterministic calculations form the complete calculation workflow; the reconciliation and scenario calculations each emit focused traces.

Stage 3 adds an opt-in server integration surface (`run_scoped_py12` in `scoped_integration.py`) backed by:
- `integration_schemas.py`: strict frozen contracts for canonical financial records, `CanonicalFinancialScope`, typed upstream context envelopes (`PY05FinancialContext`, `PY07FinancialContext`, `PY08FinancialContext`, `PY11FinancialContext`), `UpstreamFinancialPin`, `TrustedFinancialContext`, `ScopedFinancialSummary`, and `ScopedFinancialResult`.
- `canonical_adapter.py`: SELECT-only read adapter for canonical `public.*` tables (`dispute_case`, `dispute_claim`, `dispute_line_item`, `claim_adjustment`, `financial_component`, `qpa_calculation`, `qpa_benchmark_match`, `offer`, `open_negotiation`, `idr_submission`, `idr_outcome`, `document`), enforcing payer ownership, organization/visibility filtering, currency consistency, and non-invention of missing or suppressed amounts.
- `upstream_adapter.py`: pin-digest, freshness, version, scope, and evidence-visibility validation for PY-05, PY-07, PY-08, and PY-11, producing QPA comparison metrics and proposal-only batch exposure summaries.

Stage 4 adds trusted rule governance (`run_governed_py12` in `governance_service.py`) backed by `governance_schemas.py`:
- Versioned `FinancialRuleBundle` and `FinancialRuleRegistry` lifecycle (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`) with explicit `supersedes`, `retired_at`, and hash-chained `FinancialRegistryEvent` history. `PRODUCTION_FINANCIAL_REGISTRY` remains empty.
- Server-owned `TrustedFinancialGovernanceContext` enforcing `expected_registry_digest`, `canonical_scope_digest`, `released_bundle_digests`, `FinancialReleaseRecord` release identity verification, `authorized_approver_references`, `authorized_release_references`, HTTPS/SHA-256 `ArchivedSourceEvidence`, `governing_timezone`, and verified `scope_facts`.
- Fail-closed checks on caller-controlled `approved=True` flags, missing/expired/unreleased/superseded/retired bundles, altered source SHA-256 hashes, overlapping bundles or intra-bundle rules, currency/jurisdiction/payer/scope mismatches, and incomplete fee/allocation parameters.
- Explicit evidence separation (`VERIFIED_HISTORICAL_FACT`, `GOVERNED_FINANCIAL_RULE`, `ILLUSTRATIVE_SCENARIO_ASSUMPTION`, `UNAVAILABLE_OR_CONFLICTING_EVIDENCE`) and tamper-evident `FinancialEvaluationSnapshot` (`verify_financial_evaluation_replay`) preserving exact `Decimal` arithmetic (`ROUND_HALF_UP` only at output totals).

Stage 5A defines the persistence, API and human-review contracts. Stage 5B implements six protected API operations, twelve operational tables, trusted server providers, transactional assessment/review/grant writes, CAS/idempotency and immutable audit. SQLite migrations and offline PostgreSQL DDL are tested; live PostgreSQL Stage 5C remains deferred. Stage 6 verifies the synthetic protected workflow and downstream response compatibility. Canonical reconciliation compares aggregate paid amounts with verified payment entries plus signed payment adjustments; aggregate canonical adjustment summaries never become payment events.

## Contracts and data handling

Strict Pydantic v2 contracts reject extra fields, binary floats/booleans on monetary fields, naive timestamps, and invalid/non-finite/negative money. Financial amounts use `Decimal`; currency must agree across claim, entries, scenarios, and explicit costs. Entry IDs and scenario IDs must be unique. In legacy `run_py12`, upstream PY-05/07/08/11 results remain optional opaque dictionaries with no inferred conclusions. In `run_scoped_py12`, typed upstream contexts require server-supplied pins and verified evidence references.

## Formulas

- Reconciled current payment = initial payment + additional payments + signed adjustment entries (`increase`/`credit`/`add` positive; `decrease`/`debit`/`reversal` negative; `kind="payment"` forbidden on adjustments). Duplicate IDs are rejected. Negative net totals produce `CONFLICT`.
- Remaining disputed amount uses the explicitly supplied value (rounded consistently). When omitted and valid payment entries exist, it derives `max(0, disputed_amount − exact_net_payment)` without intermediate rounding and emits a review warning.
- Baseline exposure is reconciled current payment, when valid payment records exist.
- Historical payments, future incremental cost (`incremental_exposure`), and `lifetime_exposure` (`total_exposure`) are tracked distinctly. `amount_basis` defaults to `"incremental"` for `settlement`, `idr`, `withdraw_close`, and `other`, and `"total"` for `baseline` and `correct_reprocess`. `delta_vs_baseline = lifetime_exposure − baseline_exposure`.
- Explicitly declared `not_applicable_costs` are excluded without defaulting missing values to zero. Missing cost assumptions remain `UNKNOWN` and prevent a total.
- Simple interest = `principal × annual_rate × days / 365`, computed only when matched to an active, enabled, approved, currency- and rate-aligned rule in `PY12Config`. Caller-inline `RateAssumption.approved=True` without a governed rule is never treated as authorization.
- Outputs are rounded once with `ROUND_HALF_UP` under a dynamically sized `localcontext` to configured decimal places (default 2).

## Review, uncertainty, and boundaries

Incomplete inputs yield `UNKNOWN`; defined financial contradictions yield `CONFLICT` with structured `conflict_codes`; ignored rules and derived remainder produce review reasons. PY-16 evaluates PY-12 via `conflict_codes` (falling back to explicit `"conflict"` warnings) rather than treating derived-payment reconciliation wording as `CONFLICT`. The response always requires human review and denies action authorization.

## Future Governed Orchestrator Integration

`backend/app/modules/payer_preidr/graph/orchestrator.py` is intentionally unchanged in Stage 3: PY-12 still runs in the initial parallel fan-out alongside PY-05, PY-07, PY-08, and PY-11, preserving existing contracts and test behavior.

A future governed orchestrator stage will supply current upstream assessments to `run_scoped_py12` by:
1. Executing (or loading persisted, pinned heads for) PY-05, PY-07, PY-08, and PY-11 first, or running PY-12 in a second stage after joining `{PY-05, PY-07, PY-08, PY-11}`.
2. Constructing `TrustedFinancialContext(scope=..., evaluation_at=..., pins=...)` from server-verified digests, versions, expiry timestamps, and visible evidence references (`CanonicalDocument` / `BatchEvidenceProvider`).
3. Passing a read-only canonical session (or pre-read `CanonicalFinancialRecords`) and typed contexts (`py05`, `py07`, `py08`, `py11`) to `run_scoped_py12`, then forwarding `result.assessment` (`FinancialAssessmentResponse`) to PY-13, PY-15, and PY-16 without breaking their existing schemas.
