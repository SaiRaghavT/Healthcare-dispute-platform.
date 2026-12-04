# Healthcare Dispute Platform â€” Current File Inventory

**Inspection date:** 2026-11-10
**Branch:** `feature/health-dispute-crm-payer`
**Source of truth:** current working-tree filesystem and Git metadata.
**Scope:** excludes `.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `dist`, `build`, `.next`, and `coverage`. There were 136 current files before this requested report; 137 including this report. `.env` and `healthcare_dispute_db 1.dump` are shown by filename only; their contents were not read or reproduced.

## 1. Complete project folder structure

```text
.\
|-- .github/
|   |-- workflows/
|   |   `-- .gitkeep
|   `-- .gitkeep
|-- apps/
|   |-- payer-portal/
|   |   |-- public/
|   |   |   |-- favicon.svg
|   |   |   `-- icons.svg
|   |   |-- src/
|   |   |   |-- assets/
|   |   |   |   |-- hero.png
|   |   |   |   |-- react.svg
|   |   |   |   `-- vite.svg
|   |   |   |-- config/
|   |   |   |   `-- navigation.js
|   |   |   |-- data/
|   |   |   |   `-- mockData.js
|   |   |   |-- services/
|   |   |   |   |-- disputeService.js
|   |   |   |   |-- documentService.js
|   |   |   |   |-- idrService.js
|   |   |   |   |-- negotiationService.js
|   |   |   |   |-- providerNegotiationService.js
|   |   |   |   |-- taskService.js
|   |   |   |   `-- workflowService.js
|   |   |   |-- App.css
|   |   |   |-- App.jsx
|   |   |   |-- index.css
|   |   |   `-- main.jsx
|   |   |-- .gitignore
|   |   |-- .gitkeep
|   |   |-- .oxlintrc.json
|   |   |-- index.html
|   |   |-- package.json
|   |   |-- package-lock.json
|   |   |-- README.md
|   |   `-- vite.config.js
|   |-- provider-portal/
|   |   `-- .gitkeep
|   `-- .gitkeep
|-- backend/
|   |-- app/
|   |   |-- api/
|   |   |   |-- claim_reconciliation.py
|   |   |   |-- data_validation.py
|   |   |   |-- dispute_intake.py
|   |   |   |-- document_intelligence.py
|   |   |   |-- preidr_workflow.py
|   |   |   `-- tenant_admin.py
|   |   |-- core/
|   |   |   |-- .gitkeep
|   |   |   |-- authorization.py
|   |   |   |-- database.py
|   |   |   |-- upload_limits.py
|   |   |   `-- workflow_crypto.py
|   |   |-- modules/
|   |   |   |-- payer_crm/
|   |   |   |   `-- .gitkeep
|   |   |   |-- payer_preidr/
|   |   |   |   |-- agents/
|   |   |   |   |   |-- .gitkeep
|   |   |   |   |   |-- claim_reconciliation_agent.py
|   |   |   |   |   |-- data_validation_agent.py
|   |   |   |   |   |-- dispute_intake_agent.py
|   |   |   |   |   `-- document_intelligence_agent.py
|   |   |   |   |-- graph/
|   |   |   |   |   |-- .gitkeep
|   |   |   |   |   |-- claim_reconciliation_graph.py
|   |   |   |   |   |-- data_validation_graph.py
|   |   |   |   |   |-- document_intelligence_graph.py
|   |   |   |   |   |-- intake_graph.py
|   |   |   |   |   `-- preidr_workflow_graph.py
|   |   |   |   |-- repositories/
|   |   |   |   |   |-- dispute_repository.py
|   |   |   |   |   `-- workflow_repository.py
|   |   |   |   |-- schemas/
|   |   |   |   |-- services/
|   |   |   |   |   |-- .gitkeep
|   |   |   |   |   |-- claim_reconciliation_service.py
|   |   |   |   |   |-- data_validation_service.py
|   |   |   |   |   |-- document_classification_service.py
|   |   |   |   |   |-- document_extraction_service.py
|   |   |   |   |   |-- document_field_extraction_service.py
|   |   |   |   |   |-- document_upload_service.py
|   |   |   |   |   `-- intake_service.py
|   |   |   |   `-- .gitkeep
|   |   |   |-- provider_crm/
|   |   |   |   `-- .gitkeep
|   |   |   |-- provider_preidr/
|   |   |   |   |-- agents/
|   |   |   |   |   `-- .gitkeep
|   |   |   |   |-- graph/
|   |   |   |   |   `-- .gitkeep
|   |   |   |   |-- services/
|   |   |   |   |   `-- .gitkeep
|   |   |   |   `-- .gitkeep
|   |   |   `-- .gitkeep
|   |   |-- shared/
|   |   |   `-- .gitkeep
|   |   |-- .gitkeep
|   |   `-- main.py
|   |-- ingestion/
|   |   |-- cms_puf/
|   |   |   |-- __init__.py
|   |   |   |-- config.py
|   |   |   `-- importer.py
|   |   `-- __init__.py
|   |-- migrations/
|   |   |-- .gitkeep
|   |   |-- 001_create_dispute_tables.sql
|   |   |-- 002_create_workflow_executions.sql
|   |   |-- 003_add_workflow_observability.sql
|   |   `-- 004_add_authentication_and_tenants.sql
|   `-- .gitkeep
|-- data/
|   `-- oracle_fhir/
|       `-- oracle_fhir_export.json
|-- docs/
|   |-- api-documentation/
|   |   `-- .gitkeep
|   |-- architecture/
|   |   |-- .gitkeep
|   |   `-- production-hardening.md
|   |-- database/
|   |   `-- .gitkeep
|   |-- prd/
|   |   |-- payer-crm/
|   |   |   `-- .gitkeep
|   |   |-- payer-preidr/
|   |   |   `-- .gitkeep
|   |   |-- provider-crm/
|   |   |   `-- .gitkeep
|   |   |-- provider-preidr/
|   |   |   `-- .gitkeep
|   |   `-- .gitkeep
|   `-- .gitkeep
|-- infra/
|   |-- deployment/
|   |   `-- .gitkeep
|   |-- docker/
|   |   `-- .gitkeep
|   `-- .gitkeep
|-- packages/
|   |-- shared-config/
|   |   `-- .gitkeep
|   |-- shared-types/
|   |   `-- .gitkeep
|   |-- shared-ui/
|   |   `-- .gitkeep
|   `-- .gitkeep
|-- tests/
|   |-- e2e/
|   |   `-- .gitkeep
|   |-- fixtures/
|   |   `-- integration_eob.txt
|   |-- integration/
|   |   |-- .gitkeep
|   |   `-- test_payer_preidr_pipeline.py
|   |-- unit/
|   |   |-- .gitkeep
|   |   |-- test_authorization.py
|   |   |-- test_claim_reconciliation_agent.py
|   |   |-- test_claim_reconciliation_service.py
|   |   |-- test_data_validation_agent.py
|   |   |-- test_data_validation_api.py
|   |   |-- test_data_validation_graph.py
|   |   |-- test_data_validation_service.py
|   |   |-- test_database_pool.py
|   |   |-- test_dispute_intake_agent.py
|   |   |-- test_dispute_intake_api.py
|   |   |-- test_dispute_repository.py
|   |   |-- test_document_classification_service.py
|   |   |-- test_document_extraction_service.py
|   |   |-- test_document_field_extraction_service.py
|   |   |-- test_document_intelligence_agent.py
|   |   |-- test_document_intelligence_api.py
|   |   |-- test_document_intelligence_graph.py
|   |   |-- test_health_api.py
|   |   |-- test_preidr_workflow_api.py
|   |   |-- test_preidr_workflow_graph.py
|   |   `-- test_workflow_repository.py
|   |-- .gitkeep
|   `-- conftest.py
|-- .env
|-- .env.example
|-- .gitignore
|-- PROJECT_FILE_INVENTORY.md
|-- docker-compose.yml
|-- healthcare_dispute_db 1.dump
|-- README.md
`-- requirements.txt
``n
The payer portal is the only substantive frontend. pps/provider-portal, ackend/app/modules/payer_crm, ackend/app/modules/provider_crm, ackend/app/modules/provider_preidr, ackend/app/shared, packages/*, infra/*, and multiple docs/test folders currently contain only .gitkeep placeholders. No other frontend, model package, schema package, or shared-types source tree was found.

## 2â€“9. Agent-wise file inventories

Each row lists the exact path, filename, purpose, ID and specificity. The shared orchestration/API files are attributed to every dependent agent but remain marked shared. â€œMainâ€ means application entry/router registration/shared workflow integration.

### 2. PY-01 â€” Dispute Intake & Registration Agent

| Category | Repository path | Filename | Purpose | Agent ID | Specificity |
|---|---|---|---|---|---|
| Agent | `backend/app/modules/payer_preidr/agents/dispute_intake_agent.py` | `dispute_intake_agent.py` | Intake registration/result construction and duplicate handling. | PY-01 | Specific |
| Service | `backend/app/modules/payer_preidr/services/intake_service.py` | `intake_service.py` | Intake field validation helpers. | PY-01 | Specific |
| Graph | `backend/app/modules/payer_preidr/graph/intake_graph.py` | `intake_graph.py` | Individual intake validation graph/state. | PY-01 | Specific |
| API | `backend/app/api/dispute_intake.py` | `dispute_intake.py` | Standalone intake route/persistence. | PY-01 | Specific |
| Test | `tests/unit/test_dispute_intake_agent.py` | `test_dispute_intake_agent.py` | Agent tests. | PY-01 | Specific |
| Test | `tests/unit/test_dispute_intake_api.py` | `test_dispute_intake_api.py` | Standalone intake API tests. | PY-01 | Specific |
| Test | `tests/integration/test_payer_preidr_pipeline.py` | `test_payer_preidr_pipeline.py` | Four-agent in-process pipeline. | PY-01 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_graph.py` | `test_preidr_workflow_graph.py` | Shared graph/checkpoint/resume tests. | PY-01 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_api.py` | `test_preidr_workflow_api.py` | Shared workflow endpoint tests. | PY-01 | Shared PY-01â€“04 |
| Repository | `backend/app/modules/payer_preidr/repositories/dispute_repository.py` | `dispute_repository.py` | Tenant-scoped duplicate check and transactional dispute/audit persistence. | PY-01 | Shared persistence |
| Main | `backend/app/main.py` | `main.py` | FastAPI app, middleware, readiness and router registration. | PY-01 | Shared |
| Main | `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` | `preidr_workflow_graph.py` | PY-01â†’PY-04 orchestration, checkpointing and recovery. | PY-01 | Shared |
| Main | `backend/app/api/preidr_workflow.py` | `preidr_workflow.py` | Durable workflow execute/status/history API. | PY-01 | Shared |

### 3. PY-02 â€” Document Intelligence Agent

| Category | Repository path | Filename | Purpose | Agent ID | Specificity |
|---|---|---|---|---|---|
| Agent | `backend/app/modules/payer_preidr/agents/document_intelligence_agent.py` | `document_intelligence_agent.py` | Document processing agent entry point. | PY-02 | Specific |
| Service | `backend/app/modules/payer_preidr/services/document_classification_service.py` | `document_classification_service.py` | Document type classification. | PY-02 | Specific |
| Service | `backend/app/modules/payer_preidr/services/document_extraction_service.py` | `document_extraction_service.py` | Supported-file text extraction. | PY-02 | Specific |
| Service | `backend/app/modules/payer_preidr/services/document_field_extraction_service.py` | `document_field_extraction_service.py` | Structured claim-field/evidence extraction. | PY-02 | Specific |
| Service | `backend/app/modules/payer_preidr/services/document_upload_service.py` | `document_upload_service.py` | Extension/content/expanded archive validation. | PY-02 | Shared by both document entry points |
| Graph | `backend/app/modules/payer_preidr/graph/document_intelligence_graph.py` | `document_intelligence_graph.py` | Individual document classification/extraction LangGraph. | PY-02 | Specific |
| API | `backend/app/api/document_intelligence.py` | `document_intelligence.py` | Standalone document upload/analyze route. | PY-02 | Specific |
| Test | `tests/unit/test_document_intelligence_agent.py` | `test_document_intelligence_agent.py` | Agent tests. | PY-02 | Specific |
| Test | `tests/unit/test_document_intelligence_api.py` | `test_document_intelligence_api.py` | Standalone API tests. | PY-02 | Specific |
| Test | `tests/unit/test_document_intelligence_graph.py` | `test_document_intelligence_graph.py` | Individual graph tests. | PY-02 | Specific |
| Test | `tests/unit/test_document_classification_service.py` | `test_document_classification_service.py` | Classification tests. | PY-02 | Specific |
| Test | `tests/unit/test_document_extraction_service.py` | `test_document_extraction_service.py` | Extraction tests. | PY-02 | Specific |
| Test | `tests/unit/test_document_field_extraction_service.py` | `test_document_field_extraction_service.py` | Field extraction tests. | PY-02 | Specific |
| Fixture | `tests/fixtures/integration_eob.txt` | `integration_eob.txt` | Synthetic EOB test input. | PY-02 | Shared fixture |
| Test | `tests/integration/test_payer_preidr_pipeline.py` | `test_payer_preidr_pipeline.py` | Four-agent pipeline. | PY-02 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_graph.py` | `test_preidr_workflow_graph.py` | Shared orchestration/worker tests. | PY-02 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_api.py` | `test_preidr_workflow_api.py` | Shared workflow API tests. | PY-02 | Shared PY-01â€“04 |
| Main | `backend/app/main.py` | `main.py` | Registers document API and common app middleware. | PY-02 | Shared |
| Main | `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` | `preidr_workflow_graph.py` | Shared orchestration; isolated PY-02 worker. | PY-02 | Shared |
| Main | `backend/app/api/preidr_workflow.py` | `preidr_workflow.py` | Shared document/workflow request and status routes. | PY-02 | Shared |

### 4. PY-03 â€” Claim Reconciliation Agent

| Category | Repository path | Filename | Purpose | Agent ID | Specificity |
|---|---|---|---|---|---|
| Agent | `backend/app/modules/payer_preidr/agents/claim_reconciliation_agent.py` | `claim_reconciliation_agent.py` | Reconciles dispute vs. document output. | PY-03 | Specific |
| Service | `backend/app/modules/payer_preidr/services/claim_reconciliation_service.py` | `claim_reconciliation_service.py` | Field comparison and reconciliation rules. | PY-03 | Specific |
| Graph | `backend/app/modules/payer_preidr/graph/claim_reconciliation_graph.py` | `claim_reconciliation_graph.py` | Individual reconciliation LangGraph. | PY-03 | Specific |
| API | `backend/app/api/claim_reconciliation.py` | `claim_reconciliation.py` | Standalone reconciliation route. | PY-03 | Specific |
| Test | `tests/unit/test_claim_reconciliation_agent.py` | `test_claim_reconciliation_agent.py` | Agent tests. | PY-03 | Specific |
| Test | `tests/unit/test_claim_reconciliation_service.py` | `test_claim_reconciliation_service.py` | Service tests. | PY-03 | Specific |
| Test | `tests/integration/test_payer_preidr_pipeline.py` | `test_payer_preidr_pipeline.py` | Four-agent pipeline. | PY-03 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_graph.py` | `test_preidr_workflow_graph.py` | Shared sequencing tests. | PY-03 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_api.py` | `test_preidr_workflow_api.py` | Shared workflow API tests. | PY-03 | Shared PY-01â€“04 |
| Main | `backend/app/main.py` | `main.py` | Registers standalone API. | PY-03 | Shared |
| Main | `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` | `preidr_workflow_graph.py` | Calls PY-03 before PY-04. | PY-03 | Shared |
| Main | `backend/app/api/preidr_workflow.py` | `preidr_workflow.py` | Shared workflow API. | PY-03 | Shared |

### 5. PY-04 â€” Data Validation Agent

| Category | Repository path | Filename | Purpose | Agent ID | Specificity |
|---|---|---|---|---|---|
| Agent | `backend/app/modules/payer_preidr/agents/data_validation_agent.py` | `data_validation_agent.py` | Validates dispute package and returns findings. | PY-04 | Specific |
| Service | `backend/app/modules/payer_preidr/services/data_validation_service.py` | `data_validation_service.py` | Completeness, format, consistency, conflict rules. | PY-04 | Specific |
| Graph | `backend/app/modules/payer_preidr/graph/data_validation_graph.py` | `data_validation_graph.py` | Individual data-validation LangGraph. | PY-04 | Specific |
| API | `backend/app/api/data_validation.py` | `data_validation.py` | Standalone `/run` and `/validate` routes. | PY-04 | Specific |
| Test | `tests/unit/test_data_validation_agent.py` | `test_data_validation_agent.py` | Agent tests. | PY-04 | Specific |
| Test | `tests/unit/test_data_validation_service.py` | `test_data_validation_service.py` | Service tests. | PY-04 | Specific |
| Test | `tests/unit/test_data_validation_graph.py` | `test_data_validation_graph.py` | Graph tests. | PY-04 | Specific |
| Test | `tests/unit/test_data_validation_api.py` | `test_data_validation_api.py` | API tests. | PY-04 | Specific |
| Test | `tests/integration/test_payer_preidr_pipeline.py` | `test_payer_preidr_pipeline.py` | Four-agent pipeline. | PY-04 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_graph.py` | `test_preidr_workflow_graph.py` | Shared orchestration tests. | PY-04 | Shared PY-01â€“04 |
| Test | `tests/unit/test_preidr_workflow_api.py` | `test_preidr_workflow_api.py` | Shared workflow API tests. | PY-04 | Shared PY-01â€“04 |
| Main | `backend/app/main.py` | `main.py` | Registers standalone API. | PY-04 | Shared |
| Main | `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` | `preidr_workflow_graph.py` | Calls PY-04 and finalizes workflow. | PY-04 | Shared |
| Main | `backend/app/api/preidr_workflow.py` | `preidr_workflow.py` | Shared workflow API. | PY-04 | Shared |

