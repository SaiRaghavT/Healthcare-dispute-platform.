"""Column-only canonical ownership reads, with no transaction or DDL ownership."""
from collections import defaultdict

from sqlalchemy import or_, select

from ...py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine, CanonicalDocument, CanonicalOrganization
from .integration_schemas import CanonicalTriageRecords, CanonicalTriageScope, IntegrationFinding
from .upstream_adapter import clone


def read_canonical_records(session, scope):
    scope = clone(CanonicalTriageScope, scope)
    if session.new or session.dirty or session.deleted:
        raise ValueError('canonical_reader_has_pending_writes')
    claim_ids = scope.claim_ids
    with session.no_autoflush:
        disputes = session.execute(select(CanonicalDispute.dispute_id, CanonicalDispute.organization_id,
            CanonicalDispute.organization_type, CanonicalDispute.workflow_side, CanonicalDispute.source_system,
            CanonicalOrganization.organization_type.label('owner_organization_type'),
            CanonicalOrganization.is_active.label('owner_is_active')).outerjoin(CanonicalOrganization,
                CanonicalOrganization.organization_id == CanonicalDispute.organization_id).where(
                    CanonicalDispute.dispute_id == scope.dispute_id).limit(1001)).mappings().all()
        claims = session.execute(select(CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id,
            CanonicalClaim.claim_number, CanonicalClaim.source_system).where(
                CanonicalClaim.dispute_claim_id.in_(claim_ids)).limit(1001)).mappings().all()
        lines = session.execute(select(CanonicalLine.line_item_id, CanonicalLine.dispute_claim_id,
            CanonicalLine.dispute_id, CanonicalLine.service_date, CanonicalLine.service_code,
            CanonicalLine.service_code_system, CanonicalLine.source_system).where(or_(
                CanonicalLine.dispute_claim_id.in_(claim_ids), CanonicalLine.line_item_id.in_(scope.line_ids))).limit(1001)).mappings().all()
        documents = session.execute(select(CanonicalDocument.document_id, CanonicalDocument.dispute_id,
            CanonicalDocument.organization_id, CanonicalDocument.visibility).where(
                CanonicalDocument.dispute_id == scope.dispute_id).limit(1001)).mappings().all()
    if any(len(rows) > 1000 for rows in (disputes, claims, lines, documents)):
        raise ValueError('canonical_record_limit_exceeded')
    return CanonicalTriageRecords(**{name: tuple(dict(row) for row in rows) for name, rows in
        (('disputes', disputes), ('claims', claims), ('lines', lines), ('documents', documents))})


def validate_canonical(request, scope, records):
    """Every selected identity is verified against authoritative composite owners."""
    findings = []

    def note(code, status='CONFLICT', refs=()):
        findings.append(IntegrationFinding(source='canonical', status=status, code=code, references=tuple(refs)))

    indexes = []
    for rows, field in ((records.disputes, 'dispute_id'), (records.claims, 'dispute_claim_id'),
                        (records.lines, 'line_item_id'), (records.documents, 'document_id')):
        groups = defaultdict(list)
        for row in rows:
            groups[getattr(row, field)].append(row)
        if any(len(group) != 1 for group in groups.values()):
            note('duplicate_or_conflicting_canonical_record')
        indexes.append({key: values[0] for key, values in groups.items() if len(values) == 1})
    disputes, claims, lines, documents = indexes
    dispute = disputes.get(scope.dispute_id)
    if set(disputes) - {scope.dispute_id} or set(claims) - scope.claim_ids:
        note('unexpected_canonical_record')
    if dispute is None:
        note('canonical_dispute_unavailable', 'UNKNOWN')
    elif (dispute.organization_id != scope.caller_organization_id or dispute.workflow_side != 'PAYER'
          or dispute.organization_type != 'PAYER' or dispute.owner_organization_type != 'PAYER' or not dispute.owner_is_active):
        note('canonical_payer_ownership_mismatch')
    if request.dispute_id != str(scope.dispute_id):
        note('request_dispute_mismatch')
    if request.payer_entity_reference is not None and request.payer_entity_reference != str(scope.caller_organization_id):
        note('request_payer_mismatch')
    if request.claim_id is not None and request.claim_id not in {str(value) for value in scope.claim_ids}:
        note('request_claim_mismatch')
    if request.claim_number is not None and request.claim_number not in {claim.claim_number for claim in scope.claims}:
        note('request_claim_number_mismatch')
    selected = set()
    for choice in scope.claims:
        claim = claims.get(choice.claim_id)
        if claim is None:
            note('canonical_claim_unavailable', 'UNKNOWN')
            continue
        if claim.dispute_id != scope.dispute_id or claim.claim_number != choice.claim_number:
            note('canonical_claim_ownership_mismatch')
        ids = choice.line_ids or tuple(key for key, row in lines.items() if row.dispute_claim_id == choice.claim_id)
        for line_id in ids:
            line = lines.get(line_id)
            if line is None:
                note('canonical_line_unavailable', 'UNKNOWN')
            elif line.dispute_id != scope.dispute_id or line.dispute_claim_id != choice.claim_id:
                note('canonical_composite_line_ownership_mismatch')
            selected.add(line_id)
    for line in lines.values():
        if line.dispute_claim_id not in scope.claim_ids or line.dispute_id != scope.dispute_id:
            note('unexpected_canonical_line')
    for document in documents.values():
        if document.dispute_id != scope.dispute_id:
            note('unexpected_canonical_document')
    refs = [f'public.dispute_case/{scope.dispute_id}']
    refs += [f'public.dispute_claim/{claim_id}' for claim_id in sorted(scope.claim_ids, key=str)]
    refs += [f'public.dispute_line_item/{line_id}' for line_id in sorted(selected, key=str)]
    return tuple(findings), frozenset(selected), tuple(refs)
