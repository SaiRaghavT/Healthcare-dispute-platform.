# Additional payer Pre-IDR agents

The workflow runs PY-09, PY-10, and PY-14 after PY-06 and before finalization.
Their results are part of the encrypted workflow checkpoint; no agent-specific
table or migration is required.

## PY-09: evidence readiness

The workflow accepts one required `file` upload plus repeated `files` uploads,
up to 10 documents and 10 MiB combined. PY-02 classifies and extracts each
document. Existing PY-03, PY-04, and PY-06 inputs remain based on the primary
document, while PY-09 evaluates every PY-02 result and reports document-level
provenance and cross-document conflicts.

`PREIDR_EVIDENCE_RULES_JSON` is an optional JSON object whose keys are
case-insensitive claim types and whose values are required PY-02 document-type
names. The `*` key can provide a fallback. The default `{}` intentionally
assumes no payer evidence policy: readiness is `NOT_ASSESSED`, and no evidence
score is calculated. `missing_evidence` contains only document types named by
configured rules. Extraction gaps, inconclusive documents, conflicts, and
upstream review flags remain separate findings with PY-02 source references.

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
`PY10_REQUIRED_INFORMATION_JSON` configures fields used for completeness
scoring. `PY10_TONE_REVIEW_TERMS_JSON` configures terms that merit manual tone
review. With no tone terms, configured-term tone checking is explicitly
unassessed. No LLM, external provider, automatic approval, or PHI transmission
is configured.

## PY-14: similar disputes and patterns

PY-14 reads at most 500 recent disputes belonging to the current organization
and excludes the current dispute. The lookup does not select the member column
or the full claim JSON; it projects only diagnosis and procedure codes from the
claim data. It compares available structured attributes using fixed feature
weights and TF-IDF plus token overlap for reason text. A match needs at least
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
