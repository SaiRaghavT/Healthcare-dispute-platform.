"""Explicit trusted governance around Stage 2 arithmetic. No source fetching."""
from dataclasses import dataclass
from datetime import datetime
import re
from zoneinfo import ZoneInfo

from . import service
from .governance_schemas import (
    ArchivedSourceEvidence, CalendarDefinition, CalendarRegistry, DeadlineEvaluationSnapshot,
    DeadlineGovernanceFinding, DeadlineRuleBundle, DeadlineRuleRegistry, DeadlineRuleSnapshot,
    GovernedDeadlineResult, GovernanceState, RegistryEvent, SourceReference,
    aware, restore_snapshot, snapshot_digest, snapshot_json,
)
from .graph import _fallback
from .schemas import CalculationMode, DeadlineAssessmentRequest, DeadlineAssessmentResponse, DeadlineRule, DeadlineRuleConfig


PRODUCTION_DEADLINE_REGISTRY = DeadlineRuleRegistry()
PRODUCTION_CALENDAR_REGISTRY = CalendarRegistry()


def _validated(model, value):
    return model.model_validate(value.model_dump(mode="python") if isinstance(value, model) else value)


@dataclass(frozen=True)
class TrustedDeadlineContext:
    """Server-owned authorization and archive attestations, never request fields.

    Callers authenticate approvers, release manifests and source reviewers. This
    module checks those explicit bindings; it does not establish their identity.
    """
    evaluation_at: datetime
    authorized_approver_references: frozenset[str] = frozenset()
    authorized_source_reviewer_references: frozenset[str] = frozenset()
    released_bundle_digests: frozenset[str] = frozenset()
    released_calendar_digests: frozenset[str] = frozenset()
    source_evidence: tuple[ArchivedSourceEvidence, ...] = ()
    allow_test_fixtures: bool = False

    def __post_init__(self):
        if not isinstance(self.evaluation_at, datetime):
            raise TypeError("an explicit aware evaluation timestamp is required")
        aware(self.evaluation_at)
        for name in ("authorized_approver_references", "authorized_source_reviewer_references",
                     "released_bundle_digests", "released_calendar_digests"):
            values = getattr(self, name)
            if not isinstance(values, frozenset) or any(type(v) is not str or not v.strip() or v != v.strip() for v in values):
                raise TypeError("trusted policies require explicit frozensets of nonblank references")
            if name.startswith("released_") and any(re.fullmatch(r"[0-9a-f]{64}", v) is None for v in values):
                raise ValueError("release bindings must be SHA-256 digests")
        if type(self.allow_test_fixtures) is not bool or not isinstance(self.source_evidence, tuple):
            raise TypeError("invalid trusted fixture/archive policy")
        if any(not isinstance(item, ArchivedSourceEvidence) for item in self.source_evidence):
            raise TypeError("archive evidence must be typed")


def freeze_deadline_rule(rule, source, *, calendar_id=None, calendar_version=None):
    rule, source = _validated(DeadlineRule, rule), _validated(SourceReference, source)
    return DeadlineRuleSnapshot(rule_payload=snapshot_json(rule), source=source,
                                calendar_id=calendar_id, calendar_version=calendar_version)


def _criteria(bundle):
    data = bundle.model_dump(mode="python")
    for field in ("state", "approver_reference", "approval_reference", "approved_at", "review_due_at", "rules"):
        data.pop(field)
    rules = []
    for item in bundle.rules:
        body = item.rule.model_dump(exclude={"approval_status", "approver", "enabled"})
        rules.append((body, item.source, item.calendar_id, item.calendar_version))
    return snapshot_digest((data, rules))


def _authorize_change(bundle, authenticated_subject, authorized_approver_references, recorded_at):
    if not isinstance(recorded_at, datetime):
        raise TypeError("explicit recorded_at is required")
    aware(recorded_at)
    if bundle.state in {GovernanceState.APPROVED, GovernanceState.RETIRED}:
        if authenticated_subject not in authorized_approver_references:
            raise PermissionError("approval/retirement requires an authenticated authorized approver")
        if bundle.state == GovernanceState.APPROVED and (
                bundle.approver_reference != authenticated_subject or bundle.approved_at > recorded_at
                or bundle.review_due_at <= recorded_at):
            raise PermissionError("approval evidence must match the actor and current review window")
    elif authenticated_subject != bundle.owner_reference:
        raise PermissionError("draft changes require the authenticated owner")


