# System Architecture

This document describes the complete runtime architecture of the **Healthcare Dispute Platform** across frontend, backend API, LangGraph multi-agent orchestration, PostgreSQL persistence, security/RBAC, AI inference, and CRM handoff.

---

## 1. High-Level Component Architecture

```mermaid
flowchart TB
    subgraph Browser["Frontend SPA (apps/payer-portal, React 19 + Vite, Port 5180)"]
        UI["ClaimLifecycleCRM.jsx (9 Screens) + NegotiationWorkspace.jsx"]
        AuthClient["oidcClient.js (OIDC PKCE + InMemoryWebStorage)"]
        ApiClient["crmApi.js (Bearer Token + /api/* Client)"]
    end

    subgraph Security["Identity & Access Control"]
        OIDC["OIDC Identity Provider (RS256 JWKS) / scripts/dev_oidc_server.py"]
        RBAC["authorization.py (JWT Verify + Postgres Membership & Role Lookup)"]
    end

    subgraph Backend["FastAPI Application (backend/app/main.py, Port 8000)"]
        Routes["API Routers: /api/claims, /api/payer-preidr/*, /api/payer-crm/*, /api/admin/*, /api/auth/config"]
        CLGraph["Claim Lifecycle LangGraph (CL-01 → CL-02 → CL-03)"]
        PYGraph["Payer Pre-IDR LangGraph (PY-01 → PY-16)"]
        PY02Proc["Isolated Child Process Worker (spawn, 30s timeout, Semaphore 2)"]
        CRMService["CRM Handoff & Negotiation Service (Human-Gated Settlement & IDR)"]
        RuleGov["Rule Configuration Governance Service (PY-05..PY-16)"]
    end

    subgraph AI["AI & Embedding Infrastructure (SYNTHETIC_ONLY Policy)"]
        Redactor["PHIRedactionSession (Tokenized Redaction Before Cloud Inference)"]
        Groq["Groq Chat API (Primary, e.g. openai/gpt-oss-120b) / Optional Grok & OpenAI"]
        ST["Local Sentence Transformers (sentence-transformers/all-MiniLM-L6-v2)"]
    end

    subgraph DB["PostgreSQL Persistence (Migrations 001–009)"]
        CoreTables["organizations, organization_memberships, disputes, audit_history"]
        ClaimTables["claims, claim_adjudications, simulated_claim_payments, claim_remittances, claim_workflow_executions, claim_lifecycle_events"]
        WFExec["workflow_executions (Fernet-Encrypted State), workflow_execution_events"]
        CRMTables["crm_dispute_cases, crm_negotiation_events"]
        EmbRules["dispute_embeddings, tenant_rule_configurations, rule_configuration_audit_events"]
    end

    UI --> ApiClient
    UI --> AuthClient
    AuthClient --> OIDC
    ApiClient -->|HTTPS/HTTP + Bearer JWT| Routes
    Routes --> RBAC
    RBAC -->|Verify JWKS| OIDC
    RBAC -->|Resolve Tenant + Role| CoreTables

    Routes --> CLGraph
    Routes --> PYGraph
    Routes --> CRMService
    Routes --> RuleGov

    PYGraph --> PY02Proc
    PY02Proc --> Redactor
    PYGraph --> Redactor
    Redactor --> Groq
    PYGraph --> ST

    CLGraph --> ClaimTables
    PYGraph --> WFExec
    PYGraph --> CoreTables
    ST --> EmbRules
    CRMService --> CRMTables
    RuleGov --> EmbRules
```

---

## 2. Frontend Architecture (`apps/payer-portal`)

