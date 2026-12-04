"""Deterministic duplicate detection, compatibility evaluation, and proposed groups."""

from __future__ import annotations

from ...services.rule_configuration_service import build_agent_configuration_governance
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from itertools import combinations
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .rules import default_config, is_executable, select_approved_rules
from .schemas import (
    ApplicabilityDateBasis,
    AssessmentStatus,
    BatchAssessmentRequest,
    BatchAssessmentResponse,
    BatchingConfig,
    BatchingRule,
    CompatibilityField,
    CompatibilityMode,
    CompatibilityResult,
    ConflictFinding,
    ConflictHandling,
    DuplicateFinding,
    DuplicateHandling,
    FactAvailability,
    FactValue,
    FindingStatus,
    IncompatibilityFinding,
    LineCountValidation,
    LineItem,
    OverflowHandling,
    ProposedBatchGroup,
    UnassignedLineItem,
    AppliedRuleReference,
    revalidate,
)


# Budget per complete screening pass, not a statutory batch-size limit.
MAX_DUPLICATE_PAIR_CHECKS = 20_000


_FIELDS = (
    CompatibilityField.ENCOUNTER_ID,
    CompatibilityField.SERVICE_CODE,
    CompatibilityField.PROVIDER_ID,
    CompatibilityField.SPECIALTY,
    CompatibilityField.SERVICE_DATE,
    CompatibilityField.CLAIM_REFERENCE,
)


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _fact(item: LineItem, field: CompatibilityField) -> FactValue:
    return getattr(item, field.value)


def _value_key(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))


def _line_fingerprint(item: LineItem) -> str:
    data = {
        field.value: {
            "availability": _fact(item, field).availability.value,
            "value": _fact(item, field).value,
        }
        for field in _FIELDS
    }
    return json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))


def _detect_duplicates(items: list[LineItem], rule: BatchingRule | None):
    if len(items)*(len(items)-1)//2 > MAX_DUPLICATE_PAIR_CHECKS:
        raise ValueError('duplicate_pair_limit_exceeded')
    findings: list[DuplicateFinding] = []
    exact_indexes_to_exclude: set[int] = set()
    line_id_indexes: dict[str, list[int]] = defaultdict(list)
    fingerprints: dict[str, list[int]] = defaultdict(list)
    source_usage: dict[str, list[int]] = defaultdict(list)

    for index, item in enumerate(items):
        line_id_indexes[item.line_item_id].append(index)
        known = any(
            _fact(item, field).availability == FactAvailability.AVAILABLE
            for field in _FIELDS
        )
        if known:
            fingerprints[_line_fingerprint(item)].append(index)
        for source_ref in item.source_references:
            source_usage[source_ref].append(index)

    for line_id, indexes in sorted(line_id_indexes.items()):
        if len(indexes) > 1:
            same = len({_line_fingerprint(items[i]) for i in indexes}) == 1
            findings.append(DuplicateFinding(
                duplicate_type="CONFIRMED" if same else "CONFLICTING_REPRESENTATION",
                line_item_ids=[line_id],
                source_references=_dedupe([r for i in indexes for r in items[i].source_references]),
                explanation=("The same line-item ID appears more than once."
                             if same else "The same line-item ID has contradictory representations."),
                human_review_required=True,
            ))
            exact_indexes_to_exclude.update(indexes)

    for _, indexes in sorted(fingerprints.items()):
        indexes = [i for i in indexes if i not in exact_indexes_to_exclude]
        if len(indexes) > 1:
            keep = min(indexes, key=lambda i: items[i].line_item_id)
            duplicates = [i for i in indexes if i != keep]
            findings.append(DuplicateFinding(
                duplicate_type="CONFIRMED",
                line_item_ids=sorted(items[i].line_item_id for i in indexes),
                source_references=_dedupe([r for i in indexes for r in items[i].source_references]),
                explanation="Line items have identical configured fact representations.",
                human_review_required=bool(rule and rule.review_on_confirmed_duplicates),
            ))
            if rule and rule.duplicate_handling in {
                DuplicateHandling.EXCLUDE_CONFIRMED, DuplicateHandling.EXCLUDE_POTENTIAL
            }:
                exact_indexes_to_exclude.update(duplicates)

    # Same known code/provider/service date but another representation may be a duplicate.
    for first, second in combinations(range(len(items)), 2):
        if first in exact_indexes_to_exclude or second in exact_indexes_to_exclude:
            continue
        key_fields = (CompatibilityField.SERVICE_CODE, CompatibilityField.PROVIDER_ID, CompatibilityField.SERVICE_DATE)
        left = [_fact(items[first], field) for field in key_fields]
        right = [_fact(items[second], field) for field in key_fields]
        if all(f.availability == FactAvailability.AVAILABLE for f in left + right):
            if all(_value_key(a.value) == _value_key(b.value) for a, b in zip(left, right)):
                if _line_fingerprint(items[first]) != _line_fingerprint(items[second]):
                    findings.append(DuplicateFinding(
                        duplicate_type="POTENTIAL",
                        line_item_ids=sorted([items[first].line_item_id, items[second].line_item_id]),
                        source_references=_dedupe(items[first].source_references + items[second].source_references),
                        explanation="Code, provider, and service date match, while other facts differ; review for possible duplicate billing.",
                        human_review_required=bool(rule.review_on_potential_duplicates) if rule else True,
                    ))

    for source_ref, indexes in sorted(source_usage.items()):
        distinct = sorted(set(indexes))
        if len(distinct) > 1:
            findings.append(DuplicateFinding(
                duplicate_type="SOURCE_REFERENCE_REUSED",
                line_item_ids=sorted({items[i].line_item_id for i in distinct}),
                source_references=[source_ref],
                explanation="The same source reference is attached to multiple line items.",
                human_review_required=True,
            ))

    return findings, exact_indexes_to_exclude, line_id_indexes


