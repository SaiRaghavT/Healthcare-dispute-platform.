"""Versioned data completeness and preparation, independent of eligibility rules."""
from copy import deepcopy

from pydantic import ValidationError

from .fact_normalizer import normalize_observations, normalize_value
from .fact_reconciler import equivalent, reconcile_observations
from .fact_schemas import (
    FACT_TYPES, CompletenessProfile, CompletenessReport, EligibilityPreparationResult,
    FactObservation, FactProvenance, PreparationIssue, PreparationReport, PreparationScope,
    SourceAdapterResult,
)
from .schemas import DisputeContext, EligibilityAssessmentRequest, FactConflict, FactValue


def assess_completeness(facts, profile: CompletenessProfile) -> CompletenessReport:
    by_path = {fact.fact_path: fact for fact in facts}
    required = list(profile.required_facts)
    findings = []
    for condition in profile.conditional:
        trigger = by_path.get(condition.trigger_fact)
        if trigger is None or trigger.availability != "available":
            findings.append(PreparationIssue(
                code="conditional_requirement_unresolved", fact_path=condition.trigger_fact,
                message="The supplied data cannot establish whether this data requirement applies.",
            ))
        elif equivalent(trigger.value, normalize_value(condition.trigger_fact, condition.equals)):
            required.extend(condition.required_facts)
    required = list(dict.fromkeys(required))
    for path in required:
        fact = by_path.get(path)
        if fact is None or fact.availability == "missing":
            findings.append(PreparationIssue(
                code="required_fact_missing", fact_path=path, message="Required intake data is missing.",
            ))
    conflicts = [fact for fact in facts if fact.availability == "conflict"]
    findings.extend(PreparationIssue(
        code="fact_conflict", fact_path=fact.fact_path,
        message="Conflicting observations require human reconciliation; no source was preferred.",
    ) for fact in conflicts)
    return CompletenessReport(
        profile_id=profile.profile_id, profile_version=profile.version,
        status="conflict" if conflicts else "incomplete" if findings else "complete",
        findings=findings, required_facts=required,
        optional_missing=[p for p in profile.optional_facts
                          if p not in by_path or by_path[p].availability == "missing"],
    )


