# Healthcare Dispute Platform

Payer claims and Pre-IDR dispute workflow platform. The backend persists
tenant-scoped claims, simulated payments, remittances, disputes, workflow
checkpoints, and reviewer actions in PostgreSQL. The CRM connects to protected
backend APIs for both claim and dispute lifecycles.

## Repository layout

- `backend/app/api/` contains authenticated FastAPI endpoints for dispute intake,
  document analysis, claim reconciliation, data validation, workflow execution,
  result retrieval, and reviewer lifecycle actions.
- `backend/app/modules/payer_preidr/agents/` contains PY-01, PY-02, PY-03,
  PY-04, PY-06, PY-09, PY-10, and PY-14. PY-05, PY-07, PY-08, PY-11, PY-12,
  PY-13, PY-15, and PY-16 are not implemented.
- `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` coordinates
  the eight implemented agents, checkpoints their outputs, and finalizes a
  completed, partial, or failed workflow.
- `backend/app/modules/claim_lifecycle/` implements CL-01 claim intake and
  validation, CL-02 adjudication and payment calculation, and CL-03 simulated
  payment and remittance generation. Claim decisions are explicit inputs; no
  payer coverage policy is inferred by the agents.
- `backend/app/api/claims.py` exposes authenticated, tenant-scoped claims,
  adjudication, simulated payment, remittance, and formal dispute initiation
  APIs. A claim is linked to Pre-IDR only after provider initiation is recorded.
- `backend/app/core/llm/` provides shared optional OpenAI-compatible enrichment,
  environment configuration, structured output validation, and PHI redaction.
- `apps/payer-portal/` contains the API-connected CRM for Dashboard, Claims,
  Payments, Remittance, Disputes, Agent Monitoring, and Reports. It supports
  OIDC Authorization Code + PKCE and keeps access/refresh tokens in memory.
- `backend/migrations/` contains ordered database migrations. Do not apply them
  to an existing database without checking which migrations have already run.
  Migration `005_create_claim_lifecycle.sql` adds claim lifecycle tables and an
  optional claim reference on disputes without replacing existing tables or rows.

For detailed workflow, authentication, tenant, and data-handling notes, see
[`docs/architecture/production-hardening.md`](docs/architecture/production-hardening.md)
and [`docs/architecture/payer-preidr-agents.md`](docs/architecture/payer-preidr-agents.md).

## Run locally

### Backend

From the repository root, install dependencies and run the API:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn backend.app.main:app --reload
```

The backend reads database settings from the root `.env`. Protected `/api/`
routes require a valid bearer token and active tenant membership. Configure the
OIDC settings and provision a tenant before expecting API calls to succeed.
`/health` is a liveness check; `/ready` also checks authentication and required
database migrations.

### Frontend

```powershell
Set-Location apps/payer-portal
npm install
npm run dev
```

The portal is available at `http://127.0.0.1:5180/`. Set
`VITE_API_BASE_URL` when the backend is not at `http://127.0.0.1:8000`. The CRM
requires a bearer access token with active tenant membership and appropriate
role permissions. Payments are simulation-only and never transfer money.

## Optional LLM configuration

LLM use is disabled by default. Configure the backend environment (for local
development, the uncommitted root `.env`) with:

```dotenv
LLM_ENABLED=true
LLM_PROVIDER=openai
LLM_API_KEY=<secret>
LLM_MODEL=<supported-model>
LLM_BASE_URL=
LLM_TIMEOUT_SECONDS=10.0
LLM_MAX_RETRIES=2
LLM_TEMPERATURE=0.0
LLM_DATA_POLICY=SYNTHETIC_ONLY
LLM_BAA_APPROVED=false
```

Keep the key on the backend; do not place it in frontend configuration or
browser storage. The shared service uses LLMs only for optional narrative
enrichment in PY-02, PY-03, PY-09, PY-10, and PY-14. PY-01, PY-04, and PY-06
remain deterministic. Missing, invalid, or unavailable LLM configuration
preserves deterministic workflow behavior and reports whether enrichment was
disabled or unavailable. Do not send real patient data to an external provider
without the required healthcare data-processing arrangement. `.env.example`
contains placeholders and can be copied as a starting point; never replace an
existing `.env` with it.

## QA commands

Run unit tests without invoking the live PostgreSQL integration suite:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\unit -q
```

Run all tests only when the configured development database and credentials are
approved for test writes:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Frontend checks:

```powershell
Set-Location apps/payer-portal
npm run lint
npm run build
```

The browser E2E suite uses a local test issuer and an isolated temporary tenant.
Run only against an approved development database; cleanup targets only rows
created for that tenant:

```powershell
Set-Location apps/payer-portal
$env:RUN_CRM_BROWSER_E2E = '1'
npm run test:e2e
```

## Current integration limits

- The CRM supports the two separately tracked claim and dispute lifecycles and
  reads/writes their persisted records via the backend API. The original local
  demo portal remains available only as legacy source code and is not the
  default CRM experience.
- Interactive OIDC requires `OIDC_CLIENT_ID` in the backend environment and an
  IdP registration for the CRM origin using Authorization Code + PKCE and
  refresh-token support. The API exposes only the public issuer and SPA client
  ID. It falls back to in-memory token entry only when browser OIDC settings
  are incomplete. Production CORS origins must be set explicitly.
- LLM configuration is environment-only. The CRM exposes safe configuration
  status, but no runtime settings endpoint or UI for entering an LLM key; model
  and provider changes must be made in the backend environment.
- PY-02 uses an isolated child process. Windows environments that deny named
  pipe creation must grant the worker the required process permission; the
  application fails closed rather than retrying document parsing in the API
  process.
