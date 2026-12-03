# Pre IDR Engine for Provider
## Detailed Functional User Stories

### Epic 1: User Access, Claim Intake and Case Management

#### US-001: Secure Authentication and Access Control

**User Story:** I want to securely log in to the application and access only authorized information and functionalities, so that confidential hospital, provider, and patient data remains protected.

**Acceptance Criteria:**
1. The application supports Single Sign-On (SSO) and Multi-Factor Authentication (MFA).
2. Access is controlled using organization, facility, TIN/NPI, specialty, department, role, and financial authority.
3. Unauthorized users cannot access restricted records, pages, or API operations.
4. User sessions and security-related activities are logged.
5. Access restrictions are enforced consistently across the application.

**PRD Reference:** PIDR-R-FR-001  
**Priority:** Must

#### US-002: Claim Intake and Candidate Creation

**User Story:** I want the application to receive claims and payment information from multiple sources and identify potential underpayment cases, so that claims requiring investigation can be processed efficiently.

**Acceptance Criteria:**
1. The application accepts data from payment variance feeds, ERA/EOB, payer portals, correspondence, files, APIs, work queues, and manual entry.
2. Imported information is associated with the relevant claim and payment records.
3. The application creates case candidates from qualifying source information.
4. Each candidate maintains the available claim, line, encounter, payment, remittance, provider, payer/plan, notice, IDRE, determination, and recovery identifiers.
5. Incomplete and invalid records are identified for further review.

**PRD Reference:** PIDR-R-FR-002, FR-003  
**Priority:** Must

#### US-003: Duplicate Claim and Case Identification

**User Story:** I want the application to identify duplicate, corrected, replaced, and previously disputed claims, so that the same claim line is not processed or filed multiple times incorrectly.

**Acceptance Criteria:**
1. The application detects duplicate case candidates.
2. Corrected or replaced claims are linked with their previous versions.
3. Existing disputes and prior filings are checked.
4. Related claim lines and reopened cases are identified.
5. Potential duplicates are flagged for review before further processing.

**PRD Reference:** PIDR-R-FR-004  
**Priority:** Must

#### US-004: Case Assignment and Work Queue Management

**User Story:** I want cases to be assigned, tracked, delegated, and escalated, so that every case has clear ownership and progresses through the appropriate workflow.

**Acceptance Criteria:**
1. Cases can be assigned to authorized users or team pools.
2. The application supports delegation and temporary coverage.
3. Cases requiring attention can be escalated.
4. Assignment and action authority are enforced.
5. Relevant case status and ownership information is available in work queues.

**PRD Reference:** PIDR-R-FR-005  
**Priority:** Must

---

### Epic 2: Underpayment Detection and Root Cause Analysis

#### US-005: Unified Claim Information View

**User Story:** I want to view complete claim, payment, provider, payer, and related case information in one place, so that I can investigate potential payment discrepancies without navigating multiple external systems.

**Acceptance Criteria:**
1. The application displays claim and claim-line identifiers.
2. Service date, procedure code, place of service, provider, patient, and payer details are available.
3. Billed, expected, allowed, paid, and patient-responsibility amounts are displayed.
4. Relevant payment and processing dates are visible.
5. Information is linked to its related records and remains subject to access permissions.

**PRD Reference:** PIDR-R-FR-006  
**Priority:** Must

#### US-006: Automated Underpayment Calculation

**User Story:** I want the application to compare expected reimbursement with actual payer payments, so that potential underpayments can be identified and evaluated.

**Acceptance Criteria:**
1. Expected payment is calculated using an approved contract, fee schedule, historical payment, QPA disclosure, or benchmark source.
2. The application calculates and displays the payment variance.
3. The underlying calculation methodology and source are available.
4. Data quality, confidence, and missing information are shown.
5. Cases with insufficient evidence are flagged rather than presented as confirmed underpayments.

**PRD Reference:** PIDR-R-FR-007, FR-009  
**Priority:** Must

#### US-007: Root Cause Classification

**User Story:** I want the application to identify and classify the reasons behind payment discrepancies, so that the appropriate corrective or recovery action can be determined.

**Acceptance Criteria:**
1. The application identifies underpayments, denials, bundling, and downcoding issues.
2. It identifies potential duplicate, timely-filing, authorization, coding, documentation, eligibility, and network-related causes.
3. The classified reason is associated with the relevant claim or line.
4. Supporting evidence and relevant data are available for review.
5. Uncertain classifications are distinguishable from verified findings.

