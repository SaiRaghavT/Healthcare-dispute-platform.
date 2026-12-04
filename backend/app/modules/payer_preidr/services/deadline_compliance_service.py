"""Deterministic PY-08 Deadline & Compliance service.

Calculates and monitors dispute deadlines using explicit, versioned,
configurable rules, calendar/business-day arithmetic with holidays and timezones,
PY-07 pathway eligibility context, and recorded workflow/CRM events without
fabricating unsupported statutory deadlines.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone, tzinfo
import json
import os
import re
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.modules.payer_preidr.schemas.agent_results import (
    DeadlineComplianceInput,
    DeadlineComplianceResult,
    DeadlineRecord,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
)
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    AgentConfigurationGovernance,
    evaluate_effective_window,
    normalize_approval_status,
)


def _nth_sunday(year: int, month: int, nth: int) -> date:
    first = date(year, month, 1)
    offset = (6 - first.weekday()) % 7
    return first + timedelta(days=offset + (nth - 1) * 7)


class _FixedOrUSDSTTimezone(tzinfo):
    """Fallback tzinfo for standard US IANA zones when OS lacks tzdata (e.g., Windows)."""

    def __init__(self, name: str, std_hours: int, uses_dst: bool) -> None:
        self._name = name
        self._std = timedelta(hours=std_hours)
        self._dst_delta = timedelta(hours=1) if uses_dst else timedelta(0)

    def _is_dst(self, dt: datetime | None) -> bool:
        if dt is None or not self._dst_delta:
            return False
        naive = dt.replace(tzinfo=None)
        dst_start = datetime.combine(_nth_sunday(dt.year, 3, 2), datetime.min.time().replace(hour=2))
        dst_end = datetime.combine(_nth_sunday(dt.year, 11, 1), datetime.min.time().replace(hour=2))
        return dst_start <= naive < dst_end

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return self._std + (self._dst_delta if self._is_dst(dt) else timedelta(0))

    def dst(self, dt: datetime | None) -> timedelta:
        return self._dst_delta if self._is_dst(dt) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return self._name


_FALLBACK_US_ZONES: dict[str, tuple[int, bool]] = {
    "America/New_York": (-5, True),
    "US/Eastern": (-5, True),
    "America/Chicago": (-6, True),
    "US/Central": (-6, True),
    "America/Denver": (-7, True),
    "US/Mountain": (-7, True),
    "America/Phoenix": (-7, False),
    "America/Los_Angeles": (-8, True),
    "US/Pacific": (-8, True),
    "America/Anchorage": (-9, True),
    "Pacific/Honolulu": (-10, False),
}
_OFFSET_TZ_RE = re.compile(r"^(?:UTC|GMT)?([+-])(\d{2}):?(\d{2})$")


def _resolve_timezone(tz_name: str) -> tzinfo:
    name = tz_name.strip()
    if not name:
        raise ValueError("Timezone name cannot be empty.")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        upper = name.upper()
        if upper in ("UTC", "Z", "ETC/UTC", "GMT"):
            return timezone.utc
        match = _OFFSET_TZ_RE.fullmatch(upper)
        if match:
            sign = 1 if match.group(1) == "+" else -1
            hours = int(match.group(2))
            minutes = int(match.group(3))
            if hours > 23 or minutes > 59:
                raise ValueError(f"Unknown timezone '{tz_name}'.") from None
            return timezone(sign * timedelta(hours=hours, minutes=minutes), name=name)
        if name in _FALLBACK_US_ZONES:
            std_h, uses_dst = _FALLBACK_US_ZONES[name]
            return _FixedOrUSDSTTimezone(name, std_h, uses_dst)
        raise ValueError(f"Unknown timezone '{tz_name}'.") from None


class _StrictDeadlineModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeadlineRuleConfig(_StrictDeadlineModel):
    rule_id: str = Field(min_length=1)
    deadline_name: str = Field(min_length=1)
    stage: Literal[
        "OPEN_NEGOTIATION",
        "FEDERAL_IDR",
        "ALTERNATIVE_PATHWAY",
        "INTERNAL_COMPLIANCE",
        "OTHER",
    ]
    pathways: list[str] = Field(min_length=1)
    trigger_event: str = Field(min_length=1)
    trigger_field: str = Field(min_length=1)
    calculation_method: Literal["CALENDAR_DAYS", "BUSINESS_DAYS"]
    offset_days: int = Field(ge=0, le=3650)
    due_soon_threshold_days: int | None = Field(default=None, ge=0, le=365)
    completion_event: str | None = None
    effective_date: str = Field(min_length=1)
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    rule_version: str = Field(min_length=1)
    authoritative_source: str = Field(min_length=1)
    chained_from_deadline_id: str | None = None
    recommended_action: str | None = None


class DeadlineRuleSet(_StrictDeadlineModel):
    ruleset_id: str = Field(min_length=1)
    ruleset_version: str = Field(min_length=1)
    effective_date: str = Field(min_length=1)
    expiration_date: str | None = None
    provenance: Literal["CONFIGURED", "NOT_CONFIGURED"]
    approval_status: str | None = None
    approving_authority: str | None = None
    configuration_name: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
    source_description: str = Field(min_length=1)
    timezone: str = "UTC"
    holidays: list[str] = Field(default_factory=list)
    weekend_days: list[int] = Field(default_factory=lambda: [5, 6])
    default_due_soon_days: int = Field(default=5, ge=0, le=365)
    rules: list[DeadlineRuleConfig] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        _resolve_timezone(value)
        return value.strip()

    @field_validator("weekend_days")
    @classmethod
    def _validate_weekend_days(cls, values: list[int]) -> list[int]:
        for v in values:
            if v < 0 or v > 6:
                raise ValueError("weekend_days values must be integers in 0..6 (Mon..Sun).")
        if len(set(values)) >= 7:
            raise ValueError("weekend_days cannot exclude all 7 days of the week.")
        return list(dict.fromkeys(values))


NOT_CONFIGURED_DEADLINE_RULES = DeadlineRuleSet(
    ruleset_id="NONE",
    ruleset_version="NONE",
    effective_date="1970-01-01",
    provenance="NOT_CONFIGURED",
    source_description="No authoritative deadline and compliance ruleset is configured.",
    timezone="UTC",
    holidays=[],
    weekend_days=[5, 6],
    default_due_soon_days=5,
    rules=[],
)


def load_deadline_rules(raw_rules: str | Mapping[str, Any] | None = None) -> DeadlineRuleSet:
    """Load versioned deadline rules from argument or PREIDR_DEADLINE_RULES_JSON."""
    if raw_rules is None:
        env_raw = os.getenv("PREIDR_DEADLINE_RULES_JSON")
        if env_raw is None or not env_raw.strip():
            return NOT_CONFIGURED_DEADLINE_RULES
        try:
            parsed = json.loads(env_raw)
        except json.JSONDecodeError as exc:
            raise ValueError("PREIDR_DEADLINE_RULES_JSON must be valid JSON.") from exc
    elif isinstance(raw_rules, str):
        if not raw_rules.strip():
            return NOT_CONFIGURED_DEADLINE_RULES
        try:
            parsed = json.loads(raw_rules)
        except json.JSONDecodeError as exc:
            raise ValueError("Deadline rules must be valid JSON.") from exc
    elif isinstance(raw_rules, Mapping):
        parsed = dict(raw_rules)
    else:
        raise ValueError("Deadline rules must be a JSON object or mapping.")

    if not isinstance(parsed, Mapping):
        raise ValueError("Deadline rules must be a JSON object.")

    normalized = dict(parsed)
    normalized.setdefault("provenance", "CONFIGURED")
    return DeadlineRuleSet.model_validate(normalized)


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, tuple, set, Mapping)) and not value:
            continue
        return value
    return None


def _norm_upper(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip().upper().replace(" ", "_").replace("-", "_")
    return None


def _parse_iso_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = date.fromisoformat(raw)
        return parsed if parsed.isoformat() == raw else None
    except ValueError:
        return None


def _parse_event_datetime_in_tz(
    value: Any,
    target_tz: tzinfo,
) -> tuple[date | None, str | None]:
    """Parse an ISO date or timestamp and project onto target_tz without losing timezone offsets."""
    if value is None:
        return None, None
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=target_tz)
        local = aware.astimezone(target_tz)
        return local.date(), local.isoformat()
    if isinstance(value, date):
        return value, value.isoformat()
    if not isinstance(value, str) or not value.strip():
        return None, None

    raw = value.strip()
    pure_date = _parse_iso_date(raw)
    if pure_date is not None:
        return pure_date, pure_date.isoformat()

    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        return None, None
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=target_tz)
    local = aware.astimezone(target_tz)
    return local.date(), local.isoformat()


def _add_calendar_days(start: date, offset_days: int) -> date:
    return start + timedelta(days=offset_days)


def _add_business_days(
    start: date,
    offset_days: int,
    *,
    weekend_days: set[int],
    holidays: set[date],
) -> date:
    if offset_days == 0:
        return start
    current = start
    counted = 0
    while counted < offset_days:
        current += timedelta(days=1)
        if current.weekday() in weekend_days or current in holidays:
            continue
        counted += 1
    return current


def _collect_recorded_events(
    *,
    dispute: Mapping[str, Any],
    document_result: Mapping[str, Any],
    deadline_in: Mapping[str, Any],
    crm_events: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Collect traceable event timestamps and dates from workflow and CRM inputs."""
    event_values: dict[str, Any] = {}
    event_sources: dict[str, str] = {}

    def _put(key: str, val: Any, source: str) -> None:
        if val is None or (isinstance(val, str) and not val.strip()):
            return
        if key not in event_values:
            event_values[key] = val
            event_sources[key] = source

    # Explicit deadline_input trigger_dates & completed_events
    explicit_triggers = deadline_in.get("trigger_dates")
    if isinstance(explicit_triggers, Mapping):
        for k, v in explicit_triggers.items():
            _put(str(k), v, "deadline_input.trigger_dates")
            _put(_norm_upper(k) or str(k), v, "deadline_input.trigger_dates")

    explicit_completed = deadline_in.get("completed_events")
    if isinstance(explicit_completed, Mapping):
        for k, v in explicit_completed.items():
            _put(str(k), v, "deadline_input.completed_events")
            _put(_norm_upper(k) or str(k), v, "deadline_input.completed_events")

    # Direct keys on deadline_input
    for key in (
        "service_date",
        "received_date",
        "initial_notice_date",
        "open_negotiation_initiated_at",
        "open_negotiation_notice_date",
        "idr_initiated_at",
        "idr_submitted_at",
        "settlement_recorded_at",
        "case_closed_at",
    ):
        if key in deadline_in:
            _put(key, deadline_in.get(key), f"deadline_input.{key}")

    # Traceable CRM events (real persisted crm_negotiation_events or caller-supplied crm_events)
    crm_event_to_key = {
        "NEGOTIATION_OPENED": ("open_negotiation_initiated_at", "OPEN_NEGOTIATION_INITIATED"),
        "SETTLEMENT_RECORDED": ("settlement_recorded_at", "SETTLEMENT_RECORDED"),
        "SETTLEMENT_FULFILLED": ("settlement_fulfilled_at", "SETTLEMENT_FULFILLED"),
        "NEGOTIATION_FAILED": ("negotiation_failed_at", "NEGOTIATION_FAILED"),
        "IDR_AUTHORIZED": ("idr_authorized_at", "IDR_AUTHORIZED"),
        "IDR_SUBMITTED": ("idr_submitted_at", "IDR_SUBMITTED"),
        "IDR_DETERMINATION_RECORDED": ("idr_determination_at", "IDR_DETERMINATION_RECORDED"),
        "CASE_CLOSED": ("case_closed_at", "CASE_CLOSED"),
    }
    for ev in crm_events:
        if not isinstance(ev, Mapping):
            continue
        ev_type = _norm_upper(ev.get("event_type"))
        ev_ts = _first_present(ev.get("created_at"), ev.get("timestamp"), ev.get("date"))
        if ev_type and ev_ts is not None:
            _put(ev_type, ev_ts, f"crm_event:{ev_type}")
            mapped = crm_event_to_key.get(ev_type)
            if mapped:
                for alias in mapped:
                    _put(alias, ev_ts, f"crm_event:{ev_type}")

    # Extracted document dates (PY-02)
    extracted = document_result.get("extracted_fields") if isinstance(document_result, Mapping) else None
    if isinstance(extracted, Mapping):
        if extracted.get("service_date"):
            _put("service_date", extracted.get("service_date"), "py02.extracted_fields.service_date")
        if extracted.get("notice_date"):
            _put("initial_notice_date", extracted.get("notice_date"), "py02.extracted_fields.notice_date")

    # Dispute intake fields (PY-01)
    _put("service_date", dispute.get("serviceDate"), "py01.dispute.serviceDate")
    _put("received_date", dispute.get("receivedDate"), "py01.dispute.receivedDate")
    _put("dispute_deadline", dispute.get("deadline"), "py01.dispute.deadline")

    return event_values, event_sources


