"""Pure readiness assessment and explainable corrective-action planning."""
from __future__ import annotations

from collections import Counter
from datetime import timezone
from typing import Any

from ...services.rule_configuration_service import (
    build_agent_configuration_governance,
)
from .rules import active_rules
from .schemas import (ApprovalStatus, CorrectiveAction, Dimension, DimensionAssessment,
                      DimensionStatus, EvidenceStatus, FindingSeverity, PY16Request,
                      PY16Response, PY16Config, ReadinessFinding, ReadinessStatus,
                      UpstreamAgentStatus)


_AGENT_FIELDS = (
    ("PY-05", "py05_qpa_result", Dimension.QPA),
    ("PY-07", "py07_eligibility_result", Dimension.ELIGIBILITY),
    ("PY-08", "py08_deadline_result", Dimension.DEADLINE),
    ("PY-11", "py11_batching_result", Dimension.BATCHING),
    ("PY-12", "py12_financial_result", Dimension.FINANCIAL),
    ("PY-13", "py13_triage_result", Dimension.TRIAGE),
    ("PY-15", "py15_negotiation_result", Dimension.NEGOTIATION),
)


def _refs(model: Any) -> list[str]:
    if model is None:
        return []
    names = ("evidence_refs", "evidence_references", "source_references", "rule_references")
    values: list[str] = []
    for name in names:
        values.extend(str(value) for value in (getattr(model, name, []) or []) if value)
    for attr in ("findings", "deadline_results", "applied_rules", "scenarios", "recommended_actions"):
        for item in getattr(model, attr, []) or []:
            for name in ("source_reference", "evidence_references", "source_references"):
                value = getattr(item, name, None)
                if isinstance(value, str) and value:
                    values.append(value)
                elif value:
                    values.extend(str(v) for v in value if v)
    return list(dict.fromkeys(values))


def _add(findings, dimensions, dimension, status, agent, source_status, explanation,
         missing=(), conflicts=(), review=False, refs=(), severity=None,
         action=None, why=None):
    item = DimensionAssessment(dimension=dimension, status=status, source_agent=agent,
        source_status=source_status, explanation=explanation, source_references=list(refs),
        missing_information=list(dict.fromkeys(str(x) for x in missing if x)),
        conflicts=list(dict.fromkeys(str(x) for x in conflicts if x)), human_review_required=review)
    dimensions.append(item)
    if status not in {DimensionStatus.PASS, DimensionStatus.NOT_APPLICABLE} or review:
        description = explanation
        corrective = action or ("Review and resolve the reported readiness issue." if review else
                                "Provide or correct the missing information before progression.")
        findings.append(ReadinessFinding(
            finding_id=f"PY16-{dimension.value}-{len(findings)+1:03d}", dimension=dimension,
            severity=severity or FindingSeverity.HIGH,
            description=description, source_agent=agent, source_status=source_status,
            why_it_matters=why or f"{dimension.value} is {status.value.lower()} under the supplied agent result or readiness policy.",
            corrective_action=corrective, human_review_required=review or status in {DimensionStatus.CONFLICT, DimensionStatus.FAIL},
            source_references=list(refs)))
    return item


def _status_value(value):
    return value.value if hasattr(value, "value") else str(value)


def _combine(statuses):
    """Adverse details cannot be hidden by a passing summary."""
    for status in (DimensionStatus.CONFLICT, DimensionStatus.FAIL, DimensionStatus.UNKNOWN,
                   DimensionStatus.REQUIRES_REVIEW):
        if status in statuses:
            return status
    return DimensionStatus.PASS


def aggregate_status(dimensions, required, critical, policy_available, governed_exempt_dimensions=frozenset()):
    """Readiness precedence, independent of source-agent status vocabulary."""
    relevant = [d for d in dimensions if d.dimension in required]
    if any(d.dimension in critical and d.status in {DimensionStatus.FAIL, DimensionStatus.CONFLICT} for d in relevant):
        return ReadinessStatus.BLOCKED
    if any(d.status == DimensionStatus.CONFLICT for d in relevant):
        return ReadinessStatus.CONFLICT
    if any(d.status == DimensionStatus.FAIL for d in relevant):
        return ReadinessStatus.NOT_READY
    if (not policy_available or not required or set(required) - {d.dimension for d in relevant}
            or any(
                d.status == DimensionStatus.UNKNOWN
                or (d.status == DimensionStatus.NOT_APPLICABLE and d.dimension not in governed_exempt_dimensions)
                for d in relevant
            )):
        return ReadinessStatus.UNKNOWN
    if any(
        (d.human_review_required or d.status == DimensionStatus.REQUIRES_REVIEW)
        and not (d.status == DimensionStatus.NOT_APPLICABLE and d.dimension in governed_exempt_dimensions)
        for d in relevant
    ):
        return ReadinessStatus.READY_FOR_HUMAN_REVIEW
    return ReadinessStatus.READY_FOR_NEXT_STAGE


