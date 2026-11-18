# PY-05: QPA Validation

PY-05 checks the completeness and consistency of supplied QPA data and its recorded lineage. Its `pass` result means only that the configured data-quality checks passed. It does not establish legal or regulatory correctness, determine eligibility, recommend or approve settlement, or authorize an IDR submission.

## Input

`QPAValidationInput` contains a `ClaimContext` and zero or more `QPAObservation` values. An observation can provide an amount (`Decimal`), currency, source, methodology, methodology version, and evidence references. Claim number is required to associate findings with a claim. Service date and billed amount remain optional context and are not evaluated because no configured PY-05 rule currently requires them.

## Configuration

`QPAValidationConfig` supports allowed source, methodology, and version sets; flags to require source, methodology, version, currency, and an evidence reference; and a `rule_version` string. Empty allowlists do not assert that every value is legally compliant: they mean PY-05 has no configured allowlist check for that field. The service contains no hard-coded legal thresholds or QPA calculation formula.

## Output and statuses

`QPAValidationOutput` returns agent identity, status, claim number, a `validated_qpa` only when all checks pass and all valid observations agree, findings with codes and associated evidence references, a deduplicated evidence-reference list, evidence-verification state, human-review flag, rule version, and `validation_scope=data_quality_only`.

- `pass`: available observations passed configured checks and agree; it is not a legal validation.
- `fail`: an amount is invalid or configured metadata is unsupported.
- `unknown`: required data is missing, observations are empty, or required comparison context is unavailable.
- `conflict`: QPA observations disagree or an observation currency differs from the known claim currency.

Conflicting values are never reduced to a selected value. Missing, failed, conflicted, or otherwise inconclusive data requires human review. References are reported but not verified; if references are present, human review is also required because no backend evidence lookup interface exists.

## Evidence limitation and integration point

Repository inspection found no backend evidence repository or lookup service. The portal's local document metadata is not a verification interface. PY-05 therefore returns `evidence_verification.status=unavailable` and does not claim that referenced documents exist or support a QPA. A future shared evidence service can be injected at the service boundary and return verified evidence results before this status is changed.

## Separate document-ingestion evidence assessment

`document_ingestion.assess_qpa_evidence()` consumes a `QPAFieldValidationResult` and adds per-field outcomes using its existing candidate, document, page, text-location, and validation-finding data. `supported` means only that supplied candidate text can be traced to supplied extracted page text and no conflicting values were found. It does not externally authenticate documents, establish QPA correctness, determine IDR eligibility, or modify PY-05 output. The original validation result and its findings remain available under the assessment's `validation` field. This component performs no repository lookup or LangGraph integration.

The assessor checks source-list membership, document metadata consistency, page identity, extraction method, and exact text offsets against retained extracted pages. Conflicting document metadata or competing text for the same document/page/method is reported without selecting a reference. Candidate reference problems remain visible even when values conflict.

- `supported`: all candidate references are traceable and extraction completed.
- `partially_supported`: some references are traceable, or traceable evidence comes from partial extraction.
- `unsupported`: referenced text contradicts all available candidate text, with no unassessable candidates.
- `conflicting`: upstream values/statuses or source references conflict; this takes precedence over incomplete extraction.
- `insufficient_evidence`: completed extraction supplied no candidate for the field.
- `unable_to_assess`: references cannot be traced, or extraction is pending/failed. Missing candidates during partial extraction also have this outcome.

Every outcome except `supported` requires review. Existing field, candidate, extraction, and aggregate review requirements are retained even when raw text is supported. All five identified fields are assessed independently; a missing metadata field reports evidence insufficiency without introducing a metadata policy rule. Financial values remain the original `Decimal` values, including across assessment JSON serialization. This completes evidence assessment only; Stage 6 result assembly and the separate Human Review stage remain outside this component.

## Stage 6 result assembly

