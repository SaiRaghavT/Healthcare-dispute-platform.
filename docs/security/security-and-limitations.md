# Security Architecture, Governance & Prototype Limitations

This document records the exact security controls, authorization rules, AI data policies, outstanding regulatory approvals, and prototype boundaries of the Payer Pre-IDR & CRM platform. **Do not claim production HIPAA compliance or legal/regulatory readiness until all listed blockers and authority sign-offs are completed.**

---

## 1. Local OIDC Test Issuer vs. Production Identity Provider

| Aspect | Local Development / Browser E2E (`dev_oidc_server.py` / `browser_e2e_support.py`) | Production Requirement |
|---|---|---|
| **Issuer / JWKS Transport** | HTTP loopback (`http://127.0.0.1:8081` or `127.0.0.1:9100`) allowed only when `APP_ENV != production` | Strict **HTTPS** enforced for `OIDC_ISSUER` & `OIDC_JWKS_URL` when `APP_ENV=production` |
| **Signing Keys** | Ephemeral/dev RSA-2048 keys (`.dev_keys/dev_oidc_key.pem`, git-ignored) | Enterprise OIDC IdP (Okta, Entra ID, Auth0, Keycloak) with managed key rotation & MFA |
| **Login Flow** | CLI token minting (`dev_oidc_server.py token --role ...`) or synthetic test PKCE auto-redirect (`browser_e2e_support.py`) | Real user login via `Authorization Code + PKCE` (`OIDC_CLIENT_ID`), refresh tokens, session idle/absolute timeouts |
| **Token Lifetime** | Validated max `<= 3600s` (`MAX_TOKEN_LIFETIME_SECONDS` in `authorization.py`) | Must remain `<= 3600s` with immediate revocation via PostgreSQL `organization_memberships.active = FALSE` |

---

## 2. Registered RBAC Roles & Permissions

