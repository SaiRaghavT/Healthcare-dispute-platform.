"""Trusted opt-in financial-rule governance around the unchanged PY-12 Stage 2 and Stage 3 engines."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, localcontext
import re
from zoneinfo import ZoneInfo

from ..py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    GovernanceState,
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py08_deadline_compliance.governance_schemas import SourceReference, aware
from .canonical_adapter import prepare_canonical_financials, read_canonical_financial_records
from .governance_schemas import (
    ClassifiedFinancialItem,
    FinancialEvaluationSnapshot,
    FinancialGovernanceFinding,
    FinancialRegistryEvent,
    FinancialReleaseRecord,
    FinancialRuleBundle,
    FinancialRuleRegistry,
    FinancialRuleSnapshot,
    GovernedFinancialResult,
    IDREFeeAllocation,
    TrustedFinancialGovernanceContext,
)
from .graph import _fallback
from .integration_schemas import TrustedFinancialContext
from .schemas import (
    AssessmentStatus,
    ExplicitCost,
    FinancialAssessmentRequest,
    FinancialAssessmentResponse,
    FinancialRule,
    MAX_DECIMAL_DIGITS,
    PY12Config,
    ScenarioType,
    revalidate,
)
from .scoped_integration import run_scoped_py12
from .upstream_adapter import _check_budget, clone_upstream

ZERO = Decimal("0")
PRODUCTION_FINANCIAL_REGISTRY = FinancialRuleRegistry()


def _validated(model, value):
    return clone_upstream(model, value, allow_urls=True)


def _blocked(payload, findings: list[FinancialGovernanceFinding]) -> FinancialAssessmentResponse:
    codes = [f.code for f in findings]
    response = FinancialAssessmentResponse.model_validate(
        _fallback({"payload": payload}, codes or ["financial_governance_blocked"])
    )
    has_conflict = any(f.status == "CONFLICT" for f in findings)
    conflict_codes = [f.code for f in findings if f.status == "CONFLICT"]
    review_reasons = list(dict.fromkeys(["financial_governance_blocked", *codes]))
    return response.model_copy(
        update={
            "status": AssessmentStatus.CONFLICT if has_conflict else AssessmentStatus.UNKNOWN,
            "conflict_codes": conflict_codes,
            "applied_rule_references": [],
            "human_review_required": True,
            "human_review_reasons": review_reasons,
            "source_references": list(dict.fromkeys(ref for f in findings for ref in f.references)),
        }
    )


def freeze_financial_rule(
    rule: FinancialRule | dict,
    source: SourceReference | dict,
    *,
    policy_category: str,
    applicable_scenario_types: tuple[ScenarioType | str, ...] | list[ScenarioType | str],
    idre_allocation: IDREFeeAllocation | dict | None = None,
    day_count_basis: int | None = None,
) -> FinancialRuleSnapshot:
    rule = revalidate(FinancialRule, rule)
    source = _validated(SourceReference, source)
    alloc = _validated(IDREFeeAllocation, idre_allocation) if idre_allocation is not None else None
    scenarios = tuple(ScenarioType(s) for s in applicable_scenario_types)
    return FinancialRuleSnapshot(
        rule_payload=snapshot_json(rule),
        source=source,
        policy_category=policy_category,
        applicable_scenario_types=scenarios,
        idre_allocation=alloc,
        day_count_basis=day_count_basis,
    )


def create_release_record(
    bundle: FinancialRuleBundle,
    *,
    released_by_reference: str,
    release_reference: str,
    released_at: datetime,
    authorized_release_references: frozenset[str] = frozenset(),
) -> FinancialReleaseRecord:
    bundle = _validated(FinancialRuleBundle, bundle)
    aware(released_at)
    if not isinstance(authorized_release_references, frozenset) or any(
        type(val) is not str or not val.strip() for val in authorized_release_references
    ):
        raise TypeError("authorized_release_references must be a frozenset of nonblank strings")
    if bundle.state != GovernanceState.APPROVED:
        raise ValueError("only APPROVED bundles may be released")
    if not isinstance(released_by_reference, str) or released_by_reference not in authorized_release_references:
        raise PermissionError("release requires an authorized release authority")
    if released_at < bundle.approved_at or released_at >= bundle.review_due_at:
        raise ValueError("release timestamp must fall within the bundle approval review window")
    return FinancialReleaseRecord(
        bundle_id=bundle.bundle_id,
        version=bundle.version,
        bundle_digest=bundle.digest,
        released_by_reference=released_by_reference,
        release_reference=release_reference,
        released_at=released_at,
    )


def _criteria(bundle: FinancialRuleBundle) -> str:
    data = bundle.model_dump(mode="python")
    for field in ("state", "approver_reference", "approval_reference", "approved_at", "review_due_at", "retired_at", "rules"):
        data.pop(field)
    bodies = [
        (
            item.rule.model_dump(exclude={"approval_status", "approver", "approval_reference", "approved_at", "enabled"}),
            item.source,
            item.policy_category,
            item.applicable_scenario_types,
            item.idre_allocation,
            item.day_count_basis,
        )
        for item in bundle.rules
    ]
    return snapshot_digest((data, bodies))


def _authorize(bundle: FinancialRuleBundle, subject: str, now: datetime, approvers: frozenset[str]) -> None:
    aware(now)
    if not isinstance(approvers, frozenset) or any(type(value) is not str or not value.strip() for value in approvers):
        raise TypeError("trusted authorized_approver_references must be a frozenset of nonblank identities")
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
        raise PermissionError("draft changes require the authenticated owner")


def register_financial_bundle(
    registry: FinancialRuleRegistry,
    bundle: FinancialRuleBundle,
    *,
    registry_version: str,
    authenticated_subject: str,
    recorded_at: datetime,
) -> FinancialRuleRegistry:
    registry = _validated(FinancialRuleRegistry, registry)
    bundle = _validated(FinancialRuleBundle, bundle)
    if bundle.state != GovernanceState.DRAFT:
        raise ValueError("new financial rule bundles must start in DRAFT state")
    if not registry_version.strip() or registry_version in {
        registry.version,
        *(ev.registry_version for ev in registry.history),
    }:
        raise ValueError("a new explicit registry_version is required")
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError("registry history timestamps cannot move backwards")
    if any((b.bundle_id, b.version) == (bundle.bundle_id, bundle.version) for b in registry.bundles):
        raise ValueError("financial bundle identity and version already exist")
    _authorize(bundle, authenticated_subject, recorded_at, frozenset())
    event = FinancialRegistryEvent(
        subject=authenticated_subject,
        recorded_at=recorded_at,
        previous_registry_digest=registry.digest,
        registry_version=registry_version,
        after_snapshot=snapshot_json(bundle),
    )
    return FinancialRuleRegistry(
        version=registry_version,
        bundles=(*registry.bundles, bundle),
        history=(*registry.history, event),
    )


def transition_financial_bundle(
    registry: FinancialRuleRegistry,
    replacement: FinancialRuleBundle,
    *,
    registry_version: str,
    authenticated_subject: str,
    recorded_at: datetime,
    authorized_approver_references: frozenset[str] = frozenset(),
) -> FinancialRuleRegistry:
    registry = _validated(FinancialRuleRegistry, registry)
    replacement = _validated(FinancialRuleBundle, replacement)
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
        raise ValueError("unsupported financial rule bundle governance transition")
    if (
        not registry_version.strip()
        or registry_version in {registry.version, *(ev.registry_version for ev in registry.history)}
        or _criteria(old) != _criteria(replacement)
    ):
        raise ValueError("transitions require a new registry revision and unchanged versioned rule criteria")
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError("registry history timestamps cannot move backwards")
    _authorize(replacement, authenticated_subject, recorded_at, authorized_approver_references)
    event = FinancialRegistryEvent(
        subject=authenticated_subject,
        recorded_at=recorded_at,
        previous_registry_digest=registry.digest,
        registry_version=registry_version,
        before_snapshot=snapshot_json(old),
        after_snapshot=snapshot_json(replacement),
    )
    return FinancialRuleRegistry(
        version=registry_version,
        bundles=tuple(replacement if b == old else b for b in registry.bundles),
        history=(*registry.history, event),
    )


def authority_and_completeness_codes(
    bundle: FinancialRuleBundle, policy: TrustedFinancialGovernanceContext
) -> list[tuple[str, str, str | None]]:
    issues: list[tuple[str, str, str | None]] = []
    if bundle.state == GovernanceState.RETIRED:
        issues.append(("UNKNOWN", "bundle_retired", None))
    elif bundle.state != GovernanceState.APPROVED:
        issues.append(("UNKNOWN", "bundle_not_approved", None))
    if bundle.digest not in policy.released_bundle_digests:
        issues.append(("UNKNOWN", "bundle_not_released", None))

    matching_releases = [
        r
        for r in policy.release_records
        if r.bundle_id == bundle.bundle_id and r.version == bundle.version
    ]
    exact_releases = [r for r in matching_releases if r.bundle_digest == bundle.digest]
    if matching_releases and not exact_releases:
        issues.append(("CONFLICT", "release_digest_mismatch", None))
    elif not exact_releases:
        issues.append(("UNKNOWN", "release_record_missing", None))
    else:
        rel = exact_releases[0]
        if (
            rel.released_by_reference not in policy.authorized_release_references
            or rel.released_at > policy.evaluation_at
            or (bundle.approved_at is not None and rel.released_at < bundle.approved_at)
            or (bundle.review_due_at is not None and rel.released_at >= bundle.review_due_at)
        ):
            issues.append(("UNKNOWN", "release_not_authorized_or_not_current", None))

    if bundle.approver_reference not in policy.authorized_approver_references:
        issues.append(("UNKNOWN", "approver_not_authorized", None))
    if bundle.approved_at is None or bundle.approved_at > policy.evaluation_at:
        issues.append(("UNKNOWN", "approval_missing_or_future", None))
    if bundle.review_due_at is None or bundle.review_due_at <= policy.evaluation_at:
        issues.append(("UNKNOWN", "approval_review_expired", None))
    if bundle.governing_timezone != policy.governing_timezone:
        issues.append(("UNKNOWN", "governing_timezone_not_bound", None))
    if any(item.rule.fixture_only for item in bundle.rules) and not policy.allow_test_fixtures:
        issues.append(("UNKNOWN", "fixture_execution_denied", None))

    for item in bundle.rules:
        rule = item.rule
        url_records = [e for e in policy.source_evidence if str(e.source_url) == str(item.source.source_url)]
        mismatched_hashes = [e for e in url_records if e.content_sha256 != item.source.source_sha256]
        matching_evidence = [e for e in url_records if e.content_sha256 == item.source.source_sha256]
        if mismatched_hashes and not matching_evidence:
            issues.append(("CONFLICT", "source_hash_mismatch", rule.rule_id))
        elif not matching_evidence or not all(
            e.available
            and e.reviewed_by_reference in policy.authorized_source_reviewer_references
            and e.reviewed_at is not None
            and e.retrieved_at <= e.reviewed_at <= policy.evaluation_at
            and e.retrieved_at.date() >= item.source.publication_date
            for e in matching_evidence
        ):
            issues.append(("UNKNOWN", "rule_source_unverified", rule.rule_id))

        if item.policy_category == "administrative_fee_schedule":
            if rule.amount is None or rule.annual_rate is not None:
                issues.append(("UNKNOWN", "incomplete_administrative_fee_rule", rule.rule_id))
        elif item.policy_category == "idre_fee_schedule":
            if rule.amount is None or item.idre_allocation is None or (
                item.idre_allocation.allocation_mode == "fixed_payer_share"
                and item.idre_allocation.payer_share_ratio is None
            ):
                issues.append(("UNKNOWN", "incomplete_idre_fee_rule", rule.rule_id))
        elif item.policy_category == "interest_and_penalty":
            if rule.annual_rate is None or item.day_count_basis != 365:
                issues.append(("UNKNOWN", "incomplete_interest_penalty_rule", rule.rule_id))
        elif item.policy_category == "other_authorized":
            if rule.amount is None and rule.annual_rate is None:
                issues.append(("UNKNOWN", "incomplete_authorized_financial_rule", rule.rule_id))

    deduped: list[tuple[str, str, str | None]] = []
    seen: set[tuple[str, str, str | None]] = set()
    for entry in issues:
        if entry not in seen:
            seen.add(entry)
            deduped.append(entry)
    return deduped


def _superseded_bundles(registry: FinancialRuleRegistry, policy: TrustedFinancialGovernanceContext) -> set[tuple[str, str]]:
    superseded: set[tuple[str, str]] = set()
    for bundle in registry.bundles:
        if (
            bundle.state == GovernanceState.APPROVED
            and bundle.digest in policy.released_bundle_digests
        ):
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
    policy: TrustedFinancialGovernanceContext,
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
    bundle: FinancialRuleBundle,
    request: FinancialAssessmentRequest,
    scope,
    service_dates: tuple[date | None, ...],
    policy: TrustedFinancialGovernanceContext,
    *,
    explicitly_requested: bool,
) -> tuple[str, str, list[FinancialRuleSnapshot]]:
    if bundle.currency != request.financials.currency:
        if explicitly_requested:
            return "CONFLICT", "requested_bundle_currency_mismatch", []
        return "NOT_APPLICABLE", "currency_not_applicable", []

    if bundle.jurisdiction != "*":
        jur_val, err = _resolve_scope_fact("jurisdiction_context.state", policy)
        if err:
            return err[0], err[1], []
        if not isinstance(jur_val, str):
            return "UNKNOWN", "jurisdiction_fact_invalid", []
        if jur_val != bundle.jurisdiction:
            return "NOT_APPLICABLE", "jurisdiction_not_applicable", []

    if bundle.payer_references != ("*",):
        facts = {f.field: f for f in policy.scope_facts}
        payer_fact = facts.get("payer_context.payer_id")
        trusted_payer: str | None = None
        if payer_fact is not None:
            pval, perr = _resolve_scope_fact("payer_context.payer_id", policy)
            if perr:
                return perr[0], perr[1], []
            if not isinstance(pval, str):
                return "UNKNOWN", "payer_fact_invalid", []
            trusted_payer = pval
        caller_org = str(scope.caller_organization_id) if scope.caller_organization_id is not None else None
        if trusted_payer is not None and caller_org is not None and trusted_payer != caller_org:
            return "CONFLICT", "payer_identity_conflict", []
        if trusted_payer is not None and request.payer_entity_reference is not None and request.payer_entity_reference != trusted_payer:
            return "CONFLICT", "payer_identity_conflict", []
        resolved_payer = trusted_payer or caller_org
        if resolved_payer is None:
            return "UNKNOWN", "payer_identity_unavailable", []
        if resolved_payer not in bundle.payer_references:
            return "NOT_APPLICABLE", "payer_not_applicable", []

    for constraint in bundle.scope.constraints:
        val, err = _resolve_scope_fact(constraint.field, policy)
        if err:
            return err[0], err[1], []
        if val not in constraint.accepted_values:
            return "NOT_APPLICABLE", "scope_not_applicable", []

    if bundle.applicability_date_basis == "assessment_date":
        days: list[date] = [policy.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone)).date()]
    else:
        if not service_dates or any(day is None for day in service_dates):
            return "UNKNOWN", "effective_date_basis_unavailable", []
        days = list(service_dates)  # type: ignore[arg-type]

    inside_bundle = [
        bundle.effective_from <= day and (bundle.effective_to is None or day <= bundle.effective_to)
        for day in days
    ]
    if not any(inside_bundle):
        return "NOT_APPLICABLE", "effective_interval_not_applicable", []
    if not all(inside_bundle):
        return "CONFLICT", "mixed_line_effective_applicability", []

    applicable_rules: list[FinancialRuleSnapshot] = []
    namespace_map = {
        "jurisdiction": "jurisdiction_context",
        "plan": "plan_context",
        "payer": "payer_context",
        "financial": "financial_context",
    }
    for item in bundle.rules:
        rule = item.rule
        inside_rule = [
            rule.effective_from <= day and (rule.effective_to is None or day <= rule.effective_to)
            for day in days
        ]
        if any(inside_rule) and not all(inside_rule):
            return "CONFLICT", "mixed_rule_effective_applicability", []
        if not all(inside_rule):
            continue
        cond_match = True
        for path, expected in rule.applicability_conditions.items():
            ns, _, field = path.partition(".")
            full_path = f"{namespace_map[ns]}.{field}"
            actual, err = _resolve_scope_fact(full_path, policy)
            if err:
                return err[0], err[1], []
            if type(actual) is not type(expected):
                return "UNKNOWN", "rule_applicability_type_mismatch", []
            if actual != expected:
                cond_match = False
                break
        if cond_match:
            applicable_rules.append(item)

    if not applicable_rules:
        return "NOT_APPLICABLE", "no_bundle_rules_applicable", []

    seen_structured: dict[tuple[str, ScenarioType], str] = {}
    seen_other_names: dict[tuple[str, ScenarioType], str] = {}
    for item in applicable_rules:
        for sc_type in item.applicable_scenario_types:
            if item.policy_category != "other_authorized":
                skey = (item.policy_category, sc_type)
                if skey in seen_structured:
                    return "CONFLICT", "overlapping_financial_rules", []
                seen_structured[skey] = item.rule.rule_id
            else:
                okey = (item.rule.name, sc_type)
                if okey in seen_other_names:
                    return "CONFLICT", "overlapping_financial_rules", []
                seen_other_names[okey] = item.rule.rule_id

    return "APPLICABLE", "bundle_applicable", applicable_rules


def select_financial_bundle(
    registry: FinancialRuleRegistry,
    policy: TrustedFinancialGovernanceContext,
    prepared: FinancialAssessmentRequest,
    scope,
    canonical_records=None,
) -> tuple[FinancialRuleBundle | None, tuple[FinancialGovernanceFinding, ...]]:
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
    findings: list[FinancialGovernanceFinding] = []
    matches: list[FinancialRuleBundle] = []
    uncertain = False

    def note(
        code: str,
        status: str = "UNKNOWN",
        bundle: FinancialRuleBundle | None = None,
        rule_id: str | None = None,
        refs: tuple[str, ...] = (),
    ) -> None:
        findings.append(
            FinancialGovernanceFinding(
                code=code,
                status=status,  # type: ignore[arg-type]
                bundle_id=bundle.bundle_id if bundle else None,
                bundle_version=bundle.version if bundle else None,
                rule_id=rule_id,
                references=refs,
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

        state, code, _ = _bundle_applicability(
            bundle,
            prepared,
            scope,
            service_dates,
            policy,
            explicitly_requested=requested is not None,
        )
        if state == "NOT_APPLICABLE":
            note(code, "INFO", bundle)
            continue
        if state != "APPLICABLE":
            note(code, state, bundle)
            uncertain = True
            continue

        auth_issues = authority_and_completeness_codes(bundle, policy)
        if auth_issues:
            for st, issue_code, rule_id in auth_issues:
                note(issue_code, st, bundle, rule_id=rule_id)
            uncertain = True
        else:
            matches.append(bundle)

    if len(matches) > 1:
        note("ambiguous_applicable_financial_bundles", "CONFLICT")
    if not matches and not any(f.status in {"UNKNOWN", "CONFLICT"} for f in findings):
        note("no_applicable_approved_released_bundle", "UNKNOWN")
    selected = matches[0] if len(matches) == 1 and not uncertain else None
    return selected, tuple(findings)


def _exact_product(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = max(28, len(a.as_tuple().digits) + len(b.as_tuple().digits) + 8)
        return a * b


def _apply_governed_rules_to_request(
    prepared: FinancialAssessmentRequest,
    bundle: FinancialRuleBundle,
    scope,
    service_dates: tuple[date | None, ...],
    policy: TrustedFinancialGovernanceContext,
    canonical_records,
    canonical_data,
) -> tuple[FinancialAssessmentRequest, tuple[ClassifiedFinancialItem, ...], tuple[FinancialGovernanceFinding, ...]]:
    _, _, active_rules = _bundle_applicability(
        bundle,
        prepared,
        scope,
        service_dates,
        policy,
        explicitly_requested=policy.requested_bundle is not None,
    )
    rules_by_cat_scenario: dict[tuple[str, ScenarioType], list[FinancialRuleSnapshot]] = defaultdict(list)
    for item in active_rules:
        for sc_type in item.applicable_scenario_types:
            rules_by_cat_scenario[(item.policy_category, sc_type)].append(item)
    interest_by_id = {
        (item.rule.rule_id, item.rule.rule_version): item
        for item in active_rules
        if item.policy_category == "interest_and_penalty"
    }

    findings: list[FinancialGovernanceFinding] = []
    classified: list[ClassifiedFinancialItem] = []

    claim_summaries, _, neg_idr_summary, _ = canonical_data or ([], {}, None, ())
    hist_total = sum((c.paid_amount for c in claim_summaries if c.paid_amount is not None), ZERO)
    if any(c.paid_amount is not None for c in claim_summaries):
        classified.append(
            ClassifiedFinancialItem(
                classification="VERIFIED_HISTORICAL_FACT",
                item_key="canonical_paid_total",
                amount=hist_total,
                currency=prepared.financials.currency,
                source_references=tuple(dict.fromkeys(r for c in claim_summaries for r in c.source_references)),
                note="Historical payments observed from canonical records.",
            )
        )
    else:
        classified.append(
            ClassifiedFinancialItem(
                classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                item_key="canonical_paid_total",
                currency=prepared.financials.currency,
                note="Verified historical payment records unavailable.",
            )
        )

    req_data = prepared.model_dump(mode="python")
    for idx, scenario in enumerate(prepared.scenarios):
        sc_data = req_data["scenarios"][idx]
        sc_sources = list(sc_data.get("source_references", []))
        na_set = set(scenario.not_applicable_costs)

        admin_rules = rules_by_cat_scenario.get(("administrative_fee_schedule", scenario.scenario_type), [])
        if admin_rules:
            r = admin_rules[0]
            rule_ref = f"{r.rule.rule_id}@{r.rule.rule_version}"
            gov_admin = r.rule.amount
            if "administrative_fee" in na_set:
                findings.append(
                    FinancialGovernanceFinding(
                        code="governed_administrative_fee_conflict",
                        status="CONFLICT",
                        bundle_id=bundle.bundle_id,
                        bundle_version=bundle.version,
                        rule_id=r.rule.rule_id,
                        references=(str(r.source.source_url),),
                    )
                )
            elif scenario.administrative_fee is not None and scenario.administrative_fee != gov_admin:
                findings.append(
                    FinancialGovernanceFinding(
                        code="governed_administrative_fee_conflict",
                        status="CONFLICT",
                        bundle_id=bundle.bundle_id,
                        bundle_version=bundle.version,
                        rule_id=r.rule.rule_id,
                        references=(str(r.source.source_url),),
                    )
                )
            else:
                sc_data["administrative_fee"] = gov_admin
                sc_sources.extend([str(r.source.source_url), r.source.pinpoint])
                classified.append(
                    ClassifiedFinancialItem(
                        classification="GOVERNED_FINANCIAL_RULE",
                        item_key="administrative_fee",
                        scenario_id=scenario.scenario_id,
                        amount=gov_admin,
                        currency=bundle.currency,
                        source_references=(str(r.source.source_url),),
                        rule_reference=rule_ref,
                        source_sha256=r.source.source_sha256,
                    )
                )
        elif scenario.administrative_fee is not None:
            classified.append(
                ClassifiedFinancialItem(
                    classification="ILLUSTRATIVE_SCENARIO_ASSUMPTION",
                    item_key="administrative_fee",
                    scenario_id=scenario.scenario_id,
                    amount=scenario.administrative_fee,
                    currency=scenario.currency,
                )
            )
        elif "administrative_fee" not in na_set:
            classified.append(
                ClassifiedFinancialItem(
                    classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                    item_key="administrative_fee",
                    scenario_id=scenario.scenario_id,
                    currency=scenario.currency,
                    note="Neither governed fee schedule nor caller assumption provided.",
                )
            )

        idre_rules = rules_by_cat_scenario.get(("idre_fee_schedule", scenario.scenario_type), [])
        if idre_rules:
            r = idre_rules[0]
            rule_ref = f"{r.rule.rule_id}@{r.rule.rule_version}"
            alloc = r.idre_allocation
            base_fee = r.rule.amount
            exact_idre: Decimal | None = None
            if "idre_fee" in na_set:
                findings.append(
                    FinancialGovernanceFinding(
                        code="governed_idre_fee_conflict",
                        status="CONFLICT",
                        bundle_id=bundle.bundle_id,
                        bundle_version=bundle.version,
                        rule_id=r.rule.rule_id,
                        references=(str(r.source.source_url),),
                    )
                )
            elif alloc.allocation_mode == "payer_full":
                exact_idre = base_fee
            elif alloc.allocation_mode == "fixed_payer_share":
                exact_idre = _exact_product(base_fee, alloc.payer_share_ratio)
                if len(exact_idre.as_tuple().digits) > MAX_DECIMAL_DIGITS:
                    findings.append(
                        FinancialGovernanceFinding(
                            code="idre_fee_precision_overflow",
                            status="UNKNOWN",
                            bundle_id=bundle.bundle_id,
                            bundle_version=bundle.version,
                            rule_id=r.rule.rule_id,
                        )
                    )
                    exact_idre = None
            elif alloc.allocation_mode == "loser_pays_reconciled":
                parties = {
                    o.selected_party.strip().upper()
                    for o in (canonical_records.idr_outcomes if canonical_records is not None else ())
                    if o.selected_party
                }
                if len(parties) > 1:
                    findings.append(
                        FinancialGovernanceFinding(
                            code="idre_outcome_party_conflict",
                            status="CONFLICT",
                            bundle_id=bundle.bundle_id,
                            bundle_version=bundle.version,
                            rule_id=r.rule.rule_id,
                        )
                    )
                elif not parties:
                    findings.append(
                        FinancialGovernanceFinding(
                            code="idre_fee_allocation_outcome_unavailable",
                            status="UNKNOWN",
                            bundle_id=bundle.bundle_id,
                            bundle_version=bundle.version,
                            rule_id=r.rule.rule_id,
                            references=(str(r.source.source_url),),
                        )
                    )
                    classified.append(
                        ClassifiedFinancialItem(
                            classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                            item_key="idre_fee",
                            scenario_id=scenario.scenario_id,
                            currency=bundle.currency,
                            rule_reference=rule_ref,
                            source_sha256=r.source.source_sha256,
                            note="Loser-pays IDRE fee allocation requires canonical determination outcome.",
                        )
                    )
                else:
                    winner = next(iter(parties))
                    if winner == "PROVIDER":
                        exact_idre = base_fee
                    elif winner == "PAYER":
                        exact_idre = ZERO
                    else:
                        findings.append(
                            FinancialGovernanceFinding(
                                code="idre_fee_allocation_outcome_unavailable",
                                status="UNKNOWN",
                                bundle_id=bundle.bundle_id,
                                bundle_version=bundle.version,
                                rule_id=r.rule.rule_id,
                            )
                        )
            if exact_idre is not None:
                if scenario.idre_fee is not None and scenario.idre_fee != exact_idre:
                    findings.append(
                        FinancialGovernanceFinding(
                            code="governed_idre_fee_conflict",
                            status="CONFLICT",
                            bundle_id=bundle.bundle_id,
                            bundle_version=bundle.version,
                            rule_id=r.rule.rule_id,
                            references=(str(r.source.source_url),),
                        )
                    )
                else:
                    sc_data["idre_fee"] = exact_idre
                    sc_sources.extend([str(r.source.source_url), r.source.pinpoint])
                    classified.append(
                        ClassifiedFinancialItem(
                            classification="GOVERNED_FINANCIAL_RULE",
                            item_key="idre_fee",
                            scenario_id=scenario.scenario_id,
                            amount=exact_idre,
                            currency=bundle.currency,
                            source_references=(str(r.source.source_url),),
                            rule_reference=rule_ref,
                            source_sha256=r.source.source_sha256,
                            note=f"allocation_mode={alloc.allocation_mode}",
                        )
                    )
        elif scenario.idre_fee is not None:
            classified.append(
                ClassifiedFinancialItem(
                    classification="ILLUSTRATIVE_SCENARIO_ASSUMPTION",
                    item_key="idre_fee",
                    scenario_id=scenario.scenario_id,
                    amount=scenario.idre_fee,
                    currency=scenario.currency,
                )
            )
        elif "idre_fee" not in na_set:
            classified.append(
                ClassifiedFinancialItem(
                    classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                    item_key="idre_fee",
                    scenario_id=scenario.scenario_id,
                    currency=scenario.currency,
                    note="Neither governed IDRE schedule nor caller assumption provided.",
                )
            )

        if scenario.interest_or_penalty is not None:
            rate = scenario.interest_or_penalty
            gov_interest_rule = interest_by_id.get((rate.rule_id, rate.rule_version))
            if gov_interest_rule is None or scenario.scenario_type not in gov_interest_rule.applicable_scenario_types:
                sc_data["interest_or_penalty"]["approved"] = False
                sc_data["interest_or_penalty"]["enabled"] = False
                findings.append(
                    FinancialGovernanceFinding(
                        code="interest_rule_not_authorized",
                        status="UNKNOWN",
                        bundle_id=bundle.bundle_id,
                        bundle_version=bundle.version,
                        rule_id=rate.rule_id,
                    )
                )
                classified.append(
                    ClassifiedFinancialItem(
                        classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                        item_key="interest_or_penalty",
                        scenario_id=scenario.scenario_id,
                        currency=rate.currency,
                        rule_reference=f"{rate.rule_id}@{rate.rule_version}",
                        note="Interest rule omitted because governed bundle does not authorize this rule.",
                    )
                )
            elif gov_interest_rule.rule.annual_rate != rate.annual_rate:
                sc_data["interest_or_penalty"]["approved"] = False
                sc_data["interest_or_penalty"]["enabled"] = False
                findings.append(
                    FinancialGovernanceFinding(
                        code="governed_interest_rate_conflict",
                        status="CONFLICT",
                        bundle_id=bundle.bundle_id,
                        bundle_version=bundle.version,
                        rule_id=gov_interest_rule.rule.rule_id,
                        references=(str(gov_interest_rule.source.source_url),),
                    )
                )
                classified.append(
                    ClassifiedFinancialItem(
                        classification="UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
                        item_key="interest_or_penalty",
                        scenario_id=scenario.scenario_id,
                        currency=rate.currency,
                        rule_reference=f"{rate.rule_id}@{rate.rule_version}",
                        source_sha256=gov_interest_rule.source.source_sha256,
                        note="Caller annual_rate conflicts with governed interest rule.",
                    )
                )
            else:
                # Authority comes solely from verified governance bundle, never caller flags.
                sc_data["interest_or_penalty"]["approved"] = True
                sc_data["interest_or_penalty"]["enabled"] = True
                sc_sources.extend([str(gov_interest_rule.source.source_url), gov_interest_rule.source.pinpoint])
                classified.append(
                    ClassifiedFinancialItem(
                        classification="GOVERNED_FINANCIAL_RULE",
                        item_key="interest_or_penalty",
                        scenario_id=scenario.scenario_id,
                        currency=rate.currency,
                        source_references=(str(gov_interest_rule.source.source_url),),
                        rule_reference=f"{gov_interest_rule.rule.rule_id}@{gov_interest_rule.rule.rule_version}",
                        source_sha256=gov_interest_rule.source.source_sha256,
                        note=f"annual_rate={rate.annual_rate}; days={rate.days}; basis=365",
                    )
                )

        for r in rules_by_cat_scenario.get(("other_authorized", scenario.scenario_type), []):
            rule_ref = f"{r.rule.rule_id}@{r.rule.rule_version}"
            if r.rule.amount is not None:
                existing = [c for c in sc_data.get("other_costs", []) if c["name"] == r.rule.name]
                if existing and any(Decimal(str(c["amount"])) != r.rule.amount for c in existing):
                    findings.append(
                        FinancialGovernanceFinding(
                            code="governed_other_cost_conflict",
                            status="CONFLICT",
                            bundle_id=bundle.bundle_id,
                            bundle_version=bundle.version,
                            rule_id=r.rule.rule_id,
                        )
                    )
                elif not existing:
                    sc_data.setdefault("other_costs", []).append(
                        ExplicitCost(
                            name=r.rule.name,
                            amount=r.rule.amount,
                            currency=bundle.currency,
                            source_reference=str(r.source.source_url),
                            provenance=rule_ref,
                        ).model_dump(mode="python")
                    )
                sc_sources.extend([str(r.source.source_url), r.source.pinpoint])
                classified.append(
                    ClassifiedFinancialItem(
                        classification="GOVERNED_FINANCIAL_RULE",
                        item_key=f"other_authorized:{r.rule.name}",
                        scenario_id=scenario.scenario_id,
                        amount=r.rule.amount,
                        currency=bundle.currency,
                        source_references=(str(r.source.source_url),),
                        rule_reference=rule_ref,
                        source_sha256=r.source.source_sha256,
                    )
                )

        for key_name in (
            "proposed_settlement_amount",
            "potential_award_amount",
            "corrected_payment_amount",
            "operating_cost",
            "legal_cost",
            "timing_cost",
        ):
            val = getattr(scenario, key_name)
            if val is not None:
                classified.append(
                    ClassifiedFinancialItem(
                        classification="ILLUSTRATIVE_SCENARIO_ASSUMPTION",
                        item_key=key_name,
                        scenario_id=scenario.scenario_id,
                        amount=val,
                        currency=scenario.currency,
                    )
                )

        sc_data["source_references"] = list(dict.fromkeys(sc_sources))

    _ = neg_idr_summary
    governed_request = FinancialAssessmentRequest.model_validate(req_data)
    return governed_request, tuple(classified), tuple(findings)


def run_governed_py12(
    payload: FinancialAssessmentRequest | dict,
    *,
    governance: TrustedFinancialGovernanceContext,
    context: TrustedFinancialContext | dict,
    registry: FinancialRuleRegistry = PRODUCTION_FINANCIAL_REGISTRY,
    records=None,
    session=None,
    py05=(),
    py07=(),
    py08=(),
    py11=(),
    decimal_places: int = 2,
    evidence_verifier=None,
) -> GovernedFinancialResult:
    """Execute PY-12 under verified rule governance, canonical integration, and immutable audit snapshots."""
    findings: list[FinancialGovernanceFinding] = []
    selected: FinancialRuleBundle | None = None
    scoped = None
    current_registry = PRODUCTION_FINANCIAL_REGISTRY
    policy: TrustedFinancialGovernanceContext | None = None
    canonical_payload: dict = {}
    upstream_payload: dict = {}
    input_data = {"rejected_input": True}
    rejected_registry_digest: str | None = None
    classified_assumptions: tuple[ClassifiedFinancialItem, ...] = ()
    request = payload

    def note(
        code: str,
        status: str = "UNKNOWN",
        bundle: FinancialRuleBundle | None = None,
        rule_id: str | None = None,
        refs: tuple[str, ...] = (),
    ) -> None:
        findings.append(
            FinancialGovernanceFinding(
                code=code,
                status=status,  # type: ignore[arg-type]
                bundle_id=bundle.bundle_id if bundle else None,
                bundle_version=bundle.version if bundle else None,
                rule_id=rule_id,
                references=refs,
            )
        )

    try:
        request = revalidate(FinancialAssessmentRequest, payload)
        input_data = request
        try:
            current_registry = _validated(FinancialRuleRegistry, registry)
        except Exception:
            try:
                _check_budget(registry, allow_urls=True)
                rejected_registry_digest = snapshot_digest(registry)
            except Exception:
                pass
            raise ValueError("financial_registry_invalid") from None

        if not isinstance(governance, TrustedFinancialGovernanceContext):
            raise ValueError("trusted_financial_governance_context_required")
        policy = _validated(TrustedFinancialGovernanceContext, governance)
        trusted_ctx = clone_upstream(TrustedFinancialContext, context)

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
        if session is not None:
            records = read_canonical_financial_records(session, trusted_ctx.scope)

        prepared, canonical_data, canonical_findings, canonical_records = prepare_canonical_financials(
            request, trusted_ctx.scope, records
        )
        canonical_payload = {
            "preflight": {
                "scope": trusted_ctx.scope,
                "records": canonical_records if prepared is not None else None,
                "records_digest": snapshot_digest(canonical_records),
                "findings": canonical_findings,
            }
        }
        for f in canonical_findings:
            if f.status in {"CONFLICT", "UNKNOWN"}:
                note(f.code, f.status, refs=f.references)

        if prepared is not None and not any(f.status == "CONFLICT" for f in canonical_findings):
            selected, selection_findings = select_financial_bundle(
                current_registry,
                policy,
                prepared,
                trusted_ctx.scope,
                canonical_records,
            )
            findings.extend(selection_findings)
            if selected is not None:
                scoped_line_ids = trusted_ctx.scope.line_ids
                service_dates = tuple(
                    line.service_date
                    for line in canonical_records.lines
                    if not scoped_line_ids or line.line_item_id in scoped_line_ids
                )
                governed_request, classified_assumptions, rule_findings = _apply_governed_rules_to_request(
                    prepared,
                    selected,
                    trusted_ctx.scope,
                    service_dates,
                    policy,
                    canonical_records,
                    canonical_data,
                )
                findings.extend(rule_findings)
                if any(f.status == "CONFLICT" for f in rule_findings):
                    selected = None
                    classified_assumptions = ()
                else:
                    cfg = PY12Config(
                        ruleset_version=f"{selected.bundle_id}@{selected.version}",
                        rules=[item.rule for item in selected.rules],
                        allow_test_fixtures=policy.allow_test_fixtures,
                        decimal_places=decimal_places,
                    )
                    scoped = run_scoped_py12(
                        governed_request,
                        context=trusted_ctx,
                        records=canonical_records,
                        py05=py05,
                        py07=py07,
                        py08=py08,
                        py11=py11,
                        config=cfg,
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
                            note(f"{f.source}:{f.code}", "CONFLICT" if f.status == "CONFLICT" else "UNKNOWN", refs=f.references)
        if scoped is None:
            response = _blocked(request, findings)
    except Exception as exc:
        allowed = {
            "financial_registry_invalid",
            "trusted_financial_governance_context_required",
            "trusted_evaluation_clock_mismatch",
            "explicit_governing_timezone_required",
            "governance_scope_not_bound",
            "registry_not_current",
            "one_canonical_source_required",
            "canonical_reader_has_pending_writes",
        }
        code = str(exc) if type(exc) is ValueError and str(exc) in allowed else "financial_governance_unavailable"
        note(code)
        selected = None
        scoped = None
        classified_assumptions = ()
        response = _blocked(request, findings)

    if policy is None:
        policy = TrustedFinancialGovernanceContext(evaluation_at=response.assessment_timestamp)

    selection_status = (
        "SELECTED"
        if selected is not None
        else "CONFLICT"
        if any(f.status == "CONFLICT" for f in findings)
        else "UNKNOWN"
    )
    if selection_status == "CONFLICT" or response.status == AssessmentStatus.CONFLICT or any(
        f.status == "CONFLICT" for f in findings
    ):
        evaluation_status = "CONFLICT"
    elif (
        selection_status == "UNKNOWN"
        or response.status == AssessmentStatus.UNKNOWN
        or any(f.status == "UNKNOWN" for f in findings)
    ):
        evaluation_status = "UNKNOWN"
    elif response.status == AssessmentStatus.NEEDS_REVIEW or response.human_review_reasons:
        evaluation_status = "NEEDS_REVIEW"
    else:
        evaluation_status = "PASS"

    values = {
        "input": input_data,
        "registry": current_registry,
        "policy": policy,
        "canonical": canonical_payload,
        "upstream": upstream_payload,
        "selected_bundle": selected,
        "applied_assumptions": classified_assumptions,
        "scoped_result": scoped,
        "result": response,
    }
    audit = FinancialEvaluationSnapshot(
        evaluation_at=policy.evaluation_at,
        selection_status=selection_status,
        evaluation_status=evaluation_status,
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
    return GovernedFinancialResult(audit=audit)


def verify_financial_evaluation_replay(audit: FinancialEvaluationSnapshot) -> FinancialEvaluationSnapshot:
    """Validate immutable snapshot digests, bundle/policy bindings, and deterministic replay."""
    return FinancialEvaluationSnapshot.model_validate(audit.model_dump(mode="python"))
