"""Deterministic PY-07 rule evaluation and conservative status aggregation."""

from __future__ import annotations

from datetime import date, datetime

from .rules import default_config, evaluate_condition, select_rules
from .schemas import (
    AssessmentStatus,
    DisputeContext,
    EligibilityAssessmentRequest,
    EligibilityAssessmentResponse,
    EligibilityFinding,
    FactAvailability,
    PY07Config,
    RuleEvaluationResult,
    RuleResultStatus,
)


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _all_fact_paths(context: DisputeContext):
    for group in ("service", "negotiation", "provider", "payer", "plan", "jurisdiction", "other"):
        for name, fact in getattr(context, group).items():
            yield f"{group}.{name}", fact


def _context_conflict_findings(request: EligibilityAssessmentRequest) -> list[EligibilityFinding]:
    """Surface explicitly supplied conflicts, independently of selected rules."""
    findings = [EligibilityFinding(
        code="material_fact_conflict", status=AssessmentStatus.CONFLICT,
        explanation=(f"Conflicting values supplied for {conflict.fact_path}. "
                     f"{conflict.explanation}").strip(),
        evidence_references=list(conflict.evidence_refs),
    ) for conflict in request.context.conflicts]
    for path, fact in _all_fact_paths(request.context):
        if fact.availability == FactAvailability.CONFLICT:
            findings.append(EligibilityFinding(
                code="material_fact_conflict", status=AssessmentStatus.CONFLICT,
                explanation=(f"Conflicting fact: {path}. {fact.reason or ''}").strip(),
                evidence_references=list(fact.evidence_refs),
            ))
    return findings


def _context_evidence_references(request: EligibilityAssessmentRequest) -> list[str]:
    """References are opaque identifiers, not verified external evidence."""
    refs = list(request.evidence_references)
    refs.extend(ref for _, fact in _all_fact_paths(request.context) for ref in fact.evidence_refs)
    refs.extend(ref for conflict in request.context.conflicts for ref in conflict.evidence_refs)
    return _dedupe(refs)


def _evaluate_rule(request: EligibilityAssessmentRequest, rule) -> RuleEvaluationResult:
    missing: list[str] = []
    conflicts: list[str] = []
    references: list[str] = []
    required = list(dict.fromkeys(rule.required_facts + [c.fact_path for c in rule.evaluation.conditions]))

    # A specified jurisdiction or effective interval may need facts not present in a rule
    # condition. Missing context makes applicability unknown, not false.
    if rule.jurisdiction:
        jurisdiction_fact = request.context.fact("jurisdiction.state")
        if jurisdiction_fact is None or jurisdiction_fact.availability == FactAvailability.MISSING:
            missing.append("jurisdiction.state")
        elif jurisdiction_fact.availability == FactAvailability.CONFLICT:
            conflicts.append("jurisdiction.state")
        elif str(jurisdiction_fact.value).casefold() != rule.jurisdiction.casefold():
            return RuleEvaluationResult(
                rule_id=rule.rule_id, rule_version=rule.rule_version,
                source_reference=rule.source_reference, status=RuleResultStatus.UNKNOWN,
                explanation="Rule jurisdiction does not match the supplied jurisdiction.",
                fact_paths=["jurisdiction.state"],
                evidence_references=jurisdiction_fact.evidence_refs,
                missing_information=[], conflicting_information=[],
                human_review_required=True,
            )
        else:
            references.extend(jurisdiction_fact.evidence_refs)

    if rule.effective_from or rule.effective_to:
        date_fact = request.context.fact(rule.applicable_date_basis)
        if date_fact is None or date_fact.availability == FactAvailability.MISSING:
            missing.append(rule.applicable_date_basis)
        elif date_fact.availability == FactAvailability.CONFLICT:
            conflicts.append(rule.applicable_date_basis)
        else:
            raw = date_fact.value
            if isinstance(raw, datetime):
                raw = raw.date()
            if isinstance(raw, str):
                try:
                    raw = date.fromisoformat(raw)
                except ValueError:
                    raw = None
            if not isinstance(raw, date):
                missing.append(rule.applicable_date_basis)
            elif (rule.effective_from and raw < rule.effective_from) or (rule.effective_to and raw > rule.effective_to):
                return RuleEvaluationResult(
                    rule_id=rule.rule_id, rule_version=rule.rule_version,
                    source_reference=rule.source_reference, status=RuleResultStatus.UNKNOWN,
                    explanation="Rule is outside its configured effective interval for the supplied date.",
                    fact_paths=[rule.applicable_date_basis],
                    evidence_references=date_fact.evidence_refs,
                    human_review_required=True,
                )
            else:
                references.extend(date_fact.evidence_refs)

    for fact_path in required:
        fact = request.context.fact(fact_path)
        if fact is None or fact.availability == FactAvailability.MISSING:
            missing.append(fact_path)
        elif fact.availability == FactAvailability.CONFLICT:
            conflicts.append(fact_path)
        else:
            references.extend(fact.evidence_refs)

    condition_results: list[RuleResultStatus] = []
    explanations: list[str] = []
    for condition in rule.evaluation.conditions:
        result, explanation, refs = evaluate_condition(request, condition)
        references.extend(refs)
        # An evaluator that cannot return a decision must never count as satisfied.
        condition_results.append(result if result is not None else RuleResultStatus.UNKNOWN)
        if explanation:
            explanations.append(explanation)

    # Explicit conflicts dominate, then incomplete facts, then a known failed criterion.
    if conflicts or RuleResultStatus.CONFLICT in condition_results:
        status = RuleResultStatus.CONFLICT
        explanations.insert(0, "Material facts conflict; no eligibility conclusion is made.")
    elif missing or any(result == RuleResultStatus.UNKNOWN for result in condition_results):
        status = RuleResultStatus.UNKNOWN
        explanations.insert(0, "Required facts or rule applicability are unavailable.")
    elif RuleResultStatus.FAIL in condition_results:
        status = RuleResultStatus.FAIL
        explanations.insert(0, "At least one configured criterion was explicitly not satisfied.")
    else:
        status = RuleResultStatus.PASS
        explanations.insert(0, "All configured conditions were satisfied.")

    return RuleEvaluationResult(
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        source_reference=rule.source_reference,
        status=status,
        explanation=" ".join(_dedupe(explanations)),
        fact_paths=required,
        evidence_references=_dedupe(references),
        missing_information=_dedupe(missing),
        conflicting_information=_dedupe(conflicts),
        human_review_required=rule.evaluation.human_review_required or status != RuleResultStatus.PASS,
    )


