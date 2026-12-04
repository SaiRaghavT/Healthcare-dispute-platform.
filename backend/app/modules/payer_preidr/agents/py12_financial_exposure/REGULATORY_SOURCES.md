# PY-12 source inventory and rule governance

## Requirements source

- Pre IDR Engine for Payer PRD v1.0, 30 October 2026, requirements PIDR-P-FR-027, -028, -029, and -031, supplied in the implementation task. The repository checkout did not contain a separate PRD document during implementation.
- Existing payer-agent contracts were inspected for architecture patterns. They are not treated as financial or regulatory authorities.

## Regulatory and business references

No fee schedule, interest/penalty rule, settlement guideline, or regulatory calculation source has been independently verified or approved for this implementation. No production values are configured. Callers must provide auditable source references for each explicit assumption; references are provenance, not proof of legal applicability.

## Governance

Production financial rules must include a unique rule ID/version, currency, effective dates and applicability, approval status, activation state, and source reference. Only enabled approved rules may be selected. Fixture-only rules require explicit test-fixture opt-in and must never be shipped as production assumptions. The default production rule registry is empty. Rule selection does not itself establish legal applicability or authorize financial action.
