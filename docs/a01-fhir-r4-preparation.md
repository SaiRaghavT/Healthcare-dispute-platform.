# Independent A01 FHIR R4 preparation — proposal only

No schema, mapper, calculation or database changes are implemented by this proposal.
The accompanying fixtures are entirely synthetic and are not samples from the
application database. Directory references require mocked resolution in tests.

## Current implementation and gaps

Reviewed `schemas/claim.py`, `schemas/api.py`, A01 normalizer, business/reference
validators, duplicate detector, persistence, canonical service and import API.
FHIR models allow unknown fields, while normalized models reject unknown fields.
Allowing an input field does not mean it is validated or normalized.

| Source | Current normalized output | Proposed addition or policy |
| --- | --- | --- |
| id | source_claim_id | Retain resource identity; keep business identifier separate |
| identifier | Raw only | identifiers[], selected_business_identifier, selection_status/reason |
| status | claim_status, unrestricted text | R4 status validation; only active may register in this workflow |
| type | text first, otherwise first coding | Preserve concept/codings; select recognized code independently of display text |
| use | Raw only | claim_use; only claim may register in this reimbursement workflow |
| patient | patient_reference; directory patient_id | Preserve typed reference; exact scoped, active, unambiguous resolution |
| created | date only | created_value, created_precision, created_at when full timestamp; retain compatibility date |
| provider | provider_reference; organization ID | Preserve typed reference; organization resolver required; other valid FHIR provider types need explicit adapters |
| insurer | payer_reference; organization ID | Exact payer resolution; do not guess from patient or provider |
| priority | Raw only | priority concept/codings |
| diagnosis | Raw only | diagnoses[] with sequence, coded/reference choice and type |
| insurance | Raw only | insurance[] with sequence, focal and coverage reference; resolution state |
| item | lines[]; positive unique sequence | Preserve source line order and source paths; reject ambiguous choice fields |
| productOrService | First coding becomes service code/system | Preserve all codings and selection decision |
| modifier | Raw only | modifier_concepts[] and selected modifier code/system per concept |
| quantity | units from value only | Preserve unit/system/code and explicit missing state |
| unitPrice | Raw only | source_unit_price and its own currency; never treated as net |
| net | source_net_amount and currency | Preserve explicit source value; do not infer |
| supportingInfo | Raw only | supporting_info[] with sequence/category and typed value/timing |
| total | billed_amount and currency | Preserve supplied total without summing or replacing it |
| servicedDate/servicedPeriod | Date supported; period unnormalized | Preserve date-versus-period choice; do not invent a single date for a period |
| locationCodeableConcept | POS parser output | Retain existing POS behavior and raw representation |
| detail/subDetail | Raw only | Flag unsupported grouped lines before registration; never silently flatten/double count |
| meta/extension | Raw only | Preserve version/profile/extension provenance; unsupported modifierExtension blocks registration |

Add versioned `NormalizedIdentifier`, `NormalizedCoding`, `NormalizedDiagnosis`,
`NormalizedInsurance`, `NormalizedSupportingInfo`, reference and provenance models.
Store original concept arrays alongside selections. Add normalization schema,
mapper and selection-policy versions. Extend NormalizedClaimResponse with the
same approved fields: otherwise its extra-forbid policy rejects the new mapping.
This is a proposed JSON/Pydantic contract change, not permission to add DB columns.
Review persistence separately before deciding whether any indexed columns are needed.

## Explicit proposed policies

1. **Identifiers.** Keep source_claim_id as the FHIR resource ID. Preserve every
   business Identifier. Select using a connector-specific ordered system allowlist,
   then configured identifier-use precedence (official before usual). Require a
   nonblank value. Equivalent repeated system/value pairs may collapse in a derived
   index only. Distinct equally ranked candidates are AMBIGUOUS and block approval.
   Do not select the first entry or equate different identifier systems. Without a
   configured namespace, retain identifiers as UNSELECTED; source identity still
   works. Resource ID remains required by our import profile even though that is
   an application requirement, not a universal FHIR-create requirement.
2. **Coding.** Preserve every Coding including system, version, code, display and
   userSelected. Apply a versioned, field-specific system precedence. Select a
   unique supported code; userSelected alone cannot override an unsupported system.
   Distinct codes at the same precedence are ambiguous. Never infer code from
   display/text. Reordering equivalent codings must not change selection.
