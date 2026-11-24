# Provider Pre-IDR Engine — Complete Frontend User Journey

> **Authoritative Specification:** This document defines the end-to-end frontend user journey, screen architecture, agent responsibilities (D1: A01–A07, D2: A08–A15), and operational boundaries for the Provider Pre-IDR Engine.  
> **Rule for Coding Agents:** Always consult this document when designing, implementing, or updating any frontend component, route, view, or agent interaction in `apps/provider-portal`.

---

## 1. Architectural Principles & Boundaries

1. **Product Boundary**: Provider Pre-IDR performs **intelligence, analysis, recommendations, and evidence preparation**. Provider CRM owns **Open Negotiation Notices, external communication, negotiation execution, and formal IDR submission**.
2. **Agent Ownership**:
   - **Developer 1 (D1)**: A01–A07 (Claim Intake, Analysis, Underpayment, CARC/RARC, IDR Eligibility, Deadline Intelligence, Batching Intelligence).
   - **Developer 2 (D2)**: A08–A15 (Document Intake, Document Intelligence, Evidence Readiness, Contract Pricing, Financial Analysis, Negotiation Strategy, Payer Intelligence, IDR Package Assembly).
3. **Screen Model**: The 15 screens are **navigation destinations and operational workspaces**, not mandatory rigid sequential steps. Some screens are revisited, and processing pipelines run in background tasks.
4. **Data Integrity**: Never fabricate financial values, regulatory facts, or processing results. A03 consumes persisted A02 snapshots and must never recalculate financials independently.

---

## 2. High-Level Lifecycle Architecture

```mermaid
flowchart TD
    subgraph Phase1["Phase 1: Intake & Registration"]
        S1["Screen 1: Login (JWT Auth)"] --> S2["Screen 2: Executive Dashboard"]
        S2 --> S3["Screen 3: Claims Work Queue"]
        S3 --> S4["Screen 4: New Claim Intake"]
        S4 -->|Parallel: A01 Claim Intake + A08 Doc Intake| S5["Screen 5: Claim Workspace"]
    end

    subgraph Phase2["Phase 2: Intelligence & Financial Analysis"]
        S5 -->|A02 Remittance Analysis + A09 Doc Intelligence| S6["Screen 6: A02 Results & History"]
        S6 -->|Persisted A02 Snapshot| S7["Screen 7: A03 Underpayment Detection"]
    end

    subgraph Phase3["Phase 3: Regulatory & Batching Intelligence"]
        S7 --> S8["Screen 8: Dispute Work Queue"]
        S8 --> S9["Screen 9: Dispute Workspace"]
        S9 -->|A04 CARC + A05 Eligibility + A06 Deadlines + A10 Evidence + A11/A14| S11["Screen 11: IDR Readiness Review"]
        S11 -->|A07 Batching Intelligence| S12["Screen 12: Deadline & Task Center"]
    end

    subgraph Phase4["Phase 4: Evidence & Strategy"]
        S12 --> S14["Screen 14: Financial Analysis (A12)"]
        S14 --> S13["Screen 13: Negotiation Intelligence (A13 BATNA)"]
        S13 --> S10["Screen 10: Evidence Center (A10 Checklist)"]
        S10 --> S15["A15 Package Assembly (Versioned IDR Package)"]
    end

    subgraph Phase5["Phase 5: Provider CRM Handoff & Negotiation"]
        S15 --> Handoff["Human Authorization & CRM Handoff"]
        Handoff --> Negotiation["Negotiation Center (Provider CRM + A13 Strategy)"]
        Negotiation -->|Resolved| Settlement["Settlement & Reconciled Payment"]
        Negotiation -->|Unresolved| Gateway["A15 Phase 2: CMS Gateway Formal IDR"]
    end
```

---

## 3. Step-by-Step Frontend User Journey

### Phase 1 — Login and Claim Intake

#### Step 1. Login (`Screen 1`)
- **User Actions**: User enters work email and password.
- **System Behavior**:
  - Backend authenticates credentials and issues secure JWT access token.
  - Role-based access control (RBAC) permissions are loaded into memory.
  - Organization context (Provider TIN / NPI) is initialized.
