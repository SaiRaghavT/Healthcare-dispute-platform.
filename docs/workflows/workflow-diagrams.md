# Workflow Diagrams & Routing Specifications

All workflow boundaries, state transitions, and LangGraph conditional routes in this document match the active runtime implementations in `backend/app/modules/claim_lifecycle/graph.py`, `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py`, and `backend/app/modules/payer_crm/services/negotiation_service.py`.

---

## A. Claim Lifecycle Workflow (`CL-01` → `CL-02` → `CL-03` → Remittance/EOB)

The claim lifecycle runs independently in `claim_workflow` (`ClaimWorkflowState`). No step ever automatically initiates a dispute.

```mermaid
flowchart LR
    Provider["Provider / Payer Intake UI"] -->|"POST /api/claims"| START((START))
    START -->|"start_stage = CL-01"| CL01["CL-01: Claim Intake & Validation<br/>Status: SUBMITTED → VALIDATED / FAILED"]
    CL01 -->|"validation fails"| FIN((FINALIZE))
    CL01 -->|"VALIDATED & run_adjudication=false"| FIN
    CL01 -->|"POST /api/claims/{id}/adjudicate"| CL02["CL-02: Claim Adjudication<br/>Applies explicit line decisions<br/>Status: ADJUDICATED"]
    CL02 -->|"ADJUDICATED fails or simulate_payment=false"| FIN
    CL02 -->|"POST /api/claims/{id}/process-payment"| CL03["CL-03: Simulated Payment & Remittance<br/>Generates SIMULATED_835_SUMMARY (No funds transferred)<br/>Status: REMITTANCE_GENERATED"]
    CL03 --> FIN
    FIN -->|"Persists claims, claim_adjudications,<br/>simulated_claim_payments, claim_remittances,<br/>claim_lifecycle_events"| EndState["Claim Settled / Available for Review"]
```

---

## B. Formal Dispute Initiation (Strict Claim vs. Pre-IDR Boundary)

A claim only enters the Pre-IDR domain when a user/provider explicitly asserts formal dispute initiation (`provider_formally_initiates: true`) via `POST /api/claims/{claim_id}/initiate-dispute` and uploads dispute documentation to start `PY-01 → PY-16`.

```mermaid
flowchart TD
    Outcome["Claim Outcome Reviewed (ADJUDICATED / PAYMENT_PROCESSED / REMITTANCE_GENERATED)"]
    Gate{"Provider Formally<br/>Initiates Dispute?<br/>(provider_formally_initiates == true)"}
    NoDispute["Remains Claim-Only Record<br/>(disputes table untouched; returns HTTP 400 if forced false)"]
    DupCheck{"Dispute Already Exists<br/>for Claim ID?"}
    Reject409["Rejected (HTTP 409 Conflict)"]
    CreateDisp["Register Formal Dispute in disputes<br/>Link claim_record_id<br/>Append INITIATED event"]
    UploadDocs["Upload EOB / ERA / Supporting Docs<br/>POST /api/payer-preidr/workflows/run"]
    EnterPY01["Enter Payer Pre-IDR LangGraph at PY-01"]

    Outcome --> Gate
    Gate -->|"No"| NoDispute
    Gate -->|"Yes"| DupCheck
    DupCheck -->|"Yes"| Reject409
    DupCheck -->|"No"| CreateDisp --> UploadDocs --> EnterPY01
```

---

## C. Payer Pre-IDR 16-Agent Workflow (`PY-01` through `PY-16`)

Orchestrated by `build_preidr_workflow_graph()` in [preidr_workflow_graph.py](../../backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py). Every node is wrapped in `_checkpoint_node` to persist encrypted checkpoints before transitioning. Resuming a partially completed workflow skips already-`COMPLETED` stages at `START`.

