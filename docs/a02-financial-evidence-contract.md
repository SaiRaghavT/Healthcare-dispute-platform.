# A02 Financial Evidence Projection Contract v1.1

This document defines A02's internal projection of accepted normalized remittance
Contract v1.0 evidence. It does not change the remittance ingestion schema or
define a comprehensive raw X12 element/loop mapping. It does not claim
compliance with an 835 implementation guide or payer companion guide.

Contract version is stored as `financial_evidence_contract_version` in the
remittance analysis details. The immutable normalized evidence, including
unselected and historical correction events, remains in the A02 source snapshot.

## Evidence eligibility and precedence

1. Apply amounts only from a latest accepted `MATCHED` decision for this A01
   claim and an adjudication with validated correction lineage.
2. Use only distinct validated active leaves for payment calculations. A
   reversed or superseded predecessor remains in history but is not counted.
   The leaf's `payer_paid_amount` is the signed amount for this projection; do
   not infer its event type from the sign.
3. If any accepted event in the claim's correction history has unresolved or
   conflicting lineage, apply none of its remittance financial values and mark
   the evidence incomplete.
4. For claim paid amounts, add distinct active-leaf values as signed `Decimal`
   amounts. Multiple independent active payments therefore add; zero is a
   reported zero; negative values reduce the net paid amount. Reversal and
   replacement status comes from validated lineage, never from amount sign.
5. Claim-level totals and service-line components are parallel scopes. Do not
   add them together. Use a claim total for claim calculations and matched line
   amounts for line calculations. A complete line total may supply a missing
   claim total, but only when every claim line is represented exactly once and
   currency agrees.
6. Paid amounts from distinct active adjudications are additive. Repeated
   payer-reported allowed amounts are not additive: use the common reported
   value once. If active allowed totals disagree, keep the source amount for
   calculation and mark remittance allowed evidence ambiguous. The same rule
   applies per service line.
7. Payer-reported allowed values take precedence over source allowed values
   only when they are complete, currency-compatible, and unambiguous. They are
   copied into A02 inputs, not written to canonical claim records.
8. Original claim values, remittance-reported values, selected calculation
   inputs, differences, provenance, match confidence, and evidence status are
   kept separately. A disagreement is never silently resolved.

## Signs and arithmetic

All amounts are finite `Decimal` values with an explicit ISO 4217 currency.
The source amount's sign is consumed as reported; A02 performs no sign
conversion:

- Positive paid amount: increases the signed active payment total.
- Zero paid amount: is complete evidence of zero payment.
- Negative paid amount: decreases the signed active payment total. It is
  allowed in A02 analysis paid fields and ratios, and is not by itself proof of
  reversal, recoupment, or any particular event type.
- Partial payments: add across distinct active adjudications.
- Corrected/reversed/superseded events: only validated active leaves contribute;
  their inactive ancestors remain traceable but do not contribute a second
  time. A replacement leaf contributes its own reported signed amount.

The normalized contract does not specify whether a reversal amount represents
the full reversal total or a delta against its predecessor. Consequently,
A02 applies the signed amount on the active leaf as reported and does not
reconstruct a cash-flow ledger from historical amounts. Integrations needing
delta-based reversal reconstruction must add an explicit, versioned amount-basis
field before changing this rule.

The existing A02 equations remain:

- `disallowed = billed - allowed`
- `disputed = max(0, billed - paid)`; a negative paid amount can therefore
  produce a disputed value greater than billed.
- `payment_ratio_billed = paid / billed` when billed is non-zero.
- `payment_ratio_allowed = paid / allowed` when allowed is non-zero.

Currency inputs must agree exactly after uppercase normalization. No currency
conversion is performed. A currency conflict blocks use of the conflicting
evidence. Financial calculation inputs use the existing two-decimal
`ROUND_HALF_UP` amount quantization and four-decimal ratio quantization. Source
values and CAS equations retain their original Decimal precision.

## CAS adjustments

Claim CAS and service-line CAS are separate evidence and separate equations.
Every unique active adjustment with a valid amount and matching currency is
included once at its declared scope. The signed value is used as-is for every
group and CARC; A02 does not infer a sign from CO, PR, OA, PI, CR, a CARC, a
RARC, or a payer.

Claim scope:

`claim_delta = source_billed - selected_signed_claim_paid - sum(signed_claim_CAS)`

Service-line scope, independently for each exactly matched line:

`line_delta = source_line_billed - selected_signed_line_paid - sum(signed_line_CAS)`

The residual is `net_reduction - signed_adjustment_total`. Exact zero is
`BALANCED`; an absolute residual of at most `0.05` is
`ROUNDING_VARIANCE`; a larger residual is `UNRECONCILED_GAP`. If all totals
exist but no CAS is present, zero net reduction is `BALANCED_NO_ADJUSTMENTS`;
non-zero net reduction is `MISSING_CAS`. Missing amounts yield `INCOMPLETE`;
currency disagreement yields `CURRENCY_CONFLICT`; an unmatched service-line
adjustment is preserved and marked incomplete/ambiguous.

