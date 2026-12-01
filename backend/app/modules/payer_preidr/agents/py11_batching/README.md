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

## Stage 2 safety boundaries

Blank available identifier facts become missing; required matching/presence facts
cannot pass on blanks. Available encounter/code/provider/specialty/claim facts
must be nonblank strings with bounded identifiers and no control characters.
Service dates accept canonical ISO date strings or date objects unchanged.
Compact/week dates, invalid dates and non-date values are rejected.

Timestamped service dates require an aware instant and the additive server-owned
`BatchingConfig.governing_timezone` IANA name. Without that policy, the result is
UNKNOWN with review; source provenance cannot grant timezone authority. Conversion
occurs on a validated copy, preserves the original input, and reports the governing
zone in response warnings. Date-only values are never shifted. An explicit zone
also controls assessment-day rule applicability; otherwise the existing supplied
assessment timestamp's calendar date is used without an implicit conversion.

Graph and direct-service boundaries reconstruct typed inputs and nested rules
before evaluation. Mutating a model cannot bypass approval metadata or field
constraints. Safe error responses retain valid dispute/assessment/correlation IDs,
aware caller timestamps and valid supplied line references; invalid timestamps
use an aware fallback clock. Exceptions expose only sanitized error codes.

Request limits are computational safeguards: 200 input lines, a 1,000,000-byte
UTF-8/scalar data budget and 100,000 structure nodes; configuration uses the same
data budgets and a 100-rule ceiling. Budgets are checked before recursive typed
model serialization. A complete duplicate-screening pass permits
at most 20,000 potential pairs and fails closed before any partial screening if
that budget is exceeded. The service performs two passes, at most 39,800 pairs
for a 200-line request. These limits do not define regulatory batching criteria
or replace the existing configurable group counts (defaults 1–100). Oversized
error responses retain at most 200 valid line references and explicitly warn
`line_reference_limit_exceeded`; no truncated assessment can return PASS.

Group IDs now hash an unambiguous canonical JSON membership envelope using full
SHA-256. The `PY11-` string prefix is retained, but historical IDs from the old
delimiter/truncated-hash encoding will differ. Public response fields, rule
matching, exclusions and splitting/rebalancing remain unchanged. Production rules
remain empty. `test_py11_safety_remediation.py` covers these safety boundaries.

## Stage 3 opt-in canonical and upstream integration

`run_scoped_py11(payload, context=trusted_context, records=canonical_records,
py07=py07_envelopes, py08=py08_envelopes, config=config)` returns a
`ScopedBatchResult`. Forward only its `.assessment` (the existing
`BatchAssessmentResponse`) to existing orchestrator/PY-13/PY-15/PY-16 consumers.
The companion retains checksummed canonical/config/input and typed upstream
snapshots, immutable findings, evidence references and source/version lineage.
Accessing `.assessment` returns a new copy; changing it does not alter retained
snapshots. No persistence or external audit archive is introduced.

`integration_schemas.py` defines UUID-based `CanonicalBatchScope` and explicit
claim/line/cycle selections, canonical row snapshots, `PY07BatchContext`,
`PY08BatchContext`, `UpstreamPin` and `TrustedBatchContext`. Contract identifiers
`py07-assessment-v1` and `py08-assessment-v1` identify these adapters for the current
local protected-response models, not a newly deployed API version. Version fields
must be supplied explicitly. The wrappers contain the existing PY-07
`AssessmentResponse` (eligibility, candidate pathways, preparation) and PY-08
`DeadlineAssessmentView` (assessment, exact scope, lifecycle and governance digest).
The legacy request's opaque upstream dictionaries grant no verification authority.

`canonical_adapter.py` checks actual UUID/composite relationships:
`public.dispute_case.dispute_id` → `public.dispute_claim(dispute_claim_id,
dispute_id)` → `public.dispute_line_item(line_item_id, dispute_claim_id,
dispute_id)`. Duplicate selections/rows, conflicting representations, missing
records, non-payer scope and contradictory caller facts block scoped execution.
Known canonical claim number, service code and date are mapped with record/field
source references. Encounter/provider/specialty are never invented. Code-system
metadata is retained as provenance, not introduced as a new grouping criterion.
Canonical timestamps are rejected as malformed date-only records; caller timestamp
comparison requires Stage 2's explicit governing-timezone policy.