- **Next Destination**: Step 2 (Executive Dashboard).

#### Step 2. Executive Dashboard (`Screen 2`)
- **User Sees**:
  - Total adjudicated claims ingested.
  - Claims awaiting analysis.
  - Underpayments detected (\$ amount and count).
  - Potential dispute amount.
  - Potentially IDR-eligible claims (45 CFR § 149 qualified).
  - Upcoming statutory deadlines (30-day negotiation cliffs).
  - Dispute pipeline progression.
- **Primary Actions**:
  - Navigate to **Claims Work Queue**.
  - Click **New Claim Intake** to upload new remittances/claims.

#### Step 3. Claims Work Queue (`Screen 3`)
- **User Sees**: Ingested claims from provider billing/HIS/PMS systems.
- **Column Attributes**:
  - Claim ID / Canonical Reference
  - Patient Reference (HIPAA masked)
  - Payer Name & Plan Type
  - Provider Specialty / Facility
  - Date of Service (DOS)
  - Billed Amount
  - Allowed Amount
  - Paid Amount
  - Claim Status
  - Processing Status
- **User Actions**: Filter/search claims, inspect an existing claim, or launch a new intake.

#### Step 4. New Claim Intake (`Screen 4`)
- **User Submits**:
  - Original claim data (837 EDI or equivalent structured payload).
  - Payer adjudication information.
  - ERA/835 Remittance or EOB.
  - Line-level payment details, adjustment codes (CARC/RARC).
  - Supporting documents (PDF/TIFF records, itemized bills), if available.
- **Parallel Processing Engine**:
  | Developer | Agent | Responsibility |
  | :--- | :--- | :--- |
  | **D1** | **A01** | Claim Intake & Validation (schema check, patient match, NPI validation, registration) |
  | **D2** | **A08** | Document Intake (magic bytes check, checksum deduping, claim linking) |
- **Exception Rule**: If validation fails, the claim transitions to an `EXCEPTION` / `REWORK` state. It must **not** proceed as a successfully registered canonical claim.

---

### Phase 2 — Document Intelligence and Financial Analysis

#### Step 5. Claim Workspace (`Screen 5`)
- **Central Consolidated View**:
  - Canonical claim information and assigned ID.
  - Payer adjudication details.
  - Remittance balance status.
  - Document intake and indexing status.
  - Agent processing lifecycle ledger.
  - Historical snapshots and potential billing exceptions.

#### Step 6. Document Intelligence & Claim Analysis (`Screen 6` & Workspace)
- **Parallel Processing Streams**:
  | Agent | Owner | Responsibility |
  | :--- | :--- | :--- |
  | **A08** | D2 | Document Intake & Storage Verification |
  | **A09** | D2 | Extract information via OCR/AI and normalize clinical/billing text |
  | **A02** | D1 | Analyze claim financials using accepted remittance evidence |
- **Strict Remittance Rules**:
  - *Accepted remittance available* $\rightarrow$ A02 performs financial analysis.
  - *No accepted remittance* $\rightarrow$ A02 must **not** calculate financial figures.
  - *Receipt date available without remittance* $\rightarrow$ Preserve receipt date for downstream timing calculations.
- Normalized document outputs are published to downstream consumers.

#### Step 7. A02 Results & History (`Screen 6`)
- **User Reviews**:
  - Billed Amount vs. Allowed Amount vs. Paid Amount.
  - Line adjustments and patient cost-sharing responsibility.
  - Remittance reconciliation balance (`remittance_status`).
  - Financial discrepancies and anomaly severity score.
  - Analysis snapshot hash and version identifier.
- **Persistence Invariant**: A02 analysis snapshot is permanently persisted to the database. This snapshot becomes the immutable single source of truth for A03. **A03 must not independently recalculate A02 financials.**

---

### Phase 3 — Underpayment and Regulatory Intelligence

#### Step 8. A03 Underpayment Detection (`Screen 7`)
- **User Action**: Explicitly invokes A03 Underpayment Detection.
- **Data Inputs**: Consumes persisted A02 analysis snapshot + verified contractual reimbursement benchmarks.
- **User Sees**:
  - Potential underpayment amount (\$ variance).
  - Expected reimbursement vs. actual paid reimbursement.
  - Supporting contractual benchmarks and evidence.
  - Explainable detection rationale.
  - Confidence rating and statutory validation status.