### 6. PY-06 â€” Payment Validation Agent

No PY-06-specific implementation, service, graph, API or test reference was found in backend, tests, frontend, packages or documentation. No workflow integration is confirmed.

| Category | Files found | Agent ID | Specificity |
|---|---|---|---|
| Agent / Service / Graph / API / Test / Main | None | PY-06 | Not present |

### 7. PY-09 â€” Evidence Readiness Agent

No PY-09-specific implementation, service, graph, API or test reference was found. No workflow integration is confirmed.

| Category | Files found | Agent ID | Specificity |
|---|---|---|---|
| Agent / Service / Graph / API / Test / Main | None | PY-09 | Not present |

### 8. PY-10 â€” Communication Quality Agent

No PY-10-specific implementation, service, graph, API or test reference was found. No workflow integration is confirmed.

| Category | Files found | Agent ID | Specificity |
|---|---|---|---|
| Agent / Service / Graph / API / Test / Main | None | PY-10 | Not present |

### 9. PY-14 â€” Similar Dispute & Pattern Agent

No PY-14-specific implementation, service, graph, API or test reference was found. No workflow integration is confirmed.

| Category | Files found | Agent ID | Specificity |
|---|---|---|---|
| Agent / Service / Graph / API / Test / Main | None | PY-14 | Not present |