`document_ingestion.assemble_qpa_result(evidence_assessment, *, qpa_validation=None, upstream_errors=None, qpa_input=None, qpa_config=None)` returns `QPAResultAssembly`. It is a standalone consumer of completed stage outputs and does not rerun extraction, validation, evidence assessment, or the core agent. Optional original input/configuration enable cross-input metadata reconciliation. The existing `run_py05`, orchestrator, and downstream PY-13/PY-15/PY-16 contracts remain unchanged.

The output retains the entire Stage 5 result under `evidence_assessment`, including `validation.fields` with raw/normalized candidates, findings and document/page/location/method provenance, and `validation.normalization.identification.extraction` with original documents, pages and warnings. Optional `qpa_validation` retains the existing `QPAValidationOutput` and its original findings. Optional `upstream_errors` retains existing `PY05GraphError` records. Original findings stay at their original paths; top-level `findings` contains only assembly diagnostics. `status`, `human_review_required`, ordered deduplicated `review_reasons`, `rule_version=qpa-result-assembly-v1`, and `assessment_scope=data_quality_and_evidence_only` provide the summary.

The assembler uses existing lowercase PY-05 statuses with precedence `conflict > fail > unknown > pass`:

| Input condition | Contribution to overall status |
| --- | --- |
| Core result or finding | Its original `pass`, `fail`, `unknown`, or `conflict` |
| Structural field/candidate `conflict`, or conflict finding | `conflict` |
| Structural field/candidate `invalid`, or invalid finding | `fail` |
| Structural `unknown` or `not_present`, or unknown finding | `unknown` |
| Structural `structurally_valid` | `pass` |
| Structural metadata `not_evaluated` | Neutral structural status; separately supplied metadata context is reconciled |
| QPA amount `not_evaluated` | `unknown` |
| Evidence `supported` | `pass` for text traceability only |
| Evidence `unsupported` | `fail` for evidence data quality only |
| Evidence `conflicting` | `conflict` |
| Evidence `partially_supported`, `insufficient_evidence`, `unable_to_assess` | `unknown` |
| Missing Stage 5 result, incomplete processing, empty/duplicate stage field records, or upstream errors | `unknown` |
| Different finite extracted amounts or disagreement with a supplied core amount | `conflict`; neither amount is selected |

All field, candidate, aggregate and evidence findings contribute independently, so an invalid reference can contribute `fail` even when evidence is only partially supported or a containing field is ambiguous. All five pipeline field records must be present and aligned for a complete result; missing metadata evidence remains visible as `unknown` without adding a legal requiredness rule. Review requirements survive a `pass` result. Every non-pass result requires review with reasons; review completion upstream does not clear a new review requirement.

`None` for the evidence stage produces an explicit missing-stage diagnostic. Wrong argument types raise `TypeError`, matching other ingestion boundaries; violations of existing nested Pydantic contracts raise `ValidationError`. Malformed stage records are not coerced or dropped. Core output is optional because the document pipeline has no claim identity; callers must associate any supplied core result with the correct documents. The assembler neither calls the core agent nor changes its unavailable external-evidence verification state.

No top-level amount is selected. Every original amount remains in its upstream result, including a core `validated_qpa` that may disagree with extracted values; consumers must inspect the aggregate status. Decimal values retain their precision and scale through serialization using existing contracts. This summary does not establish legal QPA correctness, eligibility, document authenticity, dispute approval, settlement, or submission authorization. Stage 7 Human Review workflow is not implemented here.

## Stage 7 human review

`services.qpa_human_review_service.prepare_qpa_review()` accepts the assembled result and a caller-supplied `assessment_id`. Optional `processing_id`, `claim_number`, and original `QPAValidationInput` provide available context. Claim numbers must agree with supplied core/input context. Observations are retained only when the caller supplies the original input; they cannot be reconstructed from core output. No identifiers or timestamps are generated to suggest that a human action occurred.

