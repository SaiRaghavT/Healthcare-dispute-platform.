# Pre IDR Engine for Provider — Functional and Key Data Requirements

Source: Product Requirements Document, Pre IDR Engine for Provider, v1.0, 30 October 2026
Scope of this extraction: Complete text of PRD Section 7.1–7.9 (all 54 Functional Requirements), the accompanying Non-Functional Requirements, and PRD Section 9 (Key Data Requirements).
Note: In the source PRD, Functional Requirements are in Section 7, including subsection 7.9 (“Analytics, Remediation and Administration”). Section 9 is titled Key Data Requirements.
Editorial treatment: Requirement wording, IDs, priorities, and section titles are preserved; only Markdown formatting has been added. No new requirements have been introduced.

## 7. Functional Requirements

### 7.1 Access, Intake and Case Identity

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-001 | Support SSO/MFA and role-based access by organization, facility, TIN/NPI, specialty, department, role and authority. | Must |
| PIDR-R-FR-002 | Create candidates from variance feeds, ERA/EOB, payer portals, correspondence, APIs/files, work queues and manual intake. | Must |
| PIDR-R-FR-003 | Correlate claim, line, encounter, payment, remittance, provider, payer/plan, notice, IDRE, determination and recovery IDs. | Must |
| PIDR-R-FR-004 | Detect duplicate candidates, corrected/replaced claims, prior filings, related lines and reopened cases. | Must |
| PIDR-R-FR-005 | Support assignment, pools, delegation, coverage, escalation and financial authority. | Must |

### 7.2 Payment Variance and Root Cause

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-006 | Display claim/line, service, code, place, provider, patient, payer/plan, billed, expected, allowed, paid, patient amount and dates. | Must |
| PIDR-R-FR-007 | Calculate variance using approved contract, fee schedule, historical payment, QPA disclosure or benchmark source. | Must |
| PIDR-R-FR-008 | Classify underpayment, denial, bundling/downcoding, duplicate, timely filing, authorization, coding, documentation, eligibility, network and other causes. | Must |
| PIDR-R-FR-009 | Show expected-payment source, methodology, quality, confidence and missing facts. | Must |
| PIDR-R-FR-010 | Route correct/rebill, appeal, contract, state process, open negotiation or Federal IDR, request information, hold, withdraw or no action. | Must |

### 7.3 CARC/RARC and Document Intelligence

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-011 | Maintain effective-dated CARC/RARC definitions, combinations, NUSA indicators, payer nuances, actions and required evidence. | Must |
| PIDR-R-FR-012 | Map remittance codes and denial text to recommended workflow and evidence checklist. | Must |
| PIDR-R-FR-013 | Classify/index EOB/ERA, claim forms, records, authorization, contract/network evidence, QPA disclosure, correspondence and notices. | Must |
| PIDR-R-FR-014 | Provide available, missing, stale, conflicting, requested and approved document status. | Must |
| PIDR-R-FR-015 | Extract configured fields with source anchors and route low-confidence results for review. | Should |
| PIDR-R-FR-016 | Prohibit unsupported clinical, coding or documentary evidence generation. | Must |

### 7.4 Eligibility and Pathway

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-017 | Evaluate potential Federal scope using service, provider/facility type, network plan, geography, state process, timing, notice, prior dispute and payment facts. | Must |
| PIDR-R-FR-018 | Show pass, fail, unknown, conflict, rule source, effective date, evidence and reason for each criterion. | Must |
| PIDR-R-FR-019 | Recommend correct/rebill, appeal, contract, state process, open negotiation, Federal IDR, request information, hold, withdraw or no action. | Must |
| PIDR-R-FR-020 | Calculate open-negotiation and initiation windows with extension and cooling-off handling. | Must |
| PIDR-R-FR-021 | Require legal/compliance review for uncertain, novel, high-value or conflicting cases. | Must |
| PIDR-R-FR-022 | State clearly that pathway readiness is advisory, not binding eligibility. | Must |

### 7.5 Batching

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-023 | Evaluate provider/payer, encounter/date/claim, same/comparable code, specialty-code-range, period and 50-line cap criteria. | Must |
| PIDR-R-FR-024 | Generate alternative compliant batches and show included/excluded lines and rationale. | Should |
| PIDR-R-FR-025 | Prevent duplicate line inclusion and reconcile corrected/replaced lines. | Must |
| PIDR-R-FR-026 | Compare individual versus batch fee, effort, expected recovery, evidence consistency, risk and cycle time. | Must |
| PIDR-R-FR-027 | Require authorized approval before notice or filing. | Must |

### 7.6 BATNA and Negotiation

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-028 | Calculate expected net recovery for correct/rebill, appeal, negotiation, state, batch, IDR, hold and withdrawal. | Must |
| PIDR-R-FR-029 | Include payment variance, probability/fees, timing, filing/operating cost, delay, cash timing and risk. | Must |
| PIDR-R-FR-030 | Generate BATNA, reservation range, opening offer range, counter range and escalation threshold under approved policy. | Should |
| PIDR-R-FR-031 | Show assumptions, evidence, uncertainty, payer history, similar cases and sensitivity. | Must |
| PIDR-R-FR-032 | Enforce offer/settlement authority, negotiation of duties and human approval. | Must |
| PIDR-R-FR-033 | Track notices, response, 30-business-day period, offers, communications, requests and settlement. | Must |