## 10. Shared integration files

| Path | Shared responsibility | Confirmed consumers |
|---|---|---|
| `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` | Common `PreIDRWorkflowState`; PY-01â†’PY-04 graph, checkpoints/recovery, isolated PY-02 worker. | PY-01â€“PY-04 |
| `backend/app/api/preidr_workflow.py` | Pydantic workflow request/response contracts and durable run/status/history routes. | PY-01â€“PY-04 |
| `backend/app/main.py` | App construction, CORS/trace/upload middleware, health/readiness and router registration. | All APIs |
| `backend/app/core/authorization.py` | OIDC verification, membership and role/permission lookup. | All protected APIs |
| `backend/app/api/tenant_admin.py` | Tenant-local membership provisioning endpoint. | Tenant admin operations |
| `backend/app/core/database.py` | PostgreSQL pooled connection lifecycle. | Repositories, authorization, readiness |
| `backend/app/core/workflow_crypto.py` | Encryption/decryption for persisted workflow PHI state. | Workflow repository |
| `backend/app/core/upload_limits.py` | ASGI request-body size middleware. | Upload APIs through app |
| `backend/app/modules/payer_preidr/repositories/dispute_repository.py` | Duplicate lookup, dispute/audit writes, recovery lookup; tenant scoping. | PY-01 and workflow recovery |
| `backend/app/modules/payer_preidr/repositories/workflow_repository.py` | Execution state, idempotency, leases, checkpoints and event history. | PY-01â€“PY-04 workflow |
| `backend/app/modules/payer_preidr/services/document_upload_service.py` | Upload/file validation. | Both PY-02 entry points |
| `backend/app/modules/payer_preidr/graph/{intake,document_intelligence,claim_reconciliation,data_validation}_graph.py` | Agent-specific graph states/nodes; not one shared contract. | Corresponding PY agent |
| `tests/conftest.py` | Pytest auth dependency override. | API tests |
| `tests/integration/test_payer_preidr_pipeline.py` | Four-agent in-process data-flow integration. | PY-01â€“PY-04 |
| `tests/fixtures/integration_eob.txt` | Synthetic EOB test input. | PY-02, PY-03, PY-04 |