def _compatibility(items: list[LineItem], indexes: list[int], criteria, field: CompatibilityField):
    facts = [_fact(items[i], field) for i in indexes]
    ids = [items[i].line_item_id for i in indexes]
    refs = _dedupe([ref for fact in facts for ref in fact.evidence_references])
    if any(fact.availability == FactAvailability.CONFLICT for fact in facts):
        return CompatibilityResult(
            field=field, status=FindingStatus.CONFLICT, line_item_ids=ids,
            explanation=f"At least one {field.value} value is explicitly conflicting.",
            evidence_references=refs,
        )
    if any(fact.availability == FactAvailability.MISSING for fact in facts):
        return CompatibilityResult(
            field=field, status=FindingStatus.UNKNOWN, line_item_ids=ids,
            explanation=f"Required {field.value} information is missing.",
            evidence_references=refs,
        )

    keys = [_value_key(fact.value) for fact in facts]
    if criteria.mode == CompatibilityMode.REQUIRE_PRESENT:
        return CompatibilityResult(
            field=field, status=FindingStatus.PASS, line_item_ids=ids,
            explanation=f"Every line item has {field.value} information.", evidence_references=refs,
        )
    if criteria.mode == CompatibilityMode.MUST_MATCH:
        same = len(set(keys)) <= 1
        return CompatibilityResult(
            field=field, status=FindingStatus.PASS if same else FindingStatus.FAIL,
            line_item_ids=ids,
            explanation=(f"All line items have matching {field.value} values." if same
                         else f"Line items have incompatible {field.value} values under the configured must-match criterion."),
            evidence_references=refs,
        )

    values = {str(fact.value) for fact in facts}
    matched_group = next((group for group in criteria.allowed_value_groups if values.issubset(set(group))), None)
    return CompatibilityResult(
        field=field, status=FindingStatus.PASS if matched_group else FindingStatus.FAIL,
        line_item_ids=ids,
        explanation=(f"Values match configured {field.value} group {matched_group}." if matched_group
                     else f"Values do not fit any configured {field.value} compatibility group."),
        evidence_references=refs,
    )


