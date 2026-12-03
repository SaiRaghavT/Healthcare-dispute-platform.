# PY-16 design

## Architecture and data flow

The public entry point validates a `PY16Request` and `PY16Config`, then invokes a side-effect-free LangGraph. Its nodes validate the request/configuration and inspect upstream results, evidence, approvals, and readiness policy to build a typed response. Deterministic mapping and aggregation are in `service.py`; approved rule filtering is in `rules.py`. No database, network, LLM, document, or workflow calls are made.

Inputs use existing response contracts directly: PY-05 `QPAValidationOutput` from `qpa_schemas`; PY-07 `EligibilityAssessmentResponse`; PY-08 `DeadlineAssessmentResponse`; PY-11 `BatchAssessmentResponse`; PY-12 `FinancialAssessmentResponse`; PY-13 `TriageAssessmentResponse`; and PY-15 `NegotiationAssessmentResponse`. Missing values are optional at request level and become explicit unknown dimension assessments. Nested malformed contracts fail validation into a safe unknown response.

## Dimension mappings

- **QPA:** PY-05 `status`, findings, evidence references, and human-review flag. `pass/fail/unknown/conflict` remain distinct; PY-05's data-quality scope is preserved.
- **Eligibility:** PY-07 `assessment_status`, missing/conflicting information, and human-review flag. Potential eligibility is never recomputed.
- **Deadline:** PY-08 overall status plus each `DeadlineResult.status`, missing/conflicting event data, explanation, risk flags, and review flag. Overdue maps to readiness failure; approaching/due maps to review; no deadline is calculated here.
- **Batching:** PY-11 overall status, conflict/incompatibility findings, missing information, unassigned items, and review flag. Proposed groups remain proposals.
- **Financial:** PY-12 status, currency, missing information, warnings, and review flag; its amounts and scenarios remain in the typed audit context and are not recalculated.
- **Triage:** PY-13 priority status, escalation, review, and missing information. Score and priority are not recomputed.
- **Negotiation:** PY-15 strategy details remain in audit context, but cannot establish completion. `negotiation_completion_unverified` is explicit; the dimension remains unknown or review-required. PY-15 approval/execution state is not changed, and no comparison against an impossible `APPROVED` assessment status is used.
- **Evidence:** only caller-supplied evidence records and the active rule’s required evidence types are assessed. A reference is not a verification assertion.
- **Approval:** only caller-supplied approval records are considered. Missing/pending records and caller-reported approvals without trusted authority verification remain review-required. Future approvals, duplicate IDs and contradictory approval metadata fail validation.

Each source result retains its own raw status in `upstream_agent_statuses` and `DimensionAssessment.source_status`; normalized readiness statuses are separate. The response audit snapshot includes upstream assessment IDs/statuses, supplied evidence and approvals, case metadata, and the selected policy rule. Applicable policy ID, version, approval status, and ruleset/software versions are also returned.

## Aggregation precedence

All nine existing checklist dimensions must be retained by the selected rule. Empty, incomplete and duplicate requirement lists are rejected. Caller `case_metadata.dimension_applicability` grants no exemption; no governed exemption support exists at Stage 2. Status precedence is:

1. `BLOCKED` when a required dimension in configured `critical_blocker_dimensions` is `FAIL` or `CONFLICT`.
2. `CONFLICT` when any other required dimension is conflicting.
3. `NOT_READY` for a known failed required condition.
4. `UNKNOWN` for missing/unknown required inputs or when no single active approved rule exists.
5. `READY_FOR_HUMAN_REVIEW` when known requirements have no failure/conflict but review or mandatory approval remains.
6. `READY_FOR_NEXT_STAGE` only when all configured requirements pass without pending review/approval.

Thus missing upstream results never pass, unknown does not become fail, and human review remains distinct from technical status. With no policy or overlapping active policies, readiness cannot be ready. A proposed batch, negotiation strategy, or ready status never becomes an authorization.

Source summaries are checked against nested details before aggregation. PY-07 eligibility booleans/findings/rule evaluations, PY-08 missing/conflicting/invalid events and nested review flags, PY-11 duplicate/overlapping membership and unresolved members, and PY-13 unsupported statuses or missing information cannot silently pass. Upstream validation errors become missing requirements while exact raw statuses and assessment identifiers are preserved. Typed request/config instances are reconstructed before assessment, including nested instances, so mutation cannot bypass validation.

Deadline consistency uses retained due dates/day-count facts and the date of the supplied assessment timestamp, not an invented legal window or governing timezone. Trusted evaluation clocks and source freshness remain future integration work.

The pure aggregation function retains all six statuses, including `READY_FOR_NEXT_STAGE`. The Stage 2 public path cannot reach that final status because a legacy PY-15 strategy is not verified negotiation completion. Positive public-path fixtures therefore expect review-required readiness. This is the explicit safe boundary pending Stage 3, not permission to waive negotiation.

Corrective actions derive only from findings and supplied PY-13/PY-15 action guidance. Required approval IDs configured by policy remain pending when their records are absent. Action order puts configured critical blockers first, then deadline, eligibility/evidence, financial/batching, negotiation/approval, and other items. No deadlines or actions are synthesized beyond these rule and finding mappings.

## Governance and exception handling

Rules require `enabled=true` and `approval_status=approved`; production approvals require approver and timestamp. Fixture rules need explicit test opt-in. Default configuration has no active production rules. Invalid requests/configurations and unexpected service errors return a typed `UNKNOWN` response with no readiness recommendation. The graph exposes no action-taking capability.

## Integration boundaries

The existing orchestrator injects its typed upstream response snapshots into PY-16, preserves identity/correlation metadata and returns the readiness response. It does not provide authenticated upstream envelopes or protected PY-15 outcome history. Future governed integration must preserve provenance and handle payer/member/cycle scope, freshness, revocation, dependencies, evidence visibility and approval identity validation. These capabilities are not implemented here. Legal/compliance owners must define and approve any production readiness criteria.
