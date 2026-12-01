# PY-07 Eligibility & Pathway Agent — Analysis and Design

**Phase:** Design baseline and Phase 1 implementation foundation
**Status:** Deterministic screening framework implemented; no Federal IDR eligibility rules are approved or active
**Owner:** Payer Pre-IDR engineering with legal, compliance, and business rule owners
**As-of review date:** 2026-11-09

## 1. Purpose and decision boundary

PY-07 is intended to screen a payer-side payment dispute for potentially applicable resolution pathways, identify facts and evidence still needed, and route uncertain or legally consequential cases to a qualified reviewer. It must not represent a screening result as a legal determination or guarantee eligibility for Federal IDR, a state process, or an all-payer model.

The agent should return one or more **candidate pathways**, the facts and rule versions that led to each candidate, unresolved questions, and a human-review disposition. It does not set deadlines, select an IDR entity, decide an offer, determine a payment amount, or submit anything to a government portal. PY-08 is the proposed owner for deadline calculation; PY-11 is the proposed owner for batching coordination. Neither contract is present in this repository, so these are architectural boundaries to confirm with their owners.

No legal/regulatory criteria are approved for activation by this design. Every rule must be tied to a dated primary source, reviewed for applicability, approved by the designated legal/business owner, versioned, and tested before it can influence a production assessment.

## 2. Repository findings and constraints

- Phase 1 now implements the PY-07 schemas, empty production registry, deterministic evaluator, LangGraph workflow, public entry point, and tests. The production registry remains empty; no Federal IDR eligibility criteria are active.
- PY-05 is the only implemented payer agent found. It validates QPA data quality and can report pass/fail/unknown/conflict; it is not a legal eligibility service and does not verify source evidence. Its output can be an optional input, never proof of eligibility.
- The payer API exposes a `Dispute` record and `DisputeCreate` fields such as claim number, provider, payer, service date, financial amounts, QPA, and source system. These are insufficient to establish plan type, state-law applicability, provider/facility facts, notice/consent facts, or negotiation chronology. Do not change those existing schemas as part of PY-07.
- The repository has no PY-01, PY-03, or PY-04 contracts, and no PY-08 or PY-11 contracts. The adapters below are proposals, not claims about existing interfaces.
- No primary regulatory source documents or source registry were found in the repository. External sources in `REGULATORY_SOURCES.md` are an initial inventory; counsel must verify current text and applicability before rule activation.

## 3. Proposed business workflow

1. **Receive a canonical dispute context.** Accept an existing dispute identifier plus explicitly sourced service, provider, coverage/plan, payment, notice/consent, negotiation, jurisdiction, and evidence facts. Missing facts remain missing; they are not inferred from payer name, claim codes, or free text.
2. **Validate structure and provenance.** Check types, enumerations, dates, identifiers, and evidence references. Preserve source system, observed time, effective/service time, and original values. Report malformed and absent data separately.
3. **Determine the ruleset context.** Select only an approved ruleset by service date, relevant event dates, state/territory, plan/coverage characteristics, service class, and any legally relevant transition date. If inputs do not identify a ruleset unambiguously, return `undetermined` or `conflict` and request review.
4. **Evaluate screening requirements.** Evaluate each approved requirement as satisfied, not satisfied, unknown, conflicting, not applicable, or not approved. Do not collapse unknown into false. Keep rule-level facts, citations, evidence, and reasons.
5. **Check exceptions and parallel paths.** Identify possible state process/all-payer model routing, notice-and-consent or other exclusions, dispute-type exclusions, special air ambulance handling, and possible prior-dispute or timing complications. Where the required governing source or facts are not approved/available, create a review flag instead of deciding the exception.
6. **Aggregate a pathway candidate.** Return `federal_idr_candidate`, `state_process_candidate`, `all_payer_model_candidate`, `outside_configured_scope`, `undetermined`, or `conflict`. Multiple candidates may be returned pending jurisdictional resolution. A candidate is not a legal eligibility determination.
7. **Route for human review.** Always flag unresolved jurisdiction, source conflicts, legal exceptions, missing critical facts, unapproved rules, and any result that would block or advance a filing. Record reviewer identity, disposition, rationale, and approved rule version in the consuming workflow when that capability exists.
8. **Hand off without owning clocks or submissions.** Provide relevant dates and evidence references to an approved downstream deadline service. Do not independently compute or display a filing deadline in PY-07. Do not submit notices or initiate disputes.