- **Stack:** React 19 (`^19.3.1`), React Router DOM (`^7.18.5`), Vite (`^8.3.5`), `oidc-client-ts` (`^3.5.0`), linted with `oxlint`.
- **Entry & Views:** [App.jsx](../../apps/payer-portal/src/App.jsx) mounts [ClaimLifecycleCRM.jsx](../../apps/payer-portal/src/pages/ClaimLifecycleCRM.jsx) as the active CRM across 9 navigation screens:
  1. `Dashboard` — Live KPI cards, LLM/embedding readiness summary, claim/dispute overview.
  2. `Claims` — Per-screen search + status filtering, `CL-01` intake form, `CL-02` line adjudication, `CL-03` simulated payment, explicit formal dispute initiation checkbox gate, and `PY-01 → PY-16` workflow execution trigger.
  3. `Payments` — Tenant simulated payment ledger (search + paginated `DataTable`).
  4. `Remittance` — Simulated X12 835 summary ERAs (search + paginated `DataTable`).
  5. `Disputes` — Dispute queue linked back to origin claims, full `PY-01..PY-16` agent output panel, reviewer lifecycle controls (`APPROVE` / `REJECT` / `REQUEST_CHANGES` / `RESUBMIT` / `RESOLVE`), and `Open Negotiation Workspace`.
  6. `Negotiation` — Mounts [NegotiationWorkspace.jsx](../../apps/payer-portal/src/components/NegotiationWorkspace.jsx) showing all 16 PY agent status cards, structured rule governance/review flags, offer/counteroffer timeline, communication log, settlement approval + fulfillment, IDR authorization + submission + outcome, and closure.
  7. `Agent Monitoring` — Workflow execution list, checkpointed stage statuses, duration telemetry, and failures/review flags.
  8. `Rule Configs` — Governance inventory for `PY-05`..`PY-16` rules, JSON template loader, live payload validator, staging/approval/activation actions, and one-click labeled `SYNTHETIC_DEMO` bundle onboarding.
  9. `Reports` — `Negotiation & IDR Outcome Summary` and `Rule Governance & Pre-IDR Coverage` analytical views.
- **Session & Security Design:**
  - [oidcClient.js](../../apps/payer-portal/src/services/oidcClient.js) queries `GET /api/auth/config`, enables `Authorization Code + PKCE` (`automaticSilentRenew: true`), stores user tokens exclusively in `InMemoryWebStorage` (never `localStorage`), and falls back cleanly to in-memory bearer token entry for CLI/dev tokens.
  - [ClaimLifecycleCRM.jsx](../../apps/payer-portal/src/pages/ClaimLifecycleCRM.jsx) fetches `GET /api/payer-crm/me` after authentication to render the active role badge and gate action controls to the caller's server-resolved `permissions`.
  - [crmApi.js](../../apps/payer-portal/src/services/crmApi.js) handles all backend REST calls with deterministic error parsing for FastAPI error payloads.

---

## 3. Backend Architecture (`backend/app`)

- **API Framework:** FastAPI ([main.py](../../backend/app/main.py)) with trace-ID middleware (`X-Trace-ID`), strict upload size middleware (`UploadRequestLimitMiddleware`: max 10 documents / 10 MiB combined), and explicit non-wildcard CORS (`http://127.0.0.1:5180` dev default).
- **Routers Mounted:**
  - Claim Lifecycle (`backend/app/api/claims.py`, `/api/claims`)
  - Pre-IDR Workflow Orchestration & Reviewer Lifecycle (`backend/app/api/preidr_workflow.py`, `/api/payer-preidr/workflows`)
  - Payer CRM Handoff & Negotiation Workspace (`backend/app/api/crm.py`, `/api/payer-crm`)
  - Rule Configuration Governance (`backend/app/api/rule_configurations.py`, `/api/payer-crm/rule-configurations`)
  - Tenant Membership Admin (`backend/app/api/tenant_admin.py`, `/api/admin`)
  - Public OIDC SPA Metadata (`backend/app/api/auth_config.py`, `/api/auth/config`)
  - Standalone agent endpoints for PY-01, PY-02, PY-03, PY-04, PY-05, PY-07, PY-08, PY-11, PY-12, PY-13, PY-15, PY-16.
- **Fail-Closed Operations:**
  - `GET /health` reports process liveness.
  - `GET /ready` verifies OIDC settings, PostgreSQL connectivity, and required migration tables (`workflow_executions`, `workflow_execution_events`, `organizations`, `organization_memberships`, plus `trace_id`, `duration_ms`, `organization_id` columns), returning `503` if incomplete.