def _compatibility_results(items: list[LineItem], indexes: list[int], rule: BatchingRule):
    return [
        _compatibility(items, indexes, criterion, criterion.field)
        for criterion in rule.grouping_criteria
    ]


def _selection_applicability(request: BatchAssessmentRequest, rule: BatchingRule):
    context = {
        "jurisdiction": request.jurisdiction_context,
        "plan": request.plan_context,
    }
    for path, expected in rule.applicability_conditions.items():
        group, dot, key = path.partition(".")
        actual = context.get(group, {}).get(key) if dot else context.get(group, {}).get("")
        if actual is None:
            return "unknown", f"Missing rule applicability fact: {path}"
        if isinstance(actual, dict) and actual.get("availability") == "conflict":
            return "conflict", f"Conflicting rule applicability fact: {path}"
        if isinstance(actual, dict) and actual.get("availability") == "missing":
            return "unknown", f"Missing rule applicability fact: {path}"
        if isinstance(actual, dict) and "value" in actual:
            actual = actual["value"]
        if actual != expected:
            return "not_applicable", f"Rule condition {path} does not match supplied context."

    if rule.applicability_date_basis == ApplicabilityDateBasis.ASSESSMENT_DATE:
        dates = [request.assessment_timestamp.date()]
    else:
        dates = []
        for item in request.line_items:
            fact = item.service_date
            if fact.availability == FactAvailability.CONFLICT:
                return "conflict", f"Service date conflicts for line item {item.line_item_id}."
            if fact.availability != FactAvailability.AVAILABLE:
                return "unknown", f"Service date is missing for line item {item.line_item_id}."
            if isinstance(fact.value, datetime):
                dates.append(fact.value.date())
            elif isinstance(fact.value, date):
                dates.append(fact.value)
            else:
                return "unknown", f"Service date is invalid for line item {item.line_item_id}."
    if not rule.effective_from and not rule.effective_to:
        return "applicable", ""
    inside = [
        (rule.effective_from is None or day >= rule.effective_from)
        and (rule.effective_to is None or day <= rule.effective_to)
        for day in dates
    ]
    if all(inside):
        return "applicable", ""
    if not any(inside):
        return "not_applicable", "All applicable dates are outside the configured rule interval."
    return "conflict", "Line items fall on different sides of the configured rule applicability interval."


def _rule_exclusion(item: LineItem, rule: BatchingRule):
    for exclusion in rule.exclusions:
        fact = _fact(item, exclusion.field)
        if fact.availability == FactAvailability.CONFLICT:
            return "conflict", exclusion.field, f"Conflicting {exclusion.field.value} prevents exclusion evaluation."
        if fact.availability == FactAvailability.MISSING:
            return "unknown", exclusion.field, f"Missing {exclusion.field.value} prevents exclusion evaluation."
        if str(fact.value) in exclusion.excluded_values:
            return "excluded", exclusion.field, exclusion.reason
    return "eligible", None, ""


def _individual_fact_conflicts(item: LineItem, rule: BatchingRule):
    found = []
    for criterion in rule.grouping_criteria:
        fact = _fact(item, criterion.field)
        if fact.availability == FactAvailability.CONFLICT:
            found.append((criterion.field, fact))
    return found


def _make_group_id(dispute_id: str, rule: BatchingRule, line_ids: list[str]) -> str:
    material = json.dumps([dispute_id, rule.rule_id, rule.rule_version, sorted(line_ids)],
                          ensure_ascii=False, separators=(',', ':'))
    return 'PY11-' + hashlib.sha256(material.encode('utf-8')).hexdigest().upper()


