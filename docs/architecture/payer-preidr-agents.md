# Additional payer Pre-IDR agents

> **Note:** For the complete updated 16-agent catalog (`PY-01`–`PY-16` plus `CL-01`–`CL-03`), Groq + local Sentence Transformers AI integration, and system architecture, see [Agent Catalog](../agents/agent-catalog.md) and [System Architecture](system-architecture.md).

The workflow runs PY-09, PY-10, and PY-14 after PY-06 and before finalization.
Their results are part of the encrypted workflow checkpoint; no agent-specific
table or migration is required.

## PY-03: claim reconciliation

PY-03 retains its single-document input contract and accepts an optional
collection for workflow runs. With multiple uploaded documents, only normalized
consensus values are compared to the dispute. Conflicting candidates and fields
below the 0.60 confidence threshold remain unresolved; document IDs, filenames,
page/source references, and candidate provenance are retained. The collection-level
`aggregated_document_result` is passed to PY-04 and PY-06 so they do not
silently validate only the first upload. Identifiers of different types (for
example, a free-text member name and a member ID) are not treated as comparable.

## PY-04: data validation

PY-04 keeps its deterministic completeness, format, consistency, and conflict
rules. CARC values are structurally checked as numeric codes and RARC values as
short alphanumeric codes; this does not establish that a code is current or
official. Optional `PREIDR_CODE_REFERENCE_JSON` configuration accepts an object
such as `{"CARC":["45"],"RARC":["N1"]}`. Codes not found in a configured list
are routed for review, not rejected as invalid solely for being absent.
Descriptions are never inferred. Without configured reference data, the result
reports format-only checks and explicitly marks reference verification as
`NOT_CONFIGURED`.

## PY-06: payment validation

Amounts use `Decimal`; missing values are not imputed, adjustment values are
not summed, and CARC/RARC values are retained with source references without
interpretation. The default one-cent comparison tolerance is configurable with
`PREIDR_PAYMENT_RULES_JSON`, for example
`{"comparison_tolerance":"0.02"}`. The optional
`paid_must_not_exceed_allowed` setting can be `true` or `false`; when omitted,
that payer-specific relationship remains review-required rather than being
silently treated as policy. No configuration is an official payer policy.

## PY-09: evidence readiness

The workflow accepts one required `file` upload plus repeated `files` uploads,
up to 10 documents and 10 MiB combined. PY-02 classifies and extracts each
document. PY-03 reconciles the complete collection, and the consensus result is
shared with PY-04 and PY-06. PY-09 independently evaluates every document and
reports document-level provenance and cross-document conflicts.

`PREIDR_EVIDENCE_RULES_JSON` is an optional JSON object whose keys are
case-insensitive claim types and whose values are required PY-02 document-type
names. The `*` key can provide a fallback. If no setting is present, the
prototype uses labeled synthetic demonstration requirements: EOB for
professional claims, EOB and CLAIM_FORM for institutional claims, and EOB as
the fallback. Results expose `evidence_rule_source: SYNTHETIC_DEMO`; these
illustrative requirements are not payer policy or regulatory criteria. Set the
environment variable to explicit rules (including `{}`) to replace the demo
defaults. An explicit configuration with no applicable rule remains
`NOT_ASSESSED`, and no evidence score is calculated. `missing_evidence`
contains only document types named by the active rules. Extraction gaps,
inconclusive documents, conflicts, and upstream review flags remain separate
findings with PY-02 source references.

## PY-10: communication quality

PY-10 accepts an optional draft through the workflow API and stores it in the
encrypted checkpoint. The original draft is returned unchanged in its own
field. When draft generation is requested, the API can select
`GENERAL_REVIEW`, `MISSING_INFORMATION`, `SUPPORTING_DOCUMENTATION`,
`CLAIM_PAYMENT_DISCREPANCY`, `EVIDENCE_CLARIFICATION`, `DISPUTE_STATUS`, or
`INTERNAL_REVIEWER_SUMMARY`. Templates are deterministic; identifiers and
dates require a matching PY-03 comparison, and financial amounts also require
PY-06 `PASSED`. Missing or unresolved facts remain placeholders. No draft is
sent externally, and every generated draft requires human review.

Grammar, tone, sentence structure, terminology, and spelling findings are
deterministic prototype heuristics; spelling checks use a small built-in typo
list, not a comprehensive spell-checking library. Suggested corrections are
returned separately and never replace the submitted draft. The sentence-length
check is a configurable readability heuristic, not a payer policy.
PY-10 returns upstream evidence references and flags CARC/RARC statements that
are absent from the workflow or lack configured reference verification; it
does not interpret code descriptions.
`PY10_REQUIRED_INFORMATION_JSON` configures fields used for completeness
scoring. `PY10_TONE_REVIEW_TERMS_JSON` configures terms that merit manual tone
review. With no tone terms, configured-term tone checking is explicitly
unassessed. No LLM, external provider, automatic approval, or PHI transmission
is configured.

## PY-14: similar disputes and patterns

PY-14 reads at most 500 recent disputes belonging to the current organization
and excludes the current dispute. The lookup does not select the member column
or the full claim JSON; it projects only diagnosis and procedure codes from the
claim data. It compares available structured attributes using default feature
weights and TF-IDF plus token overlap for reason text.
`PY14_SIMILARITY_CONFIG_JSON` can override the
minimum score and individual weights, for example
`{"minimum_score":0.5,"feature_weights":{"diagnosis_codes":3.0}}`; the active
settings are included in the analysis context. A match needs at least
two positive comparison signals when structured attributes are available;
provider, claim type, and service date alone are not sufficient. Malformed,
duplicate, conflicting, and invalid financial or code values are excluded with
data warnings. Results are deterministically ranked and capped at 10.
Historical claim IDs are not returned.
Scores are similarity measures, not calibrated confidence or predictions.
PY-03 mismatches, PY-04 validation findings, and PY-06 payment findings suppress
the affected current attributes from similarity scoring. PY-10 contradictions,
unsupported statements, ambiguities, and missing-information fields are
retained only as reviewer context; communication drafts are not similarity
evidence. The existing status and stage fields are context, not historical
resolution outcomes.
The current schema stores status and stage but no structured resolution outcome
or historical PY-03/PY-06/PY-09 result; those fields are not inferred.

The local PostgreSQL database does not have pgvector installed. The existing
scikit-learn dependency supports the lexical fallback, so no vector extension,
embedding provider, database migration, or new dependency is used. Matches
always originate from tenant-scoped database rows; no synthetic cases are
returned as historical results.

## Workflow and failure behavior

PY-10 failure does not prevent PY-14 from running. Either optional stage can
fail while the dispute workflow reaches finalization; such an execution is
reported as `PARTIAL`. Completed stages are checkpointed and skipped on
recovery. Communication drafts and agent results use the existing encrypted
workflow-state persistence.