---

## 4. Dual LangGraph Orchestration

### 4.1 Claim Lifecycle Graph (`backend/app/modules/claim_lifecycle/graph.py`)
- Independent `StateGraph(ClaimWorkflowState)` executing `CL-01` → `CL-02` → `CL-03` → `FINALIZE`.
- Each stage persists via `claim_lifecycle.repository.persist_step` and only advances when explicitly triggered by the user/API (`run_adjudication`, `simulate_payment`).
- **Crucial Boundary:** Completing `CL-03` never automatically creates a dispute or triggers Pre-IDR agents.

### 4.2 Payer Pre-IDR Graph (`backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py`)
- `StateGraph(PreIDRWorkflowState)` orchestrates all 16 registered agents in [agent_registry.py](../../backend/app/modules/payer_preidr/agent_registry.py):
  - `PY-01` → `PY-02` → `PY-03` → `PY-04` → `PY-05` → `PY-06` → `PY-07` → `PY-08` → `PY-09` → `PY-10` → `PY-11` → `PY-12` → `PY-13` → `PY-14` → `PY-15` → `PY-16` → `FINALIZE`.
- **Checkpointing & Resume:** `_checkpoint_node` wraps every node, persists encrypted state + per-stage duration metrics (`duration_ms`) in `workflow_executions` and `workflow_execution_events`, skips already-`COMPLETED` nodes on replay/resume from `START`, and routes failures directly to `finalize` (except `PY-10`, whose failure does not block `PY-11`–`PY-16` and results in `PARTIAL` workflow status).
- **Process Isolation for PY-02:** Runs document parsing & OCR in a spawned child process (`_run_isolated_process`) with a 30-second timeout and concurrency limit of 2 (`asyncio.Semaphore(2)`).
- **Rule Snapshot & Governance:** Evaluates tenant rule configurations at workflow start/checkpoint (`rule_configuration_snapshot`) so rules for `PY-05`–`PY-16` resolve deterministically with `PRODUCTION` vs `SYNTHETIC_DEMO` provenance.

---

## 5. PostgreSQL Persistence (Migrations 001–009)

| Migration | Schema Purpose |
|---|---|
| `001_create_dispute_tables.sql` | `disputes` & `dispute_audit_history` |
| `002_create_workflow_executions.sql` | `workflow_executions`, `workflow_execution_events`, lease & idempotency uniqueness |
| `003_add_workflow_observability.sql` | `trace_id`, per-stage `duration_ms` observability |
| `004_add_authentication_and_tenants.sql` | `organizations`, `organization_memberships`, tenant-scoped `organization_id` & idempotency |
| `005_create_claim_lifecycle.sql` | `claims`, `claim_adjudications`, `simulated_claim_payments`, `claim_remittances`, `claim_workflow_executions`, `claim_lifecycle_events`, optional `disputes.claim_record_id` link |
| `006_add_crm_handoff_and_negotiation.sql` | `crm_dispute_cases` (encrypted handoff + negotiation/settlement/IDR state) & `crm_negotiation_events` |
| `007_add_dispute_embeddings.sql` | `dispute_embeddings` (`DOUBLE PRECISION[]` vectors keyed by `dispute_id`, `organization_id`, `embedding_model`, `content_hash`) |
| `008_add_rule_configurations.sql` | `tenant_rule_configurations` & `rule_configuration_audit_events` |
| `009_expand_rule_onboarding_and_demo.sql` | Expands `agent_id` constraint to `PY-05`–`PY-16` and adds `rule_origin` (`PRODUCTION` / `SYNTHETIC_DEMO`) & `required_reviewer_role` |

- Workflow payloads, checkpoints, and CRM handoff payloads are **Fernet-encrypted at rest** using `WORKFLOW_ENCRYPTION_KEY`.
- Database connections are managed via a thread-safe `ThreadedConnectionPool` (`DB_POOL_MIN`, `DB_POOL_MAX`).

---

