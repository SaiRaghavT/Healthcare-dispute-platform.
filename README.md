# Healthcare Dispute Platform

Payer Claims Lifecycle (`CL-01`–`CL-03`), Payer Pre-IDR 16-Agent Engine (`PY-01`–`PY-16`), and Payer CRM Negotiation / IDR Workspace.

The platform executes separated claim-intake/adjudication/remittance workflows and Pre-IDR dispute workflows via LangGraph, persists encrypted checkpoints and audit trails in PostgreSQL, runs Groq LLM inference (`openai/gpt-oss-120b` configurable) + local Sentence Transformers embeddings (`sentence-transformers/all-MiniLM-L6-v2`) under a `SYNTHETIC_ONLY` data policy, and exposes a 9-screen React CRM (`apps/payer-portal`).

---

## Documentation Index

| Document | Contents |
|---|---|
| [System Architecture](docs/architecture/system-architecture.md) | Frontend, FastAPI backend, LangGraph graphs, PostgreSQL schema (`001`–`009`), OIDC/RBAC, tenant isolation, Groq + local embeddings, CRM Handoff & Negotiation Workspace |
| [Workflow Diagrams](docs/workflows/workflow-diagrams.md) | Mermaid diagrams & routing specs for A. Claim Lifecycle (`CL-01`–`CL-03`), B. Formal Dispute Initiation, C. Pre-IDR (`PY-01`–`PY-16`), D. CRM Review, Negotiation, Settlement & IDR |
| [Agent Catalog](docs/agents/agent-catalog.md) | Detailed input, processing logic, output, downstream target, technology, AI involvement, and human-review triggers for `PY-01`–`PY-16` and `CL-01`–`CL-03` |
| [Demo Runbook & 10 Scenarios](docs/demo/demo-scenarios.md) | Repeatable local startup, DB setup/reset, synthetic rule onboarding, and 10 end-to-end test scenarios |
| [Security & Limitations](docs/security/security-and-limitations.md) | Local OIDC vs production IdP, RBAC roles, tenant isolation, human IDR gates, Groq free-tier limits, unapproved rule list, and prototype-only warnings |
| [Production Hardening Notes](docs/architecture/production-hardening.md) | Deployment, idempotency, worker isolation, Fernet key management, and readiness checks |

---

## Repository Layout

- `backend/app/main.py` — FastAPI entrypoint registering agent, workflow, claim lifecycle, CRM, rule configuration, tenant admin, and auth config routers plus `/health` and `/ready`.
- `backend/app/api/` — Authenticated FastAPI routers (`claims.py`, `preidr_workflow.py`, `crm.py`, `rule_configurations.py`, `tenant_admin.py`, `auth_config.py`, plus standalone agent routers).
- `backend/app/core/` — OIDC JWT verification + Postgres-backed RBAC (`authorization.py`), Postgres connection pooling (`database.py`), upload limits, Fernet encryption, and shared AI/embedding framework (`core/llm/`).
- `backend/app/modules/claim_lifecycle/` — `CL-01` (Claim Intake), `CL-02` (Adjudication), `CL-03` (Simulated Payment & Remittance), LangGraph state machine, and repository.
- `backend/app/modules/payer_preidr/` — All 16 agents (`PY-01` through `PY-16`), [agent_registry.py](backend/app/modules/payer_preidr/agent_registry.py), [preidr_workflow_graph.py](backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py), rule governance service (`rule_configuration_service.py`), and encrypted workflow checkpointing.
- `backend/app/modules/payer_crm/` — Handoff builder (`handoff_service.py`), negotiation/settlement/IDR state machine (`negotiation_service.py`), and CRM repository.
- `backend/migrations/` — Ordered SQL migrations `001` through `009`.
- `backend/config/rules/` — Validated rule templates (`PY-05`–`PY-16`) and labeled `synthetic_demo_bundle.json` (`PREIDR-SYNTHETIC-DEMO-V1`).
- `apps/payer-portal/` — React + Vite Payer CRM supporting Dashboard, Claims, Payments, Remittance, Disputes, Negotiation Workspace, Agent Monitoring, Rule Configs, and Reports.
- `scripts/` — Isolated dev DB bootstrap/reset (`setup_dev_database.py`) and local OIDC/JWKS mock server (`dev_oidc_server.py`).

---

## Quick Start (Local Development Demo)

> **Important:** Store real secrets only in an uncommitted root `.env` (never copy keys into docs or frontend env). Use `.env.example` as a structural reference without overwriting your `.env`.

### 1. Python Environment & Isolated Development Database

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Bootstrap or upgrade the isolated development database (`healthcare_dispute_dev_db` — script refuses production DB names), or additively seed local OIDC dev memberships (`admin`, `analyst`, `reviewer`, `auditor`, `tenant_b`) into the active non-production DB configured in `.env` (`--seed-active-db`, preserving all existing claims/disputes):

```powershell
.\.venv\Scripts\python.exe scripts/setup_dev_database.py
.\.venv\Scripts\python.exe scripts/setup_dev_database.py --seed-active-db
```

Reset synthetic demo records cleanly between demo runs:

```powershell
.\.venv\Scripts\python.exe scripts/setup_dev_database.py --reset-demo-data
```

### 2. Start Local OIDC / JWKS Server (Terminal 1)

```powershell
.\.venv\Scripts\python.exe scripts/dev_oidc_server.py serve
```

Mint a short-lived synthetic bearer token for any role (`admin`, `analyst`, `reviewer`, `auditor`, `tenant_b`):

```powershell
.\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role admin
```

### 3. Start Backend API (Terminal 2)

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

Verify liveness and readiness:
- `GET http://127.0.0.1:8000/health` -> `{"status": "healthy", ...}`
- `GET http://127.0.0.1:8000/ready` -> `{"status": "ready", "database": "available"}`

### 4. Start Frontend CRM Portal (Terminal 3)

```powershell
Set-Location apps/payer-portal
npm install
npm run dev
```

Open `http://127.0.0.1:5180/` and paste the minted bearer token (or use OIDC Authorization Code + PKCE when an external/test authorize endpoint + `OIDC_CLIENT_ID` are configured). For the zero-setup full browser walkthrough including PKCE login, see `npm run test:e2e`.

---

## QA & Verification Commands

**Unit tests (no PostgreSQL writes):**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -q
```

**Full backend suite (Unit + PostgreSQL Integration):**

```powershell
$env:RUN_PAYER_PREIDR_POSTGRES_TESTS='1'
$env:RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS='1'
# Optional: uncomment only when healthcare_dispute_dev_db is an isolated test database.
# $env:RUN_LOCAL_DEV_AUTH_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m pytest -q
```

**Frontend lint, build, and Playwright Chrome E2E:**

```powershell
Set-Location apps/payer-portal
npm run lint
npm run build
Set-Location ../..
$env:RUN_CRM_BROWSER_E2E='1'
node apps/payer-portal/e2e/run-crm-browser-e2e.mjs
```
