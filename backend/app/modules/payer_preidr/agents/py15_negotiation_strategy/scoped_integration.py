"""Opt-in trusted negotiation execution; labels and caller digests grant no authority."""
from uuid import UUID

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest, snapshot_json
from ..py13_dispute_triage.integration_schemas import TrustedTriageContext
from ..py13_dispute_triage.upstream_adapter import clone, verify_upstream, evidence_references, FIELDS
from ...py13_security import scope_key
from .canonical_adapter import read_canonical_records, validate_canonical
from .integration_schemas import (
    CanonicalNegotiationRecords, TrustedNegotiationContext, PY13NegotiationContext,
    ScopedNegotiationResult, IntegrationFinding,
)
from .graph import _fallback
from .schemas import NegotiationAssessmentRequest, NegotiationAssessmentResponse, PY15Config, revalidate
from .service import assess_negotiation


def verify_py13(context, records, raw, provider_verifier, evidence_verifier, expected_assessments):
    if raw is None:
        raise ValueError('py13_assessment_missing')
    envelope = clone(PY13NegotiationContext, raw)
    view, audit = envelope.assessment, envelope.evaluation_snapshot
    pins = [p for p in context.pins if p.source == 'PY-13']
    if len(pins) != 1:
        raise ValueError('py13_unique_pin_required')
    pin = pins[0]
    versions = {'registry': audit.registry_digest, 'bundle': view.bundle_version or 'UNSELECTED',
                'governance': view.governance_digest, 'runtime': view.runtime_digest}
    if (pin.contract_version != envelope.contract_version or pin.assessment_id != str(view.assessment_id)
        or pin.scope_digest != snapshot_digest(context.scope) or pin.payload_digest != snapshot_digest(envelope)
        or pin.snapshot_digest != view.digest or pin.versions != versions):
        raise ValueError('py13_pin_mismatch')
    if (view.scope != context.scope or view.scope_key != scope_key(context.scope)
        or view.priority != view.assessment.priority or view.priority_status != view.assessment.priority_status
        or view.dispute_id != context.scope.dispute_id
        or view.payer_organization_id != context.scope.caller_organization_id
        or view.assessment.dispute_id != str(context.scope.dispute_id)
        or view.assessment.assessment_id != view.assessment_id
        or snapshot_digest(view.model_dump(mode='python', exclude={'digest'})) != view.digest
        or audit.result_digest != snapshot_digest(view.assessment) or audit.digest != view.governance_digest
        or audit.evaluation_at != view.assessment.assessment_timestamp
        or audit.selection_status != view.selection_status or audit.tier_status != view.tier_status
        or audit.selected_handling_tier != view.handling_tier
        or snapshot_digest(restore_snapshot(audit.explanation_snapshot)) != snapshot_digest(view.explanation)
        or audit.canonical_digest != view.canonical_digest or audit.upstream_digest != view.upstream_digest):
        raise ValueError('py13_snapshot_or_scope_mismatch')
    if (view.created_at > context.evaluation_at or audit.evaluation_at > context.evaluation_at
        or pin.valid_until <= context.evaluation_at):
        raise ValueError('py13_stale_or_future')
    if view.selection_status != 'SELECTED' or view.tier_status != 'ASSIGNED' or view.handling_tier is None:
        raise ValueError('py13_governed_tier_unavailable')
    scoped = restore_snapshot(audit.scoped_result_snapshot)
    dependencies = restore_snapshot(scoped['upstream_snapshot'])['assessments']
    if any(source not in dependencies or snapshot_digest(dependencies[source]) != snapshot_digest(value)
           for source, value in expected_assessments.items()):
        raise ValueError('py13_upstream_dependency_mismatch')
    bundle = restore_snapshot(audit.selected_bundle_snapshot)
    if (view.bundle_id != bundle['bundle_id'] or view.bundle_version != bundle['version']
        or view.bundle_digest != audit.selected_bundle_digest
        or view.release_digest != view.explanation.governance_lineage.release_digest):
        raise ValueError('py13_bundle_lineage_mismatch')
    refs = evidence_references(envelope)
    if not refs or not refs <= pin.verified_evidence_references:
        raise ValueError('py13_evidence_unverified')
    docs = {doc.document_id: doc for doc in records.documents}
    for ref in refs:
        try:
            identifier = UUID(ref)
        except ValueError:
            continue
        doc = docs.get(identifier)
        if doc is None or doc.dispute_id != context.scope.dispute_id or not (
            doc.visibility == 'SHARED' or doc.visibility == 'ORGANIZATION_PRIVATE'
            and doc.organization_id == context.scope.caller_organization_id
        ):
            raise ValueError('py13_document_access_denied')
    if evidence_verifier(context.subject_reference, context.scope, refs, context.evaluation_at) is not True:
        raise ValueError('py13_evidence_revoked')
    if provider_verifier(context.subject_reference, 'PY-13', pin.provider_reference, context.scope,
        str(view.assessment_id), pin.payload_digest, view.digest, context.evaluation_at) is not True:
        raise ValueError('py13_provider_not_authorized')
    return envelope


