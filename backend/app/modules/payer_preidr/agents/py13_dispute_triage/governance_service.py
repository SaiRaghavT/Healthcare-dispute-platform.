"""Trusted opt-in PY-13 rule governance and FR-026 three-tier handling service."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from ..py07_eligibility_pathway.governance_schemas import (
    GovernanceState,
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py08_deadline_compliance.governance_schemas import SourceReference, aware
from .canonical_adapter import read_canonical_records, validate_canonical
from .governance_schemas import (
    GovernanceLineageSummary,
    GovernedTriageResult,
    HandlingFactorName,
    HandlingTier,
    HandlingTierExplanation,
    HandlingTierPolicy,
    HandlingTierPolicySnapshot,
    HandlingTierRule,
    PriorityExplanation,
    TierFactorEvaluation,
    TriageApplicabilityFact,
    TriageEvaluationSnapshot,
    TriageExplanationPackage,
    TriageGovernanceFinding,
    TriageHandlingInputs,
    TriageRegistryEvent,
    TriageReleaseRecord,
    TriageRuleBundle,
    TriageRuleRegistry,
    TriageRuleSnapshot,
    TrustedTriageGovernanceContext,
)
from .graph import _fallback
from .integration_schemas import CanonicalTriageRecords, TrustedTriageContext
from .schemas import (
    Dimension,
    PY13Config,
    TriageAssessmentRequest,
    TriageAssessmentResponse,
    TriageRule,
    revalidate,
)
from .scoped_integration import run_scoped_py13
from .upstream_adapter import clone

PRODUCTION_TRIAGE_REGISTRY = TriageRuleRegistry()


def _validated(model, value):
    return clone(model, value)


def _blocked_response(payload, codes: list[str], *, conflict: bool = False) -> TriageAssessmentResponse:
    response = TriageAssessmentResponse.model_validate(_fallback({"payload": payload}, codes or ["triage_governance_blocked"]))
    return response.model_copy(
        update={
            "priority": None,
            "overall_score": None,
            "selected_rule_id": None,
            "selected_rule_version": None,
            "priority_status": "CONFLICT" if conflict else "UNKNOWN",
            "human_review_required": True,
            "human_review_reasons": list(dict.fromkeys(["triage_governance_blocked", *codes])),
        }
    )


def freeze_triage_rule(rule: TriageRule | dict, source: SourceReference | dict) -> TriageRuleSnapshot:
    rule = revalidate(TriageRule, rule)
    source = _validated(SourceReference, source)
    return TriageRuleSnapshot(rule_payload=snapshot_json(rule), source=source)


def freeze_handling_tier_policy(
    policy: HandlingTierPolicy | dict, source: SourceReference | dict
) -> HandlingTierPolicySnapshot:
    policy = revalidate(HandlingTierPolicy, policy)
    source = _validated(SourceReference, source)
    return HandlingTierPolicySnapshot(policy_payload=snapshot_json(policy), source=source)


def create_triage_release_record(
    bundle: TriageRuleBundle,
    *,
    released_by_reference: str,
    release_reference: str,
    released_at: datetime,
    authorized_release_references: frozenset[str] = frozenset(),
) -> TriageReleaseRecord:
    bundle = _validated(TriageRuleBundle, bundle)
    aware(released_at)
    if not isinstance(authorized_release_references, frozenset) or any(
        type(val) is not str or not val.strip() for val in authorized_release_references
    ):
        raise TypeError("authorized_release_references must be a frozenset of nonblank identifiers")
    if bundle.state != GovernanceState.APPROVED:
        raise ValueError("only APPROVED triage bundles may be released")
    if not isinstance(released_by_reference, str) or released_by_reference not in authorized_release_references:
        raise PermissionError("triage bundle release requires an authorized releaser")
    if released_at < bundle.approved_at or released_at >= bundle.review_due_at:
        raise ValueError("release timestamp must fall within approved review window")
    return TriageReleaseRecord(
        bundle_id=bundle.bundle_id,
        version=bundle.version,
        bundle_digest=bundle.digest,
        released_by_reference=released_by_reference,
        release_reference=release_reference,
        released_at=released_at,
    )


def _criteria(bundle: TriageRuleBundle) -> str:
    data = bundle.model_dump(mode="python")
    for field in (
        "state",
        "approver_reference",
        "approval_reference",
        "approved_at",
        "review_due_at",
        "retired_at",
        "triage_rule",
        "handling_tier_policy",
    ):
        data.pop(field)
    r_body = bundle.triage_rule.rule.model_dump(exclude={"approval_status", "approver", "enabled"})
    tp_body = bundle.handling_tier_policy.policy.model_dump(exclude={"approval_status", "approver", "enabled"})
    return snapshot_digest((data, r_body, bundle.triage_rule.source, tp_body, bundle.handling_tier_policy.source))


def _authorize(bundle: TriageRuleBundle, subject: str, now: datetime, approvers: frozenset[str]) -> None:
    aware(now)
    if not isinstance(approvers, frozenset) or any(type(v) is not str or not v.strip() for v in approvers):
        raise TypeError("authorized_approver_references must be a frozenset of nonblank strings")
    if not isinstance(subject, str) or not subject.strip():
        raise PermissionError("an authenticated subject is required")
    if bundle.state in {GovernanceState.APPROVED, GovernanceState.RETIRED}:
        if subject not in approvers:
            raise PermissionError("approval or retirement requires a trusted authorized approver")
        if bundle.state == GovernanceState.APPROVED and (
            bundle.approver_reference != subject or bundle.approved_at > now or bundle.review_due_at <= now
        ):
            raise PermissionError("approval identity and review window are not current")
        if bundle.state == GovernanceState.RETIRED and bundle.retired_at != now:
            raise PermissionError("retirement must bind the recorded transition timestamp")
    elif subject != bundle.owner_reference:
        raise PermissionError("draft/pending triage bundle changes require the authenticated owner")


def register_triage_bundle(
    registry: TriageRuleRegistry,
    bundle: TriageRuleBundle,
    *,
    registry_version: str,
    authenticated_subject: str,
    recorded_at: datetime,
) -> TriageRuleRegistry:
    registry = _validated(TriageRuleRegistry, registry)
    bundle = _validated(TriageRuleBundle, bundle)
    if bundle.state != GovernanceState.DRAFT:
        raise ValueError("new triage rule bundles must start in DRAFT state")
    if not registry_version.strip() or registry_version in {
        registry.version,
        *(ev.registry_version for ev in registry.history),
    }:
        raise ValueError("a new explicit registry_version is required")
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError("registry history timestamps cannot move backwards")
    if any((b.bundle_id, b.version) == (bundle.bundle_id, bundle.version) for b in registry.bundles):
        raise ValueError("triage bundle identity and version already exist")
    _authorize(bundle, authenticated_subject, recorded_at, frozenset())
    event = TriageRegistryEvent(
        subject=authenticated_subject,
        recorded_at=recorded_at,
        previous_registry_digest=registry.digest,
        registry_version=registry_version,
        after_snapshot=snapshot_json(bundle),
    )
    return TriageRuleRegistry(
        version=registry_version,
        bundles=(*registry.bundles, bundle),
        history=(*registry.history, event),
    )


def transition_triage_bundle(
    registry: TriageRuleRegistry,
    replacement: TriageRuleBundle,
    *,
    registry_version: str,
    authenticated_subject: str,
    recorded_at: datetime,
    authorized_approver_references: frozenset[str] = frozenset(),
) -> TriageRuleRegistry:
    registry = _validated(TriageRuleRegistry, registry)
    replacement = _validated(TriageRuleBundle, replacement)
    old = next(
        (b for b in registry.bundles if (b.bundle_id, b.version) == (replacement.bundle_id, replacement.version)),
        None,
    )
    allowed = {
        ("DRAFT", "PENDING_APPROVAL"),
        ("PENDING_APPROVAL", "DRAFT"),
        ("PENDING_APPROVAL", "APPROVED"),
        ("DRAFT", "RETIRED"),
        ("PENDING_APPROVAL", "RETIRED"),
        ("APPROVED", "RETIRED"),
    }
    if old is None or (old.state.value, replacement.state.value) not in allowed:
        raise ValueError("unsupported triage bundle governance transition")
    if (
        not registry_version.strip()
        or registry_version in {registry.version, *(ev.registry_version for ev in registry.history)}
        or _criteria(old) != _criteria(replacement)
    ):
        raise ValueError("transitions require a new registry revision and unchanged versioned triage/tier criteria")
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError("registry history timestamps cannot move backwards")
    _authorize(replacement, authenticated_subject, recorded_at, authorized_approver_references)
    event = TriageRegistryEvent(
        subject=authenticated_subject,
        recorded_at=recorded_at,
        previous_registry_digest=registry.digest,
        registry_version=registry_version,
        before_snapshot=snapshot_json(old),
        after_snapshot=snapshot_json(replacement),
    )
    return TriageRuleRegistry(
        version=registry_version,
        bundles=tuple(replacement if b == old else b for b in registry.bundles),
        history=(*registry.history, event),
    )


def authority_codes(bundle: TriageRuleBundle, policy: TrustedTriageGovernanceContext) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    if bundle.state == GovernanceState.RETIRED:
        issues.append(("UNKNOWN", "bundle_retired"))
    elif bundle.state != GovernanceState.APPROVED:
        issues.append(("UNKNOWN", "bundle_not_approved"))
    if bundle.digest not in policy.released_bundle_digests:
        issues.append(("UNKNOWN", "bundle_not_released"))

    matching_rel = [r for r in policy.release_records if r.bundle_id == bundle.bundle_id and r.version == bundle.version]
    exact_rel = [r for r in matching_rel if r.bundle_digest == bundle.digest]
    if matching_rel and not exact_rel:
        issues.append(("CONFLICT", "release_digest_mismatch"))
    elif not exact_rel:
        issues.append(("UNKNOWN", "release_record_missing"))
    else:
        rel = exact_rel[0]
        if (
            rel.released_by_reference not in policy.authorized_release_references
            or rel.released_at > policy.evaluation_at
            or (bundle.approved_at is not None and rel.released_at < bundle.approved_at)
            or (bundle.review_due_at is not None and rel.released_at >= bundle.review_due_at)
        ):
            issues.append(("UNKNOWN", "release_not_authorized_or_not_current"))

    if bundle.approver_reference not in policy.authorized_approver_references:
        issues.append(("UNKNOWN", "approver_not_authorized"))
    if bundle.approved_at is None or bundle.approved_at > policy.evaluation_at:
        issues.append(("UNKNOWN", "approval_missing_or_future"))
    if bundle.review_due_at is None or bundle.review_due_at <= policy.evaluation_at:
        issues.append(("UNKNOWN", "approval_review_expired"))
    if bundle.governing_timezone != policy.governing_timezone:
        issues.append(("UNKNOWN", "governing_timezone_not_bound"))

    rule = bundle.triage_rule.rule
    tier_policy = bundle.handling_tier_policy.policy
    if (rule.fixture_only or tier_policy.fixture_only) and not policy.allow_test_fixtures:
        issues.append(("UNKNOWN", "fixture_execution_denied"))

    for src in (bundle.triage_rule.source, bundle.handling_tier_policy.source):
        url_records = [e for e in policy.source_evidence if str(e.source_url) == str(src.source_url)]
        mismatched = [e for e in url_records if e.content_sha256 != src.source_sha256]
        matched = [e for e in url_records if e.content_sha256 == src.source_sha256]
        if mismatched and not matched:
            issues.append(("CONFLICT", "source_hash_mismatch"))
        elif not matched or not all(
            e.available
            and e.reviewed_by_reference in policy.authorized_source_reviewer_references
            and e.reviewed_at is not None
            and e.retrieved_at <= e.reviewed_at <= policy.evaluation_at
            and e.retrieved_at.date() >= src.publication_date
            for e in matched
        ):
            issues.append(("UNKNOWN", "rule_source_unverified"))

    deduped: list[tuple[str, str]] = []
    for item in issues:
        if item not in deduped:
            deduped.append(item)
    return deduped


def _superseded_bundles(registry: TriageRuleRegistry, policy: TrustedTriageGovernanceContext) -> set[tuple[str, str]]:
    superseded: set[tuple[str, str]] = set()
    for bundle in registry.bundles:
        if bundle.state == GovernanceState.APPROVED and bundle.digest in policy.released_bundle_digests:
            pending = [(bundle.bundle_id, ver) for ver in bundle.supersedes]
            while pending:
                key = pending.pop()
                if key in superseded:
                    continue
                superseded.add(key)
                parent = next(b for b in registry.bundles if (b.bundle_id, b.version) == key)
                pending.extend((parent.bundle_id, ver) for ver in parent.supersedes)
    return superseded


def _resolve_scope_fact(
    path: str,
    policy: TrustedTriageGovernanceContext,
) -> tuple[str | bool | int | None, tuple[str, str] | None]:
    facts = {f.field: f for f in policy.scope_facts}
    fact = facts.get(path)
    hint = policy.caller_scope_hints.get(path)
    if fact is None:
        return None, ("UNKNOWN", "scope_fact_unavailable_or_unverified")
    if fact.availability == "conflict":
        return None, ("CONFLICT", "scope_fact_conflict")
    if fact.availability == "missing":
        return None, ("UNKNOWN", "scope_fact_unavailable_or_unverified")
    if (
        fact.observed_at is None
        or fact.valid_until is None
        or not (fact.observed_at <= policy.evaluation_at < fact.valid_until)
        or not fact.evidence_references
        or not (set(fact.evidence_references) <= policy.verified_scope_evidence_references)
    ):
        return None, ("UNKNOWN", "scope_fact_unavailable_or_unverified")
    if hint is not None and (hint != fact.value or type(hint) is not type(fact.value)):
        return None, ("CONFLICT", "caller_scope_hint_conflict")
    return fact.value, None


def _bundle_applicability(
    bundle: TriageRuleBundle,
    request: TriageAssessmentRequest,
    scope,
    service_dates: tuple[date | None, ...],
    policy: TrustedTriageGovernanceContext,
) -> tuple[str, str]:
    if bundle.jurisdiction != "*":
        jur, err = _resolve_scope_fact("jurisdiction_context.state", policy)
        if err:
            return err
        if not isinstance(jur, str):
            return "UNKNOWN", "jurisdiction_fact_invalid"
        if jur != bundle.jurisdiction:
            return "NOT_APPLICABLE", "jurisdiction_not_applicable"

    if bundle.payer_references != ("*",):
        facts = {f.field: f for f in policy.scope_facts}
        payer_fact = facts.get("payer_context.payer_id")
        trusted_payer: str | None = None
        if payer_fact is not None:
            pval, perr = _resolve_scope_fact("payer_context.payer_id", policy)
            if perr:
                return perr
            if not isinstance(pval, str):
                return "UNKNOWN", "payer_fact_invalid"
            trusted_payer = pval
        caller_org = str(scope.caller_organization_id)
        if trusted_payer is not None and trusted_payer != caller_org:
            return "CONFLICT", "payer_identity_conflict"
        if request.payer_entity_reference is not None and request.payer_entity_reference != caller_org:
            return "CONFLICT", "payer_identity_conflict"
        resolved_payer = trusted_payer or caller_org
        if resolved_payer not in bundle.payer_references:
            return "NOT_APPLICABLE", "payer_not_applicable"

    for constraint in bundle.scope.constraints:
        val, err = _resolve_scope_fact(constraint.field, policy)
        if err:
            return err
        if val not in constraint.accepted_values:
            return "NOT_APPLICABLE", "scope_not_applicable"

    if bundle.applicability_date_basis == "assessment_date":
        days: list[date] = [policy.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone)).date()]
    else:
        if not service_dates or any(day is None for day in service_dates):
            return "UNKNOWN", "effective_date_basis_unavailable"
        days = list(service_dates)  # type: ignore[arg-type]

    inside_bundle = [
        bundle.effective_from <= day and (bundle.effective_to is None or day <= bundle.effective_to) for day in days
    ]
    if not any(inside_bundle):
        return "NOT_APPLICABLE", "effective_interval_not_applicable"
    if not all(inside_bundle):
        return "CONFLICT", "mixed_line_effective_applicability"

    for constituent in (bundle.triage_rule.rule, bundle.handling_tier_policy.policy):
        inside_c = [
            constituent.effective_from <= day and (constituent.effective_to is None or day <= constituent.effective_to)
            for day in days
        ]
        if any(inside_c) and not all(inside_c):
            return "CONFLICT", "mixed_constituent_effective_applicability"
        if not all(inside_c):
            return "NOT_APPLICABLE", "constituent_effective_interval_not_applicable"

    return "APPLICABLE", "bundle_applicable"


def select_triage_bundle(
    registry: TriageRuleRegistry,
    policy: TrustedTriageGovernanceContext,
    request: TriageAssessmentRequest,
    scope,
    canonical_records: CanonicalTriageRecords | None = None,
) -> tuple[TriageRuleBundle | None, tuple[TriageGovernanceFinding, ...]]:
    scoped_line_ids = scope.line_ids
    if canonical_records is not None and scoped_line_ids:
        service_dates: tuple[date | None, ...] = tuple(
            line.service_date for line in canonical_records.lines if line.line_item_id in scoped_line_ids
        )
    elif canonical_records is not None:
        service_dates = tuple(line.service_date for line in canonical_records.lines)
    else:
        service_dates = ()

    superseded = _superseded_bundles(registry, policy)
    findings: list[TriageGovernanceFinding] = []
    matches: list[TriageRuleBundle] = []
    uncertain = False

    def note(code: str, status: str = "UNKNOWN", bundle: TriageRuleBundle | None = None) -> None:
        findings.append(
            TriageGovernanceFinding(
                code=code,
                status=status,  # type: ignore[arg-type]
                bundle_id=bundle.bundle_id if bundle else None,
                bundle_version=bundle.version if bundle else None,
            )
        )

    requested = policy.requested_bundle
    if requested is not None:
        req_key = (requested.bundle_id, requested.version)
        if req_key in superseded:
            note("requested_bundle_superseded", "UNKNOWN")
            uncertain = True
        elif not any((b.bundle_id, b.version) == req_key for b in registry.bundles):
            note("requested_bundle_not_found", "UNKNOWN")
            uncertain = True

    for bundle in registry.bundles:
        key = (bundle.bundle_id, bundle.version)
        if requested is not None and key != (requested.bundle_id, requested.version):
            continue
        if key in superseded:
            note("bundle_superseded", "INFO", bundle)
            continue
        if bundle.state == GovernanceState.RETIRED:
            note("bundle_retired", "UNKNOWN" if requested else "INFO", bundle)
            if requested:
                uncertain = True
            continue
        if bundle.state != GovernanceState.APPROVED:
            note("bundle_not_approved", "UNKNOWN" if requested else "INFO", bundle)
            if requested:
                uncertain = True
            continue
        if bundle.digest not in policy.released_bundle_digests:
            note("bundle_not_released", "UNKNOWN" if requested else "INFO", bundle)
            if requested:
                uncertain = True
            continue

        state, code = _bundle_applicability(bundle, request, scope, service_dates, policy)
        if state == "NOT_APPLICABLE":
            note(code, "INFO", bundle)
            continue
        if state != "APPLICABLE":
            note(code, state, bundle)
            uncertain = True
            continue

        auth_issues = authority_codes(bundle, policy)
        if auth_issues:
            for st, issue_code in auth_issues:
                note(issue_code, st, bundle)
            uncertain = True
        else:
            matches.append(bundle)

    if len(matches) > 1:
        note("ambiguous_applicable_triage_bundles", "CONFLICT")
    if not matches and not any(f.status in {"UNKNOWN", "CONFLICT"} for f in findings):
        note("no_applicable_approved_released_bundle", "UNKNOWN")
    selected = matches[0] if len(matches) == 1 and not uncertain else None
    return selected, tuple(findings)


def _resolve_tier_factors(
    tier_policy: HandlingTierPolicy,
    scoped_result,
    py12_view,
    canonical_records: CanonicalTriageRecords,
    handling_inputs: TriageHandlingInputs,
    trusted_ctx: TrustedTriageContext,
    evidence_verifier,
    policy: TrustedTriageGovernanceContext,
) -> tuple[dict[HandlingFactorName, tuple[str, object, tuple[str, ...]]], tuple[TierFactorEvaluation, ...]]:
    now = trusted_ctx.evaluation_at
    assessment = scoped_result.assessment
    dim_map = {d.dimension: d for d in assessment.dimensions}
    signals = {s.factor: s for s in handling_inputs.signals}

    resolved: dict[HandlingFactorName, tuple[str, object, tuple[str, ...]]] = {}
    eval_items: list[TierFactorEvaluation] = []

    def record_factor(factor: HandlingFactorName, status: str, val: object, refs: tuple[str, ...] = (), note: str | None = None):
        resolved[factor] = (status, val, refs)
        eval_items.append(
            TierFactorEvaluation(
                factor=factor,
                status=status,  # type: ignore[arg-type]
                value=str(val) if status == "AVAILABLE" and val is not None else None,
                source_references=refs,
                note=note,
            )
        )

    # 1. Amount & 2. Fees from verified PY-12 FinancialAssessmentResponse
    if py12_view is None:
        record_factor("amount", "MISSING", None, (), "Verified PY-12 assessment unavailable.")
        record_factor("fees", "MISSING", None, (), "Verified PY-12 fees unavailable.")
    else:
        fin = py12_view.assessment.assessment
        if tier_policy.currency and fin.currency.upper() != tier_policy.currency:
            record_factor("amount", "CONFLICT", None, ("PY-12:currency",), f"Currency {fin.currency} conflicts with policy {tier_policy.currency}.")
            record_factor("fees", "CONFLICT", None, ("PY-12:currency",), f"Currency {fin.currency} conflicts with policy {tier_policy.currency}.")
        else:
            basis = tier_policy.amount_basis
            amt = getattr(fin, basis) if basis else fin.remaining_disputed_amount
            if amt is None or fin.status.value == "UNKNOWN":
                record_factor("amount", "MISSING", None, ("PY-12",), "PY-12 amount unavailable.")
            elif fin.status.value == "CONFLICT":
                record_factor("amount", "CONFLICT", None, ("PY-12:conflict",), "PY-12 financial conflict.")
            else:
                record_factor("amount", "AVAILABLE", amt, (f"PY-12:{basis or 'remaining_disputed_amount'}",))

            if fin.status.value == "CONFLICT":
                record_factor("fees", "CONFLICT", None, ("PY-12:conflict",), "PY-12 financial conflict.")
            elif fin.status.value == "UNKNOWN":
                record_factor("fees", "MISSING", None, ("PY-12",), "PY-12 assessment status is UNKNOWN.")
            elif tier_policy.fee_basis == "first_scenario_costs":
                if not fin.scenarios or fin.scenarios[0].costs is None:
                    record_factor("fees", "MISSING", None, ("PY-12:scenarios",), "First scenario costs unavailable.")
                else:
                    record_factor("fees", "AVAILABLE", fin.scenarios[0].costs, (f"PY-12:scenario:{fin.scenarios[0].scenario_id}",))
            elif tier_policy.fee_basis == "max_scenario_costs":
                if not fin.scenarios or any(s.costs is None for s in fin.scenarios):
                    record_factor("fees", "MISSING", None, ("PY-12:scenarios",), "All scenario costs required for max_scenario_costs basis.")
                else:
                    max_fee = max(s.costs for s in fin.scenarios if s.costs is not None)
                    record_factor("fees", "AVAILABLE", max_fee, ("PY-12:scenarios:max_costs",))
            else:
                if fin.scenarios and fin.scenarios[0].costs is not None:
                    record_factor("fees", "AVAILABLE", fin.scenarios[0].costs, ("PY-12:scenario_costs",))
                else:
                    record_factor("fees", "MISSING", None, ("PY-12:scenarios",), "No fee basis or scenario costs available.")

    # 3. Eligibility, 4. Deadline, 5. Evidence from verified PY-13 dimensions
    for factor, dim_key in (
        ("eligibility", Dimension.ELIGIBILITY_PATHWAY),
        ("deadline", Dimension.DEADLINE_URGENCY),
        ("evidence", Dimension.EVIDENCE_COMPLETENESS),
    ):
        d = dim_map.get(dim_key)
        if d is None or d.category == "unknown":
            record_factor(factor, "MISSING", None, tuple(d.source_references if d else ()), f"{factor} category is unknown.")  # type: ignore[arg-type]
        elif d.category == "conflict":
            record_factor(factor, "CONFLICT", None, tuple(d.source_references), f"{factor} reported conflict.")  # type: ignore[arg-type]
        else:
            record_factor(factor, "AVAILABLE", d.category, tuple(d.source_references))  # type: ignore[arg-type]

    # 6. Human review & 7. Escalation booleans
    record_factor("human_review_required", "AVAILABLE", assessment.human_review_required, ("PY-13:human_review_required",))
    record_factor("escalation_required", "AVAILABLE", assessment.escalation_required, ("PY-13:escalation_required",))

    # 8. Trusted tier signals: outcome, provider, service, precedent, effort
    scoped_lines = [l for l in canonical_records.lines if not trusted_ctx.scope.line_ids or l.line_item_id in trusted_ctx.scope.line_ids]
    canonical_services = sorted({l.service_code.strip() for l in scoped_lines if l.service_code and l.service_code.strip()})

    for factor in ("outcome", "provider", "service", "precedent", "effort"):
        sig = signals.get(factor)  # type: ignore[arg-type]
        if sig is not None:
            refs = tuple(sig.evidence_references)
            if sig.availability == "conflict":
                record_factor(factor, "CONFLICT", None, (sig.source_reference, *refs), f"{factor} reported conflict.")  # type: ignore[arg-type]
            elif sig.availability == "missing":
                record_factor(factor, "MISSING", None, (sig.source_reference, *refs), f"{factor} reported missing.")  # type: ignore[arg-type]
            elif (
                sig.observed_at is None
                or sig.valid_until is None
                or not (sig.observed_at <= now < sig.valid_until)
                or not refs
                or not (set(refs) <= handling_inputs.verified_evidence_references)
                or evidence_verifier is None
                or evidence_verifier(trusted_ctx.subject_reference, trusted_ctx.scope, frozenset(refs), now) is not True
            ):
                record_factor(factor, "MISSING", None, (sig.source_reference, *refs), f"{factor} signal stale, unverified, or revoked.")  # type: ignore[arg-type]
            else:
                record_factor(factor, "AVAILABLE", sig.value, (sig.source_reference, *refs))  # type: ignore[arg-type]
        elif factor == "service":
            if len(canonical_services) == 1:
                record_factor("service", "AVAILABLE", canonical_services[0], (f"canonical.line_service:{canonical_services[0]}",))
            elif len(canonical_services) > 1:
                record_factor("service", "CONFLICT", None, tuple(f"canonical.line_service:{s}" for s in canonical_services), "Multiple distinct canonical service codes in scope.")
            else:
                record_factor("service", "MISSING", None, (), "Canonical service code unavailable.")
        else:
            record_factor(factor, "MISSING", None, (), f"Verified {factor} signal unavailable.")  # type: ignore[arg-type]

    return resolved, tuple(eval_items)


def _match_tier_rule(rule: HandlingTierRule, resolved: dict[HandlingFactorName, tuple[str, object, tuple[str, ...]]]) -> bool:
    if rule.min_amount is not None and resolved["amount"][1] < rule.min_amount:  # type: ignore[operator]
        return False
    if rule.max_amount is not None and resolved["amount"][1] > rule.max_amount:  # type: ignore[operator]
        return False
    if rule.min_fees is not None and resolved["fees"][1] < rule.min_fees:  # type: ignore[operator]
        return False
    if rule.max_fees is not None and resolved["fees"][1] > rule.max_fees:  # type: ignore[operator]
        return False
    for attr, factor in (
        ("eligibility_statuses", "eligibility"),
        ("deadline_categories", "deadline"),
        ("outcome_values", "outcome"),
        ("provider_values", "provider"),
        ("service_values", "service"),
        ("precedent_values", "precedent"),
        ("effort_values", "effort"),
        ("evidence_categories", "evidence"),
    ):
        allowed = getattr(rule, attr)
        if allowed is not None and resolved[factor][1] not in allowed:  # type: ignore[index]
            return False
    if rule.human_review_required is not None and resolved["human_review_required"][1] is not rule.human_review_required:
        return False
    if rule.escalation_required is not None and resolved["escalation_required"][1] is not rule.escalation_required:
        return False
    return True


def _evaluate_handling_tier(
    bundle: TriageRuleBundle,
    scoped_result,
    py12_view,
    canonical_records: CanonicalTriageRecords,
    handling_inputs: TriageHandlingInputs,
    trusted_ctx: TrustedTriageContext,
    evidence_verifier,
    policy: TrustedTriageGovernanceContext,
) -> tuple[HandlingTierExplanation, list[TriageGovernanceFinding]]:
    tier_policy = bundle.handling_tier_policy.policy
    policy_ref = f"{tier_policy.policy_id}@{tier_policy.policy_version}"
    tier_findings: list[TriageGovernanceFinding] = []
    resolved, factor_evals = _resolve_tier_factors(
        tier_policy,
        scoped_result,
        py12_view,
        canonical_records,
        handling_inputs,
        trusted_ctx,
        evidence_verifier,
        policy,
    )
    needed = set().union(*(rule.required_factors() for rule in tier_policy.tier_rules))
    needed_evals = tuple(item for item in factor_evals if item.factor in needed)

    conflicts = [f for f in needed if resolved[f][0] == "CONFLICT"]
    missing = [f for f in needed if resolved[f][0] == "MISSING"]
    if conflicts:
        tier_findings.append(
            TriageGovernanceFinding(
                code="handling_tier_factor_conflict",
                status="CONFLICT",
                bundle_id=bundle.bundle_id,
                bundle_version=bundle.version,
                references=tuple(sorted(conflicts)),
            )
        )
        return (
            HandlingTierExplanation(
                tier_status="CONFLICT",
                selected_tier=None,
                policy_reference=policy_ref,
                factor_evaluations=needed_evals,
            ),
            tier_findings,
        )
    if missing:
        tier_findings.append(
            TriageGovernanceFinding(
                code="handling_tier_factor_unavailable",
                status="UNKNOWN",
                bundle_id=bundle.bundle_id,
                bundle_version=bundle.version,
                references=tuple(sorted(missing)),
            )
        )
        return (
            HandlingTierExplanation(
                tier_status="UNKNOWN",
                selected_tier=None,
                policy_reference=policy_ref,
                factor_evaluations=needed_evals,
            ),
            tier_findings,
        )

    matched = [rule for rule in tier_policy.tier_rules if _match_tier_rule(rule, resolved)]
    if len(matched) > 1:
        tier_findings.append(
            TriageGovernanceFinding(
                code="overlapping_handling_tier_rules",
                status="CONFLICT",
                bundle_id=bundle.bundle_id,
                bundle_version=bundle.version,
                references=tuple(r.tier_rule_id for r in matched),
            )
        )
        return (
            HandlingTierExplanation(
                tier_status="CONFLICT",
                selected_tier=None,
                policy_reference=policy_ref,
                factor_evaluations=needed_evals,
            ),
            tier_findings,
        )
    if not matched:
        tier_findings.append(
            TriageGovernanceFinding(
                code="no_matching_handling_tier_rule",
                status="UNKNOWN",
                bundle_id=bundle.bundle_id,
                bundle_version=bundle.version,
            )
        )
        return (
            HandlingTierExplanation(
                tier_status="UNKNOWN",
                selected_tier=None,
                policy_reference=policy_ref,
                factor_evaluations=needed_evals,
            ),
            tier_findings,
        )

    chosen = matched[0]
    return (
        HandlingTierExplanation(
            tier_status="ASSIGNED",
            selected_tier=chosen.target_tier,
            policy_reference=policy_ref,
            matched_tier_rule_id=chosen.tier_rule_id,
            matched_rationale=chosen.rationale,
            factor_evaluations=needed_evals,
        ),
        tier_findings,
    )


def run_governed_py13(
    payload: TriageAssessmentRequest | dict,
    *,
    governance: TrustedTriageGovernanceContext,
    context: TrustedTriageContext | dict,
    registry: TriageRuleRegistry = PRODUCTION_TRIAGE_REGISTRY,
    handling_inputs: TriageHandlingInputs | dict | None = None,
    records=None,
    session=None,
    py05=None,
    py07=None,
    py08=None,
    py11=None,
    py12=None,
    provider_verifier=None,
    evidence_verifier=None,
) -> GovernedTriageResult:
    """Execute governed PY-13 priority scoring and FR-026 three-tier handling with immutable audit snapshots."""
    findings: list[TriageGovernanceFinding] = []
    selected: TriageRuleBundle | None = None
    scoped = None
    current_registry = PRODUCTION_TRIAGE_REGISTRY
    policy: TrustedTriageGovernanceContext | None = None
    parsed_handling = TriageHandlingInputs()
    canonical_payload: dict = {}
    upstream_payload: dict = {}
    input_data: dict | TriageAssessmentRequest = {"rejected_input": True}
    rejected_registry_digest: str | None = None
    request = payload
    tier_expl = HandlingTierExplanation(tier_status="UNCONFIGURED", selected_tier=None)

    def note(code: str, status: str = "UNKNOWN", bundle: TriageRuleBundle | None = None, refs: tuple[str, ...] = ()) -> None:
        findings.append(
            TriageGovernanceFinding(
                code=code,
                status=status,  # type: ignore[arg-type]
                bundle_id=bundle.bundle_id if bundle else None,
                bundle_version=bundle.version if bundle else None,
                references=refs,
            )
        )

    try:
        request = revalidate(TriageAssessmentRequest, payload)
        input_data = request
        try:
            current_registry = _validated(TriageRuleRegistry, registry)
        except Exception:
            try:
                from ..py12_financial_exposure.upstream_adapter import _check_budget

                _check_budget(registry, allow_urls=True)
                rejected_registry_digest = snapshot_digest(registry)
            except Exception:
                pass
            raise ValueError("triage_registry_invalid") from None

        if not isinstance(governance, TrustedTriageGovernanceContext):
            raise ValueError("trusted_triage_governance_context_required")
        policy = _validated(TrustedTriageGovernanceContext, governance)
        trusted_ctx = clone(TrustedTriageContext, context)
        if handling_inputs is not None:
            parsed_handling = _validated(TriageHandlingInputs, handling_inputs)

        if request.assessment_timestamp != policy.evaluation_at or trusted_ctx.evaluation_at != policy.evaluation_at:
            raise ValueError("trusted_evaluation_clock_mismatch")
        if policy.governing_timezone is None:
            raise ValueError("explicit_governing_timezone_required")
        if policy.canonical_scope_digest != snapshot_digest(trusted_ctx.scope):
            raise ValueError("governance_scope_not_bound")
        if current_registry.digest != policy.expected_registry_digest:
            raise ValueError("registry_not_current")
        if (records is None) == (session is None):
            raise ValueError("one_canonical_source_required")

        canonical_rows = (
            read_canonical_records(session, trusted_ctx.scope)
            if session is not None
            else clone(CanonicalTriageRecords, records)
        )
        canonical_problems, _, _ = validate_canonical(request, trusted_ctx.scope, canonical_rows)
        canonical_digest = snapshot_digest(canonical_rows)
        provider_ok = (
            provider_verifier is not None
            and provider_verifier(
                trusted_ctx.subject_reference,
                "canonical",
                trusted_ctx.canonical_provider_reference,
                trusted_ctx.scope,
                str(trusted_ctx.scope.dispute_id),
                canonical_digest,
                canonical_digest,
                trusted_ctx.evaluation_at,
            )
            is True
        )
        canonical_payload = {
            "preflight": {
                "scope": trusted_ctx.scope,
                "records_digest": canonical_digest,
                "findings": canonical_problems,
            }
        }
        for f in canonical_problems:
            if f.status in {"CONFLICT", "UNKNOWN"}:
                note(f"canonical:{f.code}", f.status, refs=f.references)
        if not provider_ok:
            note("canonical:canonical_provider_not_authorized", "UNKNOWN")

        if provider_ok and not any(f.status in {"UNKNOWN", "CONFLICT"} for f in canonical_problems):
            selected, sel_findings = select_triage_bundle(
                current_registry, policy, request, trusted_ctx.scope, canonical_rows
            )
            findings.extend(sel_findings)

            if selected is not None:
                cfg = PY13Config(
                    ruleset_version=f"{selected.bundle_id}@{selected.version}",
                    rules=[selected.triage_rule.rule],
                    allow_test_fixtures=policy.allow_test_fixtures,
                )
                scoped = run_scoped_py13(
                    request,
                    context=trusted_ctx,
                    records=canonical_rows if session is None else None,
                    session=session,
                    py05=py05,
                    py07=py07,
                    py08=py08,
                    py11=py11,
                    py12=py12,
                    config=cfg,
                    provider_verifier=provider_verifier,
                    evidence_verifier=evidence_verifier,
                )
                response = scoped.assessment
                canonical_payload["scoped"] = restore_snapshot(scoped.canonical_snapshot)
                upstream_payload = {
                    "context": trusted_ctx,
                    "scoped_upstream": restore_snapshot(scoped.upstream_snapshot),
                }
                for f in scoped.findings:
                    if f.status in {"CONFLICT", "UNKNOWN", "FAIL"}:
                        note(f"{f.source}:{f.code}", "CONFLICT" if f.status == "CONFLICT" else "UNKNOWN", selected, f.references)

                if scoped.status == "READY" and response.priority_status == "CONFIGURED":
                    upstream_assessments = upstream_payload["scoped_upstream"].get("assessments", {})
                    py12_view = None
                    if "PY-12" in upstream_assessments:
                        from .integration_schemas import PY12TriageContext

                        py12_view = PY12TriageContext.model_validate(upstream_assessments["PY-12"])
                    tier_expl, tier_findings = _evaluate_handling_tier(
                        selected,
                        scoped,
                        py12_view,
                        canonical_rows,
                        parsed_handling,
                        trusted_ctx,
                        evidence_verifier,
                        policy,
                    )
                    findings.extend(tier_findings)
                    # Post-check evidence verifier on handling signal references before finalizing assigned tier
                    if tier_expl.tier_status == "ASSIGNED":
                        tier_policy = selected.handling_tier_policy.policy
                        needed_factors = set().union(*(r.required_factors() for r in tier_policy.tier_rules))
                        used_signals = [
                            s for s in parsed_handling.signals if s.factor in needed_factors and s.availability == "available"
                        ]
                        if used_signals and (
                            evidence_verifier is None
                            or any(
                                evidence_verifier(
                                    trusted_ctx.subject_reference,
                                    trusted_ctx.scope,
                                    frozenset(s.evidence_references),
                                    trusted_ctx.evaluation_at,
                                )
                                is not True
                                for s in used_signals
                            )
                        ):
                            all_sig_refs = tuple(sorted({ref for s in used_signals for ref in s.evidence_references}))
                            note("handling_signal_evidence_revoked", "UNKNOWN", selected, all_sig_refs)
                            tier_expl = HandlingTierExplanation(
                                tier_status="UNKNOWN",
                                selected_tier=None,
                                policy_reference=tier_expl.policy_reference,
                                factor_evaluations=tier_expl.factor_evaluations,
                            )
                else:
                    tier_expl = HandlingTierExplanation(
                        tier_status="CONFLICT" if scoped.status == "CONFLICT" or response.priority_status == "CONFLICT" else "UNKNOWN",
                        selected_tier=None,
                        policy_reference=f"{selected.handling_tier_policy.policy.policy_id}@{selected.handling_tier_policy.policy.policy_version}",
                    )
            else:
                # Preserve verified overdue escalation cleanly with empty PY13Config and no priority/score/tier.
                fallback_scoped = run_scoped_py13(
                    request,
                    context=trusted_ctx,
                    records=canonical_rows if session is None else None,
                    session=session,
                    py05=py05,
                    py07=py07,
                    py08=py08,
                    py11=py11,
                    py12=py12,
                    config=PY13Config(),
                    provider_verifier=provider_verifier,
                    evidence_verifier=evidence_verifier,
                )
                for f in fallback_scoped.findings:
                    if f.status in {"CONFLICT", "UNKNOWN", "FAIL"}:
                        note(f"{f.source}:{f.code}", "CONFLICT" if f.status == "CONFLICT" else "UNKNOWN", refs=f.references)
                has_conflict = any(f.status == "CONFLICT" for f in findings)
                blocked = _blocked_response(request, [f.code for f in findings], conflict=has_conflict)
                fb_resp = fallback_scoped.assessment
                response = blocked.model_copy(
                    update={
                        "dimensions": fb_resp.dimensions,
                        "escalation_required": fb_resp.escalation_required,
                        "escalation_reasons": fb_resp.escalation_reasons,
                        "recommended_actions": fb_resp.recommended_actions,
                        "missing_information": list(dict.fromkeys([*blocked.missing_information, *fb_resp.missing_information])),
                        "source_references": list(dict.fromkeys([*fb_resp.source_references, *(r for f in findings for r in f.references)])),
                    }
                )
                tier_expl = HandlingTierExplanation(
                    tier_status="CONFLICT" if has_conflict else "UNCONFIGURED" if not current_registry.bundles else "UNKNOWN",
                    selected_tier=None,
                )
        else:
            has_conflict = any(f.status == "CONFLICT" for f in findings)
            response = _blocked_response(request, [f.code for f in findings], conflict=has_conflict)
            tier_expl = HandlingTierExplanation(tier_status="CONFLICT" if has_conflict else "UNKNOWN", selected_tier=None)
    except Exception as exc:
        allowed = {
            "triage_registry_invalid",
            "trusted_triage_governance_context_required",
            "trusted_evaluation_clock_mismatch",
            "explicit_governing_timezone_required",
            "governance_scope_not_bound",
            "registry_not_current",
            "one_canonical_source_required",
            "canonical_reader_has_pending_writes",
        }
        code = str(exc) if type(exc) is ValueError and str(exc) in allowed else "triage_governance_unavailable"
        note(code)
        selected = None
        scoped = None
        response = _blocked_response(payload, [f.code for f in findings], conflict=False)
        tier_expl = HandlingTierExplanation(tier_status="UNKNOWN", selected_tier=None)

    if policy is None:
        policy = TrustedTriageGovernanceContext(evaluation_at=response.assessment_timestamp)

    selection_status = (
        "SELECTED"
        if selected is not None
        else "CONFLICT"
        if any(f.status == "CONFLICT" for f in findings)
        else "UNKNOWN"
    )
    rel_used = (
        next(
            (
                r
                for r in policy.release_records
                if selected is not None
                and r.bundle_id == selected.bundle_id
                and r.version == selected.version
                and r.bundle_digest == selected.digest
            ),
            None,
        )
        if selected is not None
        else None
    )
    explanation = TriageExplanationPackage(
        priority_explanation=PriorityExplanation(
            priority_status=response.priority_status,
            priority=response.priority,
            overall_score=response.overall_score,
            selected_rule_reference=(
                f"{response.selected_rule_id}@{response.selected_rule_version}"
                if response.selected_rule_id and response.selected_rule_version
                else None
            ),
            dimension_rationales=tuple(
                f"{d.dimension.value}={d.category}" for d in response.dimensions
            ),
        ),
        handling_tier_explanation=tier_expl,
        missing_information=tuple(response.missing_information),
        conflict_codes=tuple(f.code for f in findings if f.status == "CONFLICT"),
        governance_lineage=GovernanceLineageSummary(
            bundle_id=selected.bundle_id if selected else None,
            bundle_version=selected.version if selected else None,
            bundle_digest=selected.digest if selected else None,
            release_reference=rel_used.release_reference if rel_used else None,
            release_digest=snapshot_digest(rel_used) if rel_used else None,
            approver_reference=selected.approver_reference if selected else None,
            approved_at=selected.approved_at if selected else None,
            source_references=(
                tuple(dict.fromkeys([str(selected.triage_rule.source.source_url), str(selected.handling_tier_policy.source.source_url)]))
                if selected
                else ()
            ),
            source_sha256_hashes=(
                tuple(dict.fromkeys([selected.triage_rule.source.source_sha256, selected.handling_tier_policy.source.source_sha256]))
                if selected
                else ()
            ),
        ),
        human_review_required=response.human_review_required,
        human_review_reasons=tuple(response.human_review_reasons),
        escalation_required=response.escalation_required,
        escalation_reasons=tuple(response.escalation_reasons),
    )

    values = {
        "input": input_data,
        "registry": current_registry,
        "policy": policy,
        "canonical": canonical_payload,
        "upstream": upstream_payload,
        "selected_bundle": selected,
        "handling_inputs": parsed_handling,
        "explanation": explanation,
        "scoped_result": scoped,
        "result": response,
    }
    audit = TriageEvaluationSnapshot(
        evaluation_at=policy.evaluation_at,
        selection_status=selection_status,
        tier_status=tier_expl.tier_status,
        selected_handling_tier=tier_expl.selected_tier,
        findings=tuple(findings),
        rejected_registry_digest=rejected_registry_digest,
        **{
            f"{name}_snapshot": snapshot_json(value) if value is not None else None
            for name, value in values.items()
        },
        **{
            f"{name}_digest": snapshot_digest(value) if value is not None else None
            for name, value in values.items()
        },
    )
    return GovernedTriageResult(audit=audit)


def verify_triage_evaluation_replay(audit: TriageEvaluationSnapshot) -> TriageEvaluationSnapshot:
    """Validate immutable snapshot digests and governance/tier/priority invariants."""
    return TriageEvaluationSnapshot.model_validate(audit.model_dump(mode="python"))
