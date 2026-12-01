# End-to-End Demo Runbook & 10 Reproducible Scenarios

This runbook provides reliable startup, database reset, and 10 reproducible synthetic scenarios for demonstrating the Payer Claim Lifecycle (`CL-01`–`CL-03`), Payer Pre-IDR 16-Agent Engine (`PY-01`–`PY-16`), Groq AI + local embeddings, Rule Governance, and CRM Negotiation / IDR Workspace.

> **Security Rule:** Keep API keys, database passwords, and Fernet keys exclusively in your uncommitted root `.env`. Never paste secret keys into terminal commands shown on screen, screenshots, frontend `.env`, or documentation.

---

## 1. Pre-Demo Environment & Health Verification

### Required Local Services
1. **PostgreSQL** running locally with `DB_NAME=healthcare_dispute_dev_db` configured in root `.env`.
2. **Database Schema & Synthetic Tenants** (`001`–`009` applied):
   ```powershell
   .\.venv\Scripts\python.exe scripts/setup_dev_database.py
   # When running the backend against DB_NAME=healthcare_dispute_db in .env, additively seed local OIDC dev memberships:
   .\.venv\Scripts\python.exe scripts/setup_dev_database.py --seed-active-db
   ```
   Seeds Tenant A (`11111111-1111-1111-1111-111111111111` in dev DB, or existing active demo organization in `.env` DB) with 4 roles and Tenant B (`22222222-2222-2222-2222-222222222222`) for isolation testing without touching existing claims or disputes.
3. **Resetting Demo Data Before Rehearsals / Live Demos:**
   ```powershell
   .\.venv\Scripts\python.exe scripts/setup_dev_database.py --reset-demo-data
   ```
   Safely clears synthetic demo claims, disputes, workflows, CRM cases, rule configs, and embeddings inside `healthcare_dispute_dev_db` only (refuses `healthcare_dispute_db` or production DBs) while keeping Tenant A & B organizations and memberships intact.

### AI & Embedding Readiness Check
- Configure root `.env` (non-secret checklist):
  - `LLM_ENABLED=true`, `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b`, `GROQ_API_KEY=<uncommitted-secret>`
  - `LLM_EMBEDDING_ENABLED=true`, `LLM_EMBEDDING_PROVIDER=sentence_transformers`, `LOCAL_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2`
  - `LLM_DATA_POLICY=SYNTHETIC_ONLY`
- **Verify Local Embedding Model Cached:** Run one lightweight import check (downloads `all-MiniLM-L6-v2` once to Hugging Face local cache if not already cached):
  ```powershell
  .\.venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2'); print('Embedding model ready')"
  ```
- **Verify Groq Failure Fallback:** When `GROQ_API_KEY` is absent/invalid or Groq returns a rate-limit (`429`)/timeout error, PY-02, PY-10, and PY-14 preserve deterministic workflow completion with explicit `DETERMINISTIC_FALLBACK` / `ai_execution.executed = false` and `review_required = true` telemetry (visible on CRM `Dashboard` via `/api/payer-crm/llm-status` and inside agent cards).

---

## 2. Clean 3-Terminal Demo Startup Procedure

- **Terminal 1 — Local OIDC / JWKS Mock Server (`http://127.0.0.1:8081`):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py serve
  ```
- **Terminal 2 — Backend FastAPI Server (`http://127.0.0.1:8000`):**
  ```powershell
  .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
  ```
  Verify readiness in browser or PowerShell: `Invoke-RestMethod http://127.0.0.1:8000/ready` -> `status: ready`.
- **Terminal 3 — Payer CRM React UI (`http://127.0.0.1:5180`):**
  ```powershell
  Set-Location apps/payer-portal
  npm run dev
  ```
- **Mint Role Bearer Tokens as Needed (Terminal 4):**
  ```powershell
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role admin
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role analyst
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role reviewer
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role auditor
  .\.venv\Scripts\python.exe scripts/dev_oidc_server.py token --role tenant_b
  ```
  *(Note: For zero-touch automated full browser verification including interactive OIDC Authorization Code + PKCE sign-in and silent token refresh, run `$env:RUN_CRM_BROWSER_E2E='1'; node apps/payer-portal/e2e/run-crm-browser-e2e.mjs`.)*

