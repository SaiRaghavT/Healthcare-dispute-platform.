# Provider Pre-IDR Engine — Project Rules

**Status:** Approved baseline (D1 and D2 approval reported by the project owner).  
**Purpose:** Single source of truth for product boundaries, architecture, ownership, integration and development standards.

> Items marked **Proposed** or **Unresolved** are not implementation requirements until explicitly approved and recorded in the decision register.

## 1. Product purpose and boundary

Provider Pre-IDR is a provider-side intelligence and preparation platform. It validates and analyzes claims and remittances, processes documents, evaluates evidence, identifies potential underpayments, supports contract/pricing analysis, produces financial and negotiation intelligence, and prepares reviewable IDR packages.

**Provider CRM owns operational execution:** Open Negotiation Notices, external payer communication, negotiation execution, formal dispute submission and operational follow-up.

Provider Pre-IDR prepares information and approved artifacts for Provider CRM. It must not independently execute CRM operations.

## 2. Developer ownership

Ownership is fixed unless both developers explicitly agree to change it.

| Developer | Agents | Ownership |
|---|---|---|
| D1 — Developer 1 | A01–A07 | Claim and Regulatory Intelligence |
| D2 — Developer 2 | A08–A15 | Document, Evidence, Financial and Negotiation Intelligence |

**D1:** A01 Claim Intake & Validation; A02 Claim Analysis; A03 Underpayment Detection; A04 CARC/RARC Intelligence; A05 Federal IDR Eligibility; A06 Deadline Intelligence; A07 Batching Intelligence.

**D2:** A08 Document Intake; A09 Document Intelligence; A10 Evidence Readiness; A11 Contract & Pricing Intelligence; A12 Financial Analysis; A13 BATNA & Negotiation Strategy; A14 Root Cause & Payer Intelligence; A15 IDR Preparation.

Each developer owns implementation and tests for assigned agents. Shared architecture, database structures, API application assembly, graph orchestration, authentication and shared contracts require coordination.

## 3. Technology architecture

Use the existing stack:

| Layer | Technology |
|---|---|
| Backend | Python, FastAPI |
| Validation | Pydantic |
| Database / ORM / migrations | PostgreSQL, SQLAlchemy, Alembic |
| Agent orchestration | LangGraph |
| LLM framework | LangChain |
| Frontend | React, TypeScript, Vite |
| Vector retrieval | Qdrant |
| Document storage | Existing local storage implementation |

Principles:
1. Maintain a modular monolith; do not introduce microservices without an agreed requirement.
2. Maintain one central FastAPI application.
3. Agent services remain independently callable.
4. API routes, graph nodes and standalone entry points reuse the same underlying business services.
5. PostgreSQL is the authoritative system of record.
6. Qdrant is a retrieval/indexing layer, not the authoritative source of document identity, provenance or access permissions.
7. Reuse existing components before introducing libraries, frameworks or services.
8. Avoid unnecessary infrastructure and abstractions.

## 4. Agent responsibilities and boundaries

| Agent | Primary responsibility | Must not |
|---|---|---|
| A01 | Validate and register canonical claims | Make eligibility decisions |
| A02 | Calculate claim and remittance financials | Determine contractual entitlement |
| A03 | Detect potential underpayments using verified benchmarks | Recalculate A02 financials or approve benchmarks |
| A04 | Interpret CARC/RARC codes and denial context | Invent payer policies |
| A05 | Determine Federal IDR eligibility using versioned rules | Infer missing legal facts or submit disputes |
| A06 | Calculate applicable deadlines from verified events and rules | Invent missing trigger dates or execute filings |
| A07 | Evaluate batching compatibility | Override upstream decisions or submit batches |
| A08 | Validate, store and associate documents | Interpret document contents |
| A09 | Extract, classify, structure and index documents | Treat unverified extraction as established fact |
| A10 | Evaluate evidence completeness and gaps | Fabricate evidence or decide legal eligibility |
| A11 | Extract contract terms and verify pricing applicability | Treat candidate terms as approved benchmarks |
| A12 | Consolidate A02/A03 financial results | Recalculate or override their source financials |
| A13 | Produce negotiation strategy options | Execute negotiations or contact payers |
| A14 | Identify evidence-supported payer patterns | Claim causation from insufficient data |
| A15 | Assemble a versioned IDR preparation package | Submit disputes or issue notices |