Supply either trusted `CanonicalBatchRecords` or an already authorized SQLAlchemy
session (`session=...`, omit `records`). `read_canonical_records` issues only three
column SELECTs, suppresses autoflush and rejects sessions with pending changes.
It never creates an engine, locks rows, writes, flushes, commits, rolls back or
closes the caller's session. Column reads avoid stale ORM identity-map values.
The caller owns authorization and transaction isolation/consistent-read policy;
these SELECTs do not establish a global cross-agent snapshot or freeze future
canonical ownership changes.
Canonical failures never fall back to unscoped execution, and rejected canonical
records are retained only by digest rather than exposing foreign record values.

The server must authenticate providers and supply current per-source/per-line pins
for assessment ID, complete envelope digest, ruleset version, PY-07 pathway version,
explicit freshness expiry and verified evidence identities. Pins bind actual
canonical claim/line ownership and the selected PY-08 negotiation cycle. Claim-wide
assessments are not silently expanded to individual lines. Nested preparation,
pathway and lifecycle identities, timestamps, versions and rule/due-date lineage
are validated. Missing/unsupported contracts, stale/future/naive timestamps,
unknown/conflicting facts, altered payloads and unverified evidence remain
UNKNOWN/CONFLICT with review. No default recency period is invented. Trusted
evaluation time must match the batch assessment instant and its calendar day
unless an explicit governing zone controls day selection.

Upstream context is advisory by default: unresolved context marks proposals for
review without changing compatibility membership or claiming positive eligibility.
Only an enabled, approved selected rule's explicit `upstream_requirements` blocks
grouping on upstream criteria. Each requirement declares a source and allowed
assessment statuses; optional lifecycle-status, pathway-resolution and no-human-
review requirements must also be explicit. Unknown/conflicting statuses cannot
be configured as authorizing statuses. Known disallowed values fail the declared
policy; unavailable evidence remains UNKNOWN, and existing grouping conflicts are
preserved. PY-07 candidate pathways currently support only UNKNOWN/CONFLICT, so
requiring a resolved pathway cannot succeed under the current contract.

Legacy `run_py11` and direct service calls remain compatible; a new explicit
upstream requirement without the scoped verification path fails closed. The
existing orchestrator still dispatches PY-07/PY-08/PY-11 independently and does
not automatically fetch canonical records or protected upstream assessments.
Adoption of this opt-in adapter remains a consuming-workflow integration task.

These helpers do not authenticate users, verify signatures, fetch sources,
authorize evidence access, infer cycle existence or approve legal criteria. The
caller must provide authorized read access, trustworthy snapshots/current head
pins, scoped evidence verification and provider freshness policy. Digests detect
inconsistent changes; they do not independently prove source authenticity.
Companion snapshots may contain sensitive facts and must not be logged or exposed
as public HTTP payloads. Production batching rules remain inactive. No new API,
credential, database write or migration is added. All new adapter tests use
synthetic in-memory records and SELECT-only session doubles.

## Stage 4 opt-in rule governance and evidence integrity

`run_governed_py11(payload, governance=trusted_release_context,
context=trusted_scoped_context, registry=registry, records=canonical_snapshot,
py07=py07_envelopes, py08=py08_envelopes)` wraps the existing Stage 3 path. Use
either `records` or an authorized read-only `session`, as before. Forward only
the returned `.assessment` to existing consumers. No new HTTP surface, database
write, migration, credential, source fetch or persistence is introduced.