- **Crucial Rule**: CMS Public Use File (PUF) averages and peer benchmarks are reference signals, **not legal proof of contractual underpayment**.

#### Step 9. Dispute Work Queue (`Screen 8`)
- **User Action**: Review, filter, and prioritize claims flagged with underpayment findings.
- **Capabilities**:
  - Filter by payer, dollar threshold, and aging.
  - Select candidate claims for dispute consideration.
- **Boundary Invariant**: A potential underpayment finding does **not** automatically become an approved dispute.

#### Step 10. Dispute Workspace (`Screen 9`)
- **User Action**: Reviews consolidated dispute evidence and authorizes creation of the canonical dispute record.
- **Downstream Agent Execution**:
  | Agent | Owner | Function |
  | :--- | :--- | :--- |
  | **A04** | D1 | CARC/RARC code interpretation and clinical rebuttal generation |
  | **A05** | D1 | Federal IDR eligibility statutory assessment (45 CFR § 149) |
  | **A06** | D1 | Statutory deadline intelligence and calendar rules |
  | **A10** | D2 | Evidence readiness checklist evaluation |
  | **A11** | D2 | Contract and pricing intelligence |
  | **A14** | D2 | Root cause analysis and payer behavioral intelligence |
- **Execution Rule**: A04 executes after A02. A05, A06, A10, A11, and A14 execute in parallel once their respective prerequisites are met.

#### Step 11. IDR Readiness Review (`Screen 11` — The Batching Engine)
- **Deterministic Workflow**:
  1. **A05** assesses Federal IDR eligibility.
  2. **A06** calculates applicable statutory deadlines.
  3. **A10** assesses evidence readiness against checklists.
  4. **A11** supplies contract and pricing benchmarks.
  5. **A14** supplies root cause and payer intelligence.
  6. **A07** proposes claim batches using deterministic batching rules (same provider, same payer, same service code cohort).
  7. Batch validation flags incompatible claims or statutory exceptions.
  8. Provider reviews, adjusts, and approves proposed batches.
- **Rule**: Claims are not ready simply because they are grouped. Eligibility and required evidence must be verified before approval.

#### Step 12. Deadline & Task Center (`Screen 12`)
- **User Reviews**:
  - 30-business-day Open Negotiation expiration dates.
  - 4-business-day Federal IDR filing windows.
  - Upcoming operational milestones and missing evidence alerts.
  - Tasks requiring human attention.
- **Division of Labor**: A06 computes deterministic statutory deadlines. Provider CRM manages task assignment, team reminders, and human operational scheduling.

---

### Phase 4 — Financial Strategy and Dispute Preparation

#### Step 13. Financial Analysis (`Screen 14` / Workspace)
- **Agent A12**: Performs secondary financial modeling and settlement threshold projections using the established A02 financial analysis (without replacing or recalculating it).
- **User Reviews**: Financial dispute summary, fee exposure projections, and recovery net yield.

#### Step 14. Negotiation Intelligence (`Screen 13`)
- **Agent A13**: Produces negotiation strategy options and BATNA (Best Alternative to a Negotiated Agreement).
- **User Reviews**:
  - Recommended opening offers and target settlement range.
  - Supporting evidentiary arguments for negotiations.
  - Internal settlement limits.
- **Security Rule**: **BATNA and internal settlement limits are private, provider-side confidential intelligence.** They must **never** be exposed to payers or transmitted in external notices.

#### Step 15. Evidence Center (`Screen 10`)
- **User Reviews & Organizes**:
  - Primary claim documents and 835 ERA / EOB vouchers.
  - Certified medical records and operative notes.
  - Contract rate schedules and QPA benchmark calculations.
  - Extracted document entities from A09.
- **A10 Integration**: A10 audits evidence completeness. The provider can upload missing records to clear requirement gaps prior to package assembly.

