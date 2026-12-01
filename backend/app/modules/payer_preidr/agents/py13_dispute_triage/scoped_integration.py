"""Explicit scoped execution. No automatic orchestrator adoption or database writes."""
from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .canonical_adapter import read_canonical_records, validate_canonical
from .graph import _fallback
from .integration_schemas import CanonicalTriageRecords, TrustedTriageContext, ScopedTriageResult, IntegrationFinding
from .schemas import TriageAssessmentRequest, TriageAssessmentResponse, PY13Config, revalidate
from .service import assess_triage
from .upstream_adapter import clone, verify_upstream, FIELDS


def run_scoped_py13(payload, *, context, records=None, session=None, py05=None, py07=None, py08=None,
                    py11=None, py12=None, config=None, provider_verifier=None, evidence_verifier=None):
    """Server-only opt-in path. Verifiers must independently resolve current authority.

    The application authenticates the subject and supplies an authorized read session
    or attested canonical snapshot. Both verifier callbacks are mandatory. They are
    deliberately not obtained from request/configuration metadata or provider labels.
    One protected assessment per source is projected, never an invented aggregation.
    """
    findings, canonical, upstream = [], {}, {}
    request = None
    accepted = {}
    supplied = {'PY-05': py05, 'PY-07': py07, 'PY-08': py08, 'PY-11': py11, 'PY-12': py12}
    try:
        request = revalidate(TriageAssessmentRequest, payload)
        settings = revalidate(PY13Config, config) if config is not None else PY13Config()
        trusted = clone(TrustedTriageContext, context)
        if request.assessment_timestamp != trusted.evaluation_at:
            raise ValueError('trusted_evaluation_clock_mismatch')
        if (records is None) == (session is None):
            raise ValueError('one_canonical_source_required')
        rows = read_canonical_records(session, trusted.scope) if session is not None else clone(CanonicalTriageRecords, records)
        problems, selected, refs = validate_canonical(request, trusted.scope, rows)
        findings.extend(problems)
        digest = snapshot_digest(rows)
        canonical = {'scope': trusted.scope, 'records_digest': digest}
        if provider_verifier is None or provider_verifier(trusted.subject_reference, 'canonical',
                trusted.canonical_provider_reference, trusted.scope, str(trusted.scope.dispute_id), digest,
                digest, trusted.evaluation_at) is not True:
            findings.append(IntegrationFinding(source='canonical', status='UNKNOWN', code='canonical_provider_not_authorized'))
        if not any(f.status in {'UNKNOWN', 'CONFLICT'} for f in findings):
            visible = tuple(doc for doc in rows.documents if doc.visibility == 'SHARED' or (
                doc.visibility == 'ORGANIZATION_PRIVATE' and doc.organization_id == trusted.scope.caller_organization_id))
            canonical['records'] = rows.model_copy(update={'documents': visible})
            accepted, retained, problems, checked = verify_upstream(trusted, rows, selected, supplied,
                provider_verifier, evidence_verifier)
            findings.extend(problems)
            upstream = {'context': trusted, 'assessments': retained}
            # Legacy slots are never allowed to supply unchecked replacements.
            for source, field in FIELDS.items():
                legacy = getattr(request, field)
                if legacy is not None and (source not in accepted or snapshot_digest(legacy) != snapshot_digest(accepted[source])):
                    findings.append(IntegrationFinding(source=source, status='CONFLICT', code='legacy_upstream_context_mismatch'))
            # A singular legacy QPA/eligibility/deadline result must cover the complete scope.
            for source in ('PY-05', 'PY-07', 'PY-08'):
                if source in accepted and len(trusted.scope.claims) != 1:
                    findings.append(IntegrationFinding(source=source, status='UNKNOWN', code='multi_claim_projection_requires_policy'))
            if not any(f.status in {'UNKNOWN', 'CONFLICT'} for f in findings):
                fields = {field: accepted[source] for source, field in FIELDS.items()}
                prepared = request.model_copy(update={**fields, 'source_references': list(dict.fromkeys(
                    [*request.source_references, *refs, *(ref for f in findings for ref in f.references)]))})
                response = assess_triage(prepared, settings)
                # Recheck providers/evidence after evaluation, before returning a trusted result.
                accepted, retained, final_findings, _ = verify_upstream(trusted, rows, selected, supplied, provider_verifier, evidence_verifier)
                upstream = {'context': trusted, 'assessments': retained}
                findings.extend(f for f in final_findings if f not in findings)
                if session is not None:
                    current = read_canonical_records(session, trusted.scope)
                    if snapshot_digest(current) != digest:
                        findings.append(IntegrationFinding(source='canonical', status='UNKNOWN', code='canonical_context_changed'))
                        accepted = {}
                        canonical.pop('records', None)
                        upstream = {}
                if provider_verifier(trusted.subject_reference, 'canonical', trusted.canonical_provider_reference,
                        trusted.scope, str(trusted.scope.dispute_id), digest, digest, trusted.evaluation_at) is not True:
                    findings.append(IntegrationFinding(source='canonical', status='UNKNOWN', code='canonical_provider_revoked'))
                    accepted = {}
                    canonical.pop('records', None)
                    upstream = {}
            else:
                response = None
        else:
            response = None
    except Exception:
        findings.append(IntegrationFinding(source='integration', status='UNKNOWN', code='scoped_integration_unavailable'))
        response = None
        accepted = {}
        canonical.pop('records', None)
        upstream = {}
    blocking = any(f.status in {'UNKNOWN', 'CONFLICT'} for f in findings)
    if response is None or blocking:
        response = TriageAssessmentResponse.model_validate(_fallback({'payload': request or payload},
            [f.source + ':' + f.code for f in findings]))
        if request is not None and accepted:
            # Preserve independently verified urgency/negative findings without a policy score.
            partial = request.model_copy(update={field: accepted.get(source) for source, field in FIELDS.items()})
            conservative = assess_triage(partial, PY13Config())
            response.dimensions = conservative.dimensions
            response.escalation_required = conservative.escalation_required
            response.escalation_reasons = conservative.escalation_reasons
            response.recommended_actions = conservative.recommended_actions
            response.missing_information = list(dict.fromkeys([*response.missing_information, *conservative.missing_information]))
        response.priority_status = 'CONFLICT' if any(f.status == 'CONFLICT' for f in findings) else 'UNKNOWN'
        response.human_review_reasons = list(dict.fromkeys([*response.human_review_reasons,
            *(f.source + ':' + f.code for f in findings)]))
        response.source_references = sorted({ref for f in findings for ref in f.references})
    else:
        response.human_review_required = True
        response.human_review_reasons = list(dict.fromkeys([*response.human_review_reasons,
            *(f.source + ':' + f.code for f in findings if f.status in {'REVIEW', 'FAIL'})]))
    status = 'CONFLICT' if response.priority_status == 'CONFLICT' or any(f.status == 'CONFLICT' for f in findings) else 'UNKNOWN' if blocking else 'READY'
    values = {'assessment': response, 'canonical': canonical, 'upstream': upstream}
    return ScopedTriageResult(status=status, findings=tuple(findings),
        **{name + '_snapshot': snapshot_json(value) for name, value in values.items()},
        **{name + '_digest': snapshot_digest(value) for name, value in values.items()})