CAS reconciliation is diagnostic evidence. It does not add CAS to paid,
subtract it from allowed, or alter the existing financial equations. This
avoids double-counting an adjustment already reflected in payer-reported
allowed or paid amounts. Multiple groups and CARCs are totaled separately in
analysis details. RARCs are retained as explanatory codes, not amounts.
`patient_responsibility_amount` remains a separate reported value; it is not
added to CAS because that could count the same responsibility twice.

Duplicate adjustment identity `(adjudication_id, adjustment_id)` is reported
but counted once. Contract v1.0 does not provide a global logical CAS identity
across different adjudications; cross-adjudication duplicates that do not
share a validated correction identity remain a contract limitation and are not
guessed from amount/code equality.

## PLB and transaction reconciliation

Provider-level adjustments (PLB evidence) remain at provider/transaction scope.
Contract v1.0 provides reason, optional reference, amount, date, and provenance,
but no typed claim attribution. A02 never allocates PLB to an individual claim,
including by dividing it across claims or matching an unqualified reference.
Positive and negative PLB values are preserved as signed provider-level
evidence, excluded from claim paid/allowed/CAS calculations, and duplicate
provider adjustment identities are counted once.

The remittance transaction equation is a separate processing-layer equation:
`BPR - (active CLP paid + reported PLB)`. CAS is not a contributor to that
equation. Its availability depends on the existing transaction ruleset and
validated currency/lineage. This equation is not an A02 claim financial
equation, and no raw X12 sign conversion is added here.

## Validation and incomplete evidence

- Invalid/non-finite amounts are not calculated; their reported evidence and
  source references remain visible.
- A02 payment persistence permits signed finite paid values and signed finite
  payment ratios. Billed, allowed, and disputed values remain nonnegative.
- Missing claim or line amounts remain missing; they are never coerced to zero.
- Ambiguous line matches, incomplete line sets, inconsistent currencies,
  conflicting active allowed totals, unresolved lineage, duplicate identities,
  and unsupported scope are surfaced in analysis details and warnings.
- Conflicting or incomplete evidence is not reliable for remittance-based
  conclusions. Claim-source values remain available when remittance selection
  is rejected.
- A02 analysis versions are append-only. A changed accepted evidence snapshot
  changes the source snapshot hash and creates a new version on explicit A02
  execution; ingestion, matching, or reconciliation does not execute A02.

## Raw 835 integration boundary

The canonical raw-835 integration verifies artifact bytes against the registered
SHA-256 before projection and currently accepts exactly one transaction set per
artifact. Multi-transaction artifacts fail closed rather than being partially
persisted. Reviewer associations are artifact- and tenant-scoped, and each SVC
approval must identify a line belonging to the approved claim. The A02 snapshot
retains the selected line IDs and reviewer provenance. Persisted adjudication
IDs are derived from the artifact identity and CLP occurrence, so repeated
X12 transaction control numbers do not collide in correction lineage.

The raw-835 projection maps a service-level Loop 2110 `AMT*B6` amount to
`payer_reported_allowed_amount`. It preserves the source amount as a `Decimal`
and retains the source segment reference, including its segment ordinal and raw
value. This is a reported value: the integration does not derive an allowed
amount from billed, paid, or CAS amounts. If `AMT*B6` is absent, allowed
evidence remains null.

The inspected official 005010X221 example set contained 31 samples and 53
`AMT*B6` segments across 19 files; every observed `B6` was in Loop 2110
service-line scope. Example 5a explicitly identifies `B6` as the allowed
amount and illustrates that it can differ from the service payment when an
additional tax payment is reported. The implementation also recognizes
claim-level `B6`, but these examples do not establish that usage; licensed TR3
verification remains outstanding. The examples contained no `N103`/`N104`
payer identifiers and no `PLB` segments. Their sample names and identifiers do
not establish real payer identity or payer-specific companion-guide
conformance.

Payer matching remains tenant-scoped and requires a reviewer-approved mapping.
Sample payer names or other sample values are not sufficient to resolve a
payer. A02 keeps complete transaction `MoneyEvidence` and also exposes its
reported amount as a scalar in the accepted snapshot for the existing A03
validator; A03 does not recompute A02 amounts.

## Test coverage

Focused projection tests cover signed negative payments with and without a
reversal event type, full/partial signed reversal events, replacement leaves,
multiple active payments, repeated and conflicting allowed amounts, claim and
service-line CAS, signed CAS across groups/CARCs, patient responsibility,
PLB non-attribution, duplicate CAS identity, currency conflicts, incomplete
CAS evidence, ambiguous line matching, and separation of claim and line
totals. Existing persistence and snapshot tests cover immutable history,
deterministic snapshots, idempotent retries, and new versions for changed
evidence. These tests do not establish raw X12 or payer-guide conformance.

## External dependencies and limitations

The internal contract does not establish comprehensive licensed X12
005010X221A1 element or loop mappings. The limited raw-835 mapping described
above does not establish all TR3 usage rules, X12 sign conversions,
payer-specific CAS interpretation, reversal delta semantics, or claim
attribution for PLB. Those require licensed implementation-guide and
companion-guide review plus explicit versioned contract decisions. No claim of
X12 or payer-guide compliance is made.
