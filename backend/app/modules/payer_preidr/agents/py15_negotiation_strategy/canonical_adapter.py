"""Read-only payer, provider, dispute and composite member ownership."""
from sqlalchemy import select

from ...py07_canonical_models import CanonicalDispute, CanonicalOrganization
from ..py13_dispute_triage.canonical_adapter import read_canonical_records as read_triage_records
from ..py13_dispute_triage.canonical_adapter import validate_canonical as validate_triage_records
from ..py13_dispute_triage.upstream_adapter import clone
from .integration_schemas import CanonicalNegotiationRecords, CanonicalNegotiationScope, IntegrationFinding


def read_canonical_records(session, scope):
    scope = clone(CanonicalNegotiationScope, scope)
    rows = read_triage_records(session, scope)
    with session.no_autoflush:
        providers = session.execute(select(
            CanonicalDispute.dispute_id,
            CanonicalDispute.opposing_organization_id.label('provider_organization_id'),
            CanonicalDispute.opposing_organization_type,
            CanonicalOrganization.organization_type, CanonicalOrganization.is_active,
        ).join(CanonicalOrganization, CanonicalOrganization.organization_id == CanonicalDispute.opposing_organization_id)
          .where(CanonicalDispute.dispute_id == scope.dispute_id).limit(2)).mappings().all()
    if len(providers) != 1:
        raise ValueError('canonical_provider_unavailable')
    return CanonicalNegotiationRecords(**rows.model_dump(), provider=dict(providers[0]))


def validate_canonical(request, scope, records):
    findings, selected, refs = validate_triage_records(request, scope, records)
    findings = list(findings)
    provider = records.provider
    if provider.provider_organization_id == scope.caller_organization_id or provider.dispute_id != scope.dispute_id or (
        request.provider_id is not None and request.provider_id != str(provider.provider_organization_id)
    ):
        findings.append(IntegrationFinding(source='canonical', status='CONFLICT', code='provider_identity_mismatch'))
    return tuple(findings), selected, (*refs, f'public.organization/{provider.provider_organization_id}')