No centralized Pydantic schema package or ORM model package was found. Workflow Pydantic models live in the workflow API; separate agent graph states are TypedDicts. Logging and controlled errors are implemented within `main.py`, API modules and workflow graph, not in a common logging/exception utility.

## 11. Database files

| Type | Path | Purpose |
|---|---|---|
| Connection/pool | `backend/app/core/database.py` | psycopg2 pool and shutdown. |
| Encryption | `backend/app/core/workflow_crypto.py` | Fernet-protected workflow state. |
| Dispute repository | `backend/app/modules/payer_preidr/repositories/dispute_repository.py` | Disputes, duplicates, audit history, workflow association. |
| Workflow repository | `backend/app/modules/payer_preidr/repositories/workflow_repository.py` | Persistent execution, status, lease, retry and events. |
| Membership query | `backend/app/core/authorization.py` | Active organization/membership resolution. |
| Migration | `backend/migrations/001_create_dispute_tables.sql` | Base disputes and audit history. |
| Migration | `backend/migrations/002_create_workflow_executions.sql` | Workflow execution/event tables and dispute link. |
| Migration | `backend/migrations/003_add_workflow_observability.sql` | Trace and stage-duration columns. |
| Migration | `backend/migrations/004_add_authentication_and_tenants.sql` | Organizations/memberships, tenant columns and scoped idempotency; untracked working-tree file. |
| Existing dump | `healthcare_dispute_db 1.dump` | File exists; name only, contents not inspected. |