```mermaid
flowchart TD
    START((START)) -->|"Resume checks first non-COMPLETED agent"| R0{Route Incomplete Agent}
    R0 --> PY01

    PY01["PY-01: Dispute Intake & Duplicate Check<br/>In: intake_payload, organization_id<br/>Out: dispute, duplicate_check_status"]
    -->|"COMPLETED"| PY02["PY-02: Document Intelligence (Isolated Process, 30s, Sem=2)<br/>In: file + files[] (<=10MB)<br/>Out: document_result, document_results[]"]
    PY01 -->|"FAILED (Fatal)"| FIN

    PY02 -->|"COMPLETED"| PY03["PY-03: Claim Reconciliation<br/>In: dispute, document_results[]<br/>Out: reconciliation_result"]
    PY02 -->|"FAILED"| FIN

    PY03 -->|"COMPLETED"| PY04["PY-04: Data Validation<br/>In: dispute, document_results, reconciliation_result<br/>Out: validation_result"]
    PY03 -->|"FAILED"| FIN

    PY04 -->|"COMPLETED"| PY05["PY-05: QPA Validation<br/>In: dispute, PY-02..04 outputs, qpa_rules<br/>Out: qpa_validation_result"]
    PY04 -->|"FAILED"| FIN

    PY05 -->|"COMPLETED"| PY06["PY-06: Payment Validation<br/>In: dispute, PY-02..05 outputs, payment_rules<br/>Out: payment_validation_result"]
    PY05 -->|"FAILED"| FIN

    PY06 -->|"COMPLETED"| PY07["PY-07: Eligibility & Pathway<br/>In: dispute, PY-02..06 outputs, eligibility_rules<br/>Out: eligibility_pathway_result"]
    PY06 -->|"FAILED"| FIN

    PY07 -->|"COMPLETED"| PY08["PY-08: Deadlines & Compliance<br/>In: dispute, PY-02..07 outputs, crm_events, deadline_rules<br/>Out: deadline_compliance_result"]
    PY07 -->|"FAILED"| FIN

    PY08 -->|"COMPLETED"| PY09["PY-09: Evidence Readiness<br/>In: dispute, document_results, evidence_rules<br/>Out: evidence_readiness_result"]
    PY08 -->|"FAILED"| FIN

    PY09 -->|"COMPLETED"| PY10["PY-10: Communication Quality<br/>In: dispute, PY-03/04/06/09 + communication_draft<br/>Out: communication_quality_result"]
    PY09 -->|"FAILED"| FIN

    PY10 -->|"COMPLETED or FAILED (Non-Blocking Tail Continuation)"| PY11["PY-11: Batching Intelligence<br/>In: line_items, PY-05, PY-07, PY-08, config<br/>Out: batching_result"]

    PY11 -->|"COMPLETED"| PY12["PY-12: Financial Exposure<br/>In: financials, PY-05, PY-07, PY-08, PY-11, config<br/>Out: financial_exposure_result"]
    PY11 -->|"FAILED"| FIN

    PY12 -->|"COMPLETED"| PY13["PY-13: Dispute Triage & Prioritization<br/>In: PY-05..PY-12 context, operational, config<br/>Out: dispute_triage_result"]
    PY12 -->|"FAILED"| FIN

    PY13 -->|"COMPLETED"| PY14["PY-14: Similar Historical Disputes (Embeddings + Structured)<br/>In: dispute, PY-03/04/06/09/10, tenant historicals/embeddings<br/>Out: similar_dispute_result"]
    PY13 -->|"FAILED"| FIN

    PY14 -->|"COMPLETED"| PY15["PY-15: Negotiation Strategy<br/>In: PY-05/07/08/11/12/13 context, config<br/>Out: negotiation_strategy_result"]
    PY14 -->|"FAILED"| FIN

    PY15 -->|"COMPLETED"| PY16["PY-16: IDR Readiness<br/>In: PY-05..PY-15 context, evidence[], review_lifecycle approvals<br/>Out: idr_readiness_result"]
    PY15 -->|"FAILED"| FIN

    PY16 --> FIN["FINALIZE: Derive workflow_status (COMPLETED / PARTIAL / FAILED),<br/>business_status & Initialize PENDING_REVIEW lifecycle"]
    FIN --> END((END))
```

### Routing & Fault Tolerance Rules in Graph `C`
- If `PY-01` fails, `workflow_status` is **`FAILED`**.
- If any stage `PY-02..PY-09` or `PY-11..PY-15` fails, execution stops and jumps to `FINALIZE`, recording **`PARTIAL`** (or **`FAILED`** if `PY-01` never succeeded). Completed earlier checkpoints remain preserved for idempotent recovery.
- **Exception for `PY-10`:** Because `PY-11`–`PY-16` do not depend on a communication draft, a `PY-10` failure triggers `_next_pending(...)` to proceed with `PY-11 → PY-16` while flagging the overall run as **`PARTIAL`**.

---

## D. CRM Handoff, Human Review, Negotiation, & Settlement / IDR Closure

Managed in [handoff_service.py](../../backend/app/modules/payer_crm/services/handoff_service.py), [reviewer_lifecycle_service.py](../../backend/app/modules/payer_preidr/services/reviewer_lifecycle_service.py), and [negotiation_service.py](../../backend/app/modules/payer_crm/services/negotiation_service.py).

```mermaid
flowchart TD
    PreIDR["PY-01..PY-16 Complete (COMPLETED / PARTIAL)"] -->|"Sync / POST /api/payer-crm/handoff"| Handoff["CRM Case Created (crm_dispute_cases)<br/>handoff_status: ASSESSMENT_COMPLETE / PARTIAL_ASSESSMENT"]
    Handoff --> Review["Human Review Lifecycle<br/>POST /api/payer-preidr/workflows/{id}/review<br/>PENDING_REVIEW → APPROVE / REQUEST_CHANGES / REJECT"]

    Review -->|"REQUEST_CHANGES"| Resubmit["Analyst RESUBMIT → PENDING_REVIEW"]
    Review -->|"APPROVE (Reviewer / Admin)"| OpenNeg["Open Open-Negotiation<br/>POST .../negotiation/open<br/>negotiation_status: OPEN"]

    OpenNeg --> Turns["Bilateral Offers & Communications<br/>PAYER_OFFER / PROVIDER_COUNTEROFFER / PAYER_COUNTEROFFER<br/>& Communication Logs (PORTAL / EMAIL / PHONE)"]

    Turns -->|"Settlement Reached"| Settle["Approve & Record Settlement<br/>(both_parties_agreed=true)<br/>negotiation_status: SETTLED"]
    Settle --> Fulfill["Record Settlement Fulfillment Ref<br/>settlement_fulfillment_status: FULFILLED"]
    Fulfill --> CloseCase["Close Dispute Case<br/>POST .../close → handoff_status: CLOSED"]

    Turns -->|"Deadlock / Negotiation Failed"| FailNeg["Mark Negotiation Failed<br/>POST .../negotiation/fail<br/>idr_status: ASSESSMENT_PENDING"]
    FailNeg --> AuthIDR["Explicit Human IDR Authorization<br/>POST .../idr/authorize (human_authorized=true)<br/>idr_status: AUTHORIZED"]
    AuthIDR --> SubmitIDR["Explicit Human IDR Submission<br/>POST .../idr/submit (confirm_human_submission=true)<br/>idr_status: SUBMITTED"]
    SubmitIDR --> OutcomeIDR["Record IDRE Determination Outcome<br/>POST .../idr/outcome (UPHELD / OVERTURNED / SPLIT)<br/>idr_status: DETERMINATION_RECORDED"]
    OutcomeIDR --> CloseCase
```
