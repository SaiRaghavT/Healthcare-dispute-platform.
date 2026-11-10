# PY-11 Batching Agent — Phase 1 Design

**Phase:** configurable, deterministic proposal framework
**Production legal batching rules:** none active

## 1. Responsibilities and boundaries

PY-11 receives a set of dispute line items, finds enabled approved batching rules, evaluates the configured fact compatibility, detects duplicates and conflicts, and emits proposed groupings or explicit unassigned reasons. It owns batching compatibility and proposed grouping only. It does not decide Federal IDR eligibility, deadlines, financial exposure, triage, negotiation strategy, IDR readiness, or legal filing authorization.

There are no shared line-item contracts in the current payer API. The existing `DisputeCreate` schema is a dispute summary, not a line-item contract, and its database model is unchanged. PY-11 therefore defines a canonical adapter boundary; it does not assume upstream agent APIs.

## 2. Data and provenance model

Each line item has a unique `line_item_id`, fact values for encounter ID, service/procedure code, provider ID, specialty, service date, and claim reference, source references, and an extensible provenance object. A fact is `available`, `missing`, or `conflict`, with optional source, observed timestamp, and evidence references. `service_date` is normalized to a date. No unknown encounter/provider/specialty/code value is inferred.

Duplicate input `line_item_id`s are treated as conflicting representations and are excluded from grouping. A fact marked conflict causes that line to be unassigned; configured `reject_group` can fail closed across the assessment. Multiple distinct values for a field across line items are not automatically a data conflict: configured compatibility may define them as incompatible instead.

## 3. Rule selection and governance

`BatchingRule` records ID/name/version, source and pinpoint, approval/activation, effective date interval, assessment-date or service-date basis, applicability conditions, compatibility criteria, exclusion conditions, minimum/maximum counts, overflow behavior, duplicate/conflict behavior, and review controls.

Only enabled approved rules are executable. Rules marked `fixture_only` also require `allow_test_fixtures=true`. The production registry is an empty tuple; no statutory rule or code grouping catalogue is seeded. Approved non-fixture rules require an owner, approver, source pinpoint, and effective-from date. Overlapping applicable approved rules do not cause implicit selection; the assessment returns `CONFLICT`.

Applicability conditions use exact path/value matching against supplied plan or jurisdiction context. Missing condition data yields unknown, conflict availability yields conflict, and mismatched values make a rule inapplicable. Effective date can be the assessment date or every line's service date. Mixed applicability across a date interval is surfaced as conflict instead of splitting by assumption.

## 4. Compatibility evaluation

Each configured criterion references one supported line-item field and one mode:

- `must_match`: all values must be equal.
- `allowed_group`: all values must fit inside one explicitly configured allowed group.
- `require_present`: every line must have a value; it does not require values to match.

Criteria are conjunctive: a proposed group is compatible only when all pass. Missing values yield unknown; explicitly conflicting values yield conflict; known differing values under a must-match criterion yield fail. Pairwise incompatibilities are returned with field, line references, and explanations. The service forms deterministic groups by stable line ID and only adds an item when the expanded group continues to pass all criteria.

## 5. Duplicate and conflict behavior

- Repeated line ID with same representation: confirmed duplicate ID; all copies unassigned because identity is ambiguous.
- Repeated line ID with differing representation: conflicting representation; assessment conflict.
- Identical known fact fingerprints under distinct IDs: confirmed duplicate. The configured policy may flag or exclude later deterministic representatives.
- Same known code, provider, and service date but differing other facts: potential duplicate and human review.
- Same source reference attached to different line IDs: source-reference-reused finding and review.

Duplicate signatures are technical screening heuristics only. They do not prove duplicate billing or legal exclusion. They preserve source references and do not silently discard findings.

## 6. Counts and overflow

Minimum and maximum are rule fields, never legal defaults. A candidate below minimum is left unassigned with a minimum-count explanation. When a compatible item exceeds a full group's maximum, the configured policy either leaves it unassigned or creates another candidate group. `split_groups` rebalances compatible items from earlier oversized groups to meet minimum size where possible; groups still below the minimum remain unassigned. Every emitted group validates its final count against configured bounds.

## 7. Workflow

The LangGraph entry point validates the request/configuration, normalizes/sorts line items, then invokes the pure assessment service, determines review status, and builds the response. The service keeps the logical phases distinct: duplicate detection, applicability selection, conflict handling, compatibility and exclusions, group formation, count validation, and final aggregation. The graph has no database or network side effects.

## 8. Status and review aggregation

Group compatibility PASS means only that configured criteria passed. Overall status uses `CONFLICT` when data/rule selection conflict affects the assessment; `UNKNOWN` when no applicable rule or necessary facts are unavailable; `NEEDS_REVIEW` when a candidate exists but duplicate/review policy or flags require disposition; `FAIL` when known configured constraints prevent groups; otherwise `PASS` when at least one proposed group is formed.

Human review is required for unknown/conflicting input, missing required grouping facts, no applicable rule, ignored unapproved/disabled rules, overlapping rules, source reuse, confirmed/potential duplicate review, configured rule review, and unassigned items that need disposition. Outputs always state they are not a legal determination or submission authorization.

## 9. Test plan

`backend/tests/test_py11_batching.py` uses artificial rules marked fixture-only. It covers empty/disabled/unapproved registries, compatibility by encounter/code/provider/specialty, missing/conflicting attributes, configured allowed code groups, minimum/maximum and split behavior, duplicate classes, repeated source refs, duplicate IDs, multiple groups, applicability, human review, deterministic execution, optional upstream context isolation, structured errors, and graph invocation. These tests verify implementation mechanics only.

## 10. Deferred work

Before production use, obtain legal/compliance approval and current official source pinpoints, define plan/jurisdiction/service scope and applicability date, confirm a canonical upstream line-item schema, agree exact duplicate/exclusion policy, determine reviewer queue behavior, approve line limits and overflow behavior, and provide versioned source evidence. No portal, API, database, migration, frontend, or orchestrator integration is part of this phase.