An agent must not silently take over another agent's responsibility.

## 5. Workflow and dependencies

The workflow is dependency-driven, not based solely on agent numbering.

- A01 → A02, A05, A06, A08 and relevant downstream agents.
- A08 → A09.
- A09 → A04, A10 and A11.
- A02 + applicable verified A11 benchmark → A03.
- A05 + A06 → A07.
- A02 + A03 → A12.
- A04 + A12 + A14 + applicable A05/A06/A07/A10 outputs → A13.
- Applicable approved outputs → A15.

Workflow rules:
1. Independent agents may run in parallel when required inputs are available.
2. A02 and A03 are explicitly invoked. A03 must not run automatically after A02.
3. A03 consumes a persisted, exact A02 analysis snapshot and must not recalculate A02 financials.
4. A03 consumes only applicable verified contractual benchmarks. Reference averages are not proof of underpayment.
5. A07 uses actual A05/A06 results rather than assuming eligibility or deadlines.
6. A15 assembles artifacts using exact upstream result versions.
7. Missing required inputs result in a blocked or unresolved state, not fabricated values or defaults.
8. Independent branches may finish even if another branch fails.
9. Workflow execution preserves completed results and supports safe retries.
10. Add durable checkpointing/resumable execution when required by long-running work or review pauses; avoid complexity without a demonstrated need.

Proposed shared result states: `COMPLETED`, `BLOCKED`, `NEEDS_REVIEW`, `FAILED`, `STALE`. Final state names must be confirmed in the shared contract. A business-data problem is not the same as a technical execution failure.

## 6. Data, provenance and versioning

Downstream agents must identify exactly which upstream data they consumed. Where applicable, persisted results retain:
- Organization/tenant ID.
- Claim, dispute or document identity.
- Claim/document revision or version.
- Producing agent and run ID.
- Result ID and result version.
- Input references and source hashes.
- Rules, catalog, model or prompt version.
- Execution timestamp and evaluation time.
- Processing and review status.

Rules:
1. Preserve original claim, remittance and document sources.
2. Do not silently overwrite historical assessments.
3. Corrections create new versions or revisions.
4. Mark dependent results stale when underlying inputs change.
5. Keep financial and regulatory decisions traceable to source evidence.
6. Keep candidate data separate from verified or approved data.
7. Enforce organization/tenant scope for every read and write.
8. Consumers validate the referenced result, subject, version, status and freshness.

### Financial integrity
- Use Python `Decimal` for authoritative financial calculations.
- Never use binary floating-point for authoritative money calculations.
- Preserve currency, units, calculation basis and rounding rules.
- A02 owns claim financial calculations; A03 owns underpayment comparisons; A12 consolidates their results without silently recomputing them.

### Database safety
Before any database-changing operation:
1. Verify the active database configuration and target environment.
2. Confirm the migration baseline and expected changes.
3. Use an explicitly authorized disposable database for integration tests.
4. Never assume a previously used database is still the active target.
5. Never expose credentials when reporting the target database.

## 7. AI and LLM rules

Use deterministic code for claim validation and identity, adjudication and financial calculations, verified benchmark applicability, Federal IDR eligibility, deadlines, batching criteria, evidence checklist state, financial limits, package validation, authorization and tenant access.

LLMs/ML may assist with document extraction/classification, contract-term candidate identification, denial explanation drafts, evidence summaries, payer trend exploration, anomaly detection and draft negotiation explanations.

Safeguards:
1. LLM output is not automatically trusted.
2. Validate structured output against Pydantic schemas and business constraints.
3. Preserve source document, page/chunk and confidence information.
4. Record model/provider and prompt/configuration versions when relevant.
5. An LLM must not make final financial, eligibility or regulatory decisions.
6. Model failure must not create fabricated successful results.
7. AI-generated explanations preserve uncertainty and supporting evidence.
8. Model access respects organization and document authorization.

## 8. D1–D2 integration rules

| Handoff | Required validation |
|---|---|
| A01 → A08 | Claim identity, revision, organization and permitted association |
| A09 → A04 | Document version, extraction run, normalized CARC/RARC and source references |
| A11 → A03 | Verified benchmark, contract version, applicability, effective dates and approval |
| A05 + A06 → A07 | Exact eligibility and deadline result versions |
| A02 + A03 → A12 | Exact financial result versions, line identities and currency |
| A04 + A14 → A13 | Source-backed denial interpretation and payer intelligence |
| Upstream agents → A15 | Current, authorized, scope-matching and review-approved artifacts |

