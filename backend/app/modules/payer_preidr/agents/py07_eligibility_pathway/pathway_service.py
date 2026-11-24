"""Deterministic candidate labels using supplied governed rules, never legal defaults."""
from copy import deepcopy

from pydantic import ValidationError

from .agent import run_py07
from .fact_normalizer import normalize_value
from .fact_schemas import EligibilityPreparationResult, PreparationIssue, PreparationScope
from .pathway_schemas import (
    CandidatePathway, CandidatePathwayFinding, PathwayScreeningConfig,
    PathwayScreeningResult, PY07PathwayResult,
)
from .rules import rule_is_executable
from .service import _evaluate_rule


PRODUCTION_PATHWAY_RULES = ()


def _validated(model, value):
    # Revalidate even mutated model instances, without serializer diagnostics that
    # could echo malformed source payloads before safe validation catches them.
    return model.model_validate(deepcopy(
        value.model_dump(mode="python", warnings=False) if isinstance(value, model) else value))


def _fallback(scope, version, codes, errors=(), *, conflict=False, provenance=(), ignored=()):
    return PathwayScreeningResult(
        scope=scope, config_version=version, status="CONFLICT" if conflict else "UNKNOWN",
        explanation_codes=list(codes), errors=list(errors), ignored_rule_ids=list(ignored),
        candidates=[CandidatePathwayFinding(
            pathway=CandidatePathway.UNDETERMINED, scope=scope,
            status="CONFLICT" if conflict else "UNKNOWN", explanation_codes=list(codes),
            explanation="No supported pathway conclusion can be made; qualified review is required.",
            provenance=list(provenance), evidence_references=list(dict.fromkeys(
                ref for fact in provenance for ref in fact.evidence_references)),
        )],
    )


def _scope_errors(prepared, scope):
    errors = []
    request = prepared.request
    if request is not None:
        identities = {"other.dispute_id": scope.dispute_id, "other.claim_number": scope.claim_number,
                      "other.line_item_id": scope.line_item_id}
        if request.dispute_id != scope.dispute_id:
            errors.append(PreparationIssue(code="pathway_identity_mismatch", message="Request dispute identity does not match pathway scope."))
        for path, expected in identities.items():
            fact = request.context.fact(path)
            if (fact is None and expected is not None) or (fact is not None and (
                fact.availability != "available" or fact.value != expected
            )):
                errors.append(PreparationIssue(code="pathway_identity_mismatch", fact_path=path,
                                               message="Prepared identity facts do not match pathway scope."))
    for fact in prepared.report.facts:
        if any(not item.original.fits(scope) for item in fact.observations):
            errors.append(PreparationIssue(code="pathway_scope_mismatch", fact_path=fact.fact_path,
                                           message="Prepared provenance does not match pathway scope."))
    if any(source.scope != scope for source in prepared.report.source_results):
        errors.append(PreparationIssue(code="pathway_scope_mismatch",
                                       message="A supplied source result does not match pathway scope."))
    return errors


def _normalized_rule(rule):
    """Use Stage 3B conversions and the existing evaluator, not a second rule engine."""
    rule = rule.model_copy(deep=True)
    for condition in rule.evaluation.conditions:
        if condition.operator.value == "exists":
            continue
        if condition.operator.value in {"in", "not_in"}:
            if not isinstance(condition.expected_value, (list, tuple)):
                raise ValueError("candidate membership rules require explicit value lists")
            condition.expected_value = [normalize_value(condition.fact_path, v) for v in condition.expected_value]
        else:
            condition.expected_value = normalize_value(condition.fact_path, condition.expected_value)
    return rule


