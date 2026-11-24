# PY-07 Stage 4 candidate pathway screening

`screen_candidate_pathways(preparation, scope, config=None)` consumes Stage 3B's
`EligibilityPreparationResult` and an explicit `PreparationScope`. It performs no I/O.
`PathwayScreeningConfig` defaults to an empty rule list; no legal predicates or
production pathway rules are supplied or activated.

Candidate labels are FEDERAL_IDR, STATE_PROCESS, ALL_PAYER, OTHER and UNDETERMINED.
The first four are configurable possibilities, never legal eligibility conclusions.
UNDETERMINED is the fallback when no approved screening rule applies, preparation
fails, or conflicts prevent a supported conclusion. Multiple configured possibilities
remain separate, without ranking or automatic route selection.

Rules wrap the existing RuleDefinition and retain its enabled/approval/fixture gates,
owner/approver requirements, citations, versions and applicability metadata. Expected
values use Stage 3B normalization. Conditions and date/jurisdiction applicability use
the existing PY-07 evaluator. Unsupported typed paths, malformed configurations,
invalid operands and execution exceptions cannot establish a supported candidate.
Artificial fixtures require the explicit test gate. Approval metadata is caller-supplied;
this stage adds no authenticated rule-release or regulatory approval infrastructure.

Stage 3B evidence links explicitly remain unverified. Therefore candidate status is
UNKNOWN even when an approved configured predicate matches (or fails). Predicate
PASS/FAIL/UNKNOWN/CONFLICT remains visible in `rule_evaluation`, separately from
candidate status and the core eligibility response. Explicit evidence conflicts produce
CONFLICT and require review. Reference strings alone do not authenticate evidence.
Every result requires qualified human review and reports legal_eligibility NOT_ASSESSED.

Each candidate retains the assessment scope, explanation codes, rule evaluation,
evidence references and full relevant reconciled observations, including original
values, source references, normalization version and supplied document locations.
Failed preparation/source retrieval returns safe errors with an UNDETERMINED/UNKNOWN
result. Dispute, claim and line associations are checked before evaluating or forwarding.
Completeness findings do not create an eligibility rule or a legal conclusion.

`run_py07_with_pathways(preparation, scope, eligibility_config=None, pathway_config=None)`
is an additive convenience entry point. It returns `PY07PathwayResult` containing:

- `eligibility`: the unchanged existing run_py07 response, or None when preparation
  cannot be safely forwarded;
- `pathway_screening`: the separate candidate result;
- `human_review_required`: true for the unresolved candidate assessment.

Forward only `.eligibility` to existing strict PY-13/PY-15/PY-16 contracts, checking it
is present. Retain `.pathway_screening` as a companion artifact. No candidate fields
are silently added to legacy JSON or injected into the shared orchestrator. Existing
run_py07 callers and the orchestrator's execution order remain unchanged.

Current limits: no evidence authentication, legal eligibility certification, automatic
filing/settlement/routing, HTTP exposure, database persistence, checkpointing or reviewer
workflow. No new credentials, external APIs, migrations, or environment settings.
Sensitive raw provenance is preserved for review; do not log complete result payloads.