3. **Diagnoses.** Preserve every diagnosis with its positive unique sequence and
   exactly one diagnosisCodeableConcept or diagnosisReference. Preserve source
   order and diagnosis types; maintain a sequence lookup for item.diagnosisSequence.
   Do not collapse diagnoses to one code or invent a principal diagnosis. Resolve
   Condition references explicitly; unknown/ambiguous links remain unresolved.
4. **Modifiers.** Preserve each CodeableConcept, coding systems and source order.
   Use per-concept selection. Do not blindly sort, deduplicate or uppercase codes
   across systems. A derived matching set may be added only with a named policy.
   Missing and ambiguous modifiers must never be treated as verified no-modifier
   evidence. This change does not enable modifier-specific A03 calculations.
5. **Insurance.** Preserve all entries, unique positive sequences and exactly one
   focal entry for this supported claim profile. Retain coverage reference and
   other coordination information. Resolve Coverage in the authorized source/tenant,
   validate beneficiary against patient and payer against insurer, and record
   effective-period checks where service dates are known. Never use a member ID as
   an internal patient ID. No network dereferencing of source URLs. Unsupported
   reference types/forms are review blockers, not fabricated matches.
6. **Amounts/quantity.** Missing net and quantity remain None, with separate
   missing/null/empty/invalid issues. Do not compute net from unitPrice, quantity or
   factor, or assume quantity 1. This is an explicit conservative A01 policy, not
   an assertion that FHIR defines no default arithmetic semantics. Supplied units
   must be finite and >0; net/unitPrice finite and >=0. Zero money is present.
   Preserve source precision; reject out-of-storage-range values before persistence
   rather than silently rounding. Warn on absent values; do not upgrade completeness.
   Preserve conflicting currencies and block approval; never infer USD. Do not
   import allowed, paid, benefit or adjudication amounts into A01.
7. **Created.** Accept valid R4 dateTime lexical forms, including supported partial
   precision. Preserve exact text and precision. Full timestamps require an offset;
   retain that offset and optionally derive a UTC instant. Set the compatibility
   claim_created_date only when a full calendar date exists, using the source-local
   date. Partial dates have no fabricated day. Never use created as service date,
   received timestamp or resource revision. Explicitly review leap-second handling;
   unsupported valid lexical cases must receive a clear capability error.

## Validation and registration gates

Separate FHIR structural/profile errors, unresolved references, duplicate/revision
review and optional-data warnings. Enforce strict positive integer sequences
(reject booleans and numeric strings), choice-field exclusivity, nonempty supplied
codes/identifiers, valid dates and resolvable diagnosis/supportingInfo links.
FHIR JSON null/empty elements are distinct from omission; reject them in the strict
R4 profile while retaining the original submission for diagnostics.

Required R4/profile fields must not remain optional simply because Pydantic accepts
them today. Version the stricter import profile to avoid silently breaking legacy
callers. Draft/cancelled/entered-in-error resources and non-claim use values cannot
register for this workflow. Unsupported grouped items, ambiguous primary coding,
unknown semantic modifier extensions and unresolved required references block
approval. Incomplete optional net/quantity remain warnings under current policy.