def evaluate_deadline_compliance(payload: Mapping[str, Any]) -> DeadlineComplianceResult:
    """Execute deterministic PY-08 Deadline & Compliance assessment."""
    request = DeadlineComplianceInput.model_validate(payload)
    rules = load_deadline_rules(request.deadline_rules)

    dispute = request.dispute
    document_result = request.document_result if isinstance(request.document_result, Mapping) else {}
    reconciliation = request.reconciliation_result if isinstance(request.reconciliation_result, Mapping) else {}
    validation = request.validation_result if isinstance(request.validation_result, Mapping) else {}
    qpa_result = request.qpa_validation_result if isinstance(request.qpa_validation_result, Mapping) else {}
    payment_val = request.payment_validation_result if isinstance(request.payment_validation_result, Mapping) else {}
    eligibility = request.eligibility_pathway_result if isinstance(request.eligibility_pathway_result, Mapping) else {}
    deadline_in = request.deadline_input if isinstance(request.deadline_input, Mapping) else {}
    crm_events = list(request.crm_events or [])

    dispute_id = str(dispute.get("id")) if dispute.get("id") else None
    claim_id = str(_first_present(dispute.get("claimId"), dispute.get("claim_id")) or "") or None

    # Resolve timezone safely (deadline_input override if valid -> ruleset timezone)
    tz_name = rules.timezone
    override_tz = deadline_in.get("timezone")
    if isinstance(override_tz, str) and override_tz.strip():
        _resolve_timezone(override_tz.strip())
        tz_name = override_tz.strip()
    target_tz = _resolve_timezone(tz_name)

    as_of_raw = _first_present(deadline_in.get("as_of"), deadline_in.get("reference_datetime"), deadline_in.get("reference_date"))
    if as_of_raw is not None:
        ref_date, ref_iso = _parse_event_datetime_in_tz(as_of_raw, target_tz)
        if ref_date is None:
            raise ValueError("deadline_input reference date/as_of must be valid ISO-8601.")
    else:
        now_tz = datetime.now(target_tz)
        ref_date = now_tz.date()
        ref_iso = now_tz.isoformat()

    holiday_dates: set[date] = set()
    for raw_h in rules.holidays:
        parsed_h = _parse_iso_date(raw_h)
        if parsed_h is None:
            raise ValueError(f"Invalid holiday ISO date '{raw_h}' in deadline rules.")
        holiday_dates.add(parsed_h)
    weekend_set = set(rules.weekend_days)

    elig_status = _norm_upper(eligibility.get("status")) if eligibility else None
    selected_pathway = str(eligibility.get("selected_pathway") or "") or None if eligibility else None
    federal_idr_elig = _norm_upper(eligibility.get("federal_idr_eligibility")) if eligibility else None
    eligibility_ref = {
        "py07_status": elig_status,
        "selected_pathway": selected_pathway,
        "federal_idr_eligibility": federal_idr_elig,
        "dispute_type": eligibility.get("dispute_type") if eligibility else None,
        "ruleset_id": (eligibility.get("metadata") or {}).get("ruleset_id") if eligibility else None,
        "ruleset_version": (eligibility.get("metadata") or {}).get("ruleset_version") if eligibility else None,
    }
    upstream_refs = {
        "py03_status": reconciliation.get("status") if reconciliation else None,
        "py04_status": validation.get("status") if validation else None,
        "py05_status": qpa_result.get("status") if qpa_result else None,
        "py06_status": payment_val.get("status") if payment_val else None,
        "py07_status": elig_status,
    }

    event_values, event_sources = _collect_recorded_events(
        dispute=dispute,
        document_result=document_result,
        deadline_in=deadline_in,
        crm_events=crm_events,
    )

    missing_info: list[str] = []
    compliance_findings: list[dict[str, Any]] = []
    recommended_actions: list[str] = []
    rule_references: list[dict[str, Any]] = []
    executed_iso = datetime.now(timezone.utc).isoformat()

    norm_approval = normalize_approval_status(
        rules.approval_status,
        default="APPROVED" if rules.provenance == "CONFIGURED" else "UNCONFIGURED",
    )
    win_ok, win_status, win_reason = (
        evaluate_effective_window(
            effective_from=rules.effective_date,
            effective_to=rules.expiration_date,
            as_of=ref_date,
        )
        if rules.provenance != "NOT_CONFIGURED"
        else (False, "UNCONFIGURED", None)
    )
    dl_blocked_reason: str | None = None
    if rules.provenance == "NOT_CONFIGURED":
        dl_config_status = "UNCONFIGURED"
        dl_blocked_reason = "No configured deadline and compliance ruleset is available; statutory or regulatory deadlines were not fabricated."
    elif norm_approval != "APPROVED":
        dl_config_status = "PENDING_APPROVAL" if norm_approval in ("PENDING_APPROVAL", "DRAFT") else "UNCONFIGURED"
        dl_blocked_reason = f"Deadline ruleset '{rules.ruleset_id}' has approval_status='{norm_approval}' and awaits authorized approval before execution."
    elif not win_ok:
        dl_config_status = win_status or "INVALID"
        dl_blocked_reason = win_reason or "Deadline ruleset effective date window is not active."
    else:
        dl_config_status = "CONFIGURED"

    inferred_demo = (
        str(rules.approving_authority or "").strip().upper().startswith("SYNTHETIC_DEMO")
        or str(rules.ruleset_version or "").strip().upper().endswith("-DEMO")
        or "SYNTHETIC_DEMO" in str(rules.source_description or "").upper()
    )
    py08_governance = AgentConfigurationGovernance(
        agent_id="PY-08",
        configuration_status=dl_config_status,  # type: ignore[arg-type]
        configuration_name=rules.configuration_name or "Statutory & Operational Compliance Deadlines Policy",
        rule_id=rules.rules[0].rule_id if rules.rules else rules.ruleset_id,
        rule_version=rules.rules[0].rule_version if rules.rules else rules.ruleset_version,
        ruleset_version=rules.ruleset_version,
        effective_date=rules.effective_date,
        expiration_date=rules.expiration_date,
        approval_status=norm_approval,
        approving_authority=rules.approving_authority,
        rule_origin="SYNTHETIC_DEMO" if inferred_demo else "PRODUCTION",
        required_reviewer_role="LEGAL_AND_COMPLIANCE",
        source_reference=rules.source_description,
        scope="TENANT" if rules.tenant_id else ("ENVIRONMENT" if rules.provenance == "CONFIGURED" else "UNCONFIGURED"),
        tenant_id=rules.tenant_id,
        environment=rules.environment_scope or os.getenv("APP_ENV", "production") or "production",
        validation_errors=[dl_blocked_reason] if dl_blocked_reason and dl_config_status in ("EXPIRED", "NOT_YET_EFFECTIVE", "INVALID") else [],
    ).model_dump(mode="json")

    # Check PY-07/PY-08 unconfigured, pending, or expired state first so statutory deadlines are NEVER fabricated
    if dl_blocked_reason is not None:
        missing_info.append(f"Approved active deadline ruleset (status={dl_config_status})")
        rule_references.append(
            {
                "rule_id": rules.ruleset_id,
                "version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "expiration_date": rules.expiration_date,
                "approval_status": norm_approval,
                "provenance": rules.provenance if dl_config_status == "UNCONFIGURED" else dl_config_status,
                "source": rules.source_description,
            }
        )
        compliance_findings.append(
            {
                "code": f"DEADLINE_RULES_{dl_config_status}",
                "severity": "WARNING",
                "message": dl_blocked_reason,
            }
        )
        recommended_actions.append(
            "Configure and approve an active versioned deadline ruleset before relying on automated compliance dates."
        )
        return DeadlineComplianceResult(
            status="UNABLE_TO_CALCULATE",
            review_required=True,
            dispute_id=dispute_id,
            claim_id=claim_id,
            selected_pathway=selected_pathway,
            eligibility_reference=eligibility_ref,
            deadlines=[],
            upcoming_deadlines=[],
            overdue_deadlines=[],
            completed_deadlines=[],
            compliance_findings=compliance_findings,
            missing_information=missing_info,
            rule_references=rule_references,
            explanation=f"Unable to calculate compliance deadlines: {dl_blocked_reason}",
            recommended_actions=recommended_actions,
            upstream_references=upstream_refs,
            executed_at=executed_iso,
            metadata={
                "ruleset_id": rules.ruleset_id,
                "ruleset_version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "expiration_date": rules.expiration_date,
                "approval_status": norm_approval,
                "configuration_status": dl_config_status,
                "rule_provenance": rules.provenance,
                "timezone": tz_name,
                "reference_date": ref_date.isoformat(),
                "reference_timestamp": ref_iso,
            },
            configuration_governance=py08_governance,
        )

    if not eligibility or elig_status in (None, "UNABLE_TO_DETERMINE", "NEEDS_REVIEW"):
        reason_detail = (
            f"PY-07 returned '{elig_status}'"
            if elig_status
            else "PY-07 Eligibility & Pathway result is not available"
        )
        if elig_status == "NEEDS_REVIEW":
            status = "NEEDS_REVIEW"
            missing_info.append("Confirmed PY-07 Eligibility & Pathway determination after human review")
            finding_code = "PY07_ELIGIBILITY_NEEDS_REVIEW"
            explanation = (
                f"Pathway-specific deadline calculation paused for review ({reason_detail}); "
                "unsupported Federal IDR deadlines were not applied."
            )
            recommended_actions.append(
                "Resolve PY-07 eligibility review flags before committing to Federal IDR or alternative-pathway statutory timelines."
            )
        else:
            status = "UNABLE_TO_CALCULATE"
            missing_info.append("Conclusive PY-07 Eligibility & Pathway determination (currently indeterminate)")
            finding_code = "PY07_ELIGIBILITY_INDETERMINATE"
            explanation = (
                f"Unable to determine pathway-specific compliance deadlines because {reason_detail}."
            )
            recommended_actions.append(
                "Provide missing eligibility and coverage details for PY-07 before calculating pathway deadlines."
            )
        compliance_findings.append(
            {
                "code": finding_code,
                "severity": "WARNING",
                "message": explanation,
            }
        )
        rule_references.append(
            {
                "rule_id": rules.ruleset_id,
                "version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "provenance": rules.provenance,
                "source": rules.source_description,
            }
        )
        return DeadlineComplianceResult(
            status=status,
            review_required=True,
            dispute_id=dispute_id,
            claim_id=claim_id,
            selected_pathway=selected_pathway,
            eligibility_reference=eligibility_ref,
            deadlines=[],
            upcoming_deadlines=[],
            overdue_deadlines=[],
            completed_deadlines=[],
            compliance_findings=compliance_findings,
            missing_information=missing_info,
            rule_references=rule_references,
            explanation=explanation,
            recommended_actions=recommended_actions,
            upstream_references=upstream_refs,
            executed_at=executed_iso,
            metadata={
                "ruleset_id": rules.ruleset_id,
                "ruleset_version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "expiration_date": rules.expiration_date,
                "approval_status": norm_approval,
                "configuration_status": dl_config_status,
                "rule_provenance": rules.provenance,
                "timezone": tz_name,
                "reference_date": ref_date.isoformat(),
                "reference_timestamp": ref_iso,
            },
            configuration_governance=py08_governance,
        )

    # Evaluate configured rules against PY-07 pathway eligibility
    calculated_due_by_rule_id: dict[str, date] = {}
    deadline_records: list[DeadlineRecord] = []
    pathway_upper = _norm_upper(selected_pathway) or ""
    matched_applicable_rule = False

    for rule in rules.rules:
        rule_ref = {
            "rule_id": rule.rule_id,
            "version": rule.rule_version,
            "effective_date": rule.effective_date,
            "provenance": rules.provenance,
            "source": rule.authoritative_source,
        }
        rule_references.append(rule_ref)

        target_pathways = {_norm_upper(p) for p in rule.pathways if _norm_upper(p)}
        applies_to_federal_idr = "FEDERAL_IDR" in target_pathways
        pathway_matches = "*" in target_pathways or pathway_upper in target_pathways

        if applies_to_federal_idr and not (elig_status == "ELIGIBLE" and federal_idr_elig == "ELIGIBLE"):
            pathway_matches = False

        if not pathway_matches:
            deadline_records.append(
                DeadlineRecord(
                    deadline_id=rule.rule_id,
                    deadline_name=rule.deadline_name,
                    stage=rule.stage,
                    trigger_event=rule.trigger_event,
                    trigger_date=None,
                    due_date=None,
                    calculation_method=rule.calculation_method,
                    offset_value=rule.offset_days,
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    rule_effective_date=rule.effective_date,
                    rule_provenance=rules.provenance,
                    status="NOT_APPLICABLE",
                    timezone=tz_name,
                    explanation=(
                        f"Rule {rule.rule_id} applies to pathway(s) {', '.join(rule.pathways)}, "
                        f"not PY-07 selected pathway '{selected_pathway}' (status={elig_status})."
                    ),
                    recommended_action=None,
                    calculation_inputs={"selected_pathway": selected_pathway, "py07_status": elig_status},
                )
            )
            continue

        matched_applicable_rule = True

        # Resolve trigger date (either chained from prerequisite deadline or event field)
        trigger_source = None
        trigger_raw = None
        if rule.chained_from_deadline_id:
            parent_due = calculated_due_by_rule_id.get(rule.chained_from_deadline_id)
            if parent_due is not None:
                trigger_date = parent_due
                trigger_iso = parent_due.isoformat()
                trigger_source = f"chained_from:{rule.chained_from_deadline_id}"
            else:
                trigger_raw = event_values.get(rule.trigger_field)
                trigger_date, trigger_iso = _parse_event_datetime_in_tz(trigger_raw, target_tz)
                trigger_source = event_sources.get(rule.trigger_field)
        else:
            trigger_raw = event_values.get(rule.trigger_field)
            trigger_date, trigger_iso = _parse_event_datetime_in_tz(trigger_raw, target_tz)
            trigger_source = event_sources.get(rule.trigger_field)

        if trigger_date is None:
            missing_desc = (
                f"Trigger date '{rule.trigger_field}' ({rule.trigger_event}) for {rule.deadline_name}"
            )
            missing_info.append(missing_desc)
            deadline_records.append(
                DeadlineRecord(
                    deadline_id=rule.rule_id,
                    deadline_name=rule.deadline_name,
                    stage=rule.stage,
                    trigger_event=rule.trigger_event,
                    trigger_date=None,
                    due_date=None,
                    calculation_method=rule.calculation_method,
                    offset_value=rule.offset_days,
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    rule_effective_date=rule.effective_date,
                    rule_provenance=rules.provenance,
                    status="UNABLE_TO_CALCULATE",
                    timezone=tz_name,
                    explanation=(
                        f"Unable to calculate {rule.deadline_name} ({rule.rule_id} v{rule.rule_version}): "
                        f"trigger event '{rule.trigger_event}' date ('{rule.trigger_field}') is missing or invalid."
                    ),
                    recommended_action=f"Supply valid ISO date/timestamp for '{rule.trigger_field}'.",
                    calculation_inputs={"missing_trigger_field": rule.trigger_field},
                )
            )
            continue

        # Check rule effective_date against trigger_date
        eff_date = _parse_iso_date(rule.effective_date)
        if eff_date is not None and trigger_date < eff_date:
            deadline_records.append(
                DeadlineRecord(
                    deadline_id=rule.rule_id,
                    deadline_name=rule.deadline_name,
                    stage=rule.stage,
                    trigger_event=rule.trigger_event,
                    trigger_date=trigger_iso,
                    due_date=None,
                    calculation_method=rule.calculation_method,
                    offset_value=rule.offset_days,
                    rule_id=rule.rule_id,
                    rule_version=rule.rule_version,
                    rule_effective_date=rule.effective_date,
                    rule_provenance=rules.provenance,
                    status="NOT_APPLICABLE",
                    timezone=tz_name,
                    explanation=(
                        f"Rule {rule.rule_id} (effective {eff_date.isoformat()}) is not yet in effect "
                        f"for trigger date {trigger_date.isoformat()}."
                    ),
                    recommended_action=None,
                    calculation_inputs={
                        "trigger_date": trigger_iso,
                        "rule_effective_date": eff_date.isoformat(),
                        "trigger_source": trigger_source,
                    },
                )
            )
            continue

        # Calculate due date using calendar days or business days + holidays/weekends
        if rule.calculation_method == "CALENDAR_DAYS":
            due_date = _add_calendar_days(trigger_date, rule.offset_days)
        else:
            due_date = _add_business_days(
                trigger_date,
                rule.offset_days,
                weekend_days=weekend_set,
                holidays=holiday_dates,
            )
        calculated_due_by_rule_id[rule.rule_id] = due_date

        # Check if an explicit recorded completion event completes this deadline
        completed_iso: str | None = None
        completed_source: str | None = None
        if rule.completion_event:
            comp_key_upper = _norm_upper(rule.completion_event) or rule.completion_event
            comp_raw = _first_present(
                event_values.get(rule.completion_event),
                event_values.get(comp_key_upper),
            )
            if comp_raw is not None:
                comp_date, comp_iso = _parse_event_datetime_in_tz(comp_raw, target_tz)
                if comp_date is not None:
                    completed_iso = comp_iso
                    completed_source = _first_present(
                        event_sources.get(rule.completion_event),
                        event_sources.get(comp_key_upper),
                    )

        delta_days = (due_date - ref_date).days
        threshold = (
            rule.due_soon_threshold_days
            if rule.due_soon_threshold_days is not None
            else rules.default_due_soon_days
        )

        if completed_iso is not None:
            dl_status: Literal[
                "UPCOMING",
                "DUE_SOON",
                "OVERDUE",
                "COMPLETED",
                "NOT_APPLICABLE",
                "UNABLE_TO_CALCULATE",
            ] = "COMPLETED"
            remaining_days = max(delta_days, 0) if delta_days >= 0 else None
            overdue_days = abs(delta_days) if delta_days < 0 else None
            dl_explanation = (
                f"{rule.deadline_name} completed on {completed_iso} (source: {completed_source}); "
                f"calculated due date was {due_date.isoformat()}."
            )
            action = None
        elif delta_days < 0:
            dl_status = "OVERDUE"
            remaining_days = 0
            overdue_days = abs(delta_days)
            dl_explanation = (
                f"{rule.deadline_name} is OVERDUE by {overdue_days} day(s): due date {due_date.isoformat()} "
                f"({rule.offset_days} {rule.calculation_method.lower().replace('_', ' ')} from {trigger_date.isoformat()}) "
                f"precedes reference date {ref_date.isoformat()} ({tz_name})."
            )
            action = rule.recommended_action or f"Escalate overdue {rule.deadline_name} immediately."
            recommended_actions.append(action)
            compliance_findings.append(
                {
                    "code": "DEADLINE_OVERDUE",
                    "severity": "HIGH",
                    "deadline_id": rule.rule_id,
                    "due_date": due_date.isoformat(),
                    "overdue_days": overdue_days,
                    "message": dl_explanation,
                }
            )
        elif delta_days <= threshold:
            dl_status = "DUE_SOON"
            remaining_days = delta_days
            overdue_days = 0
            dl_explanation = (
                f"{rule.deadline_name} is DUE_SOON in {remaining_days} day(s) on {due_date.isoformat()} "
                f"(alert threshold: {threshold} days, timezone: {tz_name})."
            )
            action = rule.recommended_action or f"Prioritize completing {rule.deadline_name} before {due_date.isoformat()}."
            recommended_actions.append(action)
            compliance_findings.append(
                {
                    "code": "DEADLINE_DUE_SOON",
                    "severity": "MEDIUM",
                    "deadline_id": rule.rule_id,
                    "due_date": due_date.isoformat(),
                    "remaining_days": remaining_days,
                    "message": dl_explanation,
                }
            )
        else:
            dl_status = "UPCOMING"
            remaining_days = delta_days
            overdue_days = 0
            dl_explanation = (
                f"{rule.deadline_name} is due on {due_date.isoformat()} ({remaining_days} day(s) remaining) "
                f"computed as {rule.offset_days} {rule.calculation_method.lower().replace('_', ' ')} from "
                f"{rule.trigger_event} ({trigger_date.isoformat()}, {tz_name})."
            )
            action = rule.recommended_action

        deadline_records.append(
            DeadlineRecord(
                deadline_id=rule.rule_id,
                deadline_name=rule.deadline_name,
                stage=rule.stage,
                trigger_event=rule.trigger_event,
                trigger_date=trigger_iso,
                due_date=due_date.isoformat(),
                calculation_method=rule.calculation_method,
                offset_value=rule.offset_days,
                rule_id=rule.rule_id,
                rule_version=rule.rule_version,
                rule_effective_date=rule.effective_date,
                rule_provenance=rules.provenance,
                status=dl_status,
                completed_at=completed_iso,
                remaining_days=remaining_days,
                overdue_days=overdue_days,
                timezone=tz_name,
                explanation=dl_explanation,
                recommended_action=action,
                calculation_inputs={
                    "trigger_field": rule.trigger_field,
                    "trigger_source": trigger_source,
                    "trigger_local_date": trigger_date.isoformat(),
                    "reference_date": ref_date.isoformat(),
                    "due_soon_threshold_days": threshold,
                    "holidays_count": len(holiday_dates),
                    "weekend_days": sorted(weekend_set),
                    **({"completed_source": completed_source} if completed_source else {}),
                },
            )
        )

    serialized_deadlines = [d.model_dump(mode="python") for d in deadline_records]
    upcoming = [d for d in serialized_deadlines if d["status"] in ("UPCOMING", "DUE_SOON")]
    overdue = [d for d in serialized_deadlines if d["status"] == "OVERDUE"]
    due_soon = [d for d in serialized_deadlines if d["status"] == "DUE_SOON"]
    completed = [d for d in serialized_deadlines if d["status"] == "COMPLETED"]
    unable = [d for d in serialized_deadlines if d["status"] == "UNABLE_TO_CALCULATE"]

    if not matched_applicable_rule and elig_status == "ALTERNATIVE_PATHWAY":
        missing_info.append(f"Configured deadline rules for alternative pathway '{selected_pathway}'")
        compliance_findings.append(
            {
                "code": "NO_ALTERNATIVE_PATHWAY_DEADLINE_RULES",
                "severity": "WARNING",
                "message": f"No deadline rules in ruleset '{rules.ruleset_id}' matched alternative pathway '{selected_pathway}'.",
            }
        )
        recommended_actions.append(
            f"Configure deadline rules for alternative pathway '{selected_pathway}' or track manually."
        )

    if overdue:
        overall_status: Literal[
            "COMPLETED",
            "NEEDS_ATTENTION",
            "OVERDUE",
            "UNABLE_TO_CALCULATE",
            "NEEDS_REVIEW",
        ] = "OVERDUE"
        review_required = True
        summary_explanation = (
            f"{len(overdue)} compliance deadline(s) are OVERDUE under pathway '{selected_pathway}' "
            f"({len(upcoming)} upcoming, {len(completed)} completed)."
        )
    elif unable or (not matched_applicable_rule and elig_status == "ALTERNATIVE_PATHWAY"):
        overall_status = "UNABLE_TO_CALCULATE"
        review_required = True
        summary_explanation = (
            f"Unable to calculate all applicable deadlines for pathway '{selected_pathway}': "
            + ("; ".join(missing_info) if missing_info else "missing required rule or trigger date inputs.")
        )
    elif due_soon:
        overall_status = "NEEDS_ATTENTION"
        review_required = True
        summary_explanation = (
            f"{len(due_soon)} compliance deadline(s) are DUE_SOON under pathway '{selected_pathway}' "
            f"({len(upcoming)} upcoming total, {len(completed)} completed)."
        )
    else:
        overall_status = "COMPLETED"
        review_required = False
        if elig_status == "INELIGIBLE":
            summary_explanation = (
                f"PY-07 determined dispute is INELIGIBLE for Federal IDR ({selected_pathway}); "
                "Federal IDR statutory deadlines are not applicable."
            )
        else:
            summary_explanation = (
                f"Evaluated {len(serialized_deadlines)} configured deadline rule(s) for pathway '{selected_pathway}': "
                f"{len(upcoming)} upcoming, {len(completed)} completed, 0 overdue."
            )

    result = DeadlineComplianceResult(
        status=overall_status,
        review_required=review_required,
        dispute_id=dispute_id,
        claim_id=claim_id,
        selected_pathway=selected_pathway,
        eligibility_reference=eligibility_ref,
        deadlines=serialized_deadlines,
        upcoming_deadlines=upcoming,
        overdue_deadlines=overdue,
        completed_deadlines=completed,
        compliance_findings=compliance_findings,
        missing_information=list(dict.fromkeys(missing_info)),
        rule_references=rule_references,
        explanation=summary_explanation,
        recommended_actions=list(dict.fromkeys(recommended_actions)),
        upstream_references=upstream_refs,
        executed_at=executed_iso,
        metadata={
            "ruleset_id": rules.ruleset_id,
            "ruleset_version": rules.ruleset_version,
            "effective_date": rules.effective_date,
            "expiration_date": rules.expiration_date,
            "approval_status": norm_approval,
            "configuration_status": dl_config_status,
            "rule_provenance": rules.provenance,
            "timezone": tz_name,
            "reference_date": ref_date.isoformat(),
            "reference_timestamp": ref_iso,
            "due_soon_count": len(due_soon),
        },
        configuration_governance=py08_governance,
    )
    return decimal_safe_json_value(result.model_dump(mode="python"))  # type: ignore[return-value]