No Python ORM model files were found. SQL-identifiable tables/relationships:

| Table | Role | Relationships |
|---|---|---|
| `disputes` | Dispute fields, status, monetary values and tenant/workflow links. | `workflow_execution_id` â†’ `workflow_executions(id)` `ON DELETE SET NULL`; `organization_id` â†’ `organizations(id)`. |
| `dispute_audit_history` | Dated dispute actions/user label. | `dispute_id` â†’ `disputes(id)` `ON DELETE CASCADE`. |
| `workflow_executions` | Encrypted request/state, idempotency, stages/status/errors/retries/lease/trace, dispute/tenant link. | `dispute_id` â†’ `disputes(id)` `ON DELETE SET NULL`; `organization_id` â†’ `organizations(id)`. |
| `workflow_execution_events` | Stage/status/error/retry/time/duration history. | `workflow_id` â†’ `workflow_executions(id)` `ON DELETE CASCADE`. |
| `organizations` | UUID/name/active/created timestamp. | Parent of memberships and tenant-owned disputes/executions. |
| `organization_memberships` | OIDC issuer/subject, organization, role, active/timestamps. | `organization_id` â†’ `organizations(id)` `ON DELETE CASCADE`; composite PK issuer/subject/organization. |

No database connection or SQL/migration execution was performed for this inventory; the migration files do not establish live schema state.