### Implemented primary assessment status values

`PASS`, `FAIL`, `UNKNOWN`, and `CONFLICT`.

The output is a candidate screening result, not a legal conclusion. The implementation returns `UNKNOWN` when no applicable approved rule or required information is available. `FAIL` requires an explicitly unsatisfied configured criterion and no material unresolved unknown or conflict.

## 4. Requirements catalog

Status vocabulary: **Official source identified** means a primary source for the stated subject has been located; it does not mean counsel has approved a business rule. **Pending source verification** means the precise current text, amendment, applicability, or fact mapping needs verification. **Pending legal/business approval** means the rule must not be activated until an accountable owner approves it.

| ID | Requirement / question | Primary source anchor | Initial status | Proposed handling |
|---|---|---|---|---|
| PY07-R01 | Distinguish emergency-services disputes from other services. | PHS Act §2799A-1(a), 42 U.S.C. §300gg-111(a); 45 CFR §149.110 | Official source identified; pending current-text and fact-mapping verification; pending legal/business approval | Collect emergency status, setting, service facts, dates, and source evidence. Do not infer from a procedure code alone. |
| PY07-R02 | Screen non-emergency services at participating health care facilities, including notice/consent facts and exceptions. | PHS Act §2799A-1(b), 42 U.S.C. §300gg-111(b); 45 CFR §§149.120, 149.420 | Official source identified; pending source verification; pending legal/business approval | Preserve facility participation, provider participation, facility type, notice and consent documents, and timestamps. Route uncertain exceptions to review. |
| PY07-R03 | Identify air ambulance services as a distinct statutory pathway and avoid applying facility-service rules by analogy. | PHS Act §2799A-2, 42 U.S.C. §300gg-112; 45 CFR §§149.130, 149.440 | Official source identified; pending source verification; pending legal/business approval | Require explicit service classification and aircraft/provider facts; use a separately approved ruleset. |
| PY07-R04 | Determine whether state law or an applicable all-payer model may govern before routing a payment dispute to Federal IDR. | 42 U.S.C. §300gg-111(a)(3)(K), (b), and (c); CMS state applicability materials | Official source identified; current state/plan applicability and source version pending verification; pending legal/business approval | Require service location, state, plan funding/issuer/sponsor attributes, and applicability source. Return multiple/undetermined candidates when evidence is incomplete. |
| PY07-R05 | Consider Federal IDR only in the context of the applicable negotiation process and eligible dispute type. | 42 U.S.C. §300gg-111(c)(1); 42 U.S.C. §300gg-112(b)(1); 45 CFR §149.510 | Official source identified; current amended text and event semantics pending verification; pending legal/business approval | Consume negotiation event facts and evidence. PY-08 must own deadline arithmetic and current timing rules. |
| PY07-R06 | Identify scope exclusions, including applicable notice-and-consent and other regulatory exclusions. | 45 CFR §§149.510(a), 149.420; related statutory provisions | Pending source verification; pending legal/business approval | Do not implement a generic “consent means excluded” predicate. Model the exact service, exception, form, timing, and other conditions only after legal review. |
| PY07-R07 | Keep coverage/plan type and provider/service facts explicit because applicability can depend on them. | 42 U.S.C. §§300gg-111, 300gg-112; 45 CFR Part 149; CMS applicability resources | Official source identified; exact field-to-rule mapping pending source verification; pending legal/business approval | No payer-name heuristics. Require evidence-backed fields; otherwise return unknown. |
| PY07-R08 | Retain evidence supporting payment, negotiation, and the facts used in screening. | CMS, *Federal IDR Guidance for Disputing Parties* and CMS tips (operational guidance) | Official guidance identified; not itself a complete eligibility rule; pending legal/business approval | Evidence completeness informs confidence/review. Missing evidence alone must not be treated as statutory ineligibility absent an approved rule. |
| PY07-R09 | Apply amended Federal IDR operations requirements only according to each provision’s applicability and system transition date. | Federal IDR Operations Final Rule, 91 FR 33900 (June 4, 2026), and CMS implementation timeline (Aug. 7, 2026) | Official rule and timeline identified; provision-by-provision current status pending verification; pending legal/business approval | Store event dates and rule effective/applicability metadata. Do not assume all changes applied on Aug. 3, 2026; several depend on later CMS functionality notices. |
| PY07-R10 | Apply revised batching/bundling rules according to the applicable open-negotiation start date. | CMS, *Federal IDR Batching and Bundling Guidance* (Oct. 29, 2026); 2026 Final Rule | Official source identified; exact rule-to-fact mapping pending verification; pending legal/business approval | For open negotiations beginning on/after Nov. 1, 2026, trigger review against the revised guidance. Do not determine batch validity in PY-07 until PY-11 and legal owners approve shared logic. |
| PY07-R11 | Respect publication, effective, applicability, transition, and service/event dates separately. | Applicable statute/regulation and the 2026 Final Rule/CMS timeline | Official sources identified; date semantics pending verification; pending legal/business approval | Every rule version must declare date basis and interval. Conflicting or absent event timestamps produce unknown/review. |

