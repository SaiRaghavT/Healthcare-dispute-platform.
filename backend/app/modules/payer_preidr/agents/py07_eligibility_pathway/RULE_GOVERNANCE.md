# PY-07 Stage 5 regulatory rule governance

This is an opt-in governance mechanism, not a regulatory rule implementation.
`PRODUCTION_RULE_BUNDLE_REGISTRY` is empty. No federal/state criteria, legal
interpretations, approvers, approval times, or source verification are generated.

## Records and lifecycle

`RegulatoryRuleMetadata` records ID/version, source URL and SHA-256 archive reference,
jurisdiction, explicit applicability scope and date basis, publication/effective dates,
owner, approval state, approver/approval references, approval time and review deadline.
`freeze_regulatory_rule()` validates alignment with an existing RuleDefinition and
creates a deeply immutable record with a canonical body snapshot. `.rule` returns a
fresh validated copy. Numeric/date values in arbitrary condition operands retain
their types and Decimal precision through snapshot serialization.

RuleBundle and RuleBundleRegistry are immutable versioned records. States are DRAFT,
PENDING_APPROVAL, APPROVED and RETIRED. Approved bundles require approved constituents.
Duplicate IDs/versions, inconsistent bodies under one rule version, mismatched core
metadata, reversed effective intervals and incomplete approvals are rejected.

`register_rule_bundle()` and `transition_rule_bundle()` return new registry revisions.
Draft/pending actions require the authenticated owner. Approval/import of approved
bundles requires an authenticated authorized approver matching the supplied approval;
retirement requires an authorized actor. Constituent approvers must also be authorized.
Approval records and action timestamps are explicit caller inputs. A transition cannot
change criteria or applicability under the same version, and retired versions cannot
be reactivated. Registry events retain immutable before/after bundle snapshots, actor,
supplied time and previous-registry digest. Historical registry objects are unchanged.

## Trusted execution boundary

TrustedGovernanceContext is a service-side argument, not a request-body authorization
contract. The caller must obtain:

- evaluation time from its trusted execution context;
- authorized legal/compliance approver references from its access policy;
- exact approved bundle digests from a trusted current release manifest;
- reviewed source-archive identity/hash and availability from its trusted archive.

Defaults authorize nothing. An APPROVED label or an allowlisted approver name alone
does not authorize execution: the entire bundle digest must also be explicitly released.
Metadata must not be converted into its own authorization policy or release manifest.
Rule-source review does not verify claim/document evidence or change Stage 4's UNKNOWN
candidate evidence status. The trusted caller owns authentication and approval evidence;
this package does not independently authenticate an archive or verify current law.

Selection checks bundle and constituent approval/authorization, release binding,
review deadlines, publication/approval chronology, jurisdiction, applicability facts,
service/event effective intervals, source URL/hash availability and source-review time.
Missing, conflicting, malformed or non-applicable facts block execution. Fixtures need
an explicit trusted test gate. Multiple approved applicable versions/bundles are rejected
as ambiguous; there is no automatic newest-version preference. An explicit existing
requested_ruleset_version may pin `bundle_id@version`, but bypasses none of the gates.
Expired effective intervals are checked against their configured service/event date;
review deadlines are checked against the explicitly supplied evaluation time.

## Evaluation and compatibility

`run_governed_py07(request, context=..., registry=..., preparation=None, scope=None)`
selects a bundle and uses the existing run_py07 engine for eligibility records. Pathway
records use the existing candidate service when matching Stage 3B preparation/scope is
provided. They do not become eligibility rules. Blocked governance returns a review-
required UNKNOWN response with validation errors; governance conflict is a separate
audit status. This does not reinterpret the existing eligibility status vocabulary.

Every result includes immutable input, registry, trusted-policy, selected-bundle and
outcome snapshots/digests, selection findings, evaluation errors, and per-rule version,
snapshot digest, purpose and outcome (including NOT_RUN). Core response wall-clock
assessment_timestamp is excluded from reproducible outcome snapshots; the explicit
audit evaluation_at records evaluation context. Snapshot checksums are validated on
audit parsing. Checksums detect changes but are not signatures or an independently
authenticated/tamper-proof audit store. Snapshots can contain sensitive source facts;
do not log entire payloads and apply the consuming application's access/retention policy.

Forward only `.eligibility` to existing strict downstream contracts. Retain `.audit`
and optional `.pathway_screening` as companion artifacts. Existing run_py07(), direct
service calls, Stage 4 entry points and shared orchestrator behavior are unchanged;
they do not automatically acquire this new governance gate. A later deployment must
explicitly wire the governed entry point and trusted policy provider into production
callers. Legacy caller-configured execution is not a production approval workflow.

## Remaining infrastructure

No new APIs, credentials, configuration, database migrations, HTTP endpoints or approval
UI. No persistent release/approval/audit store, role provider, signed manifest, source
refresh/revocation service or checkpointing is introduced. Trusted current approval and
archive infrastructure remains a production dependency. Test records use artificial
predicates, reserved example URLs and synthetic identities/times only.