**PRD Reference:** PIDR-R-FR-008  
**Priority:** Must

#### US-008: Recovery Pathway Routing

**User Story:** I want the application to identify the available resolution pathways for a payment discrepancy, so that claims can proceed through the most appropriate process.

**Acceptance Criteria:**
1. The application supports correction/rebill, appeal, contract issue, state dispute process, open negotiation, and Federal IDR pathways.
2. It also supports information requests, hold, withdrawal, and no-action outcomes.
3. The recommendation is linked to the claim information and supporting assessment.
4. The selected pathway is recorded in the case.
5. The application does not automatically treat all underpayments as Federal IDR disputes.

**PRD Reference:** PIDR-R-FR-010  
**Priority:** Must

---

### Epic 3: CARC/RARC Intelligence and Evidence Management

#### US-009: CARC/RARC Code Interpretation

**User Story:** I want the application to interpret claim adjustment and remittance remark codes, so that payment reductions and denials can be understood and addressed.

**Acceptance Criteria:**
1. Effective-dated CARC/RARC definitions are maintained.
2. Relevant code combinations, NUSA indicators, and payer-specific nuances are supported.
3. Remittance codes and denial text are mapped to recommended actions.
4. Required evidence is identified for the recommended workflow.
5. The code interpretation uses the applicable reference information.

**PRD Reference:** PIDR-R-FR-011, FR-012  
**Priority:** Must

#### US-010: Document and Evidence Management

**User Story:** I want supporting documents to be classified, organized, and linked to their respective claims and disputes, so that the required evidence can be reviewed efficiently.

**Acceptance Criteria:**
1. The application classifies and indexes ERA/EOB, claim forms, records, and authorization documents.
2. Contract/network evidence, QPA disclosures, correspondence, and notices can be associated with cases.
3. Document status is displayed as Available, Missing, Stale, Conflicting, Requested, or Approved.
4. The application identifies missing or conflicting evidence.
5. Authorized users can access the documents relevant to their cases.

**PRD Reference:** PIDR-R-FR-013, FR-014  
**Priority:** Must

#### US-011: Source-Linked Document Data Extraction

**User Story:** I want the application to extract relevant information from supporting documents with references to the original sources, so that extracted data can be verified.

**Acceptance Criteria:**
1. The application extracts configured fields from supported document types.
2. Extracted fields are linked to source locations or anchors.
3. Low-confidence extraction results are identified.
4. Uncertain results are routed for review.
5. Extracted data is not treated as verified when supporting evidence is insufficient.

**PRD Reference:** PIDR-R-FR-015  
**Priority:** Should

#### US-012: Evidence Integrity and Validation

**User Story:** I want the application to protect the integrity of clinical, coding, and documentary evidence, so that dispute packages contain only truthful and supported information.

**Acceptance Criteria:**
1. The application prohibits unsupported clinical evidence generation.
2. It does not fabricate medical coding information or documents.
3. Extracted and generated information must be supported by source evidence.
4. Conflicting or missing evidence is identified.
5. Relevant evidence changes and review actions remain traceable.

**PRD Reference:** PIDR-R-FR-016  
**Priority:** Must

---

### Epic 4: Federal IDR Eligibility and Pathway Assessment

#### US-013: Potential Federal IDR Eligibility Assessment

**User Story:** I want the application to assess potential Federal IDR eligibility using the relevant case facts and regulatory criteria, so that cases can be reviewed before entering the Federal IDR process.

**Acceptance Criteria:**
1. Eligibility assessment considers service type, provider/facility type, network, plan, and geography.
2. Applicable state processes, timing, notice, prior dispute, and payment information are evaluated.
3. Each criterion displays Pass, Fail, Unknown, or Conflict.
4. The rule source, effective date, supporting evidence, and explanation are shown.
5. Eligibility results are explicitly identified as advisory rather than binding.

**PRD Reference:** PIDR-R-FR-017, FR-018, FR-022  
**Priority:** Must

#### US-014: Recommended Dispute or Correction Pathway

**User Story:** I want the application to recommend an appropriate resolution pathway after evaluating claim facts and applicable rules, so that each case follows the correct process.

**Acceptance Criteria:**
1. The application evaluates available correction, appeal, contractual, state, negotiation, and Federal IDR pathways.
2. It can recommend requesting more information, holding, withdrawing, or taking no action.
3. Recommendations include a supporting rationale.
4. Cases with insufficient information are identified for further review.
5. Recommendations remain subject to appropriate human decision-making.

