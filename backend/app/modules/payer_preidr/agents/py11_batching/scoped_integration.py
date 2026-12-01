"""Opt-in canonical/upstream integration; no persistence, network or rule defaults."""
from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .canonical_adapter import prepare_canonical_batch, read_canonical_records
from .integration_schemas import ScopedBatchResult, TrustedBatchContext, IntegrationFinding
from .schemas import BatchAssessmentRequest, BatchingConfig, revalidate
from .service import _evaluate_batching
from .upstream_adapter import clone, evaluate_upstream


def run_scoped_py11(payload, *, context, records=None, session=None, py07=(), py08=(), config=None):
    """Use trusted snapshots OR a caller-authorized read-only canonical session.

    Pins and source envelopes are explicit server arguments, never extracted from
    legacy request metadata. Authentication/authorization of these providers and
    of the canonical read session remains the consuming application's duty.
    """
    findings, canonical, upstream = [], {}, {}
    prepared, settings = None, None
    try:
        request = revalidate(BatchAssessmentRequest, payload)
        settings = revalidate(BatchingConfig, config) if config is not None else BatchingConfig()
        context = clone(TrustedBatchContext, context)
        if context.evaluation_at != request.assessment_timestamp:
            raise ValueError('trusted_evaluation_clock_mismatch')
        if settings.governing_timezone is None and context.evaluation_at.date() != request.assessment_timestamp.date():
            raise ValueError('trusted_evaluation_day_mismatch')
        if (records is None) == (session is None):
            raise ValueError('one_canonical_source_required')
        if session is not None:
            records = read_canonical_records(session, context.scope)
        prepared, canonical_findings, canonical_records = prepare_canonical_batch(request, context.scope, records, settings)
        findings.extend(canonical_findings)
        canonical = {'scope': context.scope, 'input': request, 'prepared': prepared, 'config': settings,
            'records': canonical_records if prepared is not None else None,
            'records_digest': snapshot_digest(canonical_records)}
        if prepared is not None:
            evaluation = evaluate_upstream(prepared, settings, context, canonical_records, py07, py08)
            findings.extend(evaluation.findings)
            upstream = {'evaluation': evaluation}
            response = _evaluate_batching(prepared, settings, evaluation)
        else:
            response = _blocked(request, findings)
    except Exception as exc:
        # Never expose provider exceptions, database details, or raw payloads.
        code = str(exc) if type(exc) is ValueError and str(exc) in {
            'trusted_evaluation_clock_mismatch', 'trusted_evaluation_day_mismatch', 'one_canonical_source_required',
            'canonical_reader_has_pending_writes'} else 'scoped_integration_unavailable'
        finding = IntegrationFinding(source='integration', component='integrity', status='UNKNOWN', code=code)
        findings.append(finding)
        response = _blocked(payload, findings)
    statuses = {finding.status for finding in findings}
    status = 'CONFLICT' if 'CONFLICT' in statuses else 'UNKNOWN' if 'UNKNOWN' in statuses else 'READY'
    values = {'assessment': response, 'canonical': canonical, 'upstream': upstream}
    return ScopedBatchResult(status=status, findings=tuple(findings),
        **{name+'_snapshot': snapshot_json(value) for name, value in values.items()},
        **{name+'_digest': snapshot_digest(value) for name, value in values.items()})


def _blocked(payload, findings):
    from .graph import _fallback
    from .schemas import BatchAssessmentResponse, AssessmentStatus, FindingStatus
    codes = [finding.source+':'+finding.code for finding in findings]
    response = BatchAssessmentResponse.model_validate(_fallback({'payload': payload}, codes or ['canonical_scope_unknown']))
    if any(finding.status == 'CONFLICT' for finding in findings):
        response.overall_status = AssessmentStatus.CONFLICT
        for line in response.unassigned_line_items:
            line.status = FindingStatus.CONFLICT
    return response