def run_scoped_py15(payload, *, context, records=None, session=None, py05=None, py07=None, py08=None,
                    py11=None, py12=None, py13=None, config=None, provider_verifier=None, evidence_verifier=None):
    findings, canonical, upstream = [], {}, {}
    request, tier, response = None, None, None
    try:
        request = revalidate(NegotiationAssessmentRequest, payload)
        trusted = clone(TrustedNegotiationContext, context)
        settings = PY15Config() if config is None else revalidate(PY15Config, config)
        if trusted.evaluation_at != request.assessment_timestamp:
            raise ValueError('trusted_evaluation_clock_mismatch')
        if (records is None) == (session is None):
            raise ValueError('one_canonical_source_required')
        if provider_verifier is None or evidence_verifier is None:
            raise ValueError('independent_verifiers_required')
        rows = read_canonical_records(session, trusted.scope) if session is not None else clone(CanonicalNegotiationRecords, records)
        problems, selected, _ = validate_canonical(request, trusted.scope, rows)
        findings.extend(problems)
        if problems:
            raise ValueError('canonical_ownership_unavailable')
        digest = snapshot_digest(rows)
        base_context = TrustedTriageContext.model_validate({
            **trusted.model_dump(exclude={'pins'}),
            'pins': [p.model_dump() for p in trusted.pins if p.source != 'PY-13'],
        })
        supplied = {'PY-05': py05, 'PY-07': py07, 'PY-08': py08, 'PY-11': py11, 'PY-12': py12}

        def verify():
            if provider_verifier(trusted.subject_reference, 'canonical', trusted.canonical_provider_reference,
                trusted.scope, str(trusted.scope.dispute_id), digest, digest, trusted.evaluation_at) is not True:
                raise ValueError('canonical_provider_not_authorized')
            accepted, retained, problems, _ = verify_upstream(base_context, rows, selected, supplied,
                                                            provider_verifier, evidence_verifier)
            findings.extend(f for f in problems if f not in findings)
            if len(accepted) != 5 or any(f.status in {'UNKNOWN', 'CONFLICT'} for f in problems):
                raise ValueError('trusted_upstream_unavailable')
            triage = verify_py13(trusted, rows, py13, provider_verifier, evidence_verifier, retained)
            accepted['PY-13'] = triage.assessment.assessment
            retained['PY-13'] = triage
            return accepted, retained, triage.assessment.handling_tier

        accepted, retained, tier = verify()
        fields = {**FIELDS, 'PY-13': 'py13_triage_context'}
        if len(trusted.scope.claims) != 1:
            raise ValueError('multi_claim_projection_requires_policy')
        for source, field in fields.items():
            legacy = getattr(request, field)
            if legacy is not None and snapshot_digest(legacy) != snapshot_digest(accepted[source]):
                raise ValueError('legacy_upstream_context_mismatch')
        prepared = revalidate(NegotiationAssessmentRequest, {
            **request.model_dump(mode='python'), **{field: accepted[source] for source, field in fields.items()},
        })
        response = assess_negotiation(prepared, settings)
        _, retained, tier = verify()  # current provider/evidence authorization at return boundary
        if session is not None and snapshot_digest(read_canonical_records(session, trusted.scope)) != digest:
            raise ValueError('canonical_context_changed')
        visible = tuple(d for d in rows.documents if d.visibility == 'SHARED' or (
            d.visibility == 'ORGANIZATION_PRIVATE' and d.organization_id == trusted.scope.caller_organization_id))
        canonical = {'scope': trusted.scope, 'records': rows.model_copy(update={'documents': visible}), 'records_digest': digest}
        upstream = {'context': trusted, 'assessments': retained}
    except Exception:
        findings.append(IntegrationFinding(source='integration', status='UNKNOWN', code='scoped_negotiation_unavailable'))
        response = NegotiationAssessmentResponse.model_validate(_fallback({'payload': request or payload},
            [f.source + ':' + f.code for f in findings]))
        tier = None
        canonical, upstream = {}, {}
    status = 'CONFLICT' if any(f.status == 'CONFLICT' for f in findings) else (
        'UNKNOWN' if any(f.status == 'UNKNOWN' for f in findings) else 'READY')
    values = {'assessment': response, 'canonical': canonical, 'upstream': upstream}
    return ScopedNegotiationResult(status=status, evaluation_at=response.assessment_timestamp,
        handling_tier=tier, findings=tuple(findings),
        **{n + '_snapshot': snapshot_json(v) for n, v in values.items()},
        **{n + '_digest': snapshot_digest(v) for n, v in values.items()})