def register_deadline_bundle(registry, bundle, *, registry_version, authenticated_subject,
                             recorded_at, authorized_approver_references=frozenset()):
    registry, bundle = _validated(DeadlineRuleRegistry, registry), _validated(DeadlineRuleBundle, bundle)
    if registry.version == registry_version or not registry_version.strip():
        raise ValueError("a new explicit registry version is required")
    if any((b.bundle_id, b.version) == (bundle.bundle_id, bundle.version) for b in registry.bundles):
        raise ValueError("bundle version already exists")
    _authorize_change(bundle, authenticated_subject, authorized_approver_references, recorded_at)
    event = RegistryEvent(subject=authenticated_subject, recorded_at=recorded_at,
                          previous_registry_digest=registry.digest, after_snapshot=snapshot_json(bundle))
    return DeadlineRuleRegistry(version=registry_version, bundles=(*registry.bundles, bundle),
                                history=(*registry.history, event))


def transition_deadline_bundle(registry, replacement, *, registry_version, authenticated_subject,
                               recorded_at, authorized_approver_references=frozenset()):
    registry, replacement = _validated(DeadlineRuleRegistry, registry), _validated(DeadlineRuleBundle, replacement)
    old = next((b for b in registry.bundles if (b.bundle_id, b.version) ==
                (replacement.bundle_id, replacement.version)), None)
    allowed = {("DRAFT", "PENDING_APPROVAL"), ("PENDING_APPROVAL", "DRAFT"),
               ("PENDING_APPROVAL", "APPROVED"), ("DRAFT", "RETIRED"),
               ("PENDING_APPROVAL", "RETIRED"), ("APPROVED", "RETIRED")}
    if old is None or (old.state.value, replacement.state.value) not in allowed:
        raise ValueError("unsupported bundle transition")
    if registry_version == registry.version or _criteria(old) != _criteria(replacement):
        raise ValueError("transitions require a new registry revision and unchanged versioned criteria")
    _authorize_change(replacement, authenticated_subject, authorized_approver_references, recorded_at)
    event = RegistryEvent(subject=authenticated_subject, recorded_at=recorded_at,
        previous_registry_digest=registry.digest, before_snapshot=snapshot_json(old), after_snapshot=snapshot_json(replacement))
    return DeadlineRuleRegistry(version=registry_version,
        bundles=tuple(replacement if b == old else b for b in registry.bundles), history=(*registry.history, event))


def _approval_codes(record, context):
    codes = []
    if record.state != GovernanceState.APPROVED:
        codes.append("not_approved")
    if record.approver_reference not in context.authorized_approver_references:
        codes.append("approver_not_authorized")
    if record.approved_at is None or record.approved_at > context.evaluation_at:
        codes.append("approval_missing_or_future")
    if record.review_due_at is None or record.review_due_at <= context.evaluation_at:
        codes.append("review_expired")
    return codes


def _source_valid(source, context):
    if source.publication_date > context.evaluation_at.date():
        return False
    matching = [item for item in context.source_evidence if str(item.source_url) == str(source.source_url)
                and item.content_sha256 == source.source_sha256]
    return bool(matching) and all(item.available
               and item.reviewed_by_reference in context.authorized_source_reviewer_references
               and item.reviewed_at is not None
               and item.retrieved_at <= item.reviewed_at <= context.evaluation_at
               and item.retrieved_at.date() >= source.publication_date
               for item in matching)


def _normalize(request, timezone_name, evaluation_at):
    data = request.model_dump(mode="python")
    governing = ZoneInfo(timezone_name)
    data["assessment_timestamp"] = evaluation_at.astimezone(governing)
    for event in data["events"]:
        timestamp = event["event_timestamp"]
        if timestamp is not None:
            # Validate the originally asserted date before applying governing time.
            original_zone = ZoneInfo(event["timezone_name"]) if event["timezone_name"] else timestamp.tzinfo
            if event["event_date"] is not None and event["event_date"] != timestamp.astimezone(original_zone).date():
                raise ValueError("event_timezone_conflict")
            converted = timestamp.astimezone(governing)
            if event["event_date"] is not None and event["event_date"] != converted.date():
                raise ValueError("event_timezone_conflict")
            event["event_timestamp"], event["timezone_name"] = converted, timezone_name
    return DeadlineAssessmentRequest.model_validate(data)


