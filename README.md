# Pre-IDR Payer Engine

An independent payer-side workspace for reviewing out-of-network dispute intake, claim/QPA information, deadlines, and financial exposure. Recommendations support analyst review only; the application does not make binding eligibility decisions, deny claims, settle disputes, submit offers, or make payments.

## Repository location

The UI lives in `apps/payer-portal`; its API module lives in `backend/app/modules/payer_preidr`. These were empty payer-specific placeholders before this work. Existing provider, ingestion, data, and CRM modules remain separate and are not imported by this application.

## Prerequisites

- Python 3.11 (64-bit; use the last Windows installer, Python 3.11.9)
- Node.js 20.19+ or 22.12+ (Node 24 is also supported by the selected Vite React plugin)
- PostgreSQL access to `healthcare_dispute_db`

No database schema was available to inspect from this workspace (there was no local environment file, schema documentation, or `psql` client). The application therefore does not create or modify database objects on startup. The migration below creates a separate `pre_idr_payer` schema and is intentionally an explicit operator action. Review the target database catalog before running it.

## Configure and migrate

```powershell
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
# Edit backend/.env and provide the actual DATABASE_URL and JWT_SECRET; do not commit backend/.env.
# Apply the SQL migration manually only after reviewing the target schema.
# For psql, use your verified host/port/user values (psql does not read backend/.env
# and DATABASE_URL uses SQLAlchemy's postgresql+psycopg scheme):
psql -h $env:PGHOST -p $env:PGPORT -U $env:PGUSER -d healthcare_dispute_db -v ON_ERROR_STOP=1 -f backend/app/modules/payer_preidr/migrations/001_create_schema.sql
```

The SQL uses `CREATE SCHEMA/TABLE/INDEX IF NOT EXISTS`, creates no objects in other schemas, and never drops or overwrites data. Review existing `pre_idr_payer` objects for column compatibility before applying it.

## Run the API

```powershell
Set-Location backend
py -3.11 -m venv .venv311
.\.venv311\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Edit .env and set the real DATABASE_URL and a long random JWT_SECRET before starting.
uvicorn app.modules.payer_preidr.main:app --reload --port 8000
```

Open `http://localhost:8000/docs`. `GET /api/v1/health` reports API and database connectivity. Database connection values and signing secret are read from environment variables; configure production secrets outside source control. The JWT setting and dependency set provide an authentication-ready boundary, but this foundation does not yet expose login or protected workflows.

## PY-05 QPA validation

PY-05 checks QPA values, source and methodology lineage, currency, and configured evidence requirements. It returns structured `pass`, `fail`, `unknown`, or `conflict` findings without generating records or making eligibility or settlement decisions. Run its tests with `Set-Location backend; .\\.venv311\\Scripts\\python.exe -m pytest tests/test_py05_qpa_validation.py`.

## Run the frontend

```powershell
Set-Location apps/payer-portal
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# If npm offline mode is enabled and dependencies are uncached, permit registry access explicitly.
npm install --offline=false
npm run dev
```

Set `VITE_API_URL` in the frontend environment if the API is not at `http://localhost:8000/api/v1`. The frontend reads all dashboard and dispute data from FastAPI and includes loading and error states.

## Verify

```powershell
Set-Location backend
.\.venv311\Scripts\Activate.ps1
python -m pytest tests

Set-Location ..\apps\payer-portal
npm run build
```

Run the health endpoint against the configured PostgreSQL database to verify connectivity. This workspace does not contain a database snapshot or credentials.

## Initial API

- `GET /api/v1/health`
- `GET /api/v1/dashboard/summary`
- `GET /api/v1/dashboard/recent-disputes`
- `GET /api/v1/dashboard/deadlines`
- `GET /api/v1/disputes` (search, status, priority, provider, service dates, sort, pagination)
- `GET /api/v1/disputes/{dispute_id}`
- `POST /api/v1/disputes`
- `GET /api/v1/disputes/{dispute_id}/claims`
- `GET /api/v1/disputes/{dispute_id}/financials`

Pre-IDR records contain `source_system` and `external_crm_case_id` fields to prepare for a future REST integration. No CRM database or connection is configured.