def _detail_checks(context, dim, request, status, missing, conflicts, review):
    """Check retained source details without recalculating another agent's rules."""
    statuses = [status]
    validation_errors = getattr(context, "validation_errors", [])
    missing.extend(f"validation_error:{e}" for e in validation_errors)
    for name in ("review_reason_codes", "human_review_reasons", "escalation_reasons"):
        review |= bool(getattr(context, name, []))

    if dim in {Dimension.QPA, Dimension.ELIGIBILITY}:
        items = list(context.findings)
        if dim == Dimension.ELIGIBILITY:
            items.extend(context.rule_evaluations)
            expected = True if context.assessment_status == "PASS" else False if context.assessment_status == "FAIL" else None
            if context.potential_federal_idr_eligibility is not expected:
                if context.potential_federal_idr_eligibility is None:
                    missing.append("potential_federal_idr_eligibility")
                else:
                    conflicts.append("eligibility_summary_contradiction")
        for item in items:
            detail = _status_value(item.status).upper()
            label = getattr(item, "code", getattr(item, "rule_id", "finding"))
            missing.extend(getattr(item, "missing_information", []))
            conflicts.extend(getattr(item, "conflicting_information", []))
            review |= bool(getattr(item, "human_review_required", False))
            if detail == "CONFLICT":
                conflicts.append(label)
            elif detail == "UNKNOWN":
                missing.append(label)
            elif detail == "FAIL":
                if dim == Dimension.ELIGIBILITY and context.assessment_status == "PASS":
                    conflicts.append(f"eligibility_finding_contradiction:{label}")
                else:
                    statuses.append(DimensionStatus.FAIL)
        if dim == Dimension.QPA and context.status == "pass" and context.validated_qpa is None:
            missing.append("validated_qpa")

    elif dim == Dimension.DEADLINE:
        missing.extend(map(str, context.invalid_event_information))
        review |= bool(context.compliance_risk_flags)
        for item in context.deadline_results:
            missing.extend(map(str, (*item.missing_events, *item.invalid_events)))
            conflicts.extend(map(str, item.conflicting_events))
            review |= item.human_review_required or bool(item.review_reason_codes)
            # Compare retained facts only. No legal window/calendar is calculated.
            if item.status != "NOT_APPLICABLE":
                if item.calculated_due_date is None:
                    missing.append("calculated_due_date")
                else:
                    assessment_date = request.assessment_timestamp.date()
                    if item.status in {"ON_TRACK", "APPROACHING"} and item.calculated_due_date < assessment_date:
                        conflicts.append(f"{item.status.lower()}_with_past_due_date")
                    elif item.status == "OVERDUE" and item.calculated_due_date >= assessment_date:
                        conflicts.append("overdue_with_unelapsed_due_date")
                    elif item.status == "DUE" and item.calculated_due_date != assessment_date:
                        conflicts.append("due_status_date_mismatch")
            if item.days_overdue is not None and item.days_overdue > 0:
                if item.status == "ON_TRACK":
                    conflicts.append("on_track_with_overdue_days")
                else:
                    statuses.append(DimensionStatus.FAIL)
            if item.days_remaining is not None and item.days_remaining < 0 and item.status == "ON_TRACK":
                conflicts.append("on_track_with_negative_days_remaining")
            if item.days_overdue is not None and item.days_overdue < 0:
                conflicts.append("negative_days_overdue")
            if item.days_overdue and item.days_remaining is not None and item.days_remaining >= 0:
                conflicts.append("contradictory_deadline_day_counts")
            if item.trigger_date and item.calculated_due_date and item.calculated_due_date < item.trigger_date:
                conflicts.append("due_date_precedes_trigger")

    elif dim == Dimension.BATCHING:
        nested = list(context.unassigned_line_items)
        assigned = []
        if any(n > 1 for n in Counter(g.group_id for g in context.proposed_groups).values()):
            conflicts.append("duplicate_batch_group_identity")
        for group in context.proposed_groups:
            assigned.extend(group.included_line_item_ids)
            review |= group.human_review_required or bool(group.warnings or group.exclusions)
            count = group.line_count_validation
            nested.extend([count, *group.compatibility_results])
            if (count.actual_count != len(group.included_line_item_ids) or count.minimum_count > count.maximum_count
                    or not count.minimum_count <= count.actual_count <= count.maximum_count):
                conflicts.append(f"inconsistent_group_count:{group.group_id}")
            if not group.included_line_item_ids:
                missing.append(f"empty_batch_group:{group.group_id}")
        unassigned = [item.line_item_id for item in context.unassigned_line_items]
        if any(n > 1 for n in Counter(assigned + unassigned).values()):
            conflicts.append("duplicate_or_conflicting_batch_membership")
        for item in nested:
            detail = _status_value(item.status)
            if detail == "CONFLICT":
                conflicts.append(getattr(item, "reason_code", "batch_member_conflict"))
            elif detail == "UNKNOWN":
                missing.append(getattr(item, "reason_code", "batch_member_unknown"))
            elif detail == "FAIL":
                statuses.append(DimensionStatus.FAIL)
            elif detail == "NEEDS_REVIEW":
                review = True
        review |= bool(context.unassigned_line_items)
        for item in context.duplicate_findings:
            if item.duplicate_type in {"CONFIRMED", "CONFLICTING_REPRESENTATION"}:
                conflicts.append(f"duplicate_membership:{item.duplicate_type}")
            else:
                review = True

    elif dim == Dimension.FINANCIAL:
        for item in context.scenarios:
            missing.extend(item.missing_information)
            detail = _status_value(item.status)
            if detail == "CONFLICT" or item.currency != context.currency:
                conflicts.append(f"financial_scenario:{item.scenario_id}")
            elif detail == "UNKNOWN":
                missing.append(f"financial_scenario:{item.scenario_id}")
            elif detail == "FAIL":
                statuses.append(DimensionStatus.FAIL)
            elif detail == "NEEDS_REVIEW":
                review = True

    elif dim == Dimension.TRIAGE:
        if context.priority_status != "CONFIGURED":
            if context.priority_status.upper() != "CONFLICT":
                missing.append(f"unsupported_or_unavailable_priority_status:{context.priority_status}")
        elif context.priority is None or context.overall_score is None:
            missing.append("configured_priority_or_score")
        for item in context.dimensions:
            missing.extend(item.missing_information)
            if item.category.upper() == "CONFLICT":
                conflicts.append(f"triage_dimension:{item.dimension}")
            elif item.category.upper() in {"UNKNOWN", "UNAVAILABLE"}:
                missing.append(f"triage_dimension:{item.dimension}")

    if conflicts:
        statuses.append(DimensionStatus.CONFLICT)
    if missing:
        statuses.append(DimensionStatus.UNKNOWN)
    if review:
        statuses.append(DimensionStatus.REQUIRES_REVIEW)
    return _combine(statuses), review or bool(missing or conflicts)