def _unassigned(item: LineItem, status: FindingStatus, code: str, explanation: str,
                related: list[str] | None = None, refs: list[str] | None = None):
    return UnassignedLineItem(
        line_item_id=item.line_item_id, status=status, reason_code=code,
        explanation=explanation, related_line_item_ids=related or [], evidence_references=refs or [],
    )


def _build_groups(request, rule, items, candidate_indexes, duplicate_findings, config):
    clusters: list[list[int]] = []
    unassigned: list[UnassignedLineItem] = []
    incompatibilities: list[IncompatibilityFinding] = []
    for index in candidate_indexes:
        singleton = _compatibility_results(items, [index], rule)
        failed = [item for item in singleton if item.status != FindingStatus.PASS]
        if failed:
            status = FindingStatus.CONFLICT if any(r.status == FindingStatus.CONFLICT for r in failed) else (
                FindingStatus.UNKNOWN if any(r.status == FindingStatus.UNKNOWN for r in failed) else FindingStatus.FAIL
            )
            unassigned.append(_unassigned(
                items[index], status, "required_grouping_fact_unresolved" if status != FindingStatus.FAIL else "incompatible_configured_value",
                "; ".join(row.explanation for row in failed),
                refs=_dedupe([ref for row in failed for ref in row.evidence_references]),
            ))
            continue

        placed = False
        full_compatible_groups: list[int] = []
        for group_position, cluster in enumerate(clusters):
            proposal = cluster + [index]
            checks = _compatibility_results(items, proposal, rule)
            if all(row.status == FindingStatus.PASS for row in checks):
                if len(cluster) < rule.max_line_count:
                    cluster.append(index)
                    placed = True
                    break
                full_compatible_groups.append(group_position)
            else:
                for check in checks:
                    if check.status == FindingStatus.FAIL:
                        incompatibilities.append(IncompatibilityFinding(
                            rule_id=rule.rule_id,
                            line_item_ids=sorted(set(check.line_item_ids)),
                            field=check.field,
                            explanation=check.explanation,
                            evidence_references=check.evidence_references,
                        ))
        if placed:
            continue
        if full_compatible_groups and rule.overflow_handling == OverflowHandling.LEAVE_OVERFLOW_UNASSIGNED:
            group_members = [items[i].line_item_id for pos in full_compatible_groups for i in clusters[pos]]
            unassigned.append(_unassigned(
                items[index], FindingStatus.FAIL, "maximum_line_count_exceeded",
                f"The item is compatible with a full group, but the configured maximum is {rule.max_line_count}.",
                related=sorted(set(group_members)),
            ))
            continue
        clusters.append([index])

    if rule.overflow_handling == OverflowHandling.SPLIT_GROUPS:
        for small_position, small_cluster in enumerate(clusters):
            while len(small_cluster) < rule.min_line_count:
                moved = False
                for donor_position in range(small_position - 1, -1, -1):
                    donor = clusters[donor_position]
                    if len(donor) <= rule.min_line_count:
                        continue
                    candidate = donor[-1]
                    if (
                        all(row.status == FindingStatus.PASS
                            for row in _compatibility_results(items, donor[:-1], rule))
                        and all(row.status == FindingStatus.PASS
                                for row in _compatibility_results(items, small_cluster + [candidate], rule))
                    ):
                        donor.pop()
                        small_cluster.append(candidate)
                        moved = True
                        break
                if not moved:
                    break

    groups: list[ProposedBatchGroup] = []
    for cluster in clusters:
        if len(cluster) < rule.min_line_count:
            ids = [items[i].line_item_id for i in cluster]
            for index in cluster:
                unassigned.append(_unassigned(
                    items[index], FindingStatus.FAIL, "minimum_line_count_not_met",
                    f"Compatible candidate contains {len(cluster)} item(s); configured minimum is {rule.min_line_count}.",
                    related=[item_id for item_id in ids if item_id != items[index].line_item_id],
                ))
            continue
        checks = _compatibility_results(items, cluster, rule)
        ids = [items[i].line_item_id for i in cluster]
        if len(cluster) > rule.max_line_count:
            for index in cluster:
                unassigned.append(_unassigned(
                    items[index], FindingStatus.FAIL, "maximum_line_count_exceeded",
                    f"Candidate exceeds configured maximum of {rule.max_line_count} items.",
                ))
            continue
        group_warnings = []
        group_set = set(ids)
        for finding in duplicate_findings:
            if finding.duplicate_type == "POTENTIAL" and group_set.intersection(finding.line_item_ids):
                group_warnings.append("Potential duplicate finding requires review.")
        groups.append(ProposedBatchGroup(
            group_id=_make_group_id(request.dispute_id, rule, ids),
            included_line_item_ids=ids,
            rule_reference=AppliedRuleReference(
                rule_id=rule.rule_id, rule_version=rule.rule_version,
                source_reference=rule.source_reference, source_pinpoint=rule.source_pinpoint,
            ),
            grouping_rationale=(
                "Items were grouped because all configured compatibility criteria passed: "
                + ", ".join(f"{criterion.field.value} ({criterion.mode.value})" for criterion in rule.grouping_criteria)
                + ". This is a configured compatibility proposal, not authorization to submit."
            ),
            compatibility_results=checks,
            line_count_validation=LineCountValidation(
                actual_count=len(ids), minimum_count=rule.min_line_count,
                maximum_count=rule.max_line_count, status=FindingStatus.PASS,
                explanation=f"Line count {len(ids)} is within configured bounds {rule.min_line_count}–{rule.max_line_count}.",
            ),
            warnings=_dedupe(group_warnings), exclusions=[],
            human_review_required=rule.human_review_required or bool(group_warnings),
        ))
    return groups, unassigned, incompatibilities