def assess_eligibility(
    request: EligibilityAssessmentRequest, config: PY07Config | None = None
) -> EligibilityAssessmentResponse:
    config = config or default_config()
    active_rules, ignored_rules = select_rules(request, config)
    evaluations = [_evaluate_rule(request, rule) for rule in active_rules]
    return aggregate_results(request, config, evaluations, ignored_rules)


def aggregate_results(request, config, evaluations, ignored_rules=()) -> EligibilityAssessmentResponse:
    """Aggregate complete rule findings without dropping unknown, failed, or conflicting results."""
    conflicts = [conflict.fact_path for conflict in request.context.conflicts]
    conflicts.extend(path for path, fact in _all_fact_paths(request.context)
                     if fact.availability == FactAvailability.CONFLICT)
    conflicts.extend(path for result in evaluations for path in result.conflicting_information)
    missing = [path for result in evaluations for path in result.missing_information]
    evidence_refs = _context_evidence_references(request)
    evidence_refs.extend(ref for result in evaluations for ref in result.evidence_references)

    if conflicts:
        status = AssessmentStatus.CONFLICT
    elif not evaluations:
        status = AssessmentStatus.UNKNOWN
    elif any(result.status == RuleResultStatus.CONFLICT for result in evaluations):
        status = AssessmentStatus.CONFLICT
    elif any(result.status == RuleResultStatus.UNKNOWN for result in evaluations):
        status = AssessmentStatus.UNKNOWN
    elif any(result.status == RuleResultStatus.FAIL for result in evaluations):
        status = AssessmentStatus.FAIL
    else:
        status = AssessmentStatus.PASS

    findings = [
        EligibilityFinding(
            code=f"rule_{evaluation.status.value.casefold()}",
            status=AssessmentStatus(evaluation.status.value),
            explanation=evaluation.explanation,
            rule_id=evaluation.rule_id,
            evidence_references=evaluation.evidence_references,
        )
        for evaluation in evaluations
    ]
    findings.extend(_context_conflict_findings(request))
    if not evaluations:
        findings.append(EligibilityFinding(
            code="no_applicable_approved_rules", status=AssessmentStatus.UNKNOWN,
            explanation=("No applicable approved production rules are configured. "
                         "No Federal IDR eligibility conclusion can be made."),
        ))

    review_codes: list[str] = []
    if status != AssessmentStatus.PASS:
        review_codes.append(f"assessment_{status.value.casefold()}")
    if not evaluations:
        review_codes.append("no_applicable_approved_rule")
    if ignored_rules:
        review_codes.append("unapproved_or_disabled_rules_ignored")
    if conflicts:
        review_codes.append("material_fact_conflict")
    if missing:
        review_codes.append("required_information_missing")

    # PY-05 is context only: its result cannot add, remove, or alter a rule finding.
    return EligibilityAssessmentResponse(
        dispute_id=request.dispute_id,
        assessment_id=request.assessment_id,
        correlation_id=request.correlation_id,
        assessment_status=status,
        potential_federal_idr_eligibility=(
            True if status == AssessmentStatus.PASS else
            False if status == AssessmentStatus.FAIL else None
        ),
        human_review_required=(status != AssessmentStatus.PASS or any(r.human_review_required for r in evaluations)),
        findings=findings,
        rule_evaluations=evaluations,
        rule_references=_dedupe([f"{r.rule_id}@{r.rule_version}: {r.source_reference}" for r in evaluations]),
        evidence_references=_dedupe(evidence_refs),
        missing_information=_dedupe(missing),
        conflicting_information=_dedupe(conflicts),
        review_reason_codes=_dedupe(review_codes),
        ruleset_version=config.ruleset_version,
    )