**PRD Reference:** PIDR-R-FR-019  
**Priority:** Must

#### US-015: Regulatory Deadline Calculation

**User Story:** I want the application to calculate applicable negotiation and IDR initiation deadlines, so that time-sensitive actions can be completed within the required windows.

**Acceptance Criteria:**
1. Open-negotiation periods are calculated using applicable rules.
2. IDR initiation windows are calculated from the relevant trigger events.
3. Extensions and cooling-off rules are considered.
4. Business-day calculations use the appropriate calendars.
5. Calculations are based on effective-dated, configurable rules rather than fixed assumptions.

**PRD Reference:** PIDR-R-FR-020  
**Priority:** Must

#### US-016: Eligibility Exception and Compliance Review

**User Story:** I want uncertain, conflicting, novel, or high-value cases to be reviewed before further action, so that regulatory and eligibility risks are appropriately managed.

**Acceptance Criteria:**
1. The application identifies cases requiring additional compliance review.
2. Such cases are routed to authorized reviewers.
3. Relevant facts, rule conflicts, and evidence are displayed.
4. The review decision and supporting rationale are recorded.
5. Advisory eligibility assessments are not presented as binding determinations.

**PRD Reference:** PIDR-R-FR-021, FR-022  
**Priority:** Must

---

### Epic 5: Intelligent Claim Batching

#### US-017: Batch Eligibility Validation

**User Story:** I want the application to validate which claim lines can be grouped into a dispute batch, so that batching follows the applicable requirements.

**Acceptance Criteria:**
1. Batching checks applicable provider and payer criteria.
2. Encounter, date, claim, code, specialty-code-range, and period rules are evaluated.
3. The applicable 50-line-item limit is enforced when required.
4. Eligible and ineligible claim lines are identified.
5. The reasons for inclusion or exclusion are shown.

**PRD Reference:** PIDR-R-FR-023  
**Priority:** Must

#### US-018: Intelligent Batch Suggestions and Duplicate Prevention

**User Story:** I want the application to generate compliant batching alternatives and prevent duplicate line inclusion, so that dispute preparation is efficient and accurate.

**Acceptance Criteria:**
1. Alternative batch combinations can be generated.
2. Included and excluded claim lines are displayed.
3. Each alternative provides its supporting rationale.
4. Claim lines cannot be included inappropriately in duplicate batches.
5. Corrected or replaced claims are reconciled with existing case records.

**PRD Reference:** PIDR-R-FR-024, FR-025  
**Priority:** Should for alternative batch generation; Must for duplicate prevention

#### US-019: Individual vs. Batch Cost Comparison

**User Story:** I want to compare individual dispute processing with batched dispute processing, so that the economically appropriate option can be selected.

**Acceptance Criteria:**
1. The application compares individual and batch fees.
2. Expected recovery and operating effort are considered.
3. Evidence consistency, risk, and cycle time are compared.
4. Alternative scenarios and assumptions are visible.
5. The comparison provides information for an authorized decision.

**PRD Reference:** PIDR-R-FR-026  
**Priority:** Must

#### US-020: Batch, Notice and Filing Approval

**User Story:** I want the application to require appropriate authorization before notices or filings are made, so that dispute actions comply with approval requirements.

**Acceptance Criteria:**
1. Applicable notice and filing actions require prior authorized approval.
2. The review includes the relevant case or batch information.
3. Unauthorized actions are blocked.
4. Approvals are recorded.
5. The application does not autonomously file or attest.

**PRD Reference:** PIDR-R-FR-027  
**Priority:** Must

---

### Epic 6: BATNA and Negotiation Management

#### US-021: Expected Net Recovery Estimation

**User Story:** I want the application to calculate expected net recovery across available resolution pathways, so that claims can be prioritized based on defensible financial outcomes.

**Acceptance Criteria:**
1. The application supports net recovery calculations for correction/rebill, appeal, negotiation, state process, batch, IDR, hold, and withdrawal.
2. Payment variance and outcome probability are considered where applicable.
3. Fees, filing costs, operating costs, delays, cash timing, and risk are included.
4. Financial assumptions and calculation inputs are visible.
5. Available alternatives can be compared.

**PRD Reference:** PIDR-R-FR-028, FR-029  
**Priority:** Must