## 12. Agent dependency mapping

â€œConfirmedâ€ means visible in imports, graph invocations, API field names or integration code. Agent names alone are not evidence of contracts.

| Agent | Inputs confirmed in code | Output confirmed | Consumers confirmed | Shared dependencies |
|---|---|---|---|---|
| PY-01 | Intake payload fields; existing duplicate rows for standalone registration; workflow/tenant context for durable writes. | Dispute object or validation/duplicate outcome. | Dispute persisted; dispute flows into PY-03 and PY-04 in common state. | Intake service, dispute repository, workflow graph/API, database pool, auth. |
| PY-02 | Filename and uploaded bytes; workflow also carries common state. | Document type/status, extracted fields/evidence, review/conflict metadata. | PY-03 and PY-04 consume `document_result`. | Classification/extraction/field services, upload validation, worker isolation, workflow/API/auth. |
| PY-03 | `dispute` and `document_result`; named dicts in standalone API contract. | Reconciliation status, comparisons, summary. | PY-04 consumes `reconciliation_result`. | Reconciliation service/graph, shared state and API/auth. |
| PY-04 | `dispute`, optional `document_result`, optional `reconciliation_result`. | Validation status, validity/review flags, findings/actions. | Final workflow/API output. | Validation service/graph, shared state and API/auth. |
| PY-06 | Not present. | Not present. | Not confirmed. | None confirmed; any dependency is inference. |
| PY-09 | Not present. | Not present. | Not confirmed. | None confirmed; any dependency is inference. |
| PY-10 | Not present. | Not present. | Not confirmed. | None confirmed; any dependency is inference. |
| PY-14 | Not present. | Not present. | Not confirmed. | None confirmed; any dependency is inference. |

Confirmed main workflow order is PY-01 â†’ PY-02 â†’ PY-03 â†’ PY-04. The graph routes onward only when the prior agent succeeds. A central common schema covering all eight agents is absent.

