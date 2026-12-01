"""Validate current typed upstream evidence, without fetching or authorizing it."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, AnyHttpUrl

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .integration_schemas import (PY07BatchContext, PY08BatchContext, TrustedBatchContext,
    UpstreamEvaluation, IntegrationFinding)
from .schemas import MAX_REQUEST_BYTES, MAX_REQUEST_NODES


def check_budget(value, *, allow_urls=False):
    pending, nodes, size = [value], 0, 0
    while pending:
        item = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES or size > MAX_REQUEST_BYTES:
            raise ValueError('upstream_payload_limit_exceeded')
        if isinstance(item, BaseModel):
            pending.append(dict(item))
        elif isinstance(item, dict):
            if len(item)*2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('upstream_payload_limit_exceeded')
            pending.extend(item.keys()); pending.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            if len(item) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('upstream_payload_limit_exceeded')
            pending.extend(item)
        elif isinstance(item, str):
            if len(item) > MAX_REQUEST_BYTES:
                raise ValueError('upstream_payload_limit_exceeded')
            size += len(item.encode('utf-8')) + 2
        elif allow_urls and isinstance(item, AnyHttpUrl):
            size += len(str(item).encode('utf-8')) + 2
        elif item is None or isinstance(item, (date, UUID, Decimal, int, float, bool)):
            size += len(str(item)) + 2
        else:
            raise ValueError('unsupported_upstream_type')
    if size > MAX_REQUEST_BYTES:
        raise ValueError('upstream_payload_limit_exceeded')


def clone(model, value, *, allow_urls=False):
    """Bound provider payloads before recursively serializing mutable models."""
    check_budget(value, allow_urls=allow_urls)
    return model.model_validate(value.model_dump(mode='python') if isinstance(value, model) else value)


def upstream_evidence(value):
    """Collect declared evidence identities, not inferred document identities."""
    raw = value.model_dump(mode='python') if isinstance(value, BaseModel) else value
    pending, refs = [raw], set()
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for key, val in item.items():
                if key == 'evidence_references':
                    refs.update(val)
                elif key == 'evidence_id':
                    refs.add(val)
                elif isinstance(val, (dict, list, tuple)):
                    pending.append(val)
        elif isinstance(item, (tuple, list)):
            pending.extend(item)
    if any(not isinstance(ref, str) or not ref.strip() for ref in refs):
        raise ValueError('invalid_evidence_identity')
    return frozenset(refs)


def evaluate_upstream(request, config, context, records, py07=(), py08=()):
    context = clone(TrustedBatchContext, context)
    findings, retained, observed = [], [], []
    selections = {line.line_id: line for line in context.scope.lines}
    claims = {row.dispute_claim_id: row for row in records.claims}
    def note(source, line, component, status, code, refs=()):
        findings.append(IntegrationFinding(source=source, line_id=line, component=component,
            status=status, code=code, references=tuple(sorted(set(refs)))))
    try:
        check_budget((py07, py08))
    except Exception:
        note('integration', None, 'integrity', 'UNKNOWN', 'upstream_collection_limit_exceeded')
        py07, py08 = (), ()
    if (UUID(request.dispute_id) != context.scope.dispute_id or request.assessment_timestamp != context.evaluation_at):
        note('integration', None, 'integrity', 'CONFLICT', 'trusted_evaluation_identity_mismatch')
    pins = defaultdict(list)
    assessment_owners = defaultdict(set)
    for pin in context.pins:
        pins[(pin.source, pin.line_id)].append(pin)
        assessment_owners[(pin.source, pin.assessment_id)].add(pin.line_id)
        if pin.line_id not in selections:
            note(pin.source, None, 'integrity', 'CONFLICT', 'pin_outside_batch_scope')
    for (source, _), owners in assessment_owners.items():
        if len(owners) > 1:
            note(source, None, 'integrity', 'CONFLICT', 'assessment_reused_across_lines')
    for source, supplied, model in (('PY-07', py07, PY07BatchContext), ('PY-08', py08, PY08BatchContext)):
        if not isinstance(supplied, (list, tuple)) or len(supplied) > len(selections)*2:
            note(source, None, 'integrity', 'UNKNOWN', 'upstream_collection_invalid')
            continue
        grouped = defaultdict(list)
        for raw in supplied:
            try:
                value = clone(model, raw)
                observed.append({'source': source, 'assessment_id': value.assessment.assessment_id,
                    'payload_digest': snapshot_digest(value), 'source_reference': value.source_reference})
                line_id = value.assessment.line_item_id if source == 'PY-07' else value.assessment.scope.line_id
                if line_id not in selections:
                    note(source, None, 'integrity', 'CONFLICT', 'upstream_outside_batch_scope')
                    continue
                grouped[line_id].append(value)
            except Exception:
                note(source, None, 'integrity', 'UNKNOWN', 'upstream_contract_invalid')
        for line_id, selection in selections.items():
            entries, expected = grouped[line_id], pins[(source, line_id)]
            if len(entries) != 1 or len(expected) != 1:
                note(source, line_id, 'integrity', 'CONFLICT' if len(entries)>1 or len(expected)>1 else 'UNKNOWN',
                    'duplicate_upstream_binding' if len(entries)>1 or len(expected)>1 else 'upstream_or_current_pin_missing')
                continue
            value, pin = entries[0], expected[0]
            payload = value.assessment
            now = context.evaluation_at
            try:
                refs = upstream_evidence(value)
            except Exception:
                note(source, line_id, 'integrity', 'UNKNOWN', 'upstream_evidence_invalid')
                continue
            timestamps = [payload.created_at, pin.valid_until]
            timestamps += ([payload.valid_until, payload.eligibility.assessment_timestamp] if source == 'PY-07' else
                [payload.assessment.assessment_timestamp, payload.lifecycle.assessment_timestamp])
            if any(t.tzinfo is None or t.utcoffset() is None for t in timestamps):
                note(source, line_id, 'integrity', 'UNKNOWN', 'upstream_time_unavailable', refs)
                continue
            expected_cycle = selection.negotiation_cycle_id if source == 'PY-08' else None
            expected_version = 'py07-assessment-v1' if source == 'PY-07' else 'py08-assessment-v1'
            if (payload.dispute_id != context.scope.dispute_id or pin.claim_id != selection.claim_id
                    or pin.negotiation_cycle_id != expected_cycle or pin.contract_version != expected_version
                    or pin.assessment_id != payload.assessment_id or pin.payload_digest != snapshot_digest(value)):
                note(source, line_id, 'integrity', 'CONFLICT', 'upstream_identity_or_digest_mismatch', refs)
                continue
            if (payload.created_at > now or pin.valid_until <= now):
                note(source, line_id, 'integrity', 'UNKNOWN', 'upstream_stale_or_future', refs)
                continue
            if not refs or not refs <= pin.verified_evidence_references:
                note(source, line_id, 'integrity', 'UNKNOWN', 'upstream_evidence_unverified', refs)
                continue
            if source == 'PY-07':
                eligibility, paths = payload.eligibility, payload.candidate_pathways
                scope = paths.scope
                number = claims[selection.claim_id].claim_number
                def matching(s, exact=False):
                    return (s.dispute_id == str(context.scope.dispute_id) and s.claim_number == number
                        and s.line_item_id in ((str(line_id),) if exact else (None, str(line_id))))
                scopes = [s.scope for s in payload.preparation.source_results]
                scopes += [obs.original.scope for fact in payload.preparation.facts for obs in fact.observations]
                if (payload.dispute_claim_id != selection.claim_id or payload.line_item_id != line_id
                        or eligibility.dispute_id != str(payload.dispute_id) or eligibility.assessment_id != payload.assessment_id
                        or not matching(scope, True) or any(not matching(s) for s in scopes)
                        or any(not matching(candidate.scope, True) for candidate in paths.candidates)
                        or payload.ruleset_version != eligibility.ruleset_version
                        or payload.created_at < eligibility.assessment_timestamp or payload.valid_until <= payload.created_at):
                    note(source, line_id, 'integrity', 'CONFLICT', 'py07_nested_scope_or_identity_mismatch', refs)
                    continue
                if payload.ruleset_version != pin.ruleset_version or paths.config_version != pin.pathway_version:
                    note(source, line_id, 'integrity', 'UNKNOWN', 'py07_version_not_current', refs)
                    continue
                if payload.valid_until <= now:
                    note(source, line_id, 'integrity', 'UNKNOWN', 'py07_expired', refs)
                    continue
                status = str(eligibility.assessment_status)
                expected_eligibility = True if status == 'PASS' else False if status == 'FAIL' else None
                if eligibility.potential_federal_idr_eligibility is not expected_eligibility:
                    note(source, line_id, 'integrity', 'CONFLICT', 'py07_eligibility_summary_conflict', refs)
                    continue
                if eligibility.conflicting_information or payload.preparation.completeness.status == 'conflict':
                    status = 'CONFLICT'
                elif (eligibility.validation_errors or eligibility.missing_information or not payload.preparation.ready_for_assessment
                        or payload.preparation.errors or payload.preparation.completeness.status != 'complete'
                        or any(s.status != 'available' or s.errors for s in payload.preparation.source_results)):
                    status = 'UNKNOWN'
                note(source, line_id, 'assessment', status if status in {'UNKNOWN', 'CONFLICT'} else 'READY', status, refs)
                pathway_status = 'CONFLICT' if any(row.status == 'CONFLICT' for row in paths.candidates) else paths.status
                note(source, line_id, 'pathway', pathway_status, 'py07_pathway_'+pathway_status.lower(), refs)
                for reason in [*eligibility.review_reason_codes, *paths.explanation_codes]:
                    note(source, line_id, 'provenance', 'REVIEW', reason, refs)
                if eligibility.human_review_required or paths.human_review_required or payload.preparation.human_review_required:
                    note(source, line_id, 'review', 'REVIEW', 'py07_human_review_required', refs)
            else:
                assessment, lifecycle = payload.assessment, payload.lifecycle
                if (payload.scope.claim_id != selection.claim_id or payload.scope.claim_number != claims[selection.claim_id].claim_number
                        or payload.scope.negotiation_cycle_id != selection.negotiation_cycle_id
                        or not selection.negotiation_cycle_id or payload.created_at != assessment.assessment_timestamp
                        or lifecycle.assessment_timestamp != assessment.assessment_timestamp):
                    note(source, line_id, 'integrity', 'CONFLICT', 'py08_nested_scope_or_time_mismatch', refs)
                    continue
                if assessment.ruleset_version != pin.ruleset_version:
                    note(source, line_id, 'integrity', 'UNKNOWN', 'py08_version_not_current', refs)
                    continue
                status = str(assessment.overall_assessment_status)
                if (assessment.conflicting_event_information or payload.preparation_status == 'CONFLICT'
                        or any(str(row.status) == 'CONFLICT' for row in assessment.deadline_results)):
                    status = 'CONFLICT'
                elif (assessment.validation_errors or payload.preparation_status != 'READY' or not assessment.deadline_results
                        or any(str(row.status) == 'UNKNOWN' for row in assessment.deadline_results)):
                    status = 'UNKNOWN'
                note(source, line_id, 'assessment', status if status in {'UNKNOWN', 'CONFLICT'} else 'READY', status, refs)
                state = str(lifecycle.overall_status)
                if not lifecycle.results:
                    state = 'UNKNOWN'
                if any(str(row.status) == 'CONFLICT' for row in lifecycle.results):
                    state = 'CONFLICT'
                elif any(str(row.status) == 'UNKNOWN' for row in lifecycle.results) and state != 'CONFLICT':
                    state = 'UNKNOWN'
                row_states = {str(row.status) for row in lifecycle.results}
                expected = next((s for s in ('CONFLICT','UNKNOWN','MISSED','PENDING','MET') if s in row_states), 'UNKNOWN')
                invalid_lineage = False
                for row in lifecycle.results:
                    matches = [r for r in assessment.deadline_results if r.rule_id == row.rule_id]
                    if (len(matches) != 1 or row.ruleset_version != assessment.ruleset_version
                            or row.rule_version != matches[0].rule_version or row.due_date != matches[0].calculated_due_date
                            or row.governing_timezone != payload.governing_timezone):
                        invalid_lineage = True
                if invalid_lineage or str(lifecycle.overall_status) not in {expected, 'CONFLICT'}:
                    note(source, line_id, 'integrity', 'CONFLICT', 'py08_lifecycle_lineage_conflict', refs)
                    continue
                note(source, line_id, 'lifecycle', state if state in {'UNKNOWN', 'CONFLICT'} else 'READY', state, refs)
                for reason in [*assessment.review_reason_codes, *[r for row in lifecycle.results for r in row.reason_codes]]:
                    note(source, line_id, 'provenance', 'REVIEW', reason, refs)
                if assessment.human_review_required or any(row.human_review_required for row in lifecycle.results):
                    note(source, line_id, 'review', 'REVIEW', 'py08_human_review_required', refs)
            retained.append(value)
            note(source, line_id, 'integrity', 'READY', 'current_scoped_upstream', refs)
    findings.sort(key=lambda f: (f.source, str(f.line_id), f.component, f.code, f.references))
    retained.sort(key=lambda r: (type(r).__name__, str(r.assessment.assessment_id)))
    observed.sort(key=lambda r: (r['source'], str(r['assessment_id']), r['payload_digest']))
    return UpstreamEvaluation(request_digest=snapshot_digest(request), config_digest=snapshot_digest(config),
        findings=tuple(findings), snapshot=snapshot_json({'context': context, 'results': retained, 'observed': observed}))


def apply_upstream_requirements(request, config, response, evaluation):
    """Only selected, executable rules introduce upstream grouping gates."""
    from .schemas import AssessmentStatus, UnassignedLineItem
    chosen = {(ref.rule_id, ref.rule_version) for ref in response.applied_rules}
    requirements = [requirement for rule in config.rules if (rule.rule_id, rule.rule_version) in chosen
        for requirement in rule.upstream_requirements]
    known_failure = False
    if evaluation is None:
        if not requirements:
            return response
        unresolved, reasons = True, ['verified_upstream_context_required']
        conflict = False
    else:
        if evaluation.request_digest != snapshot_digest(request) or evaluation.config_digest != snapshot_digest(config):
            raise ValueError('upstream_evaluation_binding_mismatch')
        reasons = [f'{finding.source}:{finding.code}' for finding in evaluation.findings if finding.status != 'READY']
        unresolved = False
        conflict = False
        for requirement in requirements:
            for line in request.line_items:
                findings = [finding for finding in evaluation.findings if finding.line_id in (None, UUID(line.line_item_id))
                    and finding.source in (requirement.source, 'integration')]
                integrity = [finding for finding in findings if finding.component in {'integrity', 'assessment'}]
                bad = [finding for finding in integrity if finding.status in {'UNKNOWN', 'CONFLICT'}]
                assessments = [finding for finding in findings if finding.component == 'assessment']
                if not assessments or any(finding.code not in requirement.allowed_statuses for finding in assessments):
                    if assessments and all(finding.status == 'READY' for finding in assessments):
                        known_failure = True
                        reasons.append(f'{requirement.source}:required_status_not_allowed')
                    else:
                        bad += assessments or [None]
                if requirement.require_pathway:
                    bad += [finding for finding in findings if finding.component == 'pathway' and finding.status != 'READY']
                if requirement.allowed_lifecycle_statuses:
                    life = [finding for finding in findings if finding.component == 'lifecycle']
                    if not life or any(finding.code not in requirement.allowed_lifecycle_statuses for finding in life):
                        if life and all(finding.status == 'READY' for finding in life):
                            known_failure = True
                            reasons.append(f'{requirement.source}:required_lifecycle_not_allowed')
                        else:
                            bad += life or [None]
                if requirement.require_no_human_review:
                    bad += [finding for finding in findings if finding.component == 'review']
                if bad:
                    unresolved = True
                    conflict |= any(finding is not None and finding.status == 'CONFLICT' for finding in bad)
                    reasons.append(f'{requirement.source}:required_upstream_unresolved')
    if unresolved or known_failure:
        response.proposed_groups = []
        conflict = conflict or response.overall_status == AssessmentStatus.CONFLICT
        unresolved = unresolved or response.overall_status == AssessmentStatus.UNKNOWN
        response.overall_status = AssessmentStatus.CONFLICT if conflict else AssessmentStatus.UNKNOWN if unresolved else AssessmentStatus.FAIL
        response.unassigned_line_items = [UnassignedLineItem(line_item_id=line.line_item_id,
            status='CONFLICT' if conflict else 'UNKNOWN' if unresolved else 'FAIL', reason_code='required_upstream_unresolved' if unresolved else 'required_upstream_not_satisfied',
            explanation='Explicit approved upstream requirements are not satisfied; grouping is blocked.') for line in request.line_items]
    if reasons:
        response.human_review_required = True
        response.human_review_reasons = list(dict.fromkeys([*response.human_review_reasons, *reasons]))
        if response.overall_status == 'PASS':
            response.overall_status = AssessmentStatus.NEEDS_REVIEW
        for group in response.proposed_groups:
            group.human_review_required = True
    return response
