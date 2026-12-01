# PY-12 source inventory and rule governance

## Requirements source

- Pre IDR Engine for Payer PRD v1.0, 30 October 2026, requirements PIDR-P-FR-027, -028, -029, and -031, supplied in the implementation task. The repository checkout did not contain a separate PRD document during implementation.
- Existing payer-agent contracts were inspected for architecture patterns. They are not treated as financial or regulatory authorities.
- Stage 6 uses operator-supplied exact wording for FR-027, FR-028, FR-029, FR-031, FR-034, FR-037, FR-043, FR-044 and FR-047 from `Pre_IDR_Engine_for_Payer_Editable_PRD (1).docx`, version 1.0, 30 October 2026. The requirement-by-requirement handoff distinguishes implemented PY-12 capabilities from partial cross-agent delivery and external blockers. The original document is not stored in this checkout; the supplied wording does not approve any regulatory rule.

## Regulatory and business references

No fee schedule, interest/penalty rule, settlement guideline, or regulatory calculation source has been independently verified or approved for this implementation. No production values are configured. Callers must provide auditable source references for each explicit assumption; references are provenance, not proof of legal applicability.

## Governance

Production financial rules (`PRODUCTION_FINANCIAL_REGISTRY` and default `PY12Config`) remain intentionally empty and inactive until regulatory sources are independently verified and approved. Governed rule bundles (`FinancialRuleBundle`) require explicit workflow state transitions (`DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `RETIRED`), nonblank jurisdiction/payer/currency/scope constraints, effective intervals (`assessment_date` or `service_date` in an explicit `governing_timezone`), authorized approver and release attestations, reviewed HTTPS `ArchivedSourceEvidence` with matching SHA-256 digests, and unique non-overlapping applicability. Caller-supplied `approved=True` flags or unverified scope hints never authorize fees, fee allocation, interest, or penalties. Fixture-only rules require explicit `allow_test_fixtures` opt-in and must never be shipped as production assumptions. Rule selection and exposure calculation never authorize settlement, offer submission, filing, or payment.