FHIR cardinalities and types are defined in the
[R4 Claim definitions](https://hl7.org/fhir/R4/claim-definitions.html); lexical time
rules are defined in [R4 data types](https://hl7.org/fhir/R4/datatypes.html#dateTime).
The selection, enrichment and approval gates above are proposed application policy.

## Source preservation and duplicate/revision policy

Current canonical import calls model_dump before the normalizer. That can inject
defaults, convert numeric values to strings and normalize dates. `raw_source` is
therefore not guaranteed to equal the submitted resource. The compatibility
target_dispute_id setter can also edit raw_source. Fixing preservation must precede
claims of exact original-payload provenance.

Capture original bytes and parsed JSON before Pydantic transformation; keep both
immutable and separate from workflow metadata. Record raw-byte hash separately
from canonical JSON/normalized snapshot hashes. Preserve missing versus null,
unknown fields, array order and decimal tokens. Use Decimal-aware parsing and a
defined lossless serialization strategy. Do not expose raw PHI in logs or fixtures.
Record connector/source namespace, declared FHIR release, resource ID, opaque
meta.versionId, meta.lastUpdated, receipt time, mapper/policy versions and selection
source paths. meta.versionId is not the FHIR release and must not be sorted as a
number. Keep existing registered canonical snapshots immutable.

Scope duplicate identity to provider tenant plus trusted source namespace and
resource ID. Identical resource identity/version/content is a replay candidate;
same identity/version with changed content is a conflict. A changed opaque version
requires revision review, never overwrite of the existing registration. Distinct
resource IDs with the same selected business identifier are duplicate candidates.
Different systems/tenants are not exact-identity matches. Existing attribute-based
patient/provider/payer/code/date matches remain review candidates, not automatic
merges. Corrected resubmissions need an explicit relationship and review policy.

## Test matrix for implementation

| Category | Cases and required outcome |
| --- | --- |
| Positive | Single identifier/coding; multiple equivalent codings; multiple diagnoses and valid sequence links; multiple coverages with one focal; date and offset timestamp; exact Decimal preservation |
| Negative | Wrong resourceType; missing required profile field; invalid status/use; blank ID/code; boolean/string/duplicate sequence; both diagnosis or serviced choices; dangling diagnosis/info sequence; ambiguous coding/identifier; unknown modifierExtension |
| References | Missing, wrong type, unsupported contained/reference-by-identifier, absent/inactive/ambiguous patient/provider/payer/coverage; cross-tenant/provider spoof; coverage beneficiary/payer mismatch; Condition unresolved |
| Monetary | Missing net/units stay None; zero net stays zero; zero/negative units invalid; negative/nonfinite money invalid; precision/scale overflow rejected before persistence; no unitPrice-derived net; header/line mismatch preserved; no paid/allowed ingestion |
| Boundary | Resource ID 64/65 and invalid characters under strict R4 profile; legacy 120 compatibility explicitly tested; leap day; offset date rollover; year/month precision; exact storage precision/scale and one beyond; code/identifier length limits; configured payload/item limits |
| Duplicate | Same ID/version/content replay; same version changed data conflict; changed opaque version revision review; new ID same business identifier candidate; separate tenants/namespaces; reordered equivalent codings stable; service-date conflicts prevent attribute match |
| Provenance | Exact request bytes/hash; unknown fields retained; omission vs null preserved; no source mutation on target association; stable source paths; no PHI logs; normalization idempotence and immutable registered snapshots |
| Compatibility | API response accepts new fields; old normalized snapshots readable; legacy dispute flow unchanged; source-only A01 outputs do not enable A03 contractual/modifier findings |

## Synthetic fixtures and current-schema probes

See `tests/fixtures/provider_preidr/a01_fhir_r4_synthetic/manifest.json`.
The fixtures deliberately include fields not normalized today and one timestamp
case rejected by the current date-only model. They are preparation inputs, not
evidence that the proposed schema is implemented or externally R4-validated.

Database-free current-code probes completed on all four fixtures:

- 01 normalizes without business errors/warnings (reference resolution not run).
- 02 is rejected at created because the current schema accepts dates only.
- 03 normalizes with MISSING_UNITS, MISSING_SOURCE_NET_AMOUNT and MISSING_CURRENCY;
  units/net remain None despite supplied unitPrice/header total.
- 04 is rejected at item[0].sequence; after isolating its diagnosis choice issue,
  the current code accepts both diagnosis choices, confirming the validation gap.
- Additional isolated probes confirm boolean True becomes line sequence 1 and
  request-model serialization changes the submitted resource representation.
- Direct normalization leaves input dictionaries unchanged in these probes and
  leaves allowed/paid amounts None. This does not establish end-to-end byte fidelity.

Only pure schema/normalizer/business-validator code ran; no database sessions,
reference queries, HTTP requests, migrations or fixture seeding were performed.

Implementation files, after proposal approval: schemas/claim.py, schemas/api.py,
claim_normalizer.py, business_validator.py, reference_directory.py,
reference_validator.py, duplicate_detector.py, claim_persistence.py,
services/canonical_claim_service.py and api/canonical_claims.py. Review legacy
api/a01_claim_intake.py and models/claim_intake.py source-metadata handling without
changing its existing dispute behavior implicitly. Add focused unit/API tests in
the existing A01 suites and new policy/provenance suites. No migration is prepared.