## 5. Rule evaluation matrix

No outcome below is currently an executable legal rule. This matrix specifies the design questions that each future approved rule must answer.

| Rule family | Required facts/evidence | Evaluation outcomes | Safe unknown/conflict behavior | Owner / handoff |
|---|---|---|---|---|
| Federal vs state/all-payer routing | Service state; coverage type; plan funding/issuer/sponsor facts; current official applicability source; service category/date | Federal candidate; state candidate; all-payer candidate; multiple; undetermined | Never default to Federal because state data is absent. Conflicting funding or state records require review. | PY-07 screening; legal/state applicability owner approves rules |
| Emergency / non-emergency facility service | Service type; emergency status; facility status/type; provider network status; applicable notices/consents; service date | Relevant category candidate, out of configured scope, undetermined | Missing status, facility, or exception evidence remains unknown. | PY-07 with claims/provider source adapters |
| Air ambulance | Transport type; provider/operator details; service date; coverage/plan data | Air ambulance pathway candidate or undetermined | Do not apply facility pathway defaults. | PY-07 separate approved rule family |
| Payment dispute / negotiation prerequisite | Initial payment or denial/remittance; notice of open negotiation; delivery/receipt timestamps; negotiation outcome; service date | Negotiation evidenced; not evidenced; unknown; conflict | PY-07 reports event facts; PY-08 determines deadlines. Distinguish absent evidence from event did not occur. | Claims/remittance + negotiation service; PY-08 |
| Exclusions / notice and consent | Applicable notice and signed consent versions, time, service, provider/facility, circumstances, legal exception data | Potential exclusion; no exclusion established; unknown; conflicting | No automatic exclusion until legal owner approves exact rule and evidence policy. | Legal/compliance review |
| Rule version and transition | Service date, initial payment/notice date, open negotiation start, submission date, official applicability notice | Ruleset version selected; no version; transition review | If multiple dates could govern or a CMS functionality trigger is unknown, route for review. | Rules governance + PY-08/PY-11 |
| Batch/bundle relevance | Service/item relationship, provider/TIN, payer, dates, open negotiation start, batch membership and prior decisions | Potentially batchable; not supported by configured criteria; unknown | PY-07 only emits relevant attributes; PY-11 owns group validation once contract exists. | PY-11 and legal owner |

