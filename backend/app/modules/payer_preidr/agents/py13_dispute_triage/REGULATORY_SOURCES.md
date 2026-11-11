# PY-13 sources and policy governance

## Source inventory

- Requirements source: PY-13 Dispute Triage & Prioritization Agent Phase 1 task text supplied for this implementation.
- Existing interface sources: in-repository PY-05 `qpa_schemas.py`, and PY-07, PY-08, PY-11, and PY-12 response schemas. They define data contracts, not regulatory authority.
- A separate Pre-IDR Payer PRD was not found in the repository during implementation. This document does not claim a PRD mapping beyond requirements stated in the task.

No external regulatory deadline, legal eligibility rule, QPA methodology, batching rule, fee schedule, or approved business prioritization policy is embedded in PY-13. PY-08 remains authoritative for its configured deadline calculation; PY-13 only consumes its result.

## Rule governance

Production triage policy must pin category mappings, factor weights, priority thresholds, financial amount basis and currency, financial/age bands, escalation categories, effective dates, version, source reference and pinpoint, owner, and approver. The production registry is empty. Rules must be enabled and approved to execute; test-only rules additionally require explicit fixture opt-in and must not be promoted as production policy without independent governance review. PY-08-reported overdue status and explicitly supplied cross-source conflicts route for escalation without introducing a deadline rule or business threshold. No rule configuration supplied with this package represents regulatory approval.