def _applicability(bundle, request):
    if bundle.jurisdiction != "*":
        jurisdiction = request.jurisdiction_context.get("state")
        if isinstance(jurisdiction, dict) and jurisdiction.get("availability") == "conflict":
            return "jurisdiction_conflict"
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            return "jurisdiction_unavailable"
        if jurisdiction != bundle.jurisdiction:
            return "not_applicable"
    for constraint in bundle.scope.constraints:
        namespace, field = constraint.field.split(".")
        value = getattr(request, namespace).get(field)
        if isinstance(value, dict) and value.get("availability") == "conflict":
            return "scope_fact_conflict"
        if not isinstance(value, str) or not value.strip():
            return "scope_fact_unavailable"
        if value not in constraint.accepted_values:
            return "not_applicable"
    day, state, _ = service._event_state(request, bundle.applicability_event)
    if state != "available":
        return "applicability_conflict" if state == "conflict" else "applicability_unavailable"
    if day < bundle.effective_from or bundle.effective_to and day > bundle.effective_to:
        return "not_applicable"
    return None


def _blocked(request, codes, *, conflict=False):
    result = DeadlineAssessmentResponse.model_validate(_fallback(
        {"payload": request}, codes, code="deadline_governance_blocked"))
    result.review_reason_codes = list(dict.fromkeys(["deadline_governance_blocked", *codes]))
    result.deadline_results[0].review_reason_codes = result.review_reason_codes.copy()
    if conflict:
        result.overall_assessment_status = "CONFLICT"
        result.deadline_results[0].status = "CONFLICT"
        result.compliance_risk_flags = ["deadline_assessment_conflict"]
    return result