Each rule record should include: stable rule ID; title; primary citations and pinpoint; source publication/effective/applicability dates; governed event/date basis; jurisdiction and product scope; input fields and evidence requirements; decision table; unknown/conflict behavior; owner and approver; review date; version; tests; and enabled/disabled state. Unapproved rules must be disabled by default.

## 6. Proposed schemas and field ownership

The implemented Pydantic contracts are defined in `schemas.py`. They do not replace or mutate `DisputeCreate`, database models, or PY-05 schemas. The contracts remain generic and do not encode legal criteria.

### Input envelope: `EligibilityAssessmentRequest`

- `assessment_id`, `dispute_id`, `as_of`, `correlation_id`.
- `claim`: claim identifier, service date, line/service identifiers, claim disposition, initial payment/denial and remittance facts; each fact with provenance.
- `provider`: NPI/TIN as applicable, provider type, participation/network status and effective dates, source reference.
- `service`: service category, emergency indicator and source, facility type/participation, air ambulance indicator, service location/state, service codes, service date.
- `coverage`: payer/issuer, plan sponsor type, fully insured/self-funded status, plan type/market, state, applicable plan election data if relevant, coverage dates, source evidence.
- `notice_consent`: notice and consent records, versions, signatures, delivery and service timestamps, exceptions asserted and evidence references.
- `negotiation`: initial payment/denial, notice sent/received, open-negotiation start/end, resolution status, prior IDR events/decisions, extensions; raw facts only. Deadline outputs belong to PY-08.
- `evidence[]`: evidence ID/hash, type, origin, source record, created/received/effective timestamps, verification state, access control classification.
- `qpa_validation` (optional): PY-05 result and rule version, treated as data-quality context only.
- `requested_ruleset` (optional): a request hint, never authority to bypass applicability selection.

Each material fact should carry value, source, observed timestamp, effective timestamp if distinct, confidence/verification state, and correction history. Do not put PHI or full documents in graph state when a durable reference suffices.

### Output: `PathwayAssessment`

- Overall status and zero or more candidate pathways.
- Per-pathway and per-rule results: `satisfied`, `not_satisfied`, `unknown`, `conflict`, `not_applicable`, `not_approved`.
- Rule ID/version, source citations/pinpoints, source publication/effective/applicability dates, selected date basis, facts/evidence references, and plain-language rationale.
- Missing facts, data quality issues, exception flags, conflicting evidence, review reason codes, and required reviewer role.
- `is_legal_determination: false` and an explicit scope statement in API documentation.
- Assessment timestamp, code/ruleset version, correlation ID, and reproducibility metadata.

### Proposed adapters

Map existing dispute fields (claim number, provider, payer, service date, amounts, QPA, source system) into the request envelope while clearly marking unavailable fields. Do not silently enrich from names. PY-05 can populate QPA data-quality context. PY-01/PY-03/PY-04 adapter shapes must be agreed with their owners; none currently exist here.

## 7. Proposed LangGraph flow

The existing PY-05 graph is a small `TypedDict`/`StateGraph` workflow. PY-07 may follow that style after design approval, while keeping rule evaluation deterministic, versioned, and independently callable.

`START → validate_request → normalize_facts_and_provenance → select_approved_ruleset → evaluate_rule_families → detect_exceptions_and_conflicts → aggregate_candidates → determine_review_route → END`