def prepare_eligibility_request(
    scope: PreparationScope | dict, *, observations=(), sources=(),
    profile: CompletenessProfile | dict | None = None,
    base_request: EligibilityAssessmentRequest | dict | None = None,
) -> EligibilityPreparationResult:
    """Prepare an existing PY-07 request and a separate report; execute no assessment.

    Invalid source data blocks request construction. Incomplete valid data remains an
    explicit missing fact, so callers can request an UNKNOWN assessment or gather data.
    No retrieval, legal evaluation, persistence, or graph-order change happens here.
    """
    scope = PreparationScope.model_validate(deepcopy(
        scope.model_dump() if isinstance(scope, PreparationScope) else scope))
    profile = CompletenessProfile.model_validate(deepcopy(
        profile.model_dump() if isinstance(profile, CompletenessProfile) else profile or {}))
    errors, source_results, raw = [], [], list(deepcopy(observations))
    request = None
    if base_request is not None:
        try:
            request = EligibilityAssessmentRequest.model_validate(deepcopy(
                base_request.model_dump(mode="python")
                if isinstance(base_request, EligibilityAssessmentRequest) else base_request))
            if request.dispute_id != scope.dispute_id:
                raise ValueError("identity mismatch")
        except (ValidationError, ValueError):
            errors.append(PreparationIssue(code="invalid_base_request", message="Base request identity or schema is invalid."))
            request = None
    if request is None:
        request = EligibilityAssessmentRequest(dispute_id=scope.dispute_id)
    # Canonical legacy facts participate in reconciliation, never get overwritten.
    for group in ("service", "negotiation", "provider", "payer", "plan", "jurisdiction", "other"):
        for name, fact in getattr(request.context, group).items():
            path = f"{group}.{name}"
            if path in FACT_TYPES:
                raw.append({
                    "scope": scope, "fact_path": path, "availability": fact.availability,
                    "raw_value": fact.value, "reason": fact.reason, "provenance": {
                        "source_system": "legacy_request", "source_reference": fact.source or "base_request",
                        "observed_at": fact.observed_at, "effective_date": fact.effective_date,
                        "evidence": [{"evidence_id": ref} for ref in fact.evidence_refs],
                    },
                })
    for index, item in enumerate(sources):
        try:
            source = SourceAdapterResult.model_validate(deepcopy(
                item.model_dump(mode="python") if isinstance(item, SourceAdapterResult) else item))
        except ValidationError:
            errors.append(PreparationIssue(code="malformed_source", source=f"source[{index}]",
                                           message="Source result failed schema validation."))
            continue
        source_results.append(source)
        if source.scope != scope:
            errors.append(PreparationIssue(code="source_scope_mismatch", source=source.source,
                                           message="Source result does not match the requested identity and line scope."))
            continue
        errors.extend(source.errors)
        if source.status != "available":
            if not source.errors:
                errors.append(PreparationIssue(code=f"source_{source.status}", source=source.source,
                                               message="A requested source did not provide available data."))
            continue
        raw.extend(source.observations)
        request.evidence_references.extend(source.evidence_references)
        if source.qpa_context is not None:
            qpa = source.qpa_context.model_dump(mode="python")
            if source.qpa_context.claim_number != scope.claim_number:
                errors.append(PreparationIssue(code="qpa_identity_mismatch", message="QPA claim identity does not match scope."))
            elif request.qpa_validation_context is not None and request.qpa_validation_context != qpa:
                errors.append(PreparationIssue(code="qpa_context_conflict", message="Different QPA contexts were supplied; none was selected."))
            else:
                request.qpa_validation_context = qpa
    # Scope identifiers are caller-supplied facts, not fabricated documentary evidence.
    for path, value in (("other.dispute_id", scope.dispute_id), ("other.claim_number", scope.claim_number),
                        ("other.line_item_id", scope.line_item_id)):
        if value is not None:
            raw.append(FactObservation(scope=scope, fact_path=path, raw_value=value,
                                      provenance=FactProvenance(source_system="caller_scope", source_reference="preparation_scope")))
    normalized = normalize_observations(raw)
    errors.extend(normalized.errors)
    accepted = []
    for item in normalized.observations:
        identity = {"other.dispute_id": scope.dispute_id, "other.claim_number": scope.claim_number,
                    "other.line_item_id": scope.line_item_id}
        wrong_value = (item.original.fact_path in identity and item.original.availability == "available"
                       and item.value != identity[item.original.fact_path])
        if not item.original.fits(scope) or wrong_value:
            errors.append(PreparationIssue(code="observation_scope_mismatch", fact_path=item.original.fact_path,
                                           message="Observation identity or line scope does not match preparation scope."))
        else:
            accepted.append(item)
    facts = reconcile_observations(accepted)
    by_path = {fact.fact_path: fact for fact in facts}
    start, end = by_path.get("plan.coverage_start"), by_path.get("plan.coverage_end")
    if (start and end and start.availability == end.availability == "available"
            and end.value < start.value):
        errors.append(PreparationIssue(code="invalid_date_interval", fact_path="plan.coverage_end",
                                       message="Coverage end precedes coverage start."))
    try:
        completeness = assess_completeness(facts, profile)
    except (ValueError, TypeError):
        errors.append(PreparationIssue(code="invalid_profile", message="Conditional data requirement has invalid operands."))
        completeness = CompletenessReport(profile_id=profile.profile_id, profile_version=profile.version,
                                          status="incomplete", findings=errors[-1:])
    for fact in facts:
        group, name = fact.fact_path.split(".", 1)
        originals = [item.original for item in fact.observations]
        reasons = list(dict.fromkeys(item.reason for item in originals if item.reason))
        # Full source-specific dates and lineage stay in report.facts; do not select
        # a preferred observation timestamp or effective date for a merged fact.
        getattr(request.context, group)[name] = FactValue(
            value=fact.value, availability=fact.availability,
            source="; ".join(dict.fromkeys(item.provenance.source_reference for item in originals)),
            evidence_refs=fact.evidence_references, reason="; ".join(reasons) or None,
            observed_at=(originals[0].provenance.observed_at if all(
                item.provenance.observed_at == originals[0].provenance.observed_at for item in originals) else None),
            effective_date=(originals[0].provenance.effective_date if all(
                item.provenance.effective_date == originals[0].provenance.effective_date for item in originals) else None),
        )
        if fact.availability == "conflict" and len(fact.competing_values) >= 2:
            request.context.conflicts.append(FactConflict(
                fact_path=fact.fact_path, values=fact.competing_values,
                evidence_refs=fact.evidence_references, explanation="Source observations disagree; no value was selected.",
            ))
        request.evidence_references.extend(fact.evidence_references)
    # Explicit legacy conflict records remain authoritative even if the fact map
    # contains a single available observation for that same field.
    for conflict in request.context.conflicts:
        group, separator, name = conflict.fact_path.partition(".")
        if separator and group in DisputeContext.model_fields and group != "conflicts":
            existing = getattr(request.context, group).get(name)
            refs = list(dict.fromkeys((existing.evidence_refs if existing else []) + conflict.evidence_refs))
            getattr(request.context, group)[name] = FactValue(
                availability="conflict", evidence_refs=refs, reason=conflict.explanation,
                source=existing.source if existing else None,
                observed_at=existing.observed_at if existing else None,
                effective_date=existing.effective_date if existing else None,
            )
    if request.context.conflicts and completeness.status != "conflict":
        completeness.status = "conflict"
        completeness.findings.append(PreparationIssue(code="legacy_fact_conflict", message="Original request contains unresolved conflicts."))
    if any(not ref.strip() for ref in request.evidence_references):
        errors.append(PreparationIssue(code="invalid_evidence_reference", message="Evidence references must be nonblank identifiers."))
    request.evidence_references = list(dict.fromkeys(request.evidence_references))
    for path in completeness.required_facts:
        group, name = path.split(".", 1)
        if name not in getattr(request.context, group):
            getattr(request.context, group)[name] = FactValue(
                availability="missing", reason="Required data was not supplied for this completeness profile.",
            )
    ready = not errors and completeness.status == "complete"
    return EligibilityPreparationResult(
        request=None if errors else request,
        report=PreparationReport(facts=facts, completeness=completeness, source_results=source_results,
                                 errors=errors, ready_for_assessment=ready, human_review_required=not ready),
    )