`governance_schemas.py` defines immutable rule snapshots, `BatchRuleBundle`,
`BatchRuleRegistry`, transition events, trusted applicability facts and evaluation
snapshots. Bundles have DRAFT, PENDING_APPROVAL, APPROVED and terminal RETIRED
states. `register_batch_bundle` starts an owner-authenticated DRAFT;
`transition_batch_bundle` enforces authorized actors and records before/after
snapshots, time, registry revision and previous digest. Criteria, sources, scope,
effective bases and upstream requirements cannot change in place under an existing
version. A retired version cannot reactivate. Registry revisions cannot reuse
recorded revision names or move history backwards.

Rule/source snapshots pin the validated rule body, exact HTTPS URL without embedded
credentials, pinpoint, publication date and SHA-256. Approved bundles require
approval identity/reference/time, a review deadline, explicit jurisdiction/scope,
effective interval/date basis, governing timezone and approved rule bodies.
Reused rule ID/version definitions must agree across bundles. No statute, code
catalogue, line-count rule or regulatory interpretation is seeded. Existing
technical count defaults and resource budgets are not regulatory thresholds.

`TrustedBatchGovernanceContext` is server-owned authority, never request metadata.
Execution requires the exact current registry digest, exact released bundle
digest, authorized approver, unexpired approval, authorized archive reviewer and
available reviewed evidence matching the pinned URL/hash. Contradictory positive
and unavailable attestations do not resolve by implicit timestamp ordering.
Approval labels alone cannot execute a governed rule. Fixture execution requires
separate trusted opt-in; request flags cannot grant it.

Version names are opaque. Explicit `supersedes` links identify versions replaced
by an approved bundle in the current release authorization; no numeric ordering
or regulatory cutover is guessed. Supersession cycles/unknown references are
invalid. An old registry cannot be replayed against a current registry pin, and
an explicitly superseded version cannot be selected. The release provider must
authorize the appropriate version set for each evaluation, including historical
and transition cases; do not release a superseding version unless that replacement
is intended. Multiple applicable released bundles or unresolved applicability
fail closed. Existing within-bundle rule selection and ambiguity handling remain
the batching engine's responsibility; selection hints bypass no governance gate.

Plan/jurisdiction applicability is supplied as typed, provenance-bearing trusted
facts bound to the exact canonical scope digest. Used facts require current
observed/valid-until times and scoped verified evidence references. Missing,
conflicting, stale or unverified controlling facts block selection. Request labels
cannot supply missing authority or overwrite contradictory trusted facts.
Canonical ownership is checked before rule selection; service-date effective
coverage uses actual mapped canonical dates. The explicit approved governing zone
controls assessment-day applicability and timestamp normalization. No default
freshness period, jurisdiction, timezone or legal period is inferred.

The approved frozen rule body also binds its Stage 3 PY-07/PY-08 requirements.
Advisory uncertainty still marks proposals for review. Only explicitly required
upstream assessment/pathway/lifecycle conditions block grouping. Selection of an
approved bundle is not an eligibility determination or submission authorization.

The immutable evaluation retains original scoped input, registry and trusted
policy, selected bundle, source/approval provenance, canonical checks, upstream
pins and results, complete grouping/exclusion decisions, unassigned reasons and
review flags. Fresh response copies cannot mutate it. Checksums, identities,
canonical ownership, applicability and scoped configuration/upstream bindings
are revalidated on parsing; changing fields and recomputing one checksum cannot
silently detach their recorded authority. Digests remain consistency checks,
not signatures, proof of legal interpretation or an external audit archive.

External owners must authenticate actors/providers, verify archived source bytes
and authority, approve interpretations and effective transitions, produce current
release manifests and scoped evidence/freshness attestations, authorize canonical
reads, and provide protected storage, retention and administrative audit. Never
derive trusted release pins by hashing a client-supplied registry at request time.
Full snapshots can contain sensitive facts and must not be logged or exposed as
HTTP payloads. `PRODUCTION_BATCH_REGISTRY` and the legacy production rule tuple
remain empty. Governance remains opt-in: legacy `run_py11` and the existing
orchestrator retain their contracts and do not automatically establish approval
authority. Consuming production workflows must explicitly adopt the governed
entry point and trusted providers before any rule activation or deployment.
