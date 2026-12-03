# PY-16 IDR Readiness Agent

PY-16 is standalone, deterministic decision support that consolidates the supplied PY-05, PY-07, PY-08, PY-11, PY-12, PY-13, and PY-15 outputs. It describes what is present, missing, conflicting, or requires review, and produces findings and corrective actions. It does not decide legal eligibility, recalculate deadlines or triage, verify evidence, authorize a batch, approve a settlement, or submit a dispute.

## Invocation

```python
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16

result = run_py16(
    {"dispute_id": "case-123", "py05_qpa_result": qpa_result},
    config=None,
)
```

Pass actual upstream response objects or dictionaries matching those response models. Omitted results remain explicitly `UNKNOWN`; malformed nested results produce a safe validation response. The standalone `run_py16(payload, config=None)` entry point executes the LangGraph without the payer orchestrator.

## Inputs and outputs

The request accepts a dispute identifier, optional assessment/correlation metadata, typed upstream outputs, evidence records, required approval records, and case metadata. `case_metadata.dimension_applicability` is retained for audit only and grants no exemption. Stage 2 has no trusted applicability resolver or governed exemption rules, so all nine existing checklist dimensions remain mandatory. Governed applicability support is deferred. Evidence records distinguish available, unavailable, and conflicting items. A reference is not evidence verification.

The response includes an overall status, each dimension’s status and source status, upstream assessment IDs, findings, blockers, missing requirements, conflicts, human-review and pending-approval lists, ordered corrective actions, evidence summary, applicable rule/version, and an audit input snapshot. It always states that it is not legal determination or IDR submission authorization.

Overall statuses:

- `BLOCKED`: an active policy marks an unmet or conflicting dimension as a critical blocker.
- `CONFLICT`: an unresolved conflict exists in a required dimension.
- `NOT_READY`: known required information or conditions fail.
- `UNKNOWN`: required inputs or a single active approved policy are unavailable.
- `READY_FOR_HUMAN_REVIEW`: configured dimensions are known with no failure/conflict, but human review or required approval remains.
- `READY_FOR_NEXT_STAGE`: every configured required dimension passes and there are no unresolved review or mandatory approval requirements. This does not authorize an IDR filing.

Dimension statuses remain `PASS`, `FAIL`, `UNKNOWN`, `CONFLICT`, `NOT_APPLICABLE`, and `REQUIRES_REVIEW` for response compatibility. Stage 2 does not emit `NOT_APPLICABLE`; an unverified exemption cannot satisfy a mandatory dimension.

## Configuration and governance

Production rules are inactive by default. A rule participates only when enabled and approved; fixture-only rules also require `allow_test_fixtures=true`. Exactly one active approved rule is required to reach either ready status. Configure required dimensions, critical blocker dimensions, required evidence types, and required approval IDs. No regulatory requirement is embedded as an active rule.

Stage 2 rejects empty, incomplete or duplicate `required_dimensions` and duplicate/blank requirement identifiers. Every rule must retain all nine existing dimensions; evidence and approvals cannot be removed from aggregation. Critical blocker dimensions remain policy-selected from that checklist. Future-dated policy approvals do not activate a rule.

## Stage 2 safety boundary

Nested findings, rule evaluations, deadline events/review requirements, batch membership and triage details can override a passing summary. Validation errors and missing information remain unknown; conflicts remain conflicts; known failures remain failures under aggregation precedence. Raw upstream statuses and assessment IDs remain separate from normalized readiness statuses.

Deadline checks compare supplied facts and the supplied assessment timestamp's date, without deriving a legal deadline or calendar. An actionable deadline result with no supplied due date remains unknown. Negative/inconsistent day counts and contradictory on-track/approaching/due/overdue date pairs require reconciliation. Nested financial scenario statuses, missing information and currency contradictions also participate in readiness.

Approval IDs must be unique. Approved records require an approver and aware timestamp no later than the assessment. Non-approved records cannot carry approval metadata. Caller-reported approved records remain review-required because identity/authority verification is not integrated.

PY-15's legacy response is strategy support and always retains its existing non-authorization flags. It cannot establish negotiation completion or provide protected recorded outcomes. PY-16 explicitly reports `negotiation_completion_unverified`, preserving unknown or review-required readiness. Thus `READY_FOR_NEXT_STAGE` remains in the response/aggregation contract but is not reachable from this Stage 2 legacy path. Pure aggregation tests cover that status without fabricating a negotiation outcome.

`backend/tests/test_py16_safety_remediation.py` covers the nine audited defect categories, all status precedence levels, typed-model mutation, positive review-required cases and orchestrator identity preservation. The initial pre-fix run reproduced 62 failures with 3 passing controls. Canonical scope, authenticated providers, freshness/revocation checks, governed policies, protected outcome integration, API and persistence remain deferred.

## Stage 2 verification — 3 December 2026

Development decision: **GO for the verified Stage 2 safety scope**. No confirmed Stage 2 safety defect remains in that scope. Stage 3 has not begun; this decision does not establish production readiness or full PRD acceptance.

The completed full `backend/tests` run collected 2,592 cases: **2,459 passed, 133 skipped, zero failures, zero errors**, exit code 0, with 13 warnings in 616.20 seconds. This includes 95 new PY-16 safety cases, all 27 existing PY-16 cases, 248 PY-15 cases, 16 orchestrator cases and all available upstream/backend regressions. Earlier focused runs are not added to these totals. Additional nested financial/deadline cases were reproduced as eight failing tests before their fixes.

The 133 skips are live PostgreSQL cases: PY-07 canonical migration (1), authorization (15), restored clone (12), locking (24), PY-08 runtime (46), and PY-11 runtime (35). Verification blocked SQLAlchemy PostgreSQL connections, cleared opt-in live-test manifests and disabled PostgreSQL test-cluster initialization. Disposable SQLite and offline DDL tests ran; no live PostgreSQL operation was performed.

Static AST parsing and whitespace checks passed, including the new untracked safety test file. `git diff --check` passed. Application edits are restricted to PY-16; PY-05 through PY-15, the orchestrator implementation, APIs, migrations and `backend/.env` were not changed. No commit, push, deployment or external submission occurred.

## Limitations

PY-16 consumes snapshots supplied by callers. It does not query upstream agents, reconcile event histories, retrieve documents, verify approval signatures, detect every cross-agent contradiction automatically, determine legal applicability, or perform workflow actions. The caller remains responsible for supplying current and correctly correlated results. Human owners must approve policy, resolve findings, and authorize any next-stage action.
