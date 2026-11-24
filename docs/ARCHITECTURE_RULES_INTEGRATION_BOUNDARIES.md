# Provider Pre-IDR Engine — Architecture Rules & Integration Boundaries

## 1. Core system boundaries

| Component | Responsibility |
| :--- | :--- |
| **Provider Pre-IDR Engine** | Claim analysis, underpayment detection, eligibility, batching, evidence readiness, negotiation intelligence, and IDR preparation |
| **Provider CRM** | Case ownership, operational communication, open negotiation notices, offers/counteroffers, internal approvals, filing coordination, and tracking |
| **Payer CRM** | Payer-side operational case management and negotiation |
| **Payer Pre-IDR** | Independent payer-side dispute intelligence |
| **CMS / IDR Gateway** | Formal Federal IDR submission and external process |

> **Rule**: Do not duplicate Provider CRM operational communication and case-management features inside the Provider Pre-IDR Engine.

---

## 2. Claim source and idempotency

Claims may arrive from:
- Existing PostgreSQL database
- Provider billing/HIS/PMS
- External APIs
- Manual upload

Use a unified intake pipeline regardless of source.

A claim already present in the database must be discovered and processed rather than blindly inserted again. Preserve source identifiers, canonical claim identity, provenance, and idempotency keys. Duplicate detection must be explicit and auditable.

---

## 3. A02 financial source-of-truth

- A02 owns claim financial analysis.
- A02 requires accepted remittance evidence.
- A02 persists a versioned analysis snapshot.
- Downstream agents must reference the exact A02 analysis ID, version, and snapshot hash where required.
- A03 must not recalculate A02 financials.
- A12 must build on established A02 outputs rather than independently recreating source financial calculations.

If accepted remittance is unavailable, use the agreed remittance bridge and exception handling. Do not fabricate or infer a completed A02 financial analysis.

---

## 4. A03 underpayment rules

- A03 is explicitly invoked by the user; it must never run automatically after A02.
- A03 consumes persisted A02 analysis snapshots.
- A03 uses verified contractual reimbursement benchmarks from A11.
- Use deterministic Decimal calculations for financial amounts.
- LLMs may explain findings but must not perform financial calculations or make final eligibility decisions.
- CMS PUF averages and peer averages are reference signals, not proof of contractual underpayment.
- Validate patient responsibility and accepted remittance evidence carefully; do not blindly sum patient responsibility across adjudications.
- Preserve exact A02 analysis ID, version, and snapshot hash in A03 results.
- A03 does not make Federal IDR eligibility decisions; A05 owns that responsibility.

---

## 5. A05 eligibility rules

- Federal IDR eligibility is determined using deterministic, versioned rules.
- Preserve rule version, inputs, result, rationale, and exceptions.
- An LLM may help extract relevant evidence from unstructured information but cannot make the final eligibility decision.
- A potential underpayment is not automatically Federal IDR-eligible.
- Ineligible disputes should be routed to an appropriate alternative resolution path.

---

## 6. A06 deadline rules

- Calculate deadlines using actual event dates and applicable regulatory rules.
- Preserve source dates, rule versions, calculations, and exceptions.
- Do not hardcode a universal deadline for every claim or dispute.
- Calculate time-sensitive deadlines as soon as sufficient event-date information is available.
- Reassess deadlines when relevant dates or rule inputs are corrected.

---

## 7. A07 batching rules

- A07 proposes batches using deterministic rules.
- Validate all applicable batching criteria, compatibility requirements, time windows, and exclusions.
- Do not assume every eligible claim can be grouped with every other eligible claim.
- Do not automatically approve proposed batches.
- Preserve the claims included, exclusions, validation results, rule versions, and human approval.

---

## 8. Evidence rules

- Distinguish evidence collection from evidence readiness.
- Evidence collection occurs during individual claim/dispute processing.
- A09 extracts and normalizes document information.
- A10 assesses completeness, quality, consistency, and missing evidence.
- Reuse documents and extraction results already received; avoid duplicate uploads.
- Preserve document source, provenance, extraction history, and links to the canonical claim/dispute.

---

## 9. Negotiation rules

- A13 generates negotiation strategy and recommendations.
- A13 does not send offers, contact payers, or independently approve settlement positions.
- BATNA and internal settlement limits are confidential provider-side intelligence and must not be exposed to the payer.
- Provider CRM manages actual open negotiation communication, notices, offers, counteroffers, approvals, and follow-ups.
- Payer CRM manages the payer's operational workflow.

---

## 10. A15 package and submission rules

A15 has two distinct phases:

### Phase 1 — Negotiation readiness
Prepare the authorized negotiation package with relevant claim, dispute, financial, contractual, evidence, eligibility, deadline, batching, and strategy information.

### Phase 2 — Formal IDR preparation
If open negotiation fails and the dispute remains eligible, prepare the formal IDR package with required evidence and supporting information.

Both phases require human review/authorization before external action. A15 prepares packages; it does not independently submit them.

---

## 11. Human approval gates

Human decisions are required for:
1. Deciding whether to pursue a potential underpayment as a dispute.
2. Reviewing and approving proposed batches.
3. Approving the negotiation-readiness package before CRM handoff.
4. Approving settlement decisions according to provider policy.
5. Authorizing formal IDR submission.

---

## 12. Auditability and status

For every agent execution, preserve:
- Agent name and version
- Input references and source identifiers
- Execution status and timestamps
- Output reference and version
- Rule/model version where applicable
- Validation errors and exceptions
- Human decision and approver where applicable

Use explicit statuses such as:
- `Not started`
- `Queued`
- `Processing`
- `Completed`
- `Failed`
- `Needs review`
- `Blocked by dependency`
- `Approved`
- `Rejected`
- `Superseded`

Do not rerun completed work merely because a user revisits or refreshes a page. Use explicit retries, idempotency, and versioned snapshots.

---

## 13. End-to-end summary

**Login → Dashboard → Claims → A01/A08 → A09 → A02/A11 → A03/A04 → Provider dispute decision → Evidence collection → A05/A06/A10 → A07 → A12/A14 → A13 → A15 Phase 1 → Human authorization → Provider CRM/Payer CRM open negotiation → Settlement or A15 Phase 2 → Human authorization → Authorized formal IDR submission and tracking.**

This is a dependency-aware summary. Independent agents run in parallel when their required inputs are available; A14 is asynchronous; A15 has two phases.