---

## 3. Ten Reproducible End-to-End Demo Scenarios

Unless stated otherwise, sign into the CRM (`http://127.0.0.1:5180`) using an `admin` or `analyst` token. Sample EOB documents can use `tests/fixtures/integration_eob.txt` or `demo_claim.txt`.

### Scenario 1: Successful Claim Processing & Simulated Remittance (`CL-01` → `CL-03`)
- **CRM Screens:** `Claims` -> `Payments` -> `Remittance` -> `Disputes`.
- **Steps & Synthetic Data:**
  1. Navigate to `Claims`.
  2. Fill Claim Intake: `Claim number = CLM-DEMO-101`, `Provider = Metro Care Clinic`, `Provider NPI = 1234567893`, `Member ID = MEM-1001`, `Service date = 2026-10-15`, `Claim type = PROFESSIONAL`, `Procedure code = 99213`, `Diagnosis code = J18.9`, `Billed amount = 1500.00`.
  3. Click **Submit and validate**.
  4. Select `CLM-DEMO-101`, enter `Allowed amount = 1200.00`, `Member responsibility = 0.00`, click **Adjudicate and calculate**.
  5. Click **Process simulated payment & generate remittance**.
- **Expected Results:**
  - `CL-01` validates, `CL-02` computes `payer_amount = 1200.00`, `CL-03` generates `SIM-*` payment ref and `SIMULATED_835_SUMMARY` remittance.
  - Records appear in `Payments` and `Remittance` tables.
  - **Disputes screen remains empty** (`CL-03` never auto-creates a dispute).

### Scenario 2: Provider Formally Initiating a Dispute (`Claim` → `PY-01`)
- **CRM Screens:** `Claims` -> `Disputes`.
- **Steps & Synthetic Data:**
  1. Open `CLM-DEMO-101` detail in `Claims`.
  2. Attempt submission without checking **Provider formally initiates this dispute** -> HTML validation / backend `400` prevents accidental dispute creation.
  3. Check **Provider formally initiates this dispute**, fill `Reason = Out-of-network allowed amount underpaid relative to billed services`, `Amount in dispute = 300.00`, `Negotiation deadline = 2027-01-01`, `Assigned reviewer = Browser QA Reviewer`, click **Formally initiate dispute**.
- **Expected Results:**
  - Notice: *"Provider dispute initiation registered through PY-01. The claim remains in its own lifecycle."*
  - Dispute row linked to `CLM-DEMO-101` appears on `Disputes`; duplicate click returns HTTP `409 Conflict`.

### Scenario 3: Eligible Federal IDR Pathway (`PY-01` → `PY-16` with Approved/Demo Rules)
- **Prerequisite:** On `Rule Configs`, click **Activate Synthetic Demo Rules (PY-05 → PY-16)** (confirm dialog).
- **CRM Screens:** `Rule Configs` -> `Claims` -> `Disputes` -> `Agent Monitoring` -> `Negotiation`.
- **Steps & Synthetic Data:**
  1. In `Claims` (`CLM-DEMO-101`), upload `tests/fixtures/integration_eob.txt` (or synthetic matching EOB matching billed `1500.00` / allowed `1200.00` / paid `1200.00`).
  2. Pass eligibility metadata: `plan_type = ERISA_SELF_FUNDED`, `dispute_type = OUT_OF_NETWORK_PAYMENT`, `serviceDate = 2026-10-15`.
  3. Click **Run PY-01 → PY-16 workflow**.
- **Expected Results:**
  - All 16 agents execute to `COMPLETED` (`PREIDR-SYNTHETIC-DEMO-V1` provenance displayed).
  - `PY-07` returns `ELIGIBLE` (`federal_idr_eligibility: ELIGIBLE`, `FED-IDR-DEMO-01`).
  - `PY-02` invokes Groq classification/extraction (`ai_execution.provider = groq`) and `PY-14` persists a `384`-dimension `all-MiniLM-L6-v2` vector in `dispute_embeddings`.