#### US-022: BATNA and Negotiation Recommendation

**User Story:** I want the application to generate evidence-based negotiation scenarios, so that offers and counteroffers can be evaluated against the best alternative available.

**Acceptance Criteria:**
1. BATNA recommendations can be generated under approved policy.
2. Reservation, opening offer, counteroffer, and escalation ranges are supported.
3. Recommendations show assumptions and supporting evidence.
4. Uncertainty, payer history, comparable cases, and sensitivity are presented.
5. Recommendations do not independently authorize a final offer or settlement.

**PRD Reference:** PIDR-R-FR-030, FR-031  
**Priority:** Should for generated negotiation ranges; Must for assumptions and explainability

#### US-023: Offer and Settlement Approval Controls

**User Story:** I want negotiation decisions to follow defined financial authority and human approval rules, so that offers and settlements remain appropriately controlled.

**Acceptance Criteria:**
1. Offer and settlement authority limits are enforced.
2. Required separation of duties is maintained.
3. Unauthorized users cannot perform restricted actions.
4. Human approval is required for applicable decisions.
5. Approvals and relevant case decisions are recorded.

**PRD Reference:** PIDR-R-FR-032  
**Priority:** Must

#### US-024: Open Negotiation Management

**User Story:** I want to manage and track negotiation notices, payer responses, offers, communications, and settlements, so that negotiation progress remains visible and auditable.

**Acceptance Criteria:**
1. The application tracks negotiation notices and responses.
2. Applicable negotiation periods and deadlines are recorded.
3. Offers, communications, requests, and settlement information are maintained.
4. Negotiation status is visible.
5. Actions and outcomes are associated with the relevant case.

**PRD Reference:** PIDR-R-FR-033  
**Priority:** Must

---

### Epic 7: Predictive and Payer Intelligence

#### US-025: Dispute Outcome Prediction

**User Story:** I want the application to estimate dispute outcomes and payment timing where reliable models are available, so that financial uncertainty can be considered during case prioritization.

**Acceptance Criteria:**
1. Outcome estimates are generated only for model-eligible cases.
2. Supported estimates include win/loss probability, award/payment range, and payment timing.
3. Prediction intervals and explanations are available.
4. Comparable cases, data completeness, model version, and limitations are disclosed.
5. Results are labeled as estimates rather than guaranteed outcomes.

**PRD Reference:** PIDR-R-FR-034, FR-035  
**Priority:** Should for prediction; Must for explanation and safeguards when predictions are used

#### US-026: Payer Performance Analysis

**User Story:** I want the application to analyze payer behavior and historical dispute outcomes, so that reimbursement and negotiation patterns can be identified.

**Acceptance Criteria:**
1. The application analyzes payer and plan information.
2. Representative, specialty, service, and geography can be considered.
3. QPA ratios, offers, IDREs, outcomes, and payment delays are analyzed.
4. Relevant comparisons are available.
5. Analysis remains linked to recorded information.

**PRD Reference:** PIDR-R-FR-036  
**Priority:** Must

#### US-027: Predictive Model Performance Monitoring

**User Story:** I want model performance to be monitored over time, so that unreliable predictions, degradation, and potentially problematic outcomes can be detected.

**Acceptance Criteria:**
1. Calibration and prediction errors are monitored.
2. Model drift is identified.
3. Subgroup performance is assessed.
4. Overrides and outcomes are recorded.
5. Monitoring information is available to authorized reviewers.

**PRD Reference:** PIDR-R-FR-037  
**Priority:** Must

#### US-028: AI Decision Safeguards

**User Story:** I want AI-generated recommendations to remain subject to appropriate human oversight, so that the application does not make binding filing, offer, or attestation decisions autonomously.

**Acceptance Criteria:**
1. Model output cannot independently authorize dispute filing.
2. Final offers cannot be submitted solely on model recommendations.
3. Attestations require the applicable human authorization.
4. Supporting evidence and model limitations are available for review.
5. Required decision controls are enforced.

**PRD Reference:** PIDR-R-FR-038  
**Priority:** Must

---

### Epic 8: IDR Readiness, Determination and Recovery

#### US-029: IDR Initiation Readiness

**User Story:** I want the application to organize and track the information required for IDR initiation, so that authorized filings can be prepared accurately.