`QPAHumanReviewPackage` contains a deep copy of the original assembly under `assessment`, optional original observations/context under `qpa_input`, identifiers, an assessment snapshot checksum, separate lifecycle `status`, and tuple `history`. Original validation/evidence findings, errors, warnings, document IDs, pages, locations, methods, raw values and Decimal amounts remain at their Stage 6 paths. Stage 6 `human_review_required` and `review_reasons` are copied unchanged; this component does not rerun or redefine assessment rules.

The initial state is `NOT_REQUIRED` when Stage 6 does not require review, otherwise `PENDING`. Neither state contains a reviewer or decision. Lifecycle transitions are:

- `PENDING -> IN_REVIEW`
- `IN_REVIEW -> COMPLETED` with human disposition `REVIEWED`
- `IN_REVIEW -> NEEDS_MORE_INFORMATION` with the matching human disposition
- `NEEDS_MORE_INFORMATION -> IN_REVIEW` to resume review, possibly with a different authorized reviewer

`NOT_REQUIRED` and `COMPLETED` are terminal for that package. New evidence or reassessment requires a new package; old history is retained by its owner. The active reviewer must record the disposition before another reviewer can resume after an information request. An `IN_REVIEW` event records the start of work with no disposition. Completion records a human review action, not QPA approval or legal correctness; it leaves the original QPA status, conflicting amounts and review requirement unchanged.

`record_qpa_review_event()` requires an explicit `QPAReviewEvent`, authenticated subject, and trusted caller-supplied set of authorized reviewer IDs. The subject must match the event reviewer and be on that allowlist. Caller authentication and access-policy lookup must occur outside this service: the current optional JWT subject helper supplies no reviewer-role policy. The allowlist must never be taken from an untrusted request body. The service does not authenticate a raw reviewer ID or grant roles.

Events require an assessment ID and checksum, nonblank reviewer ID and rationale, and a caller-supplied timezone-aware `occurred_at`. Notes and evidence references are optional. Referenced document/evidence IDs must already occur in the snapshot; external authenticity is not asserted. Event times must be chronological. Wrong snapshot references, invalid transitions, unauthorized actors, other reviewers' active dispositions and malformed actions are rejected. The service returns a new package with the event appended and preserves the previous package. Pydantic models are frozen at the top level; deep copies isolate nested upstream objects. Checksum validation detects later nested snapshot changes and binds actions to the reviewed content, but is not a signature or tamper-proof audit log.

The repository has no PY-05 reviewer-decision store or compatible shared lifecycle model. Existing extraction review flags and other agents' rule/business approval enums have different meanings and are not reused as human dispositions. History is in-memory and JSON-serializable, including original Decimal precision and timestamps. Durable storage, retention, authenticated role policy, concurrency control and trusted history loading remain consuming-service dependencies. The service introduces no migrations, endpoints, frontend changes, or graph dependencies. The Stage 8 graph described below prepares packages without recording human actions.

## LangGraph

`graph/py05.py` extends the existing `build_py05_graph()`; it is not a second orchestrator. Without `qpa_document_input`, it retains observation-based validation and the existing serialized `qpa_validation_result` contract. `run_py05()` and the public FastAPI routes remain unchanged.

For the document path, supply `qpa_document_input` as a `PY05DocumentInput` or a matching dictionary. It requires a caller-owned `assessment_id`, a nonempty list of `PY05PDFDocument` values (existing `DocumentReference`, actual PDF `bytes`, optional password), and optionally a `processing_id` and existing `QPAAmountNormalizationRules`. Each PDF needs a unique document ID. Passwords use `SecretStr` and are passed only to the extractor. Raw PDF bytes/passwords are not included in the detailed result; the in-process graph state still contains its caller-supplied input and is not intended as a public HTTP response.