### Scenario 4: Ineligible Dispute or Alternative State IDR Pathway
- **CRM Screens:** `Claims` / `Negotiation Workspace` (or API `POST /api/payer-preidr/workflows/run` with Scenario 3 demo rules active).
- **Synthetic Data (2 Variants):**
  - *Alternative Pathway:* `plan_type = COMMERCIAL_FULLY_INSURED`, `jurisdiction = NY`, `dispute_type = OUT_OF_NETWORK_PAYMENT`.
  - *Excluded Plan:* `plan_type = MEDICARE` or `service_category = DENTAL_ROUTINE`.
- **Expected Results:**
  - NY Commercial case returns `PY-07` status **`ALTERNATIVE_PATHWAY`** citing `ALT-NY-STATE-IDR-DEMO` (NY Financial Services Law Art. 6 model).
  - Medicare/Dental case returns `PY-07` status **`INELIGIBLE`** with `federal_idr_eligibility = INELIGIBLE`, blocking accidental Federal IDR escalation and triggering downstream `PY-16` readiness warnings.

### Scenario 5: Missing or Inconsistent Documentation
- **CRM Screens:** `Claims` -> `Disputes` -> `Negotiation Workspace`.
- **Steps & Synthetic Data:**
  1. Create Claim `CLM-DEMO-102` (`Billed = 2000.00`, `Allowed = 1400.00`), formally initiate dispute (`Amount in dispute = 600.00`).
  2. Upload a mismatched `.txt` EOB stating `Billed Amount: 1750.00` and `Paid Amount: 900.00` (different from claim amounts) or omitting `Claim Number`.
  3. Run **PY-01 → PY-16 workflow**.
- **Expected Results:**
  - Workflow completes (`COMPLETED`) without crashing, while `PY-03` flags field discrepancies (`review_required = true`), `PY-04` records validation findings, `PY-09` flags incomplete/conflicted evidence, `derive_business_status` marks **`REVIEW_REQUIRED`**, and `PY-16` lists human review blockers.

### Scenario 6: QPA / Payment Discrepancy Detection (`PY-05` & `PY-06`)
- **CRM Screens:** `Claims` -> `Negotiation Workspace`.
- **Synthetic Data:**
  - Provide `qpa_input: { "paid_qpa": "950.00", "validated_qpa": "1200.00", "methodology_id": "CONTRACTED_MEDIAN_2019_INDEXED" }` (or upload EOB whose `Paid Amount` diverges from `CL-02` `Allowed Amount - Member Responsibility` beyond `$0.01` tolerance).
- **Expected Results:**
  - `PY-05` flags QPA variance (`FLAGGED` / discrepancy message, `review_required = true`).
  - `PY-06` flags payment variance outside `0.01` tolerance (`FLAGGED`), surfacing discrepancy details in `Negotiation Workspace` agent cards and increasing financial exposure context in `PY-12`.

### Scenario 7: Negotiation & Settlement Closure
- **CRM Screens:** `Disputes` -> `Negotiation`.
- **Steps & Synthetic Data:**
  1. Switch to `reviewer` or `admin` token. On `Disputes`, click **APPROVE** on the workflow review panel.
  2. Click **Open Negotiation Workspace**, then **Open Negotiation**.
  3. Record `PAYER_OFFER` (`Amount = 150.00`, `Decision notes = Initial payer offer`).
  4. Switch briefly to `analyst` token (optional) -> dropdown defaults cleanly to `PROVIDER_COUNTEROFFER` (`Amount = 225.00`) and logs `Log Communication` (`PORTAL`: *"Provider requests 225.00 settlement."*).
  5. As `reviewer`/`admin`: enter `Agreed settlement amount = 200.00`, `Settlement terms = Full bilateral OON settlement`, check **Confirm both parties agreed**, click **Approve & Record Settlement** (confirm dialog).
  6. Enter `Fulfillment reference = DEMO-PAY-200`, click **Mark Settlement Fulfilled**, then click **Close Case** (confirm dialog).