def screen_candidate_pathways(
    preparation: EligibilityPreparationResult | dict, scope: PreparationScope | dict,
    config: PathwayScreeningConfig | dict | None = None,
) -> PathwayScreeningResult:
    """Return auditable configured possibilities; perform no I/O or eligibility action.

    Stage 3B evidence is explicitly unverified. Even a matching approved screening
    rule remains UNKNOWN; its condition result is retained separately for review.
    """
    scope = _validated(PreparationScope, scope)
    try:
        prepared = _validated(EligibilityPreparationResult, preparation)
        config = _validated(PathwayScreeningConfig, config if config is not None else {})
    except (ValidationError, ValueError, TypeError):
        return _fallback(scope, "unknown", ["invalid_pathway_input"], [PreparationIssue(
            code="invalid_pathway_input", message="Preparation or pathway configuration failed validation.",
        )])
    errors = [*prepared.report.errors, *_scope_errors(prepared, scope)]
    for source in prepared.report.source_results:
        if source.status != "available":
            errors.extend(source.errors or [PreparationIssue(
                code=f"source_{source.status}", source=source.source,
                message="A supplied source is unavailable for candidate screening.",
            )])
    if errors or prepared.request is None:
        return _fallback(scope, config.version, ["preparation_unavailable"], errors,
                         provenance=prepared.report.facts)
    conflict = (prepared.report.completeness.status == "conflict"
                or bool(prepared.request.context.conflicts)
                or any(f.availability == "conflict" for f in prepared.report.facts))
    active = [r for r in config.rules if rule_is_executable(r.rule, config.allow_test_fixtures)]
    ignored = [r.rule.rule_id for r in config.rules if r not in active]
    if not active:
        codes = ["no_approved_pathway_rules"]
        if conflict:
            codes.append("conflicting_pathway_information")
        return _fallback(scope, config.version, codes, conflict=conflict,
                         provenance=prepared.report.facts, ignored=ignored)
    candidates = []
    for configured in active:
        rule = configured.rule
        paths = list(dict.fromkeys(rule.required_facts + [c.fact_path for c in rule.evaluation.conditions]
                                  + (["jurisdiction.state"] if rule.jurisdiction else [])
                                  + ([rule.applicable_date_basis] if rule.effective_from or rule.effective_to else [])))
        provenance = [f for f in prepared.report.facts if f.fact_path in paths]
        try:
            evaluation = _evaluate_rule(prepared.request, _normalized_rule(rule))
        except Exception:
            return _fallback(scope, config.version, ["pathway_evaluation_failed"], [PreparationIssue(
                code="pathway_evaluation_failed", source=rule.rule_id,
                message="Candidate rule evaluation could not complete; no pathway was selected.",
            )], provenance=prepared.report.facts, ignored=ignored)
        codes = [f"configured_condition_{evaluation.status.value.lower()}"]
        # Reference availability is insufficient: no evidence verifier exists here.
        available = [f for f in provenance if f.availability == "available"]
        if len(provenance) < len(paths) or any(f.availability == "missing" for f in provenance):
            codes.append("required_pathway_facts_missing")
        if not available or any(not f.evidence_references for f in available):
            codes.append("insufficient_pathway_evidence")
        if any(item.original.provenance.evidence for f in provenance for item in f.observations):
            codes.append("unverified_pathway_evidence")
        if prepared.report.completeness.status != "complete":
            codes.append("intake_completeness_unresolved")
        candidate_conflict = evaluation.status.value == "CONFLICT" or any(f.availability == "conflict" for f in provenance)
        if candidate_conflict:
            codes.append("conflicting_pathway_information")
            conflict = True
        candidates.append(CandidatePathwayFinding(
            pathway=configured.pathway, status="CONFLICT" if candidate_conflict else "UNKNOWN",
            scope=scope, explanation_codes=codes,
            explanation=("Configured conditions were evaluated for this possible pathway. "
                         "Evidence is unverified or insufficient; legal eligibility was not assessed."),
            rule_evaluation=evaluation, provenance=provenance,
            evidence_references=list(dict.fromkeys(evaluation.evidence_references + [
                ref for f in provenance for ref in f.evidence_references])),
        ))
    codes = ["candidate_screening_requires_review"]
    if len({candidate.pathway for candidate in candidates}) > 1:
        codes.append("multiple_configured_possibilities")
    if conflict:
        codes.append("conflicting_pathway_information")
        candidates.extend(_fallback(scope, config.version, ["conflicting_pathway_information"],
                                    conflict=True, provenance=prepared.report.facts).candidates)
    return PathwayScreeningResult(scope=scope, config_version=config.version, candidates=candidates,
                                  status="CONFLICT" if conflict else "UNKNOWN",
                                  explanation_codes=codes, ignored_rule_ids=ignored)


def run_py07_with_pathways(preparation, scope, *, eligibility_config=None, pathway_config=None) -> PY07PathwayResult:
    """Additive wrapper: strict downstream consumers receive only .eligibility."""
    pathways = screen_candidate_pathways(preparation, scope, pathway_config)
    prepared = None
    try:
        prepared = _validated(EligibilityPreparationResult, preparation)
    except (ValidationError, ValueError, TypeError):
        pass
    eligibility = (run_py07(prepared.request, eligibility_config)
                   if prepared is not None and prepared.request is not None and not _scope_errors(
                       prepared, pathways.scope) and not prepared.report.errors
                   and all(source.status == "available" for source in prepared.report.source_results) else None)
    return PY07PathwayResult(eligibility=eligibility, pathway_screening=pathways, human_review_required=True)
