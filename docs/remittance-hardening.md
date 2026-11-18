# Remittance security and processing boundary

## Client authentication

Remittance routes use a configured bearer credential and client identity:

- `REMITTANCE_API_TOKEN`: secret API credential.
- `REMITTANCE_API_CLIENT_ID`: identity recorded as the authenticated client.
- `REMITTANCE_API_SCOPES`: comma-separated scopes such as `remittance:read,remittance:ingest,remittance:match,remittance:review,claim-analysis:execute`.

The current backend has no human identity provider. Manual-resolution requests retain the caller's reviewer ID as `asserted_reviewer_id`, mark it unverified, and separately persist the authenticated API client. A client with `remittance:review` can submit a resolution; this does not prove which human made it. Integrate a real user identity provider before treating the asserted reviewer as verified.

The remittance API uses `remittance:ingest` for artifact upload and batch ingestion, `remittance:read` for batch/transaction/evidence retrieval, `remittance:match` for matching, and `remittance:review` for artifact retrieval, reviewer resolution, and explicit transaction reconciliation. A02 execution POST routes separately require `claim-analysis:execute`; `remittance:review` does not grant A02 execution. Client identity and scopes come from configured server-side token settings; request headers cannot grant scopes or replace the client identity. Artifact responses use opaque IDs and do not return storage paths.

## Protected local artifacts

Set `REMITTANCE_ARTIFACT_ROOT` to an absolute directory dedicated to remittance files. There is no implicit production path. Optional settings are `REMITTANCE_MAX_FILE_BYTES` (defaults to 10 MiB), `REMITTANCE_ARTIFACT_ACCESS_POLICY`, and `REMITTANCE_ARTIFACT_RETENTION_POLICY`.

The adapter accepts `.x12`, `.edi`, and `.835` files with an ISA signature, names stored objects by SHA-256, refuses conflicting overwrites, and preserves the uploaded bytes. It creates a private directory and applies restrictive POSIX modes or a Windows ACL for the current service account. The API requires the ingest/review client scopes for upload/read; raw bytes are never placed in logs or static paths. This is local filesystem storage. It does not provide encryption at rest, cloud storage, backups, or a user-specific authorization service.

## X12 and reconciliation status

Upload stores the original artifact and currently accepts normalized Contract v1.0 evidence; it does not parse raw X12 into that contract. Reconciliation is not run during ingestion. An authorized user explicitly requests recalculation for a persisted transaction, which calculates the contract's exact equation `BPR - (sum of active CLP paid amounts + sum of reported PLB amounts)` using `Decimal` and persisted signed amounts. It emits `BALANCED` or `DISCREPANCY` only when batch validation, currency, and correction lineage are evaluable. Missing, invalid, conflicting, or pending evidence stays `INCOMPLETE` or `CURRENCY_CONFLICT`. Each result is append-only and retries with identical evidence return the existing result. Caller-submitted reconciliation results are not accepted as derived. Raw X12 mapping and sign conventions remain unverified against a licensed implementation guide and payer companion guides; these calculations are not a claim of 835 conformance.

## A02 snapshot behavior

New staged and canonical A02 source snapshots include only the latest `MATCHED` remittance decisions targeted at that claim. The snapshot includes the batch hash/version, transaction identity/payment trace, adjudication and service-line evidence, matching ruleset, reconciliation state, and correction lineage. Collections are sorted before canonical serialization. The persistence phase re-reads accepted evidence under a share lock; a changed decision causes the existing stale-source check to fail and retry. Historical analysis rows are not rewritten.

A02 runs only when its staged-claim or canonical-claim analysis POST route is called; remittance upload, ingestion, matching, and reconciliation do not trigger it. Both execution POST routes require the configured bearer token and the distinct `claim-analysis:execute` scope. The authenticated principal is an API client; this does not establish a verified human identity or persist a human actor attribution for A02 runs.

For local provider-portal development without a gateway, set `REMITTANCE_API_TOKEN`, `REMITTANCE_API_CLIENT_ID`, and `REMITTANCE_API_SCOPES=claim-analysis:execute` in the repository-root `.env`. Set the same token as `A02_DEV_PROXY_TOKEN` in `apps/provider-portal/.env.local`. The Vite development proxy attaches it only to the staged and canonical A02 execution POST routes; it is not included in the browser bundle or other API requests. Restart both backend and Vite after changing these values. Never commit either local env file.