## 13. Git change analysis

### Current Git state

| Item | Finding |
|---|---|
| Branch | `feature/health-dispute-crm-payer` |
| Latest commit | `b23a1a1` â€” `feat: enhance PY-02 with ML/NLP and implement PY-04 data validation agent` (2026-11-10) |
| Reachable history | 6 commits found (fewer than the requested 20). |
| Staged changes | None observed. |
| Deleted files | None observed. |
| Renames | None reported by current Git status/diff. |
| Current worktree | 11 modified paths and 27 untracked paths before this report. |
| Ignored files | `.env` and `healthcare_dispute_db 1.dump`; filename-only inventory, no contents read. |

### Latest 20 commits available

| Hash | Date | Subject |
|---|---|---|
| `b23a1a1` | 2026-11-10 | feat: enhance PY-02 with ML/NLP and implement PY-04 data validation agent |
| `da662d1` | 2026-11-05 | Improve payer dispute workflow MVP |
| `6f87e61` | 2026-11-04 | feat: add payer dispute CRM portal |
| `c6565ac` | 2026-11-04 | Add CMS PUF ingestion |
| `7ccdfb8` | 2026-11-02 | chore: add complete project directory structure |
| `9e9187c` | 2026-11-02 | chore: initialize healthcare dispute platform monorepo |

### Files added in recent commits (tracked history)

- **`b23a1a1`:** added API `backend/app/api/{claim_reconciliation,data_validation,document_intelligence}.py`, `backend/app/main.py`; agents `backend/app/modules/payer_preidr/agents/{claim_reconciliation_agent,data_validation_agent,dispute_intake_agent,document_intelligence_agent}.py`; individual graphs `backend/app/modules/payer_preidr/graph/{claim_reconciliation_graph,data_validation_graph,document_intelligence_graph,intake_graph}.py`; services `backend/app/modules/payer_preidr/services/{claim_reconciliation_service,data_validation_service,document_classification_service,document_extraction_service,document_field_extraction_service,intake_service}.py`; and unit tests `tests/unit/test_{claim_reconciliation_agent,claim_reconciliation_service,data_validation_agent,data_validation_api,data_validation_graph,data_validation_service,dispute_intake_agent,document_classification_service,document_extraction_service,document_field_extraction_service,document_intelligence_agent,document_intelligence_api,document_intelligence_graph}.py`. Modified `.gitignore` and `requirements.txt`.
- **`da662d1`:** added `apps/payer-portal/src/services/workflowService.js`; modified portal README/App/CSS/mock data and existing portal services.
- **`6f87e61`:** added payer portal package/config (`apps/payer-portal/{.gitignore,.oxlintrc.json,README.md,index.html,package.json,package-lock.json,vite.config.js}`), public icons/assets, React App/styles/navigation/mock data and portal services `disputeService.js`, `documentService.js`, `idrService.js`, `negotiationService.js`, `providerNegotiationService.js`, `taskService.js`.
- **`c6565ac`:** added CMS ingestion package files `backend/ingestion/__init__.py`, `backend/ingestion/cms_puf/{__init__.py,config.py,importer.py}`, `data/oracle_fhir/oracle_fhir_export.json`, and `requirements.txt`; modified `.env.example` and `.gitignore`.
- **`7ccdfb8`:** created the `.gitkeep` directory placeholders shown in the tree under `.github`, `apps`, `backend`, `docs`, `infra`, `packages`, and `tests`.
- **`9e9187c`:** added `.env.example`, `.gitignore`, `README.md`, and `docker-compose.yml`.

### Modified files in current working tree

| Status | Repository path |
|---|---|
| Modified | `.env.example` |
| Modified | `backend/app/api/claim_reconciliation.py` |
| Modified | `backend/app/api/data_validation.py` |
| Modified | `backend/app/api/document_intelligence.py` |
| Modified | `backend/app/main.py` |
| Modified | `backend/app/modules/payer_preidr/services/claim_reconciliation_service.py` |
| Modified | `backend/app/modules/payer_preidr/services/data_validation_service.py` |
| Modified | `backend/app/modules/payer_preidr/services/intake_service.py` |
| Modified | `requirements.txt` |
| Modified | `tests/unit/test_claim_reconciliation_service.py` |
| Modified | `tests/unit/test_document_intelligence_api.py` |

### Untracked before this report