def run_governed_py08(payload, *, context, registry=PRODUCTION_DEADLINE_REGISTRY,
                      calendars=PRODUCTION_CALENDAR_REGISTRY):
    """Opt-in service entry point. Forward only `.assessment` to legacy consumers."""
    if not isinstance(context, TrustedDeadlineContext):
        raise TypeError("an explicit trusted server context is required")
    # Reconstruct snapshots to prevent caller-owned mutable or unvalidated copies.
    policy = restore_snapshot(snapshot_json(context.__dict__))
    policy["source_evidence"] = tuple(_validated(ArchivedSourceEvidence, item) for item in policy["source_evidence"])
    context = TrustedDeadlineContext(**policy)
    request = _validated(DeadlineAssessmentRequest, payload)
    registry, calendars = _validated(DeadlineRuleRegistry, registry), _validated(CalendarRegistry, calendars)
    findings, matches, uncertain = [], [], False
    normalized, selected, used_calendars, output = None, None, [], None

    def note(code, reference=None):
        findings.append(DeadlineGovernanceFinding(code=code, reference=reference,
            explanation="Explicit deadline governance or calendar evidence did not satisfy selection requirements."))

    for bundle in registry.bundles:
        label = f"{bundle.bundle_id}@{bundle.version}"
        if request.requested_ruleset_version and request.requested_ruleset_version != label:
            continue
        if bundle.state != GovernanceState.APPROVED or bundle.digest not in context.released_bundle_digests:
            note("bundle_not_approved_or_released", label)
            continue
        try:
            candidate = _normalize(request, bundle.governing_timezone, context.evaluation_at)
        except (ValueError, OverflowError):
            note("event_timezone_conflict", label)
            uncertain = True
            continue
        applicability = _applicability(bundle, candidate)
        if applicability == "not_applicable":
            continue
        if applicability:
            note(applicability, label)
            uncertain = True
            continue
        matches.append((bundle, candidate))
    if len(matches) > 1:
        note("ambiguous_bundle_applicability")
    if len(matches) != 1 or uncertain:
        if not matches:
            note("no_applicable_released_bundle")
        output = _blocked(request, [f.code for f in findings], conflict=len(matches) > 1 or any(
            "conflict" in f.code for f in findings))
    else:
        selected, normalized = matches[0]
        codes = _approval_codes(selected, context)
        if any(not _source_valid(item.source, context) for item in selected.rules):
            codes.append("rule_source_unverified")
        if any(item.rule.fixture_only for item in selected.rules) and not context.allow_test_fixtures:
            codes.append("fixture_execution_denied")
        for code in codes:
            note(code)
        results = []
        label = f"{selected.bundle_id}@{selected.version}"
        for item in selected.rules if not codes else ():
            rule = item.rule
            config = DeadlineRuleConfig(ruleset_version=label, rules=[rule],
                                        allow_test_fixtures=context.allow_test_fixtures)
            calendar = None
            if rule.calculation_mode == CalculationMode.BUSINESS_DAYS:
                candidates = [c for c in calendars.calendars if c.calendar_id == item.calendar_id
                    and c.state == GovernanceState.APPROVED and c.digest in context.released_calendar_digests
                    and c.jurisdiction in {"*", normalized.jurisdiction_context.get("state", selected.jurisdiction)}
                    and c.coverage_start <= context.evaluation_at.astimezone(ZoneInfo(selected.governing_timezone)).date() <= c.coverage_end]
                if len(candidates) > 1:
                    codes.append("calendar_version_conflict")
                    break
                calendar = next((c for c in candidates if c.version == item.calendar_version), None)
                if calendar is None:
                    codes.append("calendar_unavailable_or_outside_coverage")
                    break
                used_calendars.append(calendar)
                calendar_codes = _approval_codes(calendar, context)
                if not calendar.complete:
                    calendar_codes.append("calendar_incomplete")
                if calendar.timezone_name != selected.governing_timezone:
                    calendar_codes.append("calendar_timezone_conflict")
                if any(not _source_valid(p, context) for p in calendar.provenance):
                    calendar_codes.append("calendar_source_unverified")
                if calendar_codes:
                    codes.extend(calendar_codes)
                    break
                config.weekend_weekdays = list(calendar.weekends)
                config.holiday_calendars = {calendar.calendar_id: list(calendar.holidays)}
            try:
                result = service._evaluate_rule(normalized, rule, config)
            except Exception:
                codes.append("deadline_calculation_failed")
                break
            if calendar is not None:
                days = [normalized.assessment_timestamp.date()]
                days.extend(day for day in (result.trigger_date, result.calculated_due_date) if day is not None)
                if result.trigger_date and result.calculated_due_date:
                    days.extend(a.end_date for a in normalized.extensions_and_pauses
                        if a.kind == "pause" and rule.adjustment_handling == "pause_approved_intervals"
                        and a.approval_status != "rejected" and (not a.rule_ids or rule.rule_id in a.rule_ids)
                        and a.start_date <= result.calculated_due_date and a.end_date >= result.trigger_date)
                if min(days) < calendar.coverage_start or max(days) > calendar.coverage_end:
                    codes.append("calendar_coverage_incomplete")
                    break
            results.append(result)
        if codes:
            for code in codes:
                if code not in {f.code for f in findings}:
                    note(code)
            output = _blocked(normalized, codes, conflict=any("conflict" in code for code in codes))
        else:
            config = DeadlineRuleConfig(ruleset_version=label, rules=[item.rule for item in selected.rules],
                                        allow_test_fixtures=context.allow_test_fixtures)
            try:
                output = service.aggregate_results(normalized, config, config.rules, results, [])
            except Exception:
                note("deadline_calculation_failed")
                output = _blocked(normalized, ["deadline_calculation_failed"])

    fields = {}
    values = dict(input=request, normalized_input=normalized, registry=registry,
                  calendar_registry=calendars, policy=context.__dict__, selected_bundle=selected, result=output)
    for key, value in values.items():
        fields[f"{key}_snapshot"] = snapshot_json(value) if value is not None else None
        fields[f"{key}_digest"] = snapshot_digest(value) if value is not None else None
    unique_calendars = {c.digest: c for c in used_calendars}
    audit = DeadlineEvaluationSnapshot(
        selection_status="SELECTED" if selected is not None and not output.validation_errors else
            "CONFLICT" if output.overall_assessment_status == "CONFLICT" else "UNKNOWN",
        evaluation_at=context.evaluation_at, governing_timezone=selected.governing_timezone if selected else None,
        calendar_snapshots=tuple(snapshot_json(c) for c in unique_calendars.values()),
        calendar_digests=tuple(unique_calendars), findings=tuple(findings), **fields)
    return GovernedDeadlineResult(audit=audit)
