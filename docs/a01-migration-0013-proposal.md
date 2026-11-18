# Proposed A01 source-evidence hardening after 0012

This is a design proposal, not an executable Alembic revision. No migration is
created or applied by this remediation. Existing 0012 remains unapplied.

## Required protection

An eventual 0013 should add a PostgreSQL BEFORE UPDATE trigger on claim_intake.
When OLD.validation_result contains _a01_source, reject changes to that JSON
subtree, raw_source, source_system, source_claim_id and provider_organization_id
using IS DISTINCT FROM. Allow status and separate workflow/reviewer metadata to
change. Cover deletion/truncation of receipts with captured source evidence and
review FK/delete behavior before implementation. Never backfill or rewrite old
source hashes silently. Review database-role permissions as part of deployment.

The ORM now enforces source-update protection, but direct SQL/bulk updates can
bypass ORM events. PostgreSQL protection is therefore an outstanding release
dependency, not a claim satisfied by the application event.

Preserve transactional DDL. Test an injected failure partway through migration
and verify no partial schema/permission changes persist. Define an archival and
application rollback runbook: 0012 intentionally has no automatic downgrade.

## Index decisions

Do not add speculative GIN or business-identifier/resource-version indexes.
Current duplicate queries filter claim_intake by provider and compare JSON in
Python, so these indexes would not serve those comparisons. A provider/source/id
lookup is now used for identical replay; inspect existing index definitions and
EXPLAIN on representative data before adding any composite index.

For canonical listing, evaluate (provider_organization_id, registered_at DESC)
against the current provider-only index. It is an optimization candidate, not a
correctness requirement. The standalone canonical_claim_analysis claim-ID index
may be redundant with UNIQUE(canonical_claim_id, analysis_version); measure before
removal. No index migration is required for the release-blocker code fixes.

## Resource revision boundary

Review decisions can reject or return a duplicate/revision receipt. They cannot
overwrite an immutable registration. 0012's unique provider/source/resource-ID
constraint still permits only one registration for that identity. Accepting a
later resource revision as another canonical version requires a separate approved
versioned-registration design; do not weaken the unique constraint ad hoc.