When the latest analysis has the same canonical source snapshot and persisted analysis outputs, an explicit retry returns that immutable analysis rather than creating another version. Changed source evidence or changed analysis outputs create a new version. Versions and outputs remain append-only; only the latest marker transitions.

Correction chains can span batches and are validated across all persisted adjudications. Incomplete out-of-order chains remain pending; duplicate identities, cycles, invalid transitions, and ambiguous active leaves are conflicts. A02 retains matched chain events for traceability and marks only a validated active leaf as payment-active. Artifact files remain on local storage without encryption-at-rest or backup guarantees; filesystem ACL behavior requires verification under the deployed service account.

A02 retains robust MAD cohort statistics and CMS PUF fallback as its statistical baseline. Negative active payments are retained but are not anomaly-scored because sign alone does not establish their event meaning. A separate unsupervised Isolation Forest training/evaluation path and explicit `anomaly.ml_results` output are documented in [A02 Payment Anomaly Detection ML](./a02-payment-anomaly-ml.md). The repository has no representative reviewed training dataset or approved model artifact, so default A02 inference reports `MODEL_UNAVAILABLE` for otherwise eligible evidence; incomplete, ambiguous, or currency-conflicted payment evidence reports an explicit no-score status. The ML result never silently substitutes the MAD baseline. Cohort and PUF benchmark inputs are persisted in analysis details but are not part of the claim source snapshot hash. A rerun with changed derived anomaly outputs can therefore create a new analysis version with the same source snapshot hash.

## A02 remittance financial projection

A02 applies only complete, accepted, matched, validated active adjudication amounts, with the claim currency matching the reported currency. Claim-level and service-line amounts remain parallel evidence: the claim amount is used for claim-level calculations, line amounts for line calculations, and the two scopes are never added together. When a claim amount is absent, a complete set of matched service-line amounts can supply its value. Partial or ambiguous line evidence is retained but not applied. The source claim, remittance-reported amounts, selected calculation values, exact differences, confidence, conflicts, and completeness statuses remain separately available in the analysis details.

Claim and service-line payment reliability are reported separately. Incomplete, ambiguous, currency-conflicted, or conflicting evidence is labeled not reliable for remittance-based conclusions; source claim amounts remain visible and any source-based calculation is explicitly marked as not remittance-verified.

Line matching requires an exact normalized procedure code. An exact procedure qualifier, a service-line date qualified as `472` and sourced from a `DTM` segment, or a numeric unit count with no unit-measure code can disambiguate duplicate procedure codes only when the corresponding A01 line attribute is present and equal. A unique procedure-code candidate is the fallback when no available attribute conflicts; duplicate candidates without a verified tie-breaker are not applied. Modifiers and qualified service-line references are not used because A01 does not currently retain comparable modifier values or define a mapping from remittance references to its internal line identifiers.

The versioned [A02 Financial Evidence Projection Contract v1.1](./a02-financial-evidence-contract.md) defines signed active payments, separate claim/service-line CAS reconciliation, provider-only PLB handling, source precedence, equations, duplicate prevention, incompleteness, and validation rules. It layers on normalized Contract v1.0 without changing its ingestion schema or claiming raw X12 conformance.

Finite negative active payment amounts are applied as signed `Decimal` values; the sign alone does not establish a reversal or recoupment. Validated lineage selects active leaves and excludes reversed/superseded ancestors. A02 persistence constraints permit signed paid fields and payment ratios while retaining nonnegative billed, allowed, and disputed constraints. CAS is reconciled separately as `billed - paid - signed CAS` (claim scope) and `line billed - line paid - signed line CAS` (line scope); it does not overwrite payer-reported allowed or paid values. Patient responsibility remains separate. PLB remains provider-level because Contract v1.0 has no typed claim attribution.

The normalized contract does not distinguish a reversal's full-total amount from a delta against its predecessor. A02 therefore uses the signed amount on the validated active leaf and does not reconstruct historical cash flows. Raw X12 signs, CAS group/CARC payer semantics, and companion-guide rules remain external dependencies requiring licensed review and explicit contract changes.
