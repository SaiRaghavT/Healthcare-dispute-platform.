"""Verify real protected envelopes before projecting their existing calculation outputs."""
from uuid import UUID

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest, snapshot_json
from ..py12_financial_exposure.upstream_adapter import _check_budget, upstream_evidence
from ...py12_persistence_service import references as financial_references
from ...py11_security import scope_key as batch_scope_key
from ...py12_security import scope_key as financial_scope_key
from .integration_schemas import (
    PY05TriageContext, PY07TriageContext, PY08TriageContext, PY11TriageContext, PY12TriageContext,
    IntegrationFinding,
)

MODELS = {'PY-05': PY05TriageContext, 'PY-07': PY07TriageContext, 'PY-08': PY08TriageContext,
          'PY-11': PY11TriageContext, 'PY-12': PY12TriageContext}
FIELDS = {'PY-05': 'py05_qpa_context', 'PY-07': 'py07_eligibility_context', 'PY-08': 'py08_deadline_context',
          'PY-11': 'py11_batching_context', 'PY-12': 'py12_financial_context'}


def clone(model, value):
    _check_budget(value, allow_urls=True)
    # The tagged codec preserves money/date types and reconstructs *all* nested models.
    return model.model_validate(restore_snapshot(snapshot_json(value)))


def evidence_references(value):
    # The envelope's location is provenance, not evidence of its asserted facts.
    raw = value.model_dump(mode='python', warnings=False)
    raw.pop('source_reference', None)
    return financial_references(raw) | upstream_evidence(raw)


def describe(source, envelope):
    """Metadata only; this function does not attest authority or generate trust pins."""
    if source == 'PY-05':
        return dict(assessment_id=envelope.assessment_id, created_at=envelope.observed_at,
            valid_until=envelope.valid_until, retained_digest=snapshot_digest(envelope.output),
            versions={'ruleset': envelope.output.rule_version}, output=envelope.output)
    view = envelope.assessment
    output = view.eligibility if source == 'PY-07' else view.assessment
    versions = ({'registry': envelope.evaluation_snapshot.registry_digest,
                 'bundle_id': view.bundle_id or 'UNSELECTED', 'bundle_version': view.bundle_version or 'UNSELECTED'}
                if source == 'PY-12' else {'ruleset': view.ruleset_version if source == 'PY-07' else output.ruleset_version})
    if source == 'PY-07':
        versions['pathway'] = view.candidate_pathways.config_version
    elif source == 'PY-08':
        versions.update(governance=view.governance_digest, preparation=view.preparation_digest)
        for result in view.lifecycle.results:
            for cal in result.calendar_versions:
                # Keep every source-approved version; coverage/applicability belongs to PY-08.
                versions['calendar:' + cal.calendar_id + '@' + cal.version] = cal.version
    elif source == 'PY-11':
        versions.update(governance=view.governance_digest, runtime=view.runtime_digest)
    elif source == 'PY-12':
        versions.update(governance=view.governance_digest, runtime=view.runtime_digest,
            upstream=view.upstream_digest, bundle=view.bundle_version or 'UNSELECTED')
    return dict(assessment_id=str(view.assessment_id), created_at=view.created_at,
        valid_until=view.valid_until if source == 'PY-07' else None,
        retained_digest=view.assessment_digest if source == 'PY-07' else view.digest,
        versions=versions, output=output)