Defined authoritatively in [authorization.py](../../backend/app/core/authorization.py#L22-L73). JWT tokens never supply authorization roles or tenant IDs; all permissions are resolved per request from PostgreSQL `organization_memberships`:

| Role | Granted Permissions | Allowed Operational Scope | Explicitly Blocked |
|---|---|---|---|
| **`PAYER_ADMINISTRATOR`** | All 13 `Permission` values (including `TENANT_ADMIN`) | Organization membership provisioning (`POST /api/admin/memberships` for non-admin roles), tenant rule onboarding & synthetic demo bundle activation, claim lifecycle, Pre-IDR, review, negotiation, IDR | Cannot self-create new organizations or grant admin via `/api/admin/memberships` |
| **`DISPUTE_ANALYST`** | `claim:read`, `claim:submit`, `claim:adjudicate`, `claim:payment_simulate`, `claim:dispute_initiate`, `dispute:intake`, `document:analyze`, `claim:reconcile`, `dispute:validate`, `workflow:execute`, `workflow:read` | Submit/adjudicate/simulate claims (`CL-01..03`), register formal disputes, execute `PY-01..16`, `RESUBMIT` workflows, record `PROVIDER_COUNTEROFFER` & communications | Blocked (`403`) from reviewer actions (`APPROVE`/`REJECT`), `negotiation/open`, `PAYER_OFFER`/`PAYER_COUNTEROFFER`, IDR auth/submit, tenant rule admin |
| **`REVIEWER`** | `claim:read`, `document:analyze`, `claim:reconcile`, `dispute:validate`, `workflow:read`, `workflow:review` | Approve/reject/request changes/resolve Pre-IDR workflows, open negotiation, submit `PAYER_OFFER`/`PAYER_COUNTEROFFER`, accept/approve settlement, mark negotiation failed, authorize/submit IDR, record IDR outcome, close case | Blocked (`403`) from submitting/adjudicating claims, initiating disputes, executing `PY-01..16`, and tenant admin |
| **`READ_ONLY_AUDITOR`** | `workflow:read`, `claim:read` | View dashboards, claims, payments, remittances, disputes, monitoring, reports, and read-only rule inventory (`/api/payer-crm/me`) | Blocked (`403`) from all state-mutating endpoints |

---

## 3. Tenant Isolation & Data Protection

- **Database Filtering:** All queries across `claims`, `disputes`, `workflow_executions`, `crm_dispute_cases`, `dispute_embeddings`, and `tenant_rule_configurations` scope every `SELECT`/`INSERT`/`UPDATE` by `actor.organization_id`. Cross-tenant lookups return `404 Not Found` (preventing ID enumeration) and list queries return `[]`.
- **Encryption at Rest:** Workflow state checkpoints, uploaded/extracted structured payloads, and CRM handoff snapshots are **Fernet-encrypted** with `WORKFLOW_ENCRYPTION_KEY`. Loss of the key makes encrypted rows unrecoverable; key rotation re-encryption is not yet implemented.
- **Process Isolation (`PY-02`):** Document parsing runs in a spawned child process (`30s` deadline, concurrency semaphore 2, `10 MiB` upload cap, `50 MiB` DOCX expansion cap).

---

## 4. Human Authorization Gates

1. **Dispute Initiation Gate:** Claims never auto-convert into disputes (`CL-03` is strictly separated from `PY-01`). `POST /api/claims/{claim_id}/initiate-dispute` requires explicit `provider_formally_initiates = true`.
2. **Pre-IDR Reviewer Gate:** Completed workflows enter `PENDING_REVIEW` (`human_approved = false`) until a `REVIEWER` or `PAYER_ADMINISTRATOR` submits `APPROVE` (or `REJECT`/`REQUEST_CHANGES`).
3. **Negotiation & Settlement Gate:** `negotiation/open` requires `WORKFLOW_REVIEW` permission and cannot open a `REJECTED` review; settlement requires explicit `both_parties_agreed = true` and `window.confirm(...)` in UI before recording.
4. **Strict Two-Step IDR Gate (`negotiation_service.py`):**
   - `POST .../idr/authorize` fails closed (`409`) unless negotiation has already failed (`IDR_ASSESSMENT`) **and** `human_authorized = true`.
   - `POST .../idr/submit` fails closed (`409`) unless human authorization has already been recorded **and** `confirm_human_submission = true` — **no agent (`PY-01`–`PY-16`) ever submits to a Federal or State IDR portal autonomously.**
   - `POST .../close` fails closed (`409`) while settlement is unfulfilled or IDR determination outcome is unrecorded.

---

## 5. Groq Free-Tier Limits & `SYNTHETIC_ONLY` AI Data Policy

- **Chat Inference Provider:** Uses Groq (`LLM_PROVIDER=groq`, default `openai/gpt-oss-120b`). Free-tier accounts are subject to upstream **requests-per-minute (RPM), requests-per-day (RPD), and tokens-per-minute (TPM) rate limits**; high burst concurrency can trigger HTTP `429` throttling. When rate limits or network outages occur, `PY-02`, `PY-10`, and `PY-14` preserve deterministic execution and flag `human_review_required = true` with safe error codes (no secrets or PHI logged).
- **Embeddings Provider:** Local `sentence-transformers/all-MiniLM-L6-v2` runs in-process on CPU (first startup downloads model weights from Hugging Face if not pre-cached; ~384 dimensions stored in `dispute_embeddings`).
- **Synthetic-Only Data Policy (`LLM_DATA_POLICY=SYNTHETIC_ONLY`):**
  - Outbound prompts pass through `PHIRedactionSession` to mask structured identifiers prior to external transmission.
  - **`LLM_BAA_APPROVED` is a configuration safeguard flag only — NOT legal proof of a Business Associate Agreement (BAA).** No real patient PHI may be processed or transmitted to Groq, xAI/Grok, or OpenAI without verified institutional legal/BAA execution and compliant enterprise hosting.

---

## 6. Rules Awaiting Legal, Compliance, Finance & Operations Approval

Out of the box (without onboarding `PREIDR-SYNTHETIC-DEMO-V1`), all configurable rule templates in [rule_configuration_service.py](../../backend/app/modules/payer_preidr/services/rule_configuration_service.py) carry **`PENDING_APPROVAL`** status and **force safe fallback / `review_required=true` execution**. Rules activated via the synthetic demo bundle carry `rule_origin = "SYNTHETIC_DEMO"` (`approving_authority = "SYNTHETIC_DEMO_SIMULATION_BOARD"`) and are **explicitly prohibited from production adjudication/IDR decisions**:

| Agent | Required Reviewer Role | Pending Approving Authority | Items Awaiting Sign-Off Before Production Use |
|---|---|---|---|
| **PY-05 · QPA Validation** | `COMPLIANCE_AND_ACTUARIAL` | `PENDING_COMPLIANCE_AND_ACTUARIAL_APPROVAL` | 2019 median contracted rate indexing methodology (45 CFR § 149.140), eligible databases, fee schedule percentages & tolerances |
| **PY-06 · Payment Validation** | `FINANCE_AND_OPERATIONS` | `PENDING_FINANCE_AND_OPERATIONS_APPROVAL` | Payment comparison tolerances, `paid_must_not_exceed_allowed` flag, authorization for automated CARC/RARC interpretation |
| **PY-07 · Eligibility & Pathway** | `LEGAL_AND_COMPLIANCE` | `PENDING_LEGAL_AND_COMPLIANCE_APPROVAL` | Counsel-verified `eligible_dispute_types`, `eligible_plan_types`, `min_service_date`, exclusions, and State All-Payer / State IDR mappings |
| **PY-08 · Deadlines & Compliance** | `LEGAL_AND_COMPLIANCE` | `PENDING_LEGAL_AND_COMPLIANCE_APPROVAL` | Counsel-approved statutory open-negotiation & IDR day offsets, business-day & state holiday calendars, alert thresholds |
| **PY-09 · Evidence Readiness** | `OPERATIONS_AND_COMPLIANCE` | `PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL` | Mandatory document checklists per claim type and missing-record exception policy |
| **PY-11 · Batching Intelligence** | `LEGAL_AND_OPERATIONS` | `PENDING_LEGAL_AND_OPERATIONS_APPROVAL` | Counsel-approved 45 CFR § 149.510(c)(3) batching period/code compatibility criteria & line limits |
| **PY-12 · Financial Exposure** | `FINANCE_AND_COMPLIANCE` | `PENDING_FINANCE_AND_COMPLIANCE_APPROVAL` | Annual CMS Federal IDR administrative fee & certified IDRE fee schedules, operating/legal cost & interest schedules |
| **PY-13 · Dispute Triage** | `OPERATIONS_AND_COMPLIANCE` | `PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL` | Operational dimension weights, medium/high financial thresholds, escalation priority categories |
| **PY-15 · Negotiation Strategy** | `FINANCE_AND_LEGAL` | `PENDING_FINANCE_AND_LEGAL_APPROVAL` | Finance VP / Legal maximum offer authority ceilings & concession strategy mappings |
| **PY-16 · IDR Readiness** | `COMPLIANCE_AND_LEGAL` | `PENDING_COMPLIANCE_AND_LEGAL_APPROVAL` | Critical blocker dimensions, mandatory human approval gate IDs, and pathway evidence requirements |

---

## 7. Simulated Payment & Prototype-Only Boundaries

- **Simulated Payment Only (`CL-03`):** `PaymentRemittanceAgent` issues `SIM-*` transaction IDs and `SIMULATED_835_SUMMARY` payloads. It has no ACH/wire/clearinghouse integration and never moves money.
- **No External Clearinghouse / IDR Filing API:** Pre-IDR readiness, negotiation communications, and Federal IDR submission record human attestations and tracking references in PostgreSQL; no external CMS Federal IDR portal API submission occurs.
- **No Production Key Rotation or Ingress WAF:** Key rotation for `WORKFLOW_ENCRYPTION_KEY`, dedicated ingress body-size limits, container memory/CPU cgroups, and automated DB migration runners remain deployment-infrastructure responsibilities prior to production rollout.