Core observation validation runs first. The document path then executes `validate_document_input -> extract_pdf -> identify_fields -> normalize_fields -> validate_fields -> assess_evidence -> assemble_result -> [prepare_human_review when required] -> finish_documents`. Nodes invoke the existing functions and validate their output contracts. Multi-document extraction combines actual source documents, pages, candidates and warnings; all-completed yields completed, all-failed yields failed, and mixed outcomes yield partial. One document failure does not discard other documents' pages.

Existing `qpa_validation_input` and configuration are passed to the core agent unchanged. The graph does not manufacture observations from extracted candidates or pair unrelated metadata candidates. An empty observation list therefore retains the core UNKNOWN even if document text is traceable. The original typed input and core result remain in the detailed result, and are also passed into assembly/review through existing contracts. Missing or malformed input yields explicit errors, never fabricated documents or assessment IDs.

The graph returns a typed `qpa_document_result: PY05DocumentProcessingResult`, containing assessment/processing/claim identifiers, original core context, each completed stage artifact, `assembly`, optional `review_package`, errors and `human_review_required`. These artifacts preserve earlier findings and source lineage if a later stage fails. Valid Decimal amounts retain precision and scale through the result's JSON serialization. Error messages identify the failed stage without including exception text. Dependency stages are skipped after a failure; assembly receives a missing evidence result plus recorded upstream errors. Caller-supplied stage artifacts and review decisions in graph state are reset at the start of a document run.

For existing downstream consumers, `qpa_validation_result` remains a serialized `QPAValidationOutput`. Its compatibility projection uses the Stage 6 overall status, preserves original core findings/configured rule version/evidence-verification state, and retains the core `validated_qpa` only when the overall result passes. It does not select an extracted amount. A document conflict therefore changes the projected status to CONFLICT and removes the projected amount while preserving all original values in the detailed result. Missing/failed assembly returns UNKNOWN with review required. A review-preparation error also prevents a projected PASS; errors occurring after assembly remain in the detailed result without rewriting the original assembly.

The existing shared payer orchestrator accepts optional `py05_document_input`; omitting it uses the original `run_py05()` path. Opting in invokes the same PY-05 graph and returns optional `py05_document_result` alongside the existing `py05_result`. PY-13, PY-15 and PY-16 receive the compatible `QPAValidationOutput`, with their contracts unchanged. UNKNOWN/CONFLICT data-quality results continue through the existing downstream routing and retain review indicators. Actual document-stage validation/system errors populate existing execution metadata/errors and skip dependent agents while preserving independent agents' results. Existing correlation/dispute context remains in the orchestrator response.

Required review returns a Stage 7 package in PENDING with empty history and the original assessment/input. No review event service is called. When review is not required, review preparation is skipped. A malformed assessment reference or failed preparation returns explicit errors and no package. The repository has no configured durable LangGraph checkpointer or review store; this graph finishes with pending review rather than interrupting or providing durable resume. It does not authorize a dispute action or imply review completion. Stage 9 remains outside this implementation.

## Known limitations

PY-05 checks supplied data only. It does not retrieve evidence, calculate QPA, validate a methodology's legal status, or use service date or billed amount to infer missing values. Configuration is supplied by the caller; no legal rulebook is bundled.

## Stage 9 end-to-end verification

`backend/tests/test_py05_end_to_end.py` reuses the Stage 8 PDF/request helpers and existing FastAPI test client. Synthetic claim scenarios run through the real shared orchestrator and downstream services, then deserialize the complete response and verify original values, findings, identifiers, page/text lineage, review indicators, and consumer-visible status. Coverage includes observation-only entry points, supported PDF evidence, absent amounts, conflicting observations, conflicting amounts/currencies across documents, corrupt/blank/encrypted PDFs, partial extraction, malformed document references, high-precision Decimal values, and stage-failure isolation. Downstream timestamps and assessment IDs are not asserted against fixed values; a single validated request snapshot is used when checking caller-input preservation.

