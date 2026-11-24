# Provider Pre-IDR Engine — Agent Mapping & Execution Sequence

## 1. Agent ownership

| Agent | Name | Primary responsibility |
| :--- | :--- | :--- |
| **A01** | Claim Intake & Validation | Validate, normalize, identify duplicates, and register claim records |
| **A02** | Claim Analysis | Analyze claim financials using accepted remittance evidence and persist versioned snapshots |
| **A03** | Underpayment Detection | Detect and explain potential contractual underpayments using A02 snapshots and verified benchmarks |
| **A04** | CARC/RARC Intelligence | Interpret adjustment and remark codes in claim context |
| **A05** | Federal IDR Eligibility | Assess Federal IDR eligibility using deterministic, versioned rules |
| **A06** | Deadline Intelligence | Calculate applicable deadlines from actual dates and rules |
| **A07** | Batching Intelligence | Propose and validate compatible claim batches using deterministic rules |
| **A08** | Document Intake | Receive, classify, and route incoming claim documents |
| **A09** | Document Intelligence | Extract, classify, and normalize document information |
| **A10** | Evidence Intelligence / Readiness | Assess evidence completeness, quality, consistency, and gaps |
| **A11** | Contract & Pricing Intelligence | Retrieve and interpret applicable contractual reimbursement benchmarks and pricing terms |
| **A12** | Financial Analysis | Provide downstream financial and dispute-economic analysis using established A02 outputs |
| **A13** | Negotiation Strategy | Generate negotiation position, BATNA, settlement scenarios, and counteroffer recommendations |
| **A14** | Root Cause & Payer Intelligence | Identify payer patterns, recurring denials, and root causes; enrich downstream decisions asynchronously |
| **A15** | IDR Preparation | Prepare negotiation-readiness package (Phase 1) and formal IDR package (Phase 2) |

---

## 2. Execution sequence and dependencies

The numbered list below is a logical orchestration guide, not a requirement that every agent wait for the previous row. Independent branches should execute in parallel when their inputs are available.

### Stage 1 — Claim intake
1. **A01 — Claim Intake & Validation**
   - *Input*: adjudicated claim data from database, integration, API, or manual intake.
   - *Output*: validated/normalized claim record, duplicate result, canonical claim reference, validation exceptions.
2. **A08 — Document Intake**
   - Starts in parallel with A01 when documents are available.
   - *Input*: EOB/ERA/835 and other supporting documents.
   - *Output*: document records, document types, routing status, source/provenance.
3. **A09 — Document Intelligence**
   - Depends on A08 document availability.
   - *Output*: extracted and normalized document information, confidence/provenance, extraction exceptions.

### Stage 2 — Financial and contract intelligence
4. **A02 — Claim Analysis**
   - Depends on a validated claim and accepted remittance evidence.
   - *Output*: deterministic financial analysis and persisted snapshot with ID, version, and hash.
5. **A11 — Contract & Pricing Intelligence**
   - Runs independently/in parallel with A02 when contract and pricing inputs are available.
   - *Output*: applicable contractual benchmark, terms, source, effective dates, and verification status.

### Stage 3 — Underpayment and code intelligence
6. **A03 — Underpayment Detection**
   - Depends on the exact persisted A02 snapshot and verified A11 benchmark inputs.
   - Must be explicitly invoked; it does not run automatically after A02.
   - *Output*: potential underpayment findings, deterministic calculations, evidence references, and source snapshot binding.
7. **A04 — CARC/RARC Intelligence**
   - Uses claim and accepted remittance code information.
   - Can run in parallel with A03 when its own inputs are ready.
   - *Output*: code interpretation, denial/adjustment context, and relevant action explanations.
8. **Provider human decision**
   - Provider decides whether to pursue a potential underpayment.
   - Only an affirmative provider decision creates/advances a dispute record.
   - This is a human workflow gate, not an agent.

### Stage 4 — Eligibility, deadlines, evidence readiness
9. **A05 — Federal IDR Eligibility**
   - Uses required claim and dispute information.
   - *Output*: rule-based eligibility outcome, reasoning, rule version, and exceptions.
10. **A06 — Deadline Intelligence**
    - Uses actual relevant event dates and applicable rules.
    - Start as soon as sufficient date inputs are available.
    - *Output*: calculated deadlines, source dates, rule versions, and warnings.