def assess_batching(request: BatchAssessmentRequest, config: BatchingConfig | None = None) -> BatchAssessmentResponse:
    return _evaluate_batching(request, config)


def _evaluate_batching(request, config=None, upstream_evaluation=None):
    original = request
    try:
        request = revalidate(BatchAssessmentRequest, request)
        config = revalidate(BatchingConfig, config) if config is not None else default_config()
        binding_request = request.model_copy(deep=True)
        converted = False
        zone = ZoneInfo(config.governing_timezone) if config.governing_timezone else None
        for line in request.line_items:
            value = line.service_date.value
            if isinstance(value, datetime):
                if zone is None:
                    raise ValueError('service_date_governing_timezone_required')
                line.service_date.value = value.astimezone(zone).date()
                converted = True
        if zone is not None:
            request.assessment_timestamp = request.assessment_timestamp.astimezone(zone)
        response = _assess_validated(request, config)
        if upstream_evaluation is not None or any(rule.upstream_requirements for rule in config.rules):
            from .upstream_adapter import apply_upstream_requirements
            response = apply_upstream_requirements(binding_request, config, response, upstream_evaluation)
        if converted:
            response.warnings.append(f'Service-date timestamps normalized in explicit governing timezone {config.governing_timezone}.')
        return response
    except Exception as exc:
        from .graph import _fallback
        internal = not isinstance(exc, (ValidationError, ValueError, TypeError, OverflowError))
        code = str(exc) if isinstance(exc, ValueError) and str(exc) in {
            'duplicate_pair_limit_exceeded', 'service_date_governing_timezone_required'} else (
                'assessment_execution_failed' if internal else 'assessment_input_invalid')
        return BatchAssessmentResponse.model_validate(_fallback({'payload': original}, [code], internal=internal))


