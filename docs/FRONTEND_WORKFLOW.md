# Provider Pre-IDR Engine — Frontend Workflow

## 1. Final sidebar

| Navigation item | Purpose |
| :--- | :--- |
| **Dashboard** | Executive KPIs, claim statistics, underpayment value, dispute pipeline, and deadlines |
| **Claims** | Claim list, intake, individual claim workspace, financial analysis, underpayment, CARC/RARC, and evidence collection |
| **IDR Eligibility & Batching** | Eligibility assessment, deadline management, evidence readiness, batching, and IDR readiness |
| **Negotiation** | Negotiation strategy, BATNA, negotiation package, and CRM-linked negotiation progress |
| **Intelligence & Analytics** | Payer trends, root-cause insights, and financial analytics |
| **Integrations** | Billing/HIS/PMS, databases, APIs, and external connectivity |
| **Settings** | Users, roles, permissions, and application configuration |

---

## 2. Login

1. User enters credentials.
2. Backend validates credentials.
3. Backend issues JWT access credentials.
4. Application loads the user's role and permissions.
5. User is routed to the Dashboard.

---

## 3. Dashboard

**Display:**
- Total adjudicated claims
- Claims awaiting validation or analysis
- Underpayments detected
- Potential dispute value
- Disputes in progress
- IDR eligibility and readiness status
- Upcoming deadlines
- Processing exceptions

> **Important**: Dashboard metrics are read from persisted workflow and agent results. Opening the dashboard must not trigger agent execution.

---

## 4. Claims

### 4.1 Claims list
Fetch existing claims from the configured database and display claims received through supported integrations. Include filters for payer, provider, date of service, claim status, processing status, and exception status.

A claim already stored in the database must be discovered and processed, not blindly inserted again.

### 4.2 Claim intake
Support:
- Existing database claims
- Provider billing/HIS/PMS integrations
- External APIs
- Manual upload, where enabled

Normalize source data and preserve source identifiers. Apply idempotency and duplicate checks.

### 4.3 Initial processing
A01 Claim Intake & Validation and A08 Document Intake are initiated as parallel branches when their respective inputs are available.

A01 validates and registers the claim. A08 receives and classifies incoming documents and routes them to the appropriate processing paths.

### 4.4 Document intelligence
A09 extracts and normalizes information from documents using OCR/AI. Preserve document provenance and link extracted information to the canonical claim and document records.

### 4.5 Claim workspace
The Claim Workspace is the central individual-claim view. It should show:
- Claim and payer information
- Provider and service information
- Remittance availability and validation
- Documents and extraction status
- Agent execution status
- Financial analysis and snapshot history
- Underpayment findings
- CARC/RARC explanations
- Evidence collection status
- Exceptions and audit history

### 4.6 Financial analysis
A02 performs financial analysis only when accepted remittance evidence is available. It persists a versioned analysis snapshot.

A11 retrieves applicable contractual reimbursement benchmarks and pricing terms. A02 and A11 may run in parallel when their inputs are independently available.

### 4.7 Underpayment and code intelligence
A03 is explicitly invoked by the user. It consumes the persisted A02 snapshot and verified A11 contractual benchmarks. It must not recalculate A02 financials.

A04 interprets CARC/RARC codes and relevant denial or adjustment reasons using claim and remittance context.

The user reviews the findings and decides whether to pursue a dispute. A potential underpayment is not automatically an approved dispute.

### 4.8 Evidence collection
For a dispute the provider elects to pursue, the user reviews and organizes supporting evidence, including:
- Original claim information
- EOB/ERA and remittance
- Medical records
- Contracts and pricing documents
- Payment records
- Clinical and financial supporting documents

Reuse A09 extraction results. Do not require duplicate uploads of documents already received and processed.

---

## 5. IDR Eligibility & Batching

This sidebar section consumes completed claim/dispute records. Users should not re-upload claims.

### 5.1 Eligibility assessment — A05
Assess Federal IDR eligibility using applicable, versioned rules. Display the outcome, reasoning, exclusions, and exceptions. A05 owns eligibility decisions; an LLM must not make the final decision.

### 5.2 Deadline management — A06
Calculate applicable deadlines from actual event dates and the relevant regulatory rules. Show source dates, calculated dates, rule versions, exceptions, and upcoming or missed deadlines. Start calculations as soon as required dates are available; do not unnecessarily wait for evidence completion.

### 5.3 Evidence readiness — A10
Assess evidence completeness, quality, consistency, and missing documentation. A10 assesses evidence readiness; it does not decide Federal IDR eligibility.

### 5.4 Batching — A07
Propose groups of claims using deterministic batching criteria. Validate applicable compatibility requirements, time windows, exclusions, and other relevant rules. Show proposed batches and exceptions for human review. Do not automatically approve batches.

### 5.5 IDR readiness review
Consolidate:
- A05 eligibility results
- A06 deadline results
- A07 batching results
- A10 evidence-readiness results
- Relevant financial and contractual information

Require human review and approval before the package proceeds.

---

## 6. Negotiation

### 6.1 Negotiation strategy — A13
Present negotiation recommendations, opening position, BATNA, settlement scenarios, counteroffer guidance, and supporting rationale. A13 recommends; it does not independently send offers or communicate with the payer.

### 6.2 IDR preparation — A15 Phase 1
Prepare a negotiation-readiness package containing dispute details, financial analysis, contractual benchmarks, evidence references, eligibility, deadlines, batching information, and negotiation recommendations.

Require provider authorization before handing the approved package to Provider CRM.

### 6.3 Open negotiation
Provider CRM manages operational negotiation:
- Open negotiation initiation and notices
- Provider and payer communications
- Offers and counteroffers
- Internal approvals
- Follow-up tasks
- Negotiation history and status

Provider CRM integrates with Payer CRM. The Provider Pre-IDR Engine supplies intelligence and recommendations rather than duplicating CRM communication management.

### 6.4 Outcome
- **If settled:** Record the agreement in the appropriate CRM/workflow record. Track payment and reconciliation. Close the dispute when closure requirements are satisfied.
- **If unresolved:** Revalidate eligibility and deadlines. Invoke A15 Phase 2 for formal IDR package preparation, if the dispute remains eligible. Obtain human authorization. Submit through the authorized CMS/IDR submission integration. Track determination, payment, and reconciliation.

---

## 7. Supporting navigation

### Intelligence & Analytics
Show payer trends, recurring denial patterns, root-cause insights, and financial analytics. A14 supplies payer and root-cause intelligence asynchronously.

### Integrations
Manage connections to provider billing/HIS/PMS systems, databases, APIs, Provider CRM, Payer CRM, and authorized submission services.

### Settings
Manage users, roles, permissions, and application configuration.

---

## 8. User journey summary

**Login → Dashboard → Claims list → Individual Claim Workspace → Intake/validation and document processing → Financial and contract analysis → Underpayment and CARC/RARC review → Provider dispute decision → Evidence collection → IDR Eligibility & Batching → IDR Readiness approval → Negotiation → Settlement or Formal IDR.**

Not every claim follows the Federal IDR path. Claims that are not eligible must be routed to an appropriate alternative resolution path.