def verify_upstream(context, records, selected_lines, supplied, provider_verifier, evidence_verifier):
    findings, accepted, retained, checked = [], {}, {}, []
    scope, now = context.scope, context.evaluation_at
    claims = {row.dispute_claim_id: row for row in records.claims}
    lines = {row.line_item_id: row for row in records.lines}
    docs = {row.document_id: row for row in records.documents}

    def note(source, code, status='UNKNOWN', refs=()):
        findings.append(IntegrationFinding(source=source, status=status, code=code, references=tuple(sorted(refs))))

    def verified(callback, *args):
        try:
            return callback is not None and callback(*args) is True
        except Exception:
            return False

    def check_member(claim_id, line_id):
        if claim_id not in scope.claim_ids:
            raise ValueError('upstream_claim_scope_mismatch')
        if line_id is not None and (line_id not in selected_lines or lines[line_id].dispute_claim_id != claim_id):
            raise ValueError('upstream_line_scope_mismatch')
        if line_id is None and any(choice.claim_id == claim_id and choice.line_ids
                and set(choice.line_ids) != {key for key, row in lines.items() if row.dispute_claim_id == claim_id}
                for choice in scope.claims):
            raise ValueError('broader_claim_assessment_not_line_scoped')

    def scope_bindings(fin_scope):
        return {(choice.claim_id, line_id) for choice in fin_scope.claims for line_id in
                (choice.line_ids or tuple(key for key in selected_lines if lines[key].dispute_claim_id == choice.claim_id) or (None,))}

    expected_bindings = scope_bindings(scope)
    for source, model in MODELS.items():
        raw = supplied.get(source)
        if raw is None:
            note(source, 'upstream_assessment_missing')
            continue
        try:
            value = clone(model, raw)
        except Exception:
            note(source, 'upstream_contract_or_snapshot_invalid', 'CONFLICT')
            continue
        try:
            info = describe(source, value)
        except Exception:
            note(source, 'upstream_metadata_conflict', 'CONFLICT')
            continue
        pins = [pin for pin in context.pins if pin.source == source]
        if len(pins) != 1:
            note(source, 'upstream_pin_missing' if not pins else 'duplicate_upstream_pin', 'UNKNOWN' if not pins else 'CONFLICT')
            continue
        pin = pins[0]
        refs = evidence_references(value)
        try:
            if (pin.contract_version != value.contract_version or pin.assessment_id != info['assessment_id']
                    or pin.scope_digest != snapshot_digest(scope) or pin.payload_digest != snapshot_digest(value)
                    or pin.snapshot_digest != info['retained_digest']):
                raise ValueError('upstream_pin_identity_or_digest_mismatch')
            if pin.versions != info['versions']:
                note(source, 'upstream_version_not_current', refs=refs)
                continue
            times = [info['created_at'], pin.valid_until] + ([info['valid_until']] if info['valid_until'] else [])
            if any(t.tzinfo is None or t.utcoffset() is None for t in times):
                note(source, 'upstream_time_unavailable', refs=refs)
                continue
            if info['created_at'] > now or pin.valid_until <= now or (info['valid_until'] and info['valid_until'] <= now):
                note(source, 'upstream_stale_or_future', refs=refs)
                continue
            output = info['output']
            output_time = getattr(output, 'assessment_timestamp', None)
            if output_time is not None and output_time > now:
                note(source, 'upstream_stale_or_future', refs=refs)
                continue
            if source == 'PY-05':
                if value.dispute_id != scope.dispute_id:
                    raise ValueError('upstream_dispute_mismatch')
                check_member(value.claim_id, value.line_id)
                if output.claim_number != claims[value.claim_id].claim_number:
                    raise ValueError('qpa_claim_number_mismatch')
            else:
                view = value.assessment
                if (view.dispute_id != scope.dispute_id or output.dispute_id != str(scope.dispute_id)
                        or output.assessment_id != view.assessment_id):
                    raise ValueError('upstream_dispute_or_assessment_mismatch')
                if source == 'PY-07':
                    check_member(view.dispute_claim_id, view.line_item_id)
                    if view.line_item_id is not None and len(expected_bindings) != 1:
                        note(source, 'single_line_context_not_full_scope', refs=refs)
                        continue
                    if output.ruleset_version != view.ruleset_version:
                        raise ValueError('eligibility_version_mismatch')
                    expected = True if output.assessment_status == 'PASS' else False if output.assessment_status == 'FAIL' else None
                    if output.potential_federal_idr_eligibility is not expected:
                        raise ValueError('eligibility_summary_conflict')
                    for member in [view.candidate_pathways.scope, *(item.scope for item in view.candidate_pathways.candidates)]:
                        if (member.dispute_id != str(scope.dispute_id) or member.claim_number != claims[view.dispute_claim_id].claim_number
                                or member.line_item_id != (str(view.line_item_id) if view.line_item_id else None)):
                            raise ValueError('pathway_scope_mismatch')
                elif source == 'PY-08':
                    check_member(view.scope.claim_id, view.scope.line_id)
                    if view.scope.line_id is not None and len(expected_bindings) != 1:
                        note(source, 'single_line_context_not_full_scope', refs=refs)
                        continue
                    if (view.scope.claim_number != claims[view.scope.claim_id].claim_number
                            or view.scope.negotiation_cycle_id != scope.negotiation_cycle_id):
                        raise ValueError('deadline_scope_or_cycle_mismatch')
                elif source == 'PY-11':
                    if (view.scope.dispute_id != scope.dispute_id or view.scope_key != batch_scope_key(view.scope)
                            or snapshot_digest(view.model_dump(mode='python', exclude={'digest'})) != view.digest):
                        raise ValueError('batch_snapshot_mismatch')
                    members = {(member.claim_id, member.line_id) for member in view.scope.lines}
                    if members != expected_bindings or any(m.negotiation_cycle_id != scope.negotiation_cycle_id for m in view.scope.lines):
                        raise ValueError('batch_scope_mismatch')
                    result_ids = [identifier for group in output.proposed_groups for identifier in group.included_line_item_ids]
                    result_ids += [item.line_item_id for item in output.unassigned_line_items]
                    for item in (*output.duplicate_findings, *output.conflict_findings, *output.incompatibility_findings):
                        result_ids.extend(item.line_item_ids)
                    if any(UUID(identifier) not in selected_lines for identifier in result_ids):
                        raise ValueError('batch_group_line_scope_mismatch')
                elif source == 'PY-12':
                    audit = value.evaluation_snapshot
                    if (view.payer_organization_id != scope.caller_organization_id or view.scope.dispute_id != scope.dispute_id
                            or scope_bindings(view.scope) != expected_bindings or view.scope.negotiation_cycle_id != scope.negotiation_cycle_id
                            or view.scope_key != financial_scope_key(view.scope)):
                        raise ValueError('financial_scope_mismatch')
                    if (snapshot_digest(view.model_dump(mode='python', exclude={'digest'})) != view.digest
                            or audit.digest != view.governance_digest or audit.result_snapshot != snapshot_json(output)
                            or audit.canonical_digest != view.canonical_digest or audit.upstream_digest != view.upstream_digest
                            or audit.evaluation_at != output.assessment_timestamp
                            or audit.selection_status != view.selection_status or audit.evaluation_status != view.evaluation_status):
                        raise ValueError('financial_snapshot_mismatch')
                    if audit.selected_bundle_snapshot is not None:
                        bundle = restore_snapshot(audit.selected_bundle_snapshot)
                        if (view.bundle_id != bundle['bundle_id'] or view.bundle_version != bundle['version']
                                or view.bundle_digest != snapshot_digest(bundle)):
                            raise ValueError('financial_rule_lineage_mismatch')
                    if {row.dispute_claim_id for row in view.summary.claims} != scope.claim_ids:
                        raise ValueError('financial_summary_claim_scope_mismatch')
                    for row in view.summary.claims:
                        if row.claim_number != claims[row.dispute_claim_id].claim_number:
                            raise ValueError('financial_summary_claim_number_mismatch')
                        if any(line.line_item_id not in selected_lines or line.dispute_claim_id != row.dispute_claim_id
                               for line in row.lines):
                            raise ValueError('financial_summary_line_scope_mismatch')
            if not refs or not refs <= pin.verified_evidence_references:
                note(source, 'upstream_evidence_unverified', refs=refs)
                continue
            denied = False
            for ref in refs:
                try:
                    document_id = UUID(ref)
                except ValueError:
                    continue
                document = docs.get(document_id)
                if (document is None or document.dispute_id != scope.dispute_id or not (
                        document.visibility == 'SHARED' or document.visibility == 'ORGANIZATION_PRIVATE'
                        and document.organization_id == scope.caller_organization_id)):
                    denied = True
            if denied or not verified(evidence_verifier, context.subject_reference, scope, refs, now):
                note(source, 'upstream_evidence_access_denied', refs=refs)
                continue
            if not verified(provider_verifier, context.subject_reference, source, pin.provider_reference,
                    scope, info['assessment_id'], pin.payload_digest, info['retained_digest'], now):
                note(source, 'upstream_provider_not_authorized', refs=refs)
                continue
        except ValueError:
            # Only fixed codes raised here are exposed; provider exceptions stay private.
            note(source, 'upstream_scope_or_integrity_mismatch', 'CONFLICT', refs)
            continue
        except Exception:
            note(source, 'upstream_verification_unavailable', refs=refs)
            continue
        accepted[source] = output
        retained[source] = value
        checked.append((source, value, pin, refs, info))
        status = str(getattr(output, 'assessment_status', getattr(output, 'overall_assessment_status',
            getattr(output, 'overall_status', getattr(output, 'status', 'unknown')))))
        if status.upper() in {'UNKNOWN', 'CONFLICT', 'FAIL'}:
            note(source, 'upstream_' + status.lower(), status.upper(), refs)
        if getattr(output, 'conflict_codes', []) or getattr(output, 'conflicting_information', []) or getattr(output, 'conflicting_event_information', []):
            note(source, 'upstream_explicit_conflict', 'CONFLICT', refs)
        if source == 'PY-07':
            view = value.assessment
            if view.candidate_pathways.status == 'CONFLICT' or view.preparation.completeness.status == 'conflict':
                note(source, 'upstream_pathway_or_preparation_conflict', 'CONFLICT', refs)
            elif not view.preparation.ready_for_assessment or view.preparation.completeness.status != 'complete':
                note(source, 'upstream_preparation_unknown', refs=refs)
            note(source, 'candidate_pathway_is_not_eligibility_authorization', 'REVIEW', refs)
        if source == 'PY-08':
            view = value.assessment
            for status in (view.preparation_status, str(view.lifecycle.overall_status)):
                if status in {'UNKNOWN', 'CONFLICT'}:
                    note(source, 'upstream_lifecycle_or_preparation_' + status.lower(), status, refs)
        if source == 'PY-11':
            note(source, 'batch_groups_are_proposals_only', 'REVIEW', refs)
        if source == 'PY-12':
            view = value.assessment
            for status in (view.selection_status, view.evaluation_status, view.summary.reconciliation_status, view.summary.qpa_comparison.status):
                if status in {'UNKNOWN', 'CONFLICT'}:
                    note(source, 'upstream_financial_' + status.lower(), status, refs)
            note(source, 'financial_estimate_is_not_settlement_authorization', 'REVIEW', refs)
        if getattr(output, 'human_review_required', False):
            note(source, 'upstream_human_review_required', 'REVIEW', refs)
    if any(pin.source not in retained for pin in context.pins):
        note('integration', 'pin_without_assessment')
    if 'PY-05' in accepted and 'PY-12' in accepted:
        qpa = retained['PY-05'].output
        comparison = retained['PY-12'].assessment.summary.qpa_comparison
        if retained['PY-05'].currency != retained['PY-12'].assessment.assessment.currency:
            note('PY-05', 'qpa_financial_currency_conflict', 'CONFLICT')
        if (qpa.status == 'pass' and qpa.validated_qpa is not None
                and any(amount is not None and qpa.validated_qpa != amount for amount in
                        (comparison.py05_validated_qpa, comparison.canonical_qpa_total))):
            note('PY-05', 'qpa_financial_context_conflict', 'CONFLICT')
    return accepted, retained, tuple(findings), checked