def _assess_validated(request, config):
    config = config or default_config()
    items = sorted(request.line_items, key=lambda item: (item.line_item_id, _line_fingerprint(item)))
    selected, ignored = select_approved_rules(request, config)
    duplicates, duplicate_indexes, line_id_indexes = _detect_duplicates(items, None)
    conflict_findings: list[ConflictFinding] = []
    missing: list[str] = []

    repeated_id_indexes = {i for indexes in line_id_indexes.values() if len(indexes) > 1 for i in indexes}
    for line_id, indexes in sorted(line_id_indexes.items()):
        if len(indexes) > 1:
            conflict_findings.append(ConflictFinding(
                code="duplicate_line_item_id", line_item_ids=[line_id],
                explanation="Line item identifiers are not unique in the request.",
                evidence_references=_dedupe([ref for i in indexes for ref in items[i].source_references]),
            ))

    # Select exactly one applicable rule; overlapping approved rules are deliberately ambiguous.
    applicable_rules: list[BatchingRule] = []
    applicability_unknown: list[str] = []
    for rule in selected:
        status, reason = _selection_applicability(request, rule)
        if status == "applicable":
            applicable_rules.append(rule)
        elif status == "unknown":
            applicability_unknown.append(reason)
        elif status == "conflict":
            conflict_findings.append(ConflictFinding(
                code="rule_applicability_conflict", line_item_ids=[item.line_item_id for item in items],
                explanation=reason,
            ))

    applied_rule = applicable_rules[0] if len(applicable_rules) == 1 else None
    if len(applicable_rules) > 1:
        conflict_findings.append(ConflictFinding(
            code="overlapping_approved_rules", line_item_ids=[item.line_item_id for item in items],
            explanation="More than one enabled approved batching rule applies; no rule was chosen implicitly.",
        ))

    if applied_rule is not None and applicability_unknown:
        repeated_ids = {items[i].line_item_id for i in repeated_id_indexes}
        unassigned = [_unassigned(
            item, FindingStatus.UNKNOWN, "rule_applicability_unknown",
            "One or more approved rules may apply, but applicability cannot be resolved from supplied facts.",
        ) for item in items if item.line_item_id not in repeated_ids]
        return _response(
            request, config, AssessmentStatus.UNKNOWN, [], unassigned, duplicates,
            conflict_findings, applicability_unknown.copy(), [], ignored, applicability_unknown,
        )

    # Re-run duplicate assessment with policy metadata; same detections, policy-specific review state.
    duplicates, duplicate_indexes, line_id_indexes = _detect_duplicates(items, applied_rule)
    blocked_indexes = set(repeated_id_indexes)
    unassigned: list[UnassignedLineItem] = []
    for index in sorted(repeated_id_indexes):
        unassigned.append(_unassigned(
            items[index], FindingStatus.CONFLICT, "duplicate_line_item_id",
            "This identifier has multiple representations and cannot be safely grouped.",
        ))

    if applied_rule is None:
        status = AssessmentStatus.CONFLICT if conflict_findings else AssessmentStatus.UNKNOWN
        reason = (
            "No enabled approved rule matches the request, or rule applicability is unresolved."
            if not conflict_findings else "Rule selection or line-item data contains an unresolved conflict."
        )
        for index, item in enumerate(items):
            if index not in repeated_id_indexes:
                unassigned.append(_unassigned(
                    item, FindingStatus.UNKNOWN, "no_applicable_approved_rule", reason,
                ))
        return _response(
            request, config, status, [], unassigned, duplicates, conflict_findings,
            missing, [], ignored, applicability_unknown,
        )

    # A configured reject-group policy fails closed if any grouping fact conflicts.
    fact_conflict_indexes: set[int] = set()
    for index, item in enumerate(items):
        for field, fact in _individual_fact_conflicts(item, applied_rule):
            fact_conflict_indexes.add(index)
            conflict_findings.append(ConflictFinding(
                code="grouping_fact_conflict", line_item_ids=[item.line_item_id], field=field,
                explanation=f"Conflicting {field.value} records prevent safe grouping.",
                evidence_references=fact.evidence_references,
            ))
    if fact_conflict_indexes and applied_rule.conflict_handling == ConflictHandling.REJECT_GROUP:
        for index, item in enumerate(items):
            if index not in repeated_id_indexes:
                unassigned.append(_unassigned(
                    item, FindingStatus.CONFLICT, "group_rejected_due_to_conflict",
                    "The configured rule rejects the proposed assessment because a grouping fact conflicts.",
                ))
        return _response(
            request, config, AssessmentStatus.CONFLICT, [], unassigned, duplicates,
            conflict_findings, missing, [applied_rule], ignored, applicability_unknown,
        )

    blocked_indexes.update(fact_conflict_indexes)
    for index in sorted(fact_conflict_indexes):
        item = items[index]
        fields = [field.value for field, _ in _individual_fact_conflicts(item, applied_rule)]
        unassigned.append(_unassigned(
            item, FindingStatus.CONFLICT, "grouping_fact_conflict",
            "Conflicting grouping facts: " + ", ".join(fields),
            refs=_dedupe([ref for _, fact in _individual_fact_conflicts(item, applied_rule) for ref in fact.evidence_references]),
        ))

    for finding in duplicates:
        if finding.duplicate_type == "CONFIRMED" and applied_rule.duplicate_handling in {
            DuplicateHandling.EXCLUDE_CONFIRMED, DuplicateHandling.EXCLUDE_POTENTIAL
        }:
            for line_id in finding.line_item_ids:
                matching = [i for i, item in enumerate(items) if item.line_item_id == line_id]
                if len(matching) > 1:
                    continue
                # Keep the lexical first item as the representative in an exact duplicate set.
                if matching and matching[0] in duplicate_indexes:
                    index = matching[0]
                    blocked_indexes.add(index)
                    unassigned.append(_unassigned(
                        items[index], FindingStatus.NEEDS_REVIEW if finding.human_review_required else FindingStatus.FAIL,
                        "confirmed_duplicate_excluded", finding.explanation,
                        related=[line for line in finding.line_item_ids if line != line_id],
                        refs=finding.source_references,
                    ))
        if finding.duplicate_type == "POTENTIAL" and applied_rule.duplicate_handling == DuplicateHandling.EXCLUDE_POTENTIAL:
            for line_id in finding.line_item_ids:
                matches = [i for i, item in enumerate(items) if item.line_item_id == line_id]
                if matches:
                    index = matches[0]
                    blocked_indexes.add(index)
                    unassigned.append(_unassigned(
                        items[index], FindingStatus.NEEDS_REVIEW, "potential_duplicate_excluded",
                        finding.explanation,
                        related=[line for line in finding.line_item_ids if line != line_id],
                        refs=finding.source_references,
                    ))

    # Apply explicit exclusions and validate each item's required rule facts before grouping.
    candidate_indexes = []
    for index, item in enumerate(items):
        if index in blocked_indexes:
            continue
        state, field, reason = _rule_exclusion(item, applied_rule)
        if state == "excluded":
            unassigned.append(_unassigned(item, FindingStatus.FAIL, "configured_exclusion", reason))
            continue
        if state in {"unknown", "conflict"}:
            finding_status = FindingStatus.UNKNOWN if state == "unknown" else FindingStatus.CONFLICT
            unassigned.append(_unassigned(item, finding_status, "exclusion_fact_unresolved", reason))
            if field:
                missing.append(f"{item.line_item_id}.{field.value}")
            continue
        candidate_indexes.append(index)

    groups, grouping_unassigned, incompatibilities = _build_groups(
        request, applied_rule, items, candidate_indexes, duplicates, config
    )
    unassigned.extend(grouping_unassigned)

    for finding in duplicates:
        if finding.duplicate_type == "POTENTIAL" and applied_rule.duplicate_handling == DuplicateHandling.EXCLUDE_POTENTIAL:
            continue

    # Collect missing configured grouping facts for unassigned candidates.
    for item in items:
        for criterion in applied_rule.grouping_criteria:
            fact = _fact(item, criterion.field)
            if fact.availability == FactAvailability.MISSING:
                missing.append(f"{item.line_item_id}.{criterion.field.value}")

    response = _response(
        request, config, AssessmentStatus.PASS, groups, unassigned, duplicates,
        conflict_findings, missing, [applied_rule], ignored, applicability_unknown,
        incompatibilities=incompatibilities,
    )
    return response


