# PY-13 design

## Workflow

The LangGraph workflow validates the request and rule configuration, evaluates nine dimensions from typed context, applies an approved active policy when present, separates escalation and human-review requirements, builds deterministic next actions, and returns a typed response. The service has no external side effects, database writes, LLM calls, or authority to take action.

## Upstream adapters

PY-13 imports and validates the existing public output models directly: PY-05 `QPAValidationOutput`, PY-07 `EligibilityAssessmentResponse`, PY-08 `DeadlineAssessmentResponse`, PY-11 `BatchAssessmentResponse`, and PY-12 `FinancialAssessmentResponse`. Dispute IDs are checked for matching across compatible dispute-scoped outputs. PY-05 uses its own `claim_number`, kept separate from the caller's optional `claim_id`. No upstream field contract is inferred beyond those model definitions.

## Dimension methods

| Dimension | Basis | Method |
|---|---|---|
| Deadline urgency | PY-08 `deadline_results[].status`, `compliance_risk_flags`, and conflict fields | Worst supplied status or risk flag is categorized; no deadline is recalculated. |
| Financial exposure | PY-12 amount explicitly selected by policy (`remaining_disputed_amount` or `baseline_exposure`) | Compared with policy-supplied financial bands only when currency matches; no conversion or financial arithmetic is repeated. |
| Eligibility/pathway | PY-07 `assessment_status` | Pass/fail/unknown/conflict is carried through without a new legal conclusion. |
| QPA validation | PY-05 `status` and `rule_version` | Existing validation status is carried through. |
| Evidence completeness | Explicit evidence counts and references | Count comparison and caller-reported conflicts; no document retrieval or verification. |
| Batching/grouping | PY-11 duplicate, conflict, incompatibility, and review findings | Existing findings are summarized, not re-adjudicated. |
| Operational risk | Caller workflow status, tasks, escalation indicators, manual review flag | Explicit caller flags only. |
| Dispute age/workflow delay | Creation and assessment timestamps | UTC-normalized calendar-date difference is compared with configured bands; equivalent instants yield identical age. This is not a legal deadline or business calendar. |
| Data uncertainty/conflict | Explicit `data_conflicts` supplied by caller | Only cross-source conflicts are scored here to avoid counting upstream unknowns twice. |

Each dimension's score and contribution come only from the selected rule's category table and weight. If a category is not configured, it has no contribution and is reported missing. The score is the weighted mean of dimensions with configured category scores and positive weights. Configured priority thresholds map that score to CRITICAL/HIGH/MEDIUM/LOW. No production weights, thresholds, or bands are bundled.

## Policy governance and result states

Only enabled, approved, in-effect rules are eligible. Production-approved rules require owner, approver, and effective start date. Fixture rules require explicit fixture opt-in. Default production policy has no rules. No rule yields `UNCONFIGURED`; an active rule with no scored dimensions yields `INSUFFICIENT_DATA`. Neither state presents a guessed priority.

Multiple applicable active rules yield `CONFLICT` with no selected rule, score or
priority. Ambiguous rule references are sorted and retained, so reversing rule
order cannot change the result. Request/configuration models, including typed
nested upstream objects, are recursively revalidated before evaluation. The
processing budgets documented in README are technical safeguards only.

Failure metadata is validated field by field. Unavailable fields are explicitly
listed; zero/unknown identity and UTC epoch timestamp sentinels are not evidence of
an assessment identity or authoritative assessment time. Existing valid metadata
survives failures elsewhere in a request.

Escalation is triggered by a PY-08 confirmed overdue result, an explicitly supplied cross-source conflict, configured category rules, or caller-supplied operational escalation indicators. Configured rules can also escalate critical evidence gaps. Human review can be required independently due to missing information, upstream review flags, conflicts, or unconfigured policy. Unknown is never treated as fail.

## Stage 4 governed triage policy & three-tier handling

`run_governed_py13` (`governance_schemas.py` and `governance_service.py`) wraps `run_scoped_py13` with versioned `TriageRuleBundle` lifecycle states (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`), hash-chained registry transitions, release records, HTTPS/SHA-256 archived source verification, supersession/retirement enforcement, and immutable `TriageEvaluationSnapshot` replay (`verify_triage_evaluation_replay`).

A separate three-tier operational handling model (`TIER_1`, `TIER_2`, `TIER_3`) is evaluated strictly from approved `HandlingTierPolicy` predicates over trusted FR-026 inputs (`amount`, `fees`, `eligibility`, `deadline`, `outcome`, `provider`, `service`, `precedent`, `effort`, `evidence`, `human_review_required`, `escalation_required`) without equating tiers to `CRITICAL`/`HIGH`/`MEDIUM`/`LOW`. Missing, unverified, revoked, or conflicting inputs fail closed without assigning a handling tier. `PRODUCTION_TRIAGE_REGISTRY` remains empty.

## Next actions and limits

Action codes direct staff to review existing deadline, eligibility, QPA, evidence, batching, or conflict findings. The module does not assign legal meaning or make final financial, settlement, eligibility, filing, denial, or payment decisions. Upstream status summaries are operational signals only.