- **State:** request reference/canonical facts, selected ruleset ID, rule-level findings, missing facts, conflicts, review flags, final assessment, structured error.
- **Routing:** invalid structure goes to a validation-error response; absent ruleset or unapproved rules goes to `undetermined` plus review; rule conflict never branches to an optimistic candidate; human-review-required outcomes return a complete audit record.
- **Purity:** evaluation nodes should be deterministic and side-effect free. Do not let an LLM infer legal facts or choose governing law. An LLM, if introduced later, may summarize already-produced findings but cannot create/override findings.
- **External effects:** none in this graph. No database mutation, portal submission, email, or deadline creation.
- **Reproducibility:** persist immutable input/evidence references, rule bundle version, software version, and output. Any rerun under a new ruleset creates a new assessment revision.

## 8. Exceptions, human review, and operational controls

Always route to qualified review when: state/plan applicability is unresolved; current source or effective date is uncertain; a 2026 transition or Gateway applicability trigger may control; service, facility, emergency, network, or consent facts conflict; the case involves air ambulance or a less common product not covered by an approved rule; negotiation event dates are absent or contested; an unapproved rule would change disposition; or the result would close a case or cause a filing decision.

The reviewer must be able to see the facts, their sources, missing facts, exact rule version, citations, and why the system returned its status. A reviewer override should capture reviewer identity/role, timestamp, disposition, rationale, evidence, and any policy decision. Overrides must not rewrite the automated finding.

Access to evidence and outputs must follow the payer application’s existing security/retention policy. Minimize PHI in logs, redact identifiers, and log access and rule changes. Define a two-person approval or equivalent release control for rule changes with compliance/legal ownership before production use.

## 9. Test plan for a later implementation phase

The Phase 1 test file covers the listed behaviors with artificial, fixture-only rules. Future extensions should include:

1. Schema validation: required/optional fields, unsupported values, timestamps/time zones, provenance, invalid evidence references.
2. Unknown/conflict behavior: missing state/plan facts, conflicting funding status, disputed network status, contradictory notice timestamps, absent consent artifact.
3. Rule governance: disabled/unapproved rule cannot affect outcome; pinned rule version is reproducible; source/applicability metadata is required; expired or superseded bundle triggers review.
4. Date boundaries: service date, payment date, notice date, open-negotiation start, and rule transition boundaries tested independently with approved calendars and date semantics. PY-07 must not assert PY-08 deadlines.
5. Scenario coverage: emergency, non-emergency facility, air ambulance, possible state/all-payer route, potential consent exception, unresolved scope, and prior IDR facts. Expected legal outcomes require approved fixtures and citations.
6. Graph behavior: validation failure, no applicable bundle, multiple candidate routes, exception path, deterministic repeat run, node failure recovery, no external side effects.
7. Integration contracts: existing dispute adapter, optional PY-05 QPA output, and future PY-08/PY-11 contracts. Missing upstream modules must be represented as missing data, not mocked legal truth.
8. Security/audit: PHI redaction, evidence access controls, immutable audit facts, reviewer override capture, and denial of unauthorized rule changes.

## 10. Decisions needed before implementation

1. Which states, territories, plan types, and service categories are in the initial product scope?
2. Which official version of the CMS state applicability materials and what plan-level evidence will the business maintain?
3. Which data owners provide plan funding, network participation, facility status, emergency status, notice/consent, and negotiation timestamps?
4. What precise meaning should “eligible” have in the product: intake candidate, operational filing readiness, or a counsel-approved legal conclusion? This design assumes candidate screening only.
5. Who is the named legal approver and business rule owner, and what is the process for rules updates, urgent changes, and annual source review?
6. What is the system of record for official CMS functionality notices controlling staged applicability of the 2026 rule?
7. How will PY-08 and PY-11 consume fact-level outputs and communicate their contracts to PY-07?
8. What reviewer queue, response SLA, override permissions, evidence retention period, and PHI logging policy apply?

## 11. Proposed future directory organization

The current Phase 1 implementation provides generic contracts and declarative conditions in the existing module files. Any future source/rule registry may hold source metadata and approved rule records, but must not ship executable legal criteria before approval. This phase adds no migrations, runtime dependencies, or application entry points outside the PY-07 module.