| Status | Repository path |
|---|---|
| Untracked | `backend/app/api/dispute_intake.py` |
| Untracked | `backend/app/api/preidr_workflow.py` |
| Untracked | `backend/app/api/tenant_admin.py` |
| Untracked | `backend/app/core/authorization.py` |
| Untracked | `backend/app/core/database.py` |
| Untracked | `backend/app/core/upload_limits.py` |
| Untracked | `backend/app/core/workflow_crypto.py` |
| Untracked | `backend/app/modules/payer_preidr/graph/preidr_workflow_graph.py` |
| Untracked | `backend/app/modules/payer_preidr/repositories/dispute_repository.py` |
| Untracked | `backend/app/modules/payer_preidr/repositories/workflow_repository.py` |
| Untracked | `backend/app/modules/payer_preidr/services/document_upload_service.py` |
| Untracked | `backend/migrations/001_create_dispute_tables.sql` |
| Untracked | `backend/migrations/002_create_workflow_executions.sql` |
| Untracked | `backend/migrations/003_add_workflow_observability.sql` |
| Untracked | `backend/migrations/004_add_authentication_and_tenants.sql` |
| Untracked | `docs/architecture/production-hardening.md` |
| Untracked | `tests/conftest.py` |
| Untracked | `tests/fixtures/integration_eob.txt` |
| Untracked | `tests/integration/test_payer_preidr_pipeline.py` |
| Untracked | `tests/unit/test_authorization.py` |
| Untracked | `tests/unit/test_database_pool.py` |
| Untracked | `tests/unit/test_dispute_intake_api.py` |
| Untracked | `tests/unit/test_dispute_repository.py` |
| Untracked | `tests/unit/test_health_api.py` |
| Untracked | `tests/unit/test_preidr_workflow_api.py` |
| Untracked | `tests/unit/test_preidr_workflow_graph.py` |
| Untracked | `tests/unit/test_workflow_repository.py` |

Those files exist in the current filesystem but are not in Git history. Their authorship/ownership is not inferred. This report is the only file created for the current request.

## 14. Implementation status summary

â€œCompleteâ€ means agent/service/graph/API/test and shared integration references are present in this repository. It does not mean tests were run for this report or that deployment is verified.

| Agent | Implementation/service/graph/API | Standalone tests | Integration test | Main workflow integration | Missing components | Status |
|---|---|---|---|---|---|---|
| PY-01 | Found | Agent and API unit tests found | Four-agent pipeline found | Yes | Central shared schema absent; not re-tested here | Complete (code presence) |
| PY-02 | Found | Agent/API/graph/service tests found | Four-agent pipeline found | Yes | Central shared schema absent; not re-tested here | Complete (code presence) |
| PY-03 | Found | Agent and service tests found; no dedicated API test file found | Four-agent pipeline found | Yes | Standalone API test absent | Partial (API implemented; direct API test not found) |
| PY-04 | Found | Agent/service/graph/API tests found | Four-agent pipeline found | Yes | Central shared schema absent; not re-tested here | Complete (code presence) |
| PY-06 | Not found | Not found | Not found | No evidence | Agent/service/graph/API/test integration absent | Not Found |
| PY-09 | Not found | Not found | Not found | No evidence | Agent/service/graph/API/test integration absent | Not Found |
| PY-10 | Not found | Not found | Not found | No evidence | Agent/service/graph/API/test integration absent | Not Found |
| PY-14 | Not found | Not found | Not found | No evidence | Agent/service/graph/API/test integration absent | Not Found |

## 15. Missing files and recommended next steps

1. Define contracts and implement agent, service, graph, API and test packages for PY-06, PY-09, PY-10 and PY-14 before workflow integration.
2. Add a dedicated API test for PY-03's standalone route.
3. Consider centralized shared contracts for dispute/document/reconciliation/validation state; none exists currently.
4. If the payer portal is intended to call the backend, add/verify live API integration and end-to-end coverage; current portal files include mock/localStorage behavior.
5. Review the current untracked files and determine which should be versioned. This report does not stage or otherwise change them.
6. Handle migration 004 and legacy tenant mapping as separate deployment work; a migration source file does not prove application to a database.
7. Run tests/builds separately when desired. No test, build, live API, or database operation was executed for this inventory; no pass/fail results are asserted.

### Path verification

The project tree was generated by enumerating the current filesystem while excluding only the stated generated/dependency directories. Paths in the agent, shared, database and Git sections were cross-checked against the current filesystem or Git output. This report is the only file created for this request. No application, configuration, database or Git history was changed.