def _response(request, config, status, groups, unassigned, duplicates,
              conflicts, missing, applied_rules, ignored, applicability_unknown,
              incompatibilities=None):
    review_reasons: list[str] = []
    warnings = [
        "Proposed groups reflect configured compatibility rules only; they are not legal eligibility determinations or submission authorization."
    ]
    if not applied_rules:
        review_reasons.append("no_applicable_approved_rule")
    if ignored:
        review_reasons.append("unapproved_or_disabled_rules_ignored")
    if applicability_unknown:
        review_reasons.append("rule_applicability_unknown")
    if conflicts:
        review_reasons.append("conflicting_line_item_or_rule_data")
    if missing:
        review_reasons.append("required_grouping_information_missing")
    if any(item.duplicate_type == "POTENTIAL" and item.human_review_required for item in duplicates):
        review_reasons.append("potential_duplicate_review")
    if any(item.duplicate_type == "SOURCE_REFERENCE_REUSED" for item in duplicates):
        review_reasons.append("source_reference_reused")
    if any(item.human_review_required for item in duplicates):
        review_reasons.append("duplicate_review_required")
    if any(rule.human_review_required for rule in applied_rules) or any(
        group.human_review_required for group in groups
    ):
        review_reasons.append("rule_requires_human_review")
    if any(item.status in {FindingStatus.UNKNOWN, FindingStatus.CONFLICT, FindingStatus.NEEDS_REVIEW}
           for item in unassigned):
        review_reasons.append("unassigned_item_requires_review")

    if conflicts:
        status = AssessmentStatus.CONFLICT
    elif not applied_rules:
        status = AssessmentStatus.UNKNOWN
    elif applicability_unknown or any(item.status == FindingStatus.UNKNOWN for item in unassigned):
        status = AssessmentStatus.UNKNOWN
    elif review_reasons:
        status = AssessmentStatus.NEEDS_REVIEW
    elif any(item.status == FindingStatus.FAIL for item in unassigned):
        status = AssessmentStatus.FAIL
    elif groups:
        status = AssessmentStatus.PASS
    else:
        status = AssessmentStatus.FAIL

    governance = build_agent_configuration_governance(
        agent_id="PY-11",
        config_obj=config,
        selected_rule=applied_rules[0] if applied_rules else None,
        as_of=request.assessment_timestamp.date(),
        has_active_rules=bool(applied_rules),
        ignored_rule_ids=[r.rule_id for r in ignored],
        conflict_detected=any(c.code == "overlapping_approved_rules" for c in conflicts),
    )
    return BatchAssessmentResponse(
        dispute_id=request.dispute_id,
        assessment_id=request.assessment_id,
        correlation_id=request.correlation_id,
        overall_status=status,
        proposed_groups=groups,
        unassigned_line_items=unassigned,
        duplicate_findings=duplicates,
        conflict_findings=conflicts,
        incompatibility_findings=incompatibilities or [],
        missing_information=_dedupe(missing + applicability_unknown),
        applied_rules=[AppliedRuleReference(
            rule_id=rule.rule_id, rule_version=rule.rule_version,
            source_reference=rule.source_reference, source_pinpoint=rule.source_pinpoint,
        ) for rule in applied_rules],
        human_review_required=bool(review_reasons),
        human_review_reasons=_dedupe(review_reasons),
        warnings=warnings,
        ruleset_version=config.ruleset_version,
        software_version=config.software_version,
        assessment_timestamp=request.assessment_timestamp,
        configuration_governance=governance,
    )