#### Step 16. IDR Preparation (`A15 Assembly`)
- **Agent A15**: Assembles the complete, versioned IDR preparation package containing:
  - Canonical claim and dispute identity.
  - Statutory eligibility determination (A05).
  - Batching group configuration (A07).
  - A02 financial baseline and A12 financial summaries.
  - Certified evidentiary packet (A10).
  - Negotiation strategy and position memo (A13).
  - Statutory deadlines and calendar ledger (A06).
- **Authorization Rule**: The provider must review and explicitly authorize the package. **No automatic submission to external portals is permitted.**

---

### Phase 5 — Provider CRM Handoff and Negotiation

#### Step 17. Human Authorization & Controlled Handoff
- The provider reviews and approves the A15 dispute preparation package.
- The package is transmitted to **Provider CRM** via a controlled API / event integration.
- **Provider CRM Manages**:
  - Operational case assignment to negotiators.
  - Delivery of the formal Open Negotiation Notice to the payer.
  - Tracking the 30-business-day negotiation clock.
  - Ingestion of counteroffers and external correspondence.

#### Step 18. Negotiation Center (`Screen 13`)
- **Role Split**: Provider Pre-IDR provides continuous decision intelligence and BATNA guidance, while Provider CRM carries out active communications with the payer CRM.
- **Two Possible Lifecycles**:
  ```
  Negotiation Outcome
  ├── [RESOLVED: Settlement]
  │   ├── Agreed settlement amount recorded
  │   ├── Payment tracking and 835 reconciliation
  │   └── Case closure & yield analytics
  └── [UNRESOLVED: Formal IDR]
      ├── Statutory eligibility recheck
      ├── A15 Phase 2: Formal IDR Submission Packet Assembly
      ├── Provider Executive Authorization
      └── Controlled submission to Federal CMS IDR Gateway
  ```

---

## 4. Frontend Screen Inventory Summary

| # | Screen Name | Key Agents | Core Responsibility |
| :-: | :--- | :---: | :--- |
| **1** | **Login** | Auth Engine | JWT authentication, RBAC, organization context. |
| **2** | **Executive Dashboard** | Core Reporting | High-level financial KPIs, underpayment counts, statutory alerts. |
| **3** | **Claims Work Queue** | A01 | Ingested claim inspection, filtering, and status tracking. |
| **4** | **New Claim Intake** | A01 + A08 | Parallel claim schema validation and document upload. |
| **5** | **Claim Workspace** | A01 + A08 | Consolidated canonical claim and document dossier. |
| **6** | **A02 Results & History** | A02 + A09 | Remittance financial analysis and OCR extraction results. |
| **7** | **A03 Underpayments** | A03 | Contractual underpayment assessment and variance detection. |
| **8** | **Dispute Work Queue** | Pre-IDR Queue | Prioritizing and triaging potential disputes. |
| **9** | **Dispute Workspace** | A04, A05, A06, A10, A11, A14 | Multi-agent dispute preparation and statutory assessment. |
| **10** | **Evidence Center** | A10 | Checklist verification, document chunk linking, evidence readiness. |
| **11** | **IDR Readiness Review** | A07 + A05/A06/A10/A11 | Deterministic claim batching and multi-claim dispute packaging. |
| **12** | **Deadline & Task Center** | A06 | Deterministic calendar rules, milestone countdowns, and alerts. |
| **13** | **Negotiation Center** | A13 | Provider-side strategy, confidential BATNA, and offer analysis. |
| **14** | **Financial Analysis** | A12 | Secondary financial modeling and IDR fee-exposure projections. |
| **15** | **IDR Preparation Package** | A15 | Assembling certified, versioned IDR package for CRM handoff. |

---

## 5. Checklist for Frontend Developers

When building or modifying any screen in `apps/provider-portal`:
- [ ] Confirm screen maps to one of the 15 documented destinations.
- [ ] Ensure D1 vs. D2 agent boundaries are preserved.
- [ ] Verify A02 financial snapshots are treated as immutable by downstream views.
- [ ] Verify private provider intelligence (BATNA, settlement minimums) is flagged as confidential.
- [ ] Ensure no UI button triggers direct external payer contact or automatic arbitration filing (Provider CRM boundary).
- [ ] Verify all patient identifiers displayed on screen adhere to HIPAA masking rules (`PT-***821`).