11. **A10 — Evidence Intelligence / Readiness**
    - Uses A09 extraction results and the evidence collected for the dispute.
    - *Output*: evidence completeness, quality/consistency findings, and missing-item list.

> *Note*: A05, A06, and A10 are independent branches where their required inputs are available. They should not be artificially serialized.

### Stage 5 — Batching and advanced intelligence
12. **A07 — Batching Intelligence**
    - Uses eligible dispute candidates and the applicable claim/batch criteria.
    - *Output*: proposed batches, compatibility validation, exceptions, and rationale.
    - Requires human review/approval of proposed batches.
13. **A12 — Financial Analysis**
    - Uses persisted A02 results and relevant A11 contract/pricing information.
    - *Output*: downstream dispute economics and financial scenarios.
    - Must not replace or independently recalculate A02 source financials.
14. **A14 — Root Cause & Payer Intelligence**
    - Runs asynchronously when payer and claim-history inputs are available.
    - *Output*: payer trends, recurring denial patterns, root causes, and supporting insights.
    - Can enrich A12, A13, and A15 when results are available; do not make unrelated workflow stages wait unnecessarily.

### Stage 6 — Negotiation preparation
15. **A13 — Negotiation Strategy**
    - Uses dispute information, A12 financial outputs, A14 payer insights when available, and relevant evidence.
    - *Output*: negotiation position, opening offer recommendation, BATNA, settlement scenarios, counteroffer guidance, and rationale.
    - Recommendations require human review; A13 does not send offers.
16. **A15 — IDR Preparation Phase 1**
    - Consolidates information for negotiation readiness.
    - *Output*: package containing dispute details, financial/contract information, evidence references, eligibility, deadlines, batching, and negotiation recommendations.
    - Requires provider authorization before CRM handoff.

### Stage 7 — Negotiation and formal IDR
17. **Provider CRM ↔ Payer CRM**
    - CRM systems manage open negotiation notices, communication, offers, counteroffers, internal approvals, and negotiation tracking.
18. **Outcome decision**
    - *Settlement*: record agreement, track payment/reconciliation, and close as appropriate.
    - *No agreement*: revalidate applicable eligibility and deadlines before formal IDR.
19. **A15 — IDR Preparation Phase 2**
    - Invoked if negotiation fails and the dispute remains eligible.
    - Prepares the formal IDR package and supporting evidence.
    - Requires human authorization before submission.
20. **Authorized submission and tracking**
    - Provider CRM / authorized integration handles submission through the applicable CMS/IDR process.
    - Track determination, payment, reconciliation, and closure.

---

## 3. Parallel execution summary

| Parallel group | Agents | Condition |
| :--- | :--- | :--- |
| **Initial intake** | A01 + A08 | Claim and available documents received |
| **Document processing** | A08 → A09 | A09 follows document intake |
| **Financial/contract** | A02 + A11 | Independent required inputs available |
| **Underpayment/code** | A03 + A04 | A03 needs A02 + A11; A04 needs claim/remittance codes |
| **Eligibility/deadline/evidence** | A05 + A06 + A10 | Each runs when its own required inputs are available |
| **Payer intelligence** | A14 | Asynchronous, based on available payer/claim history |

---

## 4. Frontend-to-agent mapping

| Frontend page / workspace | Agent(s) |
| :--- | :--- |
| **Login** | None |
| **Dashboard** | Reads persisted workflow and agent outputs |
| **Claims list** | None; reads claim records |
| **Claim intake** | A01, A08 |
| **Document intelligence** | A09 |
| **Claim financial analysis** | A02, A11 |
| **Underpayment detection** | A03 |
| **CARC/RARC intelligence** | A04 |
| **Evidence collection** | A09 outputs and document/evidence management |
| **IDR eligibility** | A05 |
| **Deadline management** | A06 |
| **Evidence readiness** | A10 |
| **Batching** | A07 |
| **Financial intelligence** | A12 |
| **Intelligence & Analytics** | A14 |
| **Negotiation strategy** | A13 |
| **Negotiation/IDR package** | A15 |
| **CRM communication and offers** | Provider CRM integration, not an autonomous Pre-IDR agent |

---

## 5. Important interpretation

A01–A15 are all represented, but not all run once in a rigid linear chain. Agent execution is dependency-driven. A15 has two distinct phases. A14 is asynchronous. Human decisions and CRM actions are workflow steps, not agents.
