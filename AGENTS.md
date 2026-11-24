# Instructions for Coding Agents

Before performing any task in this repository, read the root `PROJECT_RULES.md` and follow it throughout the task.

## Before changes
1. Identify whether the task belongs to D1 (A01–A07), D2 (A08–A15), or requires shared approval.
2. Inspect the implementation, Git branch and working-tree status.
3. Preserve all existing uncommitted and unrelated changes.
4. Check upstream dependencies, downstream consumers and shared contracts.
5. Verify the active database and target environment before any database-changing operation.

## During changes
1. Stay within assigned ownership.
2. Reuse existing services, schemas and infrastructure.
3. Do not duplicate another agent's logic.
4. Do not fabricate evidence, financial values, regulatory facts or successful processing results.
5. Do not weaken validation just to make tests pass.
6. Do not silently change shared schemas, migrations, workflow behavior, architecture or product boundaries.
7. Coordinate shared-file changes with both developers.
8. Never reset, clean, overwrite or discard existing work without explicit authorization.

## After changes
Report:
- Files changed and functionality implemented.
- Tests run and exact results.
- Database/migration impact.
- Shared contracts or consumers affected.
- Known limitations and follow-up work.
- Deviations from `PROJECT_RULES.md`.

## Ownership
- D1 owns A01–A07.
- D2 owns A08–A15.
- Shared contracts, graph orchestration, application assembly, authentication, tenant scope and shared migrations require coordination.

## Product boundary
Provider Pre-IDR performs intelligence, analysis, recommendations and preparation. Provider CRM owns Open Negotiation Notices, external communication, negotiation execution and formal submission.

## Rule changes
Do not edit `PROJECT_RULES.md` as part of an ordinary implementation task. Propose rule changes with rationale, impact and compatibility notes. Shared architecture and ownership changes require joint D1/D2 approval or explicit approval from the designated project owner.