The HTTP tests use a private in-memory SQLite database with the existing model and a scoped `get_db` dependency override. They create/read a synthetic dispute and verify that the API stores the supplied scalar QPA without invoking the document graph. The current `DisputeCreate` contract ignores unknown fields: an extra `py05_document_input` on an otherwise valid CRUD request is ignored, not processed or persisted. A graph-shaped request without required dispute fields returns 422. OpenAPI exposes neither the document-processing input nor the review package. These checks exercise the ASGI app in-process; they do not validate a deployed HTTP server or a live PostgreSQL database.

Separate checks forbid database-session creation during graph scenarios, confirm no review/assessment tables or dispute rows are created by graph execution in the isolated test database, and show that an explicitly recorded synthetic reviewer disposition does not change the original assessment. Re-running the graph still creates a new pending package with empty history: serializable review history does not provide durable graph resume. Observation-level evidence-reference strings remain unverified even when the extracted field text is supported; they are preserved for human review and do not cause fabricated documents.

Stage 9 introduces verification tests and this documentation only. No production-code fixes, endpoints, migrations, persistence, checkpoints, or Stage 10 functionality are added. HTTP document submission, persistent assessment/review history, role-policy integration, and durable human-review resume remain explicit dependencies for any deployed workflow that requires them.

## Stage 10 metadata reconciliation remediation

Assembly now reconciles the existing normalized PDF fields `currency`, `source`, `methodology`, and `methodology_version` with corresponding fields on every supplied `QPAObservation`. Currency is also compared with available `ClaimContext.currency`. The graph supplies the original validated `QPAValidationInput` and effective `QPAValidationConfig` to assembly; observation-only execution is unchanged. Standalone callers opt in through `qpa_input` and/or `qpa_config`. A core output alone has no original metadata fields and cannot reconstruct this context. Supplied input/core claim identities must agree.

Currency comparison uses the existing three-letter-code formatting convention (trim and uppercase), without inferring currency symbols or identities. Source, methodology and methodology-version comparisons trim surrounding whitespace but otherwise use exact identifiers: no case folding, aliases, inferred formulas, or version conversions. Original raw and normalized values are unchanged. `allowed_versions` applies only to QPA methodology versions; configuration `rule_version`, normalization rule versions, processing IDs, assessment IDs, filenames and document IDs are not compared as methodology versions or QPA sources.

Confirmed disagreements generate `qpa_<field>_metadata_conflict` findings with CONFLICT status. PDF membership violations against supplied `allowed_sources`, `allowed_methodologies`, or `allowed_versions` generate `qpa_<field>_metadata_unsupported` with FAIL, preserving existing configured-policy semantics. Allowlist entries are alternatives, not a preferred value; two allowed but contradictory concrete values still conflict. Missing required context, unsupported normalization, or incomplete candidate provenance produces `qpa_<field>_metadata_incomplete` with UNKNOWN, not an invented contradiction. Missing optional observation metadata is neutral. Existing Stage 5 insufficiency for missing PDF fields remains unchanged. A known contradiction retains precedence even if extraction elsewhere is incomplete.

Reconciliation uses candidate structural findings and Stage 5 candidate reference findings to avoid asserting confirmed conflicts from unassessable evidence. Findings retain PDF document IDs, candidate indexes, pages/offsets, raw/normalized values, observation indexes/values, observation evidence references, and applicable allowlist values. Full original candidates and findings remain in the existing evidence result; no new public output schema is introduced. Status precedence remains `conflict > fail > unknown > pass`, with review required for every non-pass result.

Existing graph wiring carries assembly findings into PENDING review packages and compatible `QPAValidationOutput` results. The unmodified core result remains in the assembly/detail; a conflicting projected result has no `validated_qpa`. Shared orchestration and PY-13/PY-15/PY-16 use the same existing contracts, without duplicated reconciliation code. No legal rules, evidence authentication, endpoints, migrations, durable resume, or PY-07 changes are introduced.