_MANDATORY_SAFETY_DIMENSIONS = frozenset({
    Dimension.ELIGIBILITY,
    Dimension.DEADLINE,
    Dimension.EVIDENCE,
    Dimension.APPROVAL,
})


def assess_readiness(
    request: PY16Request,
    config: PY16Config,
    *,
    _verified_outcome=None,
    _verified_evidence_refs: frozenset[str] | None = None,
    _governed_exemptions: dict[Dimension, str] | None = None,
) -> PY16Response:
    exempt_map = {
        dim: ref for dim, ref in (_governed_exemptions or {}).items()
        if dim not in _MANDATORY_SAFETY_DIMENSIONS
    }
    # Readiness policy date windows use the canonical UTC assessment date.
    as_of_date = request.assessment_timestamp.astimezone(timezone.utc).date()
    rules = [
        r for r in active_rules(config, as_of=as_of_date)
        if r.approved_at is None or r.approved_at <= request.assessment_timestamp
    ]
    rule = rules[0] if len(rules) == 1 else None
    dimensions: list[DimensionAssessment] = []
    findings: list[ReadinessFinding] = []
    agent_statuses: list[UpstreamAgentStatus] = []
    missing_requirements: list[str] = []
    conflicts: list[str] = []
    review_requirements: list[str] = []
    pending_approvals: list[str] = []

    if len(rules) != 1:
        text = "No single active approved readiness rule is available; production readiness is undetermined." if not rules else "Multiple active readiness rules conflict; the policy selection needs human resolution."
        findings.append(ReadinessFinding(finding_id="PY16-policy-001", dimension=Dimension.APPROVAL,
            severity=FindingSeverity.HIGH, description=text, source_agent="PY-16",
            source_status="NO_ACTIVE_RULE" if not rules else "MULTIPLE_ACTIVE_RULES",
            why_it_matters="A governed readiness policy must define what is required before a readiness status can be trusted.",
            corrective_action="Obtain approval for one applicable readiness rule." if not rules else "Resolve overlapping active readiness rules.",
            human_review_required=True))

    required = set(rule.required_dimensions if rule else list(Dimension))
    # No governed applicability resolver exists in Stage 2. Caller metadata is
    # retained for audit only and grants no exemption, including for approvals.
    contexts = {dim: getattr(request, field) for _, field, dim in _AGENT_FIELDS}

    for agent, field, dim in _AGENT_FIELDS:
        context = contexts[dim]
        if context is None:
            if dim in exempt_map:
                _add(
                    findings,
                    dimensions,
                    dim,
                    DimensionStatus.NOT_APPLICABLE,
                    agent,
                    "GOVERNED_EXEMPTION",
                    f"Dimension marked NOT_APPLICABLE by governed readiness policy exemption ({exempt_map[dim]}).",
                    review=False,
                )
                agent_statuses.append(UpstreamAgentStatus(agent=agent, status="NOT_APPLICABLE", present=False))
                continue
            source_status = "MISSING_RESULT"
            _add(findings, dimensions, dim, DimensionStatus.UNKNOWN, agent, source_status,
                 f"{agent} result was not supplied; absence is not treated as a pass.",
                 missing=[f"{agent}_result"], review=True,
                 action=f"Obtain or run {agent} assessment and provide its typed result.")
            missing_requirements.append(f"{agent} result")
            agent_statuses.append(UpstreamAgentStatus(agent=agent, status="MISSING", present=False))
            continue
        source_status = _status_value(
            getattr(context, "recommendation_status", None) if dim == Dimension.NEGOTIATION else
            getattr(context, "priority_status", None) if dim == Dimension.TRIAGE else
            getattr(context, "status", getattr(context, "assessment_status", getattr(context, "overall_assessment_status", getattr(context, "overall_status", "UNKNOWN"))))
        )
        assessment_id = getattr(context, "assessment_id", None)
        refs = _refs(context)
        agent_statuses.append(UpstreamAgentStatus(agent=agent, status=source_status, present=True,
            assessment_id=str(assessment_id) if assessment_id else None, source_references=refs))
        upstream_dispute_id = getattr(context, "dispute_id", None)
        if upstream_dispute_id is not None and upstream_dispute_id != request.dispute_id:
            conflict_text = f"{agent} dispute_id {upstream_dispute_id} does not match request dispute_id {request.dispute_id}."
            _add(findings, dimensions, dim, DimensionStatus.CONFLICT, agent, source_status,
                 conflict_text, conflicts=["dispute_id_mismatch"], review=True, refs=refs,
                 action="Reconcile case identifiers and supply a correctly correlated upstream result.")
            conflicts.append(conflict_text)
            review_requirements.append(f"{agent} case correlation requires human review")
            continue
        miss: list[str] = []
        conf: list[str] = []
        review = bool(getattr(context, "human_review_required", False))
        explanation = f"Supplied {agent} result reports {source_status}."
        status = DimensionStatus.UNKNOWN

        if dim == Dimension.QPA:
            status = {"pass": DimensionStatus.PASS, "fail": DimensionStatus.FAIL,
                      "conflict": DimensionStatus.CONFLICT, "unknown": DimensionStatus.UNKNOWN}.get(source_status.lower(), DimensionStatus.UNKNOWN)
            miss.extend(f.code for f in context.findings if f.status == "unknown")
            conf.extend(f.code for f in context.findings if f.status == "conflict")
            review |= status != DimensionStatus.PASS
            explanation += " QPA validation is limited to its supplied data-quality result."
        elif dim == Dimension.ELIGIBILITY:
            status = {"PASS": DimensionStatus.PASS, "FAIL": DimensionStatus.FAIL,
                      "UNKNOWN": DimensionStatus.UNKNOWN, "CONFLICT": DimensionStatus.CONFLICT}.get(source_status, DimensionStatus.UNKNOWN)
            miss.extend(context.missing_information)
            conf.extend(context.conflicting_information)
            review |= context.human_review_required or status in {DimensionStatus.UNKNOWN, DimensionStatus.CONFLICT}
            explanation += " PY-16 carries forward the candidate screening status and makes no eligibility determination."
        elif dim == Dimension.DEADLINE:
            deadline_statuses = {_status_value(item.status) for item in context.deadline_results}
            conf.extend(map(str, context.conflicting_event_information))
            miss.extend(map(str, context.missing_event_information))
            if "CONFLICT" in deadline_statuses or source_status == "CONFLICT":
                status = DimensionStatus.CONFLICT
            elif "OVERDUE" in deadline_statuses:
                status = DimensionStatus.FAIL
            elif "UNKNOWN" in deadline_statuses or source_status == "UNKNOWN" or not context.deadline_results:
                status = DimensionStatus.UNKNOWN
            elif any(s in {"APPROACHING", "DUE"} for s in deadline_statuses) or source_status == "RISK":
                status = DimensionStatus.REQUIRES_REVIEW
            elif all(s == "NOT_APPLICABLE" for s in deadline_statuses):
                status = DimensionStatus.UNKNOWN
            else:
                status = DimensionStatus.PASS if source_status == "ON_TRACK" else DimensionStatus.UNKNOWN
            review |= context.human_review_required or status in {DimensionStatus.FAIL, DimensionStatus.CONFLICT, DimensionStatus.REQUIRES_REVIEW, DimensionStatus.UNKNOWN}
            explanations = [item.calculation_explanation for item in context.deadline_results if item.calculation_explanation]
            explanation += " PY-08 deadline results and explanations are preserved; PY-16 does not recalculate deadlines."
            if explanations:
                explanation += " Supplied explanations: " + " | ".join(explanations)
        elif dim == Dimension.BATCHING:
            conf.extend(f.code for f in context.conflict_findings)
            if source_status == "CONFLICT" or context.conflict_findings:
                status = DimensionStatus.CONFLICT
            elif source_status == "FAIL" or context.incompatibility_findings or any(x.status.value == "FAIL" for x in context.unassigned_line_items):
                status = DimensionStatus.FAIL
            elif source_status == "UNKNOWN" or source_status == "NEEDS_REVIEW" or context.missing_information:
                status = DimensionStatus.UNKNOWN if source_status == "UNKNOWN" else DimensionStatus.REQUIRES_REVIEW
                miss.extend(context.missing_information)
            else:
                status = DimensionStatus.PASS if source_status == "PASS" else DimensionStatus.UNKNOWN
            review |= context.human_review_required or status != DimensionStatus.PASS
            explanation += " Proposed groups remain proposals, not submission authorization."
            if context.conflict_findings or context.incompatibility_findings:
                explanation += " Reported grouping issues: " + " | ".join(
                    [x.explanation for x in context.conflict_findings] + [x.explanation for x in context.incompatibility_findings])
        elif dim == Dimension.FINANCIAL:
            miss.extend(context.missing_information)
            conf.extend(getattr(context, "conflict_codes", []) or [])
            if not conf:
                conf.extend(w for w in context.warnings if "conflict" in w.lower() or "reconcil" in w.lower())
            if source_status == "CONFLICT" or conf:
                status = DimensionStatus.CONFLICT
            elif source_status == "FAIL":
                status = DimensionStatus.FAIL
            elif source_status == "UNKNOWN" or miss or context.status.value == "NEEDS_REVIEW":
                status = DimensionStatus.UNKNOWN if source_status == "UNKNOWN" else DimensionStatus.REQUIRES_REVIEW
            else:
                status = DimensionStatus.PASS if source_status == "PASS" else DimensionStatus.UNKNOWN
            review |= context.human_review_required or status != DimensionStatus.PASS
            explanation += f" Currency {context.currency} and supplied scenario amounts remain in the original PY-12 result."
        elif dim == Dimension.TRIAGE:
            miss.extend(context.missing_information)
            if context.priority_status in {"CONFLICT", "conflict"}: status = DimensionStatus.CONFLICT
            elif context.priority_status in {"UNKNOWN", "UNCONFIGURED", "VALIDATION_ERROR"}: status = DimensionStatus.UNKNOWN
            elif context.escalation_required or context.human_review_required: status = DimensionStatus.REQUIRES_REVIEW
            else: status = DimensionStatus.PASS
            review |= context.human_review_required or context.escalation_required
            explanation += " Priority and score are reported without recalculation."
            if context.escalation_reasons:
                explanation += " Escalation reasons: " + "; ".join(context.escalation_reasons)
            if context.recommended_actions:
                explanation += " PY-13 suggested actions: " + "; ".join(x.description for x in context.recommended_actions)
        elif dim == Dimension.NEGOTIATION:
            miss.extend(context.missing_information)
            if _verified_outcome is not None:
                refs = list(dict.fromkeys([*refs, *_verified_outcome.evidence_references]))
                source_status = f"OUTCOME:{_verified_outcome.outcome}"
                if _verified_outcome.status == "CONFLICT":
                    status = DimensionStatus.CONFLICT
                    conf.extend(_verified_outcome.conflicts)
                    review = True
                elif _verified_outcome.status == "INCOMPLETE":
                    status = DimensionStatus.UNKNOWN
                    miss.extend(_verified_outcome.missing_information)
                    review = True
                elif _verified_outcome.status == "REQUIRES_REVIEW" or context.escalation_required or context.escalation_reasons:
                    status = DimensionStatus.REQUIRES_REVIEW
                    miss.extend(_verified_outcome.missing_information)
                    review = True
                else:
                    status = DimensionStatus.PASS
                    review = False
                explanation += f" {_verified_outcome.explanation}"
            else:
                status = DimensionStatus.REQUIRES_REVIEW
                review = True
                # Strategy approval is not negotiation completion. PY-15 deliberately
                # never approves its legacy assessment; protected outcomes are separate.
                explanation += " negotiation_completion is not established by this strategy response; a trusted protected outcome contract is not integrated. No settlement is approved here."
                missing_requirements.append("PY-15: negotiation_completion_unverified")
            if context.escalation_reasons:
                explanation += " Escalation reasons: " + "; ".join(context.escalation_reasons)
            if context.next_actions:
                explanation += " PY-15 next actions: " + "; ".join(context.next_actions)
        if dim == Dimension.NEGOTIATION and _verified_outcome is not None:
            validation_errors = getattr(context, "validation_errors", [])
            if validation_errors:
                miss.extend(f"validation_error:{e}" for e in validation_errors)
                status = DimensionStatus.UNKNOWN
                review = True
        else:
            status, review = _detail_checks(context, dim, request, status, miss, conf, review)
        if dim in exempt_map and status not in {DimensionStatus.FAIL, DimensionStatus.CONFLICT}:
            status = DimensionStatus.NOT_APPLICABLE
            review = False
            miss.clear()
            missing_requirements = [
                m for m in missing_requirements
                if not m.startswith(f"{agent}:") and m != "PY-15: negotiation_completion_unverified"
            ]
            explanation = f"Dimension marked NOT_APPLICABLE by governed readiness policy exemption ({exempt_map[dim]})."
        explanation += f" Readiness dimension: {status.value}."
        if conf:
            explanation += " Conflicts: " + "; ".join(dict.fromkeys(conf)) + "."
        if miss:
            explanation += " Missing or invalid: " + "; ".join(dict.fromkeys(miss)) + "."
        _add(findings, dimensions, dim, status, agent, source_status, explanation,
             missing=miss, conflicts=conf, review=review, refs=refs,
             action=("Resolve the supplied conflict with the owning agent or reviewer." if status == DimensionStatus.CONFLICT else
                     "; ".join(x.description for x in context.recommended_actions) if dim == Dimension.TRIAGE and context.recommended_actions else
                     "; ".join(context.next_actions) if dim == Dimension.NEGOTIATION and context.next_actions else None))
        missing_requirements.extend(f"{agent}: {x}" for x in miss)
        conflicts.extend(f"{agent}: {x}" for x in conf)
        if review:
            review_requirements.append(f"{agent} result requires human review")

    evidence_missing = []
    evidence_conflicts = []
    evidence_unavailable = []
    evidence_unverified = []
    for item in request.evidence:
        if item.status == EvidenceStatus.CONFLICT:
            evidence_conflicts.append(item.evidence_type)
        elif item.status == EvidenceStatus.UNAVAILABLE:
            evidence_unavailable.append(item.evidence_type)
        elif not item.reference:
            evidence_missing.append(f"reference:{item.evidence_type}")
        elif _verified_evidence_refs is not None and item.reference not in _verified_evidence_refs:
            evidence_unverified.append(f"unverified:{item.evidence_type}:{item.reference}")
    required_evidence = rule.required_evidence_types if rule else []
    supplied_types = {item.evidence_type for item in request.evidence}
    evidence_missing.extend(f"required:{kind}" for kind in required_evidence if kind not in supplied_types)
    if evidence_conflicts:
        evidence_status = DimensionStatus.CONFLICT
    elif evidence_missing:
        evidence_status = DimensionStatus.FAIL
    elif evidence_unverified:
        evidence_status = DimensionStatus.UNKNOWN
    elif evidence_unavailable:
        evidence_status = DimensionStatus.REQUIRES_REVIEW
    elif request.evidence:
        evidence_status = DimensionStatus.PASS
    else:
        evidence_status = DimensionStatus.UNKNOWN
    refs = [item.reference for item in request.evidence if item.reference]
    evidence_explanation = (
        "Evidence completeness is verified against canonical visibility and trusted evidence authority."
        if _verified_evidence_refs is not None and evidence_status == DimensionStatus.PASS
        else "Evidence completeness is assessed only from supplied evidence records and configured required evidence types; references are not verification."
    )
    _add(findings, dimensions, Dimension.EVIDENCE, evidence_status, "PY-16", evidence_status.value,
         evidence_explanation,
         missing=evidence_missing + evidence_unverified + evidence_unavailable, conflicts=evidence_conflicts,
         review=evidence_status != DimensionStatus.PASS, refs=refs,
         action="Provide missing evidence references or reconcile conflicting evidence records.")
    missing_requirements.extend(evidence_missing + evidence_unverified + evidence_unavailable)
    conflicts.extend(f"Evidence: {x}" for x in evidence_conflicts)
    if evidence_status != DimensionStatus.PASS:
        review_requirements.append("Evidence completeness requires human review")

    required_ids = set(rule.required_approval_ids if rule else [])
    required_approvals = [a for a in request.approvals if a.required or a.approval_id in required_ids]
    pending_approvals = [f"{a.approval_id}: {a.description} ({a.status.value})" for a in required_approvals if a.status != ApprovalStatus.APPROVED]
    supplied_ids = {a.approval_id for a in request.approvals}
    pending_approvals.extend(f"{approval_id}: required approval record missing (MISSING)"
                             for approval_id in sorted(required_ids - supplied_ids))
    unverified_approvals = [a.approval_id for a in required_approvals if a.status == ApprovalStatus.APPROVED]
    pending_approvals.extend(f"{identifier}: caller approval authority not verified" for identifier in unverified_approvals)
    approval_status = (DimensionStatus.CONFLICT if len(rules) > 1 else
                       DimensionStatus.UNKNOWN if not rules else
                       DimensionStatus.REQUIRES_REVIEW if pending_approvals else DimensionStatus.PASS)
    _add(findings, dimensions, Dimension.APPROVAL, approval_status, "PY-16", approval_status.value,
         "Required approvals are checked from explicitly supplied approval records; missing status is not approval.",
         missing=(pending_approvals + (["active_approved_readiness_rule"] if not rules else [])),
         conflicts=["multiple_active_readiness_rules"] if len(rules) > 1 else [],
         review=bool(pending_approvals) or len(rules) != 1,
         action="Obtain and record the required human approval before progression.")
    if pending_approvals:
        review_requirements.append("Required human approvals are pending or missing")
        if unverified_approvals:
            review_requirements.append("Caller-supplied approval authority is not verified; trusted verification is deferred")
        missing_requirements.extend(pending_approvals)

    # Stage 2 policies must retain all existing checklist dimensions.
    dimension_map = {item.dimension: item for item in dimensions}
    for dim in required:
        if dim not in dimension_map:
            _add(findings, dimensions, dim, DimensionStatus.UNKNOWN, "PY-16", "NOT_ASSESSED",
                 "Required readiness dimension was not assessed.", missing=[dim.value], review=True)
    if rule:
        for dim in rule.critical_blocker_dimensions:
            if dim in dimension_map and dimension_map[dim].status in {DimensionStatus.FAIL, DimensionStatus.CONFLICT}:
                for index, finding in enumerate(findings):
                    if finding.dimension == dim:
                        findings[index] = finding.model_copy(update={"severity": FindingSeverity.CRITICAL})

    blockers = [f.description for f in findings if f.severity == FindingSeverity.CRITICAL]
    applied_exempt_dims = {
        d.dimension for d in dimensions
        if d.dimension in exempt_map and d.status == DimensionStatus.NOT_APPLICABLE
    }
    overall = aggregate_status(
        dimensions,
        required,
        set(rule.critical_blocker_dimensions) if rule else set(),
        len(rules) == 1,
        governed_exempt_dimensions=applied_exempt_dims,
    )

    priority = {Dimension.DEADLINE: 2, Dimension.ELIGIBILITY: 3, Dimension.EVIDENCE: 3,
                Dimension.FINANCIAL: 4, Dimension.BATCHING: 4, Dimension.NEGOTIATION: 5,
                Dimension.APPROVAL: 5}
    actions = [CorrectiveAction(action_id=f"ACT-{i:03d}", priority=priority.get(f.dimension, 6),
                description=f.corrective_action, dimension=f.dimension, source_finding_id=f.finding_id,
                source_references=f.source_references, requires_human_review=f.human_review_required)
               for i, f in enumerate(findings, 1)]
    actions.sort(key=lambda a: (0 if a.dimension in (rule.critical_blocker_dimensions if rule else []) else 1,
                               a.priority, a.action_id))
    actions = [a.model_copy(update={"priority": i}) for i, a in enumerate(actions, 1)]
    source_refs = list(dict.fromkeys(ref for status in agent_statuses for ref in status.source_references))
    if overall == ReadinessStatus.READY_FOR_NEXT_STAGE:
        explanation = "Every dimension required by the single active approved readiness rule passed, with no pending mandatory approval or review requirement. This is readiness support, not submission authorization."
    else:
        explanation = f"Readiness is {overall.value} under deterministic precedence; unresolved findings and required actions are listed for review. No IDR submission is authorized."
    return PY16Response(
        dispute_id=request.dispute_id, assessment_id=request.assessment_id, correlation_id=request.correlation_id,
        assessment_timestamp=request.assessment_timestamp, overall_status=overall, overall_explanation=explanation,
        dimensions=dimensions, upstream_agent_statuses=agent_statuses, findings=findings,
        blockers=blockers, missing_requirements=list(dict.fromkeys(missing_requirements)),
        conflicts_and_exceptions=list(dict.fromkeys(conflicts)),
        human_review_requirements=list(dict.fromkeys(review_requirements)), pending_approvals=pending_approvals,
        recommended_corrective_actions=actions, ordered_action_plan=actions,
        evidence_completeness_summary=f"{len(request.evidence)} evidence record(s) supplied; references are not verified. Required types: {', '.join(rule.required_evidence_types) if rule else 'not configured'}.",
        source_agent_references=source_refs, rule_id=rule.rule_id if rule else None,
        rule_version=rule.rule_version if rule else None, rule_approval_status=rule.approval_status if rule else None,
        audit_inputs={"upstream_assessment_ids": {x.agent: x.assessment_id for x in agent_statuses},
                      "upstream_statuses": {x.agent: x.status for x in agent_statuses},
                      "upstream_results": {agent: getattr(request, field).model_dump(mode="json")
                                           for agent, field, _ in _AGENT_FIELDS if getattr(request, field) is not None},
                      "evidence": [item.model_dump(mode="json") for item in request.evidence],
                      "approvals": [item.model_dump(mode="json") for item in request.approvals],
                      "case_metadata": request.case_metadata,
                      "rule": rule.model_dump(mode="json") if rule else None,
                      "active_rule_count": len(rules),
                      "governed_exemptions": {k.value: v for k, v in exempt_map.items() if k in applied_exempt_dims}},
        ruleset_version=config.ruleset_version,
        software_version=config.software_version,
        configuration_governance=build_agent_configuration_governance(
            agent_id="PY-16",
            config_obj=config,
            selected_rule=rule,
            as_of=as_of_date,
            has_active_rules=len(rules) == 1,
            ignored_rule_ids=[r.rule_id for r in config.rules if r not in rules],
            conflict_detected=len(rules) > 1,
        ),
    )