**Acceptance Criteria:**
1. Applicable initiation windows are tracked.
2. Required dispute and other-party details are maintained.
3. Preferred IDRE information is recorded where applicable.
4. Conflict-attestation information and supporting proof are managed.
5. Required readiness information is available for authorized review.

**PRD Reference:** PIDR-R-FR-039  
**Priority:** Must

#### US-030: Eligibility Information Request Management

**User Story:** I want the application to manage eligibility information requests and response deadlines, so that requested information is provided within applicable timeframes.

**Acceptance Criteria:**
1. Eligibility information requests are recorded.
2. Response deadlines are tracked.
3. Supporting evidence is associated with each request.
4. Request and response status is visible.
5. Relevant responses and actions are preserved in the case history.

**PRD Reference:** PIDR-R-FR-040  
**Priority:** Must

#### US-031: IDR Administrative and Entity Fee Tracking

**User Story:** I want the application to track administrative and IDRE fees throughout a dispute, so that financial obligations and refunds remain transparent.

**Acceptance Criteria:**
1. Applicable administrative and IDRE fees are recorded.
2. Fee due dates are tracked.
3. Payments and supporting proof are maintained.
4. Refunds and retained fees are recorded.
5. Fee records remain associated with the relevant dispute.

**PRD Reference:** PIDR-R-FR-041  
**Priority:** Must

#### US-032: Final Offer and Determination Management

**User Story:** I want the application to manage final-offer preparation and record formal IDR determinations, so that the complete dispute outcome is documented.

**Acceptance Criteria:**
1. Final offers, rationale, and additional supporting information can be prepared.
2. Approval and attestation packages are maintained.
3. IDRE selection and eligibility outcomes are tracked.
4. Determinations, selected offers, and award amounts are recorded.
5. All relevant information remains linked to the case.

**PRD Reference:** PIDR-R-FR-042, FR-043  
**Priority:** Must

#### US-033: Recovery Payment Reconciliation

**User Story:** I want the application to reconcile dispute outcomes with actual payer payments, so that recovered money and outstanding balances can be tracked accurately.

**Acceptance Criteria:**
1. Initial payment and additional recovery amounts are recorded.
2. Fees, payer payments, due dates, and cash posting are tracked.
3. Payment variances are calculated.
4. Late, short, missing, or mismatched payments are identified.
5. Payment discrepancies are routed for follow-up.

**PRD Reference:** PIDR-R-FR-044, FR-045  
**Priority:** Must

---

### Epic 9: Analytics, Dashboards, Administration and Integration

#### US-034: Dispute Analytics and Reporting

**User Story:** I want the application to analyze claims and disputes across multiple operational and financial dimensions, so that underpayment patterns and improvement opportunities can be identified.

**Acceptance Criteria:**
1. Dispute data can be analyzed by payer/plan and reason.
2. Code, specialty, facility, and provider dimensions are supported.
3. Contract/network, authorization, and documentation information can be analyzed.
4. Relevant comparisons and breakdowns are available.
5. Reported information is based on the underlying case data.

**PRD Reference:** PIDR-R-FR-046  
**Priority:** Must

#### US-035: Recurring Root Cause and Corrective Action Tracking

**User Story:** I want the application to identify recurring provider-side errors and support corrective-action tracking, so that preventable underpayments can be reduced.

**Acceptance Criteria:**
1. Recurring coding and documentation issues are identified.
2. Registration, authorization, billing, and timely-filing patterns are analyzed.
3. Corrective-action cases can be created.
4. Corrective actions are linked to relevant findings.
5. Recurrence can be measured after remediation.

**PRD Reference:** PIDR-R-FR-047, FR-048  
**Priority:** Must for recurring-cause detection; Should for corrective-action cases and recurrence measurement

#### US-036: Operational and Financial Dashboards

**User Story:** I want the application to provide dashboards showing dispute operations, decisions, and financial recovery, so that performance and pending activities can be monitored.

**Acceptance Criteria:**
1. A Pipeline Dashboard is available.
2. Decision, Batch, and Filing Dashboards are available.
3. Determination and Recovery Dashboards are available.
4. Finance and Executive Dashboards are available.
5. Dashboard information is accessible according to the appropriate permissions.

**PRD Reference:** PIDR-R-FR-049  
**Priority:** Must

#### US-037: Rule and Configuration Administration

**User Story:** I want the application to maintain configurable and version-controlled regulatory and business rules, so that cases are evaluated using the applicable requirements.