- **Expected Results:**
  - Case transitions `ASSESSMENT_COMPLETE -> OPEN_NEGOTIATION -> SETTLED -> CLOSED`; fulfillment status = `FULFILLED`; all actions appear in audit timeline and update `Reports`.

### Scenario 8: Failed Negotiation & Human-Gated IDR Escalation
- **CRM Screens:** `Negotiation`.
- **Steps & Synthetic Data:**
  1. On a second approved case (`CLM-DEMO-102`), click **Open Negotiation**.
  2. Click **Mark Negotiation Failed (Proceed to IDR)** (confirm dialog).
  3. Check **Human reviewer explicitly authorizes IDR submission**, enter reason, click **Authorize IDR** (confirm dialog).
  4. Check **Confirm human IDR filing submission**, enter `IDR filing reference = FED-IDR-DEMO-001`, click **Submit IDR** (confirm dialog).
  5. Select `Outcome = SPLIT`, `Determination amount = 450.00`, `Determination notes = IDRE split award`, click **Record IDR Outcome**.
  6. Click **Close Case** (confirm dialog).
- **Expected Results:**
  - Attempting Submit before Authorize or with unchecked human boxes fails closed (UI disabled + API `409`).
  - Completing the human-gated steps transitions `IDR_ASSESSMENT -> IDR_AUTHORIZED -> IDR_SUBMITTED -> IDR_DETERMINATION -> CLOSED`.

### Scenario 9: Missing or Pending Rule Configuration Governance
- **CRM Screens:** `Rule Configs` -> `Claims` / `Negotiation`.
- **Steps & Synthetic Data:**
  1. Ensure no active rules exist (`.\.venv\Scripts\python.exe scripts/setup_dev_database.py --reset-demo-data`).
  2. Open `Rule Configs` -> inspect inventory (`PY-05`–`PY-16` show `UNCONFIGURED` with required approver roles like `LEGAL_AND_COMPLIANCE`, `FINANCE_AND_LEGAL`).
  3. Select `PY-07`, click **Load Template**, verify `approval_status: PENDING_APPROVAL` and click **Validate JSON**.
  4. Run a `PY-01 → PY-16` workflow *before* onboarding any rules.
- **Expected Results:**
  - `PY-07`, `PY-08`, `PY-11`, `PY-12`, `PY-13`, `PY-15`, `PY-16` execute safely in fail-closed mode (`UNCONFIGURED` / `UNABLE_TO_DETERMINE` / `Unable to calculate compliance deadlines`), setting `review_required = true` rather than inventing statutory deadlines or fee schedules.

### Scenario 10: Tenant Isolation & Multi-Role Access Control
- **CRM Screens:** All CRM screens (Role badge in topbar + API responses).
- **Steps & Synthetic Data:**
  1. Connect with **`auditor`** token (`READ_ONLY_AUDITOR`): verify Claims, Disputes, Monitoring, and Reports load read-only while mutation buttons (`Submit and validate`, `APPROVE`, `Open Negotiation`, `Activate Synthetic Demo Rules`) are hidden in UI and return `403 Forbidden` via API.
  2. Connect with **`analyst`** token (`DISPUTE_ANALYST`): verify intake/adjudication/payment/dispute initiation/`PY-01..16`/provider counteroffer succeed while Reviewer actions (`APPROVE`, `Open Negotiation`, `PAYER_OFFER`) and Admin onboarding return `403`.
  3. Connect with **`tenant_b`** token (`admin@tenant-b.example`): open Claims/Disputes/Negotiation and query Tenant A claim/dispute/workflow IDs directly.
- **Expected Results:**
  - Tenant B sees **zero** Tenant A records (`[]` in lists) and receives HTTP `404 Not Found` on any direct Tenant A claim, workflow, or CRM case lookup.
