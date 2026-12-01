"""Read-only canonical snapshots; no ownership is inferred from caller labels."""
from collections import defaultdict
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ...py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine
from ..py07_eligibility_pathway.governance_schemas import snapshot_json
from .integration_schemas import CanonicalBatchRecords, CanonicalBatchScope, IntegrationFinding
from .schemas import BatchAssessmentRequest, BatchingConfig, FactValue, revalidate


def read_canonical_records(session, scope):
    """Use an already authorized session; never flush/commit/rollback/close it.

    Explicit column reads avoid stale ORM identity-map values and return all
    matching IDs so an unexpected composite owner cannot masquerade as missing.
    """
    scope = revalidate(CanonicalBatchScope, scope)
    if session.new or session.dirty or session.deleted:
        raise ValueError('canonical_reader_has_pending_writes')
    claims = {line.claim_id for line in scope.lines}
    lines = {line.line_id for line in scope.lines}
    with session.no_autoflush:
        disputes = session.execute(select(CanonicalDispute.dispute_id, CanonicalDispute.workflow_side,
            CanonicalDispute.organization_type, CanonicalDispute.source_system).where(
                CanonicalDispute.dispute_id == scope.dispute_id)).mappings().all()
        claim_rows = session.execute(select(CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id,
            CanonicalClaim.claim_number, CanonicalClaim.source_system).where(
                CanonicalClaim.dispute_claim_id.in_(claims))).mappings().all()
        line_rows = session.execute(select(CanonicalLine.line_item_id, CanonicalLine.dispute_claim_id,
            CanonicalLine.dispute_id, CanonicalLine.service_date, CanonicalLine.service_code,
            CanonicalLine.service_code_system, CanonicalLine.source_system).where(
                CanonicalLine.line_item_id.in_(lines))).mappings().all()
    return CanonicalBatchRecords(disputes=tuple(dict(row) for row in disputes),
        claims=tuple(dict(row) for row in claim_rows), lines=tuple(dict(row) for row in line_rows))


def prepare_canonical_batch(payload, scope, records, config=None):
    request = revalidate(BatchAssessmentRequest, payload)
    scope = revalidate(CanonicalBatchScope, scope)
    records = revalidate(CanonicalBatchRecords, records)
    config = revalidate(BatchingConfig, config) if config is not None else BatchingConfig()
    findings = []
    def note(code, status='CONFLICT', line_id=None, refs=()):
        findings.append(IntegrationFinding(source='canonical', component='ownership', status=status,
            code=code, line_id=line_id, references=tuple(refs)))
    if UUID(request.dispute_id) != scope.dispute_id:
        note('canonical_dispute_mismatch')
    ids = [UUID(line.line_item_id) for line in request.line_items]
    if len(ids) != len(set(ids)):
        note('duplicate_requested_line')
    if set(ids) != {line.line_id for line in scope.lines}:
        note('requested_line_scope_mismatch')
    indexes = []
    for values, field, expected in (
        (records.disputes, 'dispute_id', {scope.dispute_id}),
        (records.claims, 'dispute_claim_id', {line.claim_id for line in scope.lines}),
        (records.lines, 'line_item_id', set(ids)),
    ):
        grouped = defaultdict(list)
        for record in values:
            grouped[getattr(record, field)].append(record)
        for identifier, rows in grouped.items():
            if identifier not in expected:
                note('unexpected_canonical_record')
            if len(rows) > 1:
                note('duplicate_canonical_record' if len({snapshot_json(row) for row in rows}) == 1 else 'conflicting_canonical_record')
        indexes.append({key: rows[0] for key, rows in grouped.items() if len(rows) == 1})
    disputes, claims, lines = indexes
    dispute = disputes.get(scope.dispute_id)
    if dispute is None:
        note('canonical_dispute_unavailable', 'UNKNOWN')
    elif dispute.workflow_side != 'PAYER' or dispute.organization_type != 'PAYER':
        note('canonical_not_payer_scope')
    selected = {line.line_id: line for line in scope.lines}
    for line in request.line_items:
        identifier = UUID(line.line_item_id)
        selection = selected.get(identifier)
        if selection is None:
            continue
        claim, canonical = claims.get(selection.claim_id), lines.get(identifier)
        if claim is None or canonical is None:
            note('canonical_claim_or_line_unavailable', 'UNKNOWN', identifier)
            continue
        if (claim.dispute_id != scope.dispute_id or canonical.dispute_id != scope.dispute_id
                or canonical.dispute_claim_id != selection.claim_id):
            note('canonical_composite_ownership_mismatch', line_id=identifier)
            continue
        if not claim.claim_number.strip():
            note('canonical_claim_number_unavailable', 'UNKNOWN', identifier)
            continue
        line.line_item_id = str(identifier)
        for field, value, table, key in (
            ('claim_reference', claim.claim_number, 'dispute_claim', selection.claim_id),
            ('service_date', canonical.service_date, 'dispute_line_item', identifier),
            ('service_code', canonical.service_code, 'dispute_line_item', identifier),
        ):
            reference = f'public.{table}/{key}/{field}'
            supplied = getattr(line, field)
            if supplied.availability == 'conflict':
                note('caller_canonical_fact_conflict', line_id=identifier, refs=supplied.evidence_references)
                continue
            observed = supplied.value
            if isinstance(observed, datetime):
                if config.governing_timezone is None:
                    note('canonical_comparison_timezone_required', 'UNKNOWN', identifier)
                    continue
                observed = observed.astimezone(ZoneInfo(config.governing_timezone)).date()
            if value is None or isinstance(value, str) and not value.strip():
                if supplied.availability == 'available':
                    note('canonical_fact_unavailable', 'UNKNOWN', identifier, (reference,))
                continue
            if supplied.availability == 'available' and observed != value:
                note('caller_canonical_fact_mismatch', line_id=identifier, refs=(reference,))
                continue
            setattr(line, field, FactValue(value=value, availability='available', source_reference=reference,
                observed_at=request.assessment_timestamp, evidence_references=supplied.evidence_references))
            line.source_references = list(dict.fromkeys([*line.source_references, reference]))
        line.provenance = {**line.provenance, 'py11_canonical': canonical.model_dump(mode='json'),
            'canonical_claim_id': str(selection.claim_id)}
    return (None if findings else request), tuple(findings), records
