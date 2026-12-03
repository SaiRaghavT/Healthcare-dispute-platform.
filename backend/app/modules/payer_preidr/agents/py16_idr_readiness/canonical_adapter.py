"""Read-only payer, provider, dispute, composite claim/line, and cycle ownership validation."""
from collections import defaultdict

from ..py13_dispute_triage.integration_schemas import IntegrationFinding
from ..py15_negotiation_strategy.canonical_adapter import read_canonical_records as _read_negotiation_records
from .integration_schemas import CanonicalReadinessRecords, CanonicalReadinessScope


def read_canonical_records(session, scope: CanonicalReadinessScope) -> CanonicalReadinessRecords:
    """Execute SELECT-only canonical reads across payer, provider, dispute, claims, lines, and documents."""
    return _read_negotiation_records(session, scope)


def validate_canonical(request, scope: CanonicalReadinessScope, records: CanonicalReadinessRecords):
    """Validate payer, distinct active provider, dispute, composite claim/line, and cycle ownership."""
    findings: list[IntegrationFinding] = []

    def note(code: str, status: str = "CONFLICT", refs: tuple[str, ...] = ()):
        findings.append(IntegrationFinding(source="canonical", status=status, code=code, references=refs))

    indexes = []
    for rows, field in (
        (records.disputes, "dispute_id"),
        (records.claims, "dispute_claim_id"),
        (records.lines, "line_item_id"),
        (records.documents, "document_id"),
    ):
        groups = defaultdict(list)
        for row in rows:
            groups[getattr(row, field)].append(row)
        if any(len(group) != 1 for group in groups.values()):
            note("duplicate_or_conflicting_canonical_record")
        indexes.append({key: values[0] for key, values in groups.items() if len(values) == 1})
    disputes, claims, lines, documents = indexes

    dispute = disputes.get(scope.dispute_id)
    if set(disputes) - {scope.dispute_id} or set(claims) - scope.claim_ids:
        note("unexpected_canonical_record")
    if dispute is None:
        note("canonical_dispute_unavailable", "UNKNOWN")
    elif (
        dispute.organization_id != scope.caller_organization_id
        or dispute.workflow_side != "PAYER"
        or dispute.organization_type != "PAYER"
        or dispute.owner_organization_type != "PAYER"
        or not dispute.owner_is_active
    ):
        note("canonical_payer_ownership_mismatch")

    provider = records.provider
    if (
        provider.provider_organization_id == scope.caller_organization_id
        or provider.dispute_id != scope.dispute_id
        or not provider.is_active
    ):
        note("provider_identity_mismatch")

    if request.dispute_id != str(scope.dispute_id):
        note("request_dispute_mismatch")

    metadata = request.case_metadata or {}
    if isinstance(metadata, dict):
        payer_ref = metadata.get("payer_entity_reference") or metadata.get("payer_organization_id")
        if payer_ref is not None and str(payer_ref) != str(scope.caller_organization_id):
            note("request_payer_mismatch")
        provider_ref = metadata.get("provider_id") or metadata.get("provider_organization_id")
        if provider_ref is not None and str(provider_ref) != str(provider.provider_organization_id):
            note("request_provider_mismatch")
        cycle_ref = metadata.get("negotiation_cycle_id")
        if cycle_ref is not None and str(cycle_ref) != scope.negotiation_cycle_id:
            note("request_cycle_mismatch")
        claim_ref = metadata.get("claim_id")
        if claim_ref is not None and str(claim_ref) not in {str(value) for value in scope.claim_ids}:
            note("request_claim_mismatch")
        claim_num = metadata.get("claim_number")
        if claim_num is not None and str(claim_num) not in {choice.claim_number for choice in scope.claims}:
            note("request_claim_number_mismatch")

    selected = set()
    for choice in scope.claims:
        claim = claims.get(choice.claim_id)
        if claim is None:
            note("canonical_claim_unavailable", "UNKNOWN")
            continue
        if claim.dispute_id != scope.dispute_id or claim.claim_number != choice.claim_number:
            note("canonical_claim_ownership_mismatch")
        ids = choice.line_ids or tuple(key for key, row in lines.items() if row.dispute_claim_id == choice.claim_id)
        for line_id in ids:
            line = lines.get(line_id)
            if line is None:
                note("canonical_line_unavailable", "UNKNOWN")
            elif line.dispute_id != scope.dispute_id or line.dispute_claim_id != choice.claim_id:
                note("canonical_composite_line_ownership_mismatch")
            selected.add(line_id)
    for line in lines.values():
        if line.dispute_claim_id not in scope.claim_ids or line.dispute_id != scope.dispute_id:
            note("unexpected_canonical_line")
    for document in documents.values():
        if document.dispute_id != scope.dispute_id:
            note("unexpected_canonical_document")

    refs = [f"public.dispute_case/{scope.dispute_id}", f"public.organization/{provider.provider_organization_id}"]
    refs += [f"public.dispute_claim/{claim_id}" for claim_id in sorted(scope.claim_ids, key=str)]
    refs += [f"public.dispute_line_item/{line_id}" for line_id in sorted(selected, key=str)]
    return tuple(findings), frozenset(selected), tuple(refs)
