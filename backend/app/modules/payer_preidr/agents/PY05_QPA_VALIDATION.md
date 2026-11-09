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

## LangGraph

`graph/py05.py` exposes `build_py05_graph()` with one typed state node. Valid input produces the serialized output contract. Schema errors produce an `unknown` result plus a `validation_error`; unexpected exceptions produce an `unknown` result plus a generic `system_error`. Exception text is not included in graph output.

## Known limitations

PY-05 checks supplied data only. It does not retrieve evidence, calculate QPA, validate a methodology's legal status, or use service date or billed amount to infer missing values. Configuration is supplied by the caller; no legal rulebook is bundled.