## 6. Authentication, OIDC, RBAC & Tenant Isolation

- **Token Verification (`backend/app/core/authorization.py`):** Validates RS256 JWT `signature`, `iss`, `aud`, `iat`, `exp` (`<= 3600s` lifetime) against the configured OIDC JWKS endpoint on every `/api/*` request.
- **Database-Driven Authorization:** Token claims never supply roles or tenant access. The backend queries active `organization_memberships` matching `(issuer, subject)` (and optional `X-Organization-ID` selector) on every request.
- **Roles:** `PAYER_ADMINISTRATOR`, `DISPUTE_ANALYST`, `REVIEWER`, `READ_ONLY_AUDITOR`.
- **Cross-Tenant Isolation:** Every SQL query filters by `organization_id`. Tenant B receives `404` on Tenant A resource lookups and `[]` on list endpoints.

---

## 7. Groq AI & Local Sentence Transformers Integration

- **Chat Inference (`backend/app/core/llm/`):**
  - Primary provider defaults to **Groq** (`LLM_PROVIDER=groq`, `https://api.groq.com/openai/v1/chat/completions`, default model `openai/gpt-oss-120b` via `LLM_MODEL` / `GROQ_MODEL`) when `LLM_ENABLED=true`.
  - Optional providers: `grok` (xAI), `openai`, and `mock` (used only in tests or explicit mock config).
  - **Fail-Closed Validation & Safeguards:** Enforces `LLM_DATA_POLICY` (`SYNTHETIC_ONLY` default), strips/redacts identifiers with `PHIRedactionSession` before outbound HTTP calls, verifies `LLM_API_KEY != WORKFLOW_ENCRYPTION_KEY`, and blocks missing credentials or unapproved `PHI_WITH_VERIFIED_BAA` without BAA flag. When live inference fails at runtime, workflows degrade gracefully with explicit `DETERMINISTIC_FALLBACK` markers and `review_required = True`.
  - **Active Chat Consumers:** `PY-02` (classification & structured extraction + narrative), `PY-10` (communication quality evaluation & draft suggestions), `PY-14` (natural-language similarity explanation), and `PY-03`/`PY-09` optional narrative helpers.
- **Local Vector Embeddings (`PY-14`):**
  - Uses local **Sentence Transformers** (`LLM_EMBEDDING_PROVIDER=sentence_transformers`, `LOCAL_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2`) with zero paid OpenAI embedding dependency.
  - Vectors are persisted per tenant in PostgreSQL `dispute_embeddings` (`DOUBLE PRECISION[]`, 384 dims for `all-MiniLM-L6-v2`) and scored with cosine similarity in Python + structured signal matching in `PY-14` (no `pgvector` extension required).

---

## 8. CRM Handoff & Negotiation Workspace

- [handoff_service.py](../../backend/app/modules/payer_crm/services/handoff_service.py) packages all 16 PY agent outputs, provenance, workflow status, and business status into a versioned `PreIdrCrmHandoff` persisted in `crm_dispute_cases` (`POST /api/payer-crm/handoff` or automatic sync).
- [negotiation_service.py](../../backend/app/modules/payer_crm/services/negotiation_service.py) governs human-only downstream actions:
  - Reviewer opens open negotiation (`NOT_STARTED -> OPEN`), records payer/provider offers and counteroffers (`PAYER_OFFER`, `PROVIDER_COUNTEROFFER`, `PAYER_COUNTEROFFER`, `ACCEPT`, `REJECT`), and logs bilateral communications.
  - **Settlement Path:** Record approved settlement (`both_parties_agreed=true`) -> record fulfillment reference (`FULFILLED`) -> Close Case.
  - **IDR Escalation Path:** Mark negotiation failed (`IDR_ASSESSMENT`) -> Explicit Human Authorization (`human_authorized=true` -> `IDR_AUTHORIZED`) -> Explicit Human Submission (`confirm_human_submission=true` -> `IDR_SUBMITTED`) -> Record IDRE Outcome (`IDR_DETERMINATION`) -> Close Case.
