# PY-11 Batching Agent

## Purpose

PY-11 deterministically assesses whether dispute line items can be grouped under an explicitly configured batching rule and emits proposed groups with traceable rationale. It also reports duplicates, conflicts, missing facts, incompatible items, and line-count validation results.

**The production batching registry is empty. No Federal IDR batching criteria are activated.** With the default config the result is `UNKNOWN` and all line items remain visible as unassigned. A passing test fixture is only evidence that the configurable framework behaves as coded; it does not establish legal compliance.

PY-11 does not make a legal determination, authorize submission, submit to a portal, persist to a database, or call external services. It does not infer encounter/provider/specialty/service-code facts. Optional PY-05/PY-07/PY-08 contexts are accepted as opaque metadata and do not affect grouping compatibility.

## Architecture

- `schemas.py`: Pydantic v2 input, fact/provenance, rule, compatibility, duplicate, conflict, group, and output models.
- `rules.py`: empty production registry and enabled/approved rule selection.
- `service.py`: deterministic duplicate/conflict detection, rule applicability, compatibility, group construction, line-count checks, and review aggregation.
- `graph.py`: LangGraph wrapper for request validation, normalization, assessment, review determination, and response construction.
- `agent.py`: independent `run_py11(payload, config=None)` entry point.
- `__init__.py`: public exports.

## Input contract

`BatchAssessmentRequest` includes dispute, assessment, correlation IDs, a timezone-aware assessment timestamp, and one or more `LineItem`s. Each line has a stable line ID and explicit `FactValue`s for encounter, service code, provider, specialty, service date, and claim reference. Facts preserve availability (`available`, `missing`, `conflict`), provenance, observed timestamp, and evidence references. Optional upstream contexts, jurisdiction/plan data, and rule-selection hint are carried without inventing integration contracts.

Grouping criteria are selected by each rule (`must_match`, `allowed_group`, or `require_present`). Missing required fields stay unknown. The rule determines minimum/maximum counts, overflow, duplicate, conflict, exclusion, effective-date, and applicability behavior.

## Output contract and status

The response carries proposed groups, included line IDs, rule and source/version references, compatibility results, rationale, line-count validation, warnings, and review flags. It also includes unassigned lines with explicit reason codes, duplicate findings, conflicts, incompatibilities, missing-information paths, applied rules, and software/ruleset metadata. `is_legal_determination` and `is_submission_authorization` are always false.

- `PASS`: at least one proposed group passes configured criteria and there are no outstanding review or failure conditions.
- `FAIL`: configured criteria explicitly prevent group formation or configured line-count/exclusion conditions fail, without higher-priority unknown/conflict/review status.
- `UNKNOWN`: no approved applicable rule or required applicability/grouping information is unavailable.
- `CONFLICT`: contradictory line-item identifiers/facts or rule selection prevent reliable assessment.
- `NEEDS_REVIEW`: grouping proposal is possible, but duplicate evidence, review policy, or other flagged conditions need human disposition.

Aggregation prioritizes `CONFLICT`, then `UNKNOWN`, then `NEEDS_REVIEW`, then `FAIL`, then `PASS`. A candidate group is only a proposal under configured criteria.

## Rule governance

Only enabled, approved rules execute. Approved production rules require an owner, approver, source pinpoint, and effective-from date. The default `PRODUCTION_BATCHING_RULES` tuple and default config are empty. Test fixtures must be marked `fixture_only=true` and require explicit `allow_test_fixtures=true`.

No production code catalogue, line limit, encounter rule, provider rule, or Federal IDR batching rule is supplied. Rule sources and interpretations require review and approval before configuration. See [DESIGN.md](DESIGN.md) and [REGULATORY_SOURCES.md](REGULATORY_SOURCES.md).

## Usage

```python
from app.modules.payer_preidr.agents.py11_batching import run_py11

response = run_py11({
    "dispute_id": "DISP-123",
    "line_items": [{"line_item_id": "line-1"}],
})
assert response.overall_status == "UNKNOWN"  # Empty production registry.
```

## Testing

From `backend/`:

```powershell
.\.venv311\Scripts\python.exe -m pytest tests/test_py11_batching.py -q
```

Fixtures in that test file are artificial compatibility examples, not Federal IDR policy.