Use existing `schemas/agent_contracts.py` as the starting point for shared contracts. Review and extend it before introducing competing contract structures. Shared-contract changes require both developers to review producer/consumer compatibility.

## 9. Git and collaboration

1. `main` is the shared stable branch; no direct pushes to `main`.
2. Each developer works on feature branches; changes enter `main` through Pull Requests.
3. Shared files require coordination before editing.
4. Preserve existing uncommitted work.
5. Never reset, clean, overwrite or discard another developer's work without explicit agreement.
6. PRs describe changed agents, shared contracts, migrations, tests and known limitations.
7. Shared migrations require coordinated review.
8. Keep secrets and credentials out of Git.

Suggested branch names: `feature/d1-a06-deadline-intelligence`, `feature/d2-a09-document-intelligence`.

Suggested commit format: `type(scope): short description`, e.g. `fix(a08): repair document repository retrieval`.

## 10. Testing and Definition of Done

Minimum tests:
- Unit tests for business rules and edge cases.
- API tests for valid and invalid requests.
- Authorization and tenant-isolation tests.
- Persistence/repository tests where applicable.
- Integration tests for real agent handoffs.
- Workflow tests for branches, joins and failure handling.
- Financial precision and regulatory boundary tests where applicable.

Database integration tests use an explicitly authorized disposable database.

An agent is complete only when:
1. Its responsibility and boundaries are implemented.
2. Inputs and outputs are validated.
3. Missing and conflicting information is handled explicitly.
4. Business logic is correct and deterministic where required.
5. Required results are persisted and traceable.
6. Authorization and tenant scope are enforced.
7. Required tests pass.
8. Downstream consumers use outputs through documented contracts.
9. Failure and retry behavior is handled appropriately.
10. Documentation and configuration requirements are updated.

## 11. Coding-agent instructions

Before starting:
1. Read this root `PROJECT_RULES.md`.
2. Identify assigned developer and agent ownership.
3. Inspect implementation, Git branch and working-tree status.
4. Identify upstream dependencies, downstream consumers and shared files.
5. Verify the active database before database-changing work.

During implementation:
1. Stay within assigned scope unless a shared change is approved.
2. Reuse existing services and schemas.
3. Do not duplicate another agent's business logic.
4. Do not fabricate evidence, financial values, regulatory facts or successful processing results.
5. Do not weaken validation to make tests pass.
6. Do not silently change architecture, contracts or product boundaries.
7. Preserve unrelated worktree changes.
8. Do not modify the database or migrations without an authorized plan.

After implementation, report files changed, functionality, exact tests/results, database/migration impact, shared contracts affected, limitations and deviations from these rules.

Coding agents must not silently rewrite this document. A proposed change explains the existing rule, reason, affected components, compatibility impact and recommended replacement. Shared architecture and ownership changes require joint D1/D2 approval or explicit approval from the designated project owner.

## 12. Decision register

### Already agreed
- Provider Pre-IDR and Provider CRM have separate responsibilities.
- D1 owns A01–A07; D2 owns A08–A15.
- The project uses the existing Python/FastAPI/PostgreSQL/React/LangGraph/LangChain stack.
- Shared changes require coordination.
- `main` is the stable integration branch.
- Existing uncommitted work must be preserved.

### Proposed — record approval before implementation
- Modular monolith as the formal architecture.
- Standard versioned agent-result envelope.
- Dependency-driven parallel LangGraph workflow.
- Consistent execution and review states.
- Minimum testing and Definition of Done requirements.
- Shared migration ownership procedure.
- Selective stale-result invalidation and workflow resumption policy.

### Unresolved
- Canonical claim revision and dispute-line mapping.
- Authoritative document-table and migration ownership.
- Supported document formats and OCR requirements.
- Regulatory rule-source maintenance ownership.
- Exact evidence checklist requirements.
- A12–A15 detailed artifact contracts.
- Provider CRM handoff format and approval mechanism.
- Production document storage and deployment configuration.

Do not treat unresolved items or proposals as approved implementation requirements until the decision register is updated.