**Acceptance Criteria:**
1. Rules, forms, codes, fees, calendars, and checklists are configurable.
2. Playbooks, authorities, queues, and models can be maintained.
3. Changes have supporting sources and effective dates.
4. Maker-checker approval and tests are required.
5. Configuration rollback is supported.

**PRD Reference:** PIDR-R-FR-050, FR-051  
**Priority:** Must

#### US-038: External System Integration

**User Story:** I want the application to integrate with existing hospital, payer, and financial systems, so that claims, documents, and payment information are available without replacing those systems.

**Acceptance Criteria:**
1. Integration capabilities cover billing and claims systems.
2. ERA/EOB, payer portal, and contract-system integration are supported.
3. EHR/HIM, authorization, DRG, and CRM integration capabilities are supported.
4. Finance/cash and analytics integration capabilities are supported.
5. Approved IDR Gateway actions and integration activity are tracked without assuming that credentials must be stored.

**PRD Reference:** PIDR-R-FR-052, FR-053  
**Priority:** Must

#### US-039: Immutable Audit Trail

**User Story:** I want the application to preserve a complete and tamper-resistant history of case activities, so that decisions, approvals, evidence, and financial transactions can be reviewed.

**Acceptance Criteria:**
1. Case and evidence changes are recorded in an immutable audit history.
2. Approval, rule, and model activity is tracked.
3. Communications and submission activities are recorded.
4. Determinations, payments, and closure events are preserved.
5. Access to audit information follows applicable security permissions.

**PRD Reference:** PIDR-R-FR-054  
**Priority:** Must

---

## Cross-Cutting System Requirements

The following requirements apply across the application rather than to just one user story.

| Requirement | Expected Application Behavior |
|---|---|
| Security | SSO/MFA, role-based access, least privilege, encryption, secure sessions |
| Privacy | HIPAA-aligned minimum-necessary access, PHI/PII masking, controlled exports |
| Reliability | Duplicate prevention, retry/replay support, reconciliation, no silent data loss |
| Availability | Target 99.5% availability during operating windows |
| Scalability | Multiple hospitals, providers, payers, high-volume claim lines, large documents |
| Regulatory Maintainability | Effective-dated rules, fees, calendars, forms, notices, and source references |
| Explainability | Show calculation methods, rule sources, model assumptions, uncertainty, and limitations |
| Model Governance | Validation, calibration, drift monitoring, overrides, and rollback |
| Accessibility | Keyboard access, readable contrast, screen-reader compatibility |
| Auditability | Immutable records of actions, decisions, approvals, communications, and payments |

## End-to-End Application Flow

1. **Login and Access Control** — Authenticate and apply relevant permissions.
2. **Claim Intake** — Receive claims, remittances, payment data, and supporting records.
3. **Claim Validation** — Link records, check completeness, and identify duplicates.
4. **Underpayment Detection** — Compare expected and actual payments.
5. **Root Cause Analysis** — Interpret payment differences and adjustment reasons.
6. **Pathway Assessment** — Recommend correction, appeal, contractual resolution, state process, negotiation, or Federal IDR where appropriate.
7. **Eligibility and Deadline Checks** — Assess potential eligibility and applicable timeframes.
8. **Evidence Preparation** — Collect and validate supporting documents.
9. **Batch and Recovery Analysis** — Evaluate qualifying batches and expected net recovery.
10. **Negotiation and Approval** — Prepare strategies and track authorized negotiations.
11. **IDR Readiness and Tracking** — Prepare required information and follow formal dispute outcomes where applicable.
12. **Recovery Reconciliation** — Track additional payments, fees, cash posting, and outstanding amounts.
13. **Analytics and Closure** — Analyze outcomes, identify recurring causes, and maintain audit records.

**Important:** This is an overall capability flow, not a mandatory linear journey for every claim. Some cases may be corrected, appealed, held, withdrawn, or closed without entering Federal IDR.

## Final Coverage Summary

| Item | Count |
|---|---:|
| Functional Epics | 9 |
| Detailed User Stories | 39 |
| PRD Functional Requirements Covered | 54 |
| Explicit Should Requirements | 5 |
| Explicit Must Requirements | 49 |

**Document basis:** Pre IDR Engine for Provider PRD v1.0 — Sections 4, 5, 7, 8, and 11.

**Note:** User-story IDs `US-001` through `US-039` are created for the development backlog. The `PIDR-R-FR` requirement identifiers are from the original PRD.