### 7.7 Predictive and Payer Intelligence

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-034 | Estimate win/loss probability, award/payment range and payment timing only for model-eligible cases. | Should |
| PIDR-R-FR-035 | Show interval, explanation, similar cases, completeness, model version and limitations. | Must |
| PIDR-R-FR-036 | Analyze payer/plan, representative, specialty, service, geography, QPA ratio, offer, IDRE, outcome and payment delay. | Must |
| PIDR-R-FR-037 | Monitor calibration, error, drift, subgroup performance, overrides and outcomes. | Must |
| PIDR-R-FR-038 | Prohibit binding filing, final offer or attestation based solely on model output. | Must |

### 7.8 IDR Readiness and Recovery

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-039 | Track initiation window, dispute data, other party, preferred IDRE, conflict attestation and proof. | Must |
| PIDR-R-FR-040 | Manage eligibility information requests and response deadlines. | Must |
| PIDR-R-FR-041 | Track administrative and IDRE fees, due date, payment, refund/retention and proof. | Must |
| PIDR-R-FR-042 | Manage final offer, rationale, additional information, approval and attestation package. | Must |
| PIDR-R-FR-043 | Track IDRE selection, eligibility, determination, selected offer and amount. | Must |
| PIDR-R-FR-044 | Reconcile initial payment, additional amount, fee, payer payment, due date, cash posting and variance. | Must |
| PIDR-R-FR-045 | Route late, short, missing or mismatched payment to follow-up. | Must |

### 7.9 Analytics, Remediation and Administration

| Requirement ID | Requirement | Priority |
| --- | --- | --- |
| PIDR-R-FR-046 | Analyze disputes by payer/plan, reason, code, specialty, facility, provider, contract/network, authorization and documentation. | Must |
| PIDR-R-FR-047 | Detect recurring provider-side coding, documentation, registration, authorization, billing and timely-filing causes. | Must |
| PIDR-R-FR-048 | Create corrective-action cases and measure recurrence after remediation. | Should |
| PIDR-R-FR-049 | Provide pipeline, decision, batch, filing, determination, recovery, finance and executive dashboards. | Must |
| PIDR-R-FR-050 | Maintain effective-dated rules, forms, codes, fees, calendars, checklists, playbooks, authorities, queues and models. | Must |
| PIDR-R-FR-051 | Require source, maker-checker approval, tests, effective date and rollback for changes. | Must |
| PIDR-R-FR-052 | Integrate with billing/claims, ERA/EOB, portals, contract, EHR/HIM, authorization, DRG, CRM, finance/cash and analytics. | Must |
| PIDR-R-FR-053 | Track approved Gateway actions/integration without assuming credential storage. | Must |
| PIDR-R-FR-054 | Maintain immutable case, evidence, approval, rule, model, communication, submission, determination, payment and closure audit. | Must |

## Non-Functional Requirements

| Category | Requirement |
| --- | --- |
| Security | SSO/MFA, RBAC/ABAC, case-level restrictions, least privilege, segregation of duties, secure sessions, encryption, secrets management and immutable security logs. |
| Privacy | HIPAA-aligned minimum-necessary access, PHI/PII masking, controlled export, document sensitivity, retention, legal hold and disclosure policy. |
| Regulatory maintainability | Rules, forms, notices, fees, codes, calendars, applicability dates and guidance references must be versioned, source-linked and configurable. |
| Explainability | Eligibility, prioritization, prediction, BATNA and offer recommendations must show evidence, assumptions, rule/model version, uncertainty and limitations. |
| Model risk | Document intended use, training population, features, labels, prohibited variables, validation, calibration, subgroup performance, drift, overrides, rollback and approval. |
| Reliability | Idempotent intake/export, duplicate prevention, retry/replay, reconciliation, exact business-day calculations and no silent data loss. |
| Availability | Target 99.5% service availability during operating windows, with deadline continuity, manual fallback and control-plane procedures. |
| Performance | Interactive case pages should load within agreed operational SLAs; batch scoring and portfolio analytics may execute asynchronously. |
| Scalability | Multi-entity, multi-plan/payer, multi-provider, high-volume line-item batching, large documents and long dispute histories. |
| Observability | End-to-end trace IDs, feed health, deadline risk, portal activity, model quality, document readiness, fees, payment and user-facing exceptions. |
| Accessibility | Applicable accessibility standards for keyboard use, screen readers, scalable text, focus order and color contrast. |

## 9. Key Data Requirements

| Domain | Key data |
| --- | --- |
| Claim/remittance | Claim/line, codes, service/place, billed, expected, allowed, paid, patient amount, CARC/RARC, ERA/EOB and dates. |
| Payer/QPA/network | Payer/plan identity, contract, registry, QPA disclosure, network/contract, market and portal context. |
| Clinical/authorization | Record, order, diagnosis/procedure, coding, authorization, referral, medical necessity and provenance. |
| Dispute | Candidate, pathway, notice, negotiation, batch, offers, eligibility, IDRE, fees, determination, payment and deadlines. |
| Finance/recovery | Gross opportunity, expected net, settlement, award, costs, cash, outstanding and variance. |
