"""Server-only governed readiness policy selection and exemption evaluation.

Production registry remains intentionally empty; no regulatory deadlines or
exemptions are embedded here.
"""
from zoneinfo import ZoneInfo

from ..py07_eligibility_pathway.governance_schemas import (
    GovernanceState,
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py13_dispute_triage.upstream_adapter import clone
from .governance_schemas import (
    MANDATORY_SAFETY_DIMENSIONS,
    ReadinessEvaluationSnapshot,
    ReadinessPolicyBundle,
    ReadinessPolicyRegistry,
    ReadinessRegistryEvent,
    TrustedReadinessGovernanceContext,
)
from .integration_schemas import (
    ReadinessApplicabilityInputs,
    TrustedReadinessContext,
)
from .schemas import Dimension, PY16Config, PY16Request
from .scoped_integration import run_scoped_py16
from .upstream_adapter import check_document_visibility

PRODUCTION_READINESS_REGISTRY = ReadinessPolicyRegistry()


def authority_issues(bundle: ReadinessPolicyBundle, context: TrustedReadinessGovernanceContext) -> list[str]:
    issues: list[str] = []
    now = context.evaluation_at
    if bundle.state != GovernanceState.APPROVED:
        issues.append("policy_not_approved")
    if (
        bundle.approver_reference not in context.authorized_approver_references
        or bundle.approved_at is None
        or bundle.approved_at > now
        or bundle.review_due_at is None
        or bundle.review_due_at <= now
    ):
        issues.append("approval_not_current_or_authorized")
    if bundle.governing_timezone != context.governing_timezone:
        issues.append("governing_timezone_mismatch")
    releases = [
        r for r in context.release_records if (r.bundle_id, r.version) == (bundle.bundle_id, bundle.version)
    ]
    if len(releases) != 1 or bundle.digest not in context.released_bundle_digests:
        issues.append("independent_release_missing")
    else:
        release = releases[0]
        if (
            release.bundle_digest != bundle.digest
            or release.released_by_reference not in context.authorized_release_references
            or release.released_by_reference.strip().casefold()
            in {
                bundle.owner_reference.strip().casefold(),
                (bundle.approver_reference or "").strip().casefold(),
            }
            or release.released_at > now
            or bundle.approved_at is None
            or release.released_at < bundle.approved_at
        ):
            issues.append("release_not_independent_or_current")
    for src in bundle.sources:
        records = [s for s in context.source_evidence if str(s.source_url) == str(src.source_url)]
        if len(records) != 1 or not all(
            s.content_sha256 == src.source_sha256
            and s.available
            and s.reviewed_by_reference in context.authorized_source_reviewer_references
            and s.retrieved_at <= s.reviewed_at <= now
            for s in records
        ):
            issues.append("source_integrity_or_review_unavailable")
    config = bundle.config
    if config.allow_test_fixtures and not context.allow_test_fixtures:
        issues.append("fixture_execution_denied")
    return issues


def transition_readiness_bundle(
    registry: ReadinessPolicyRegistry,
    replacement: ReadinessPolicyBundle,
    *,
    registry_version: str,
    authenticated_subject: str,
    recorded_at,
    authorized_approvers=frozenset(),
) -> ReadinessPolicyRegistry:
    registry = clone(ReadinessPolicyRegistry, registry)
    replacement = clone(ReadinessPolicyBundle, replacement)
    old = next(
        (b for b in registry.bundles if (b.bundle_id, b.version) == (replacement.bundle_id, replacement.version)),
        None,
    )
    pair = (old.state.value if old else None, replacement.state.value)
    if pair not in {
        (None, "DRAFT"),
        ("DRAFT", "PENDING_APPROVAL"),
        ("PENDING_APPROVAL", "DRAFT"),
        ("PENDING_APPROVAL", "APPROVED"),
        ("DRAFT", "RETIRED"),
        ("PENDING_APPROVAL", "RETIRED"),
        ("APPROVED", "RETIRED"),
    }:
        raise ValueError("unsupported governance transition")
    changed = {"state", "approver_reference", "approval_reference", "approved_at", "review_due_at", "retired_at", "config_snapshot"}
    if old is not None:
        if old.model_dump(exclude=changed) != replacement.model_dump(exclude=changed):
            raise ValueError("policy criteria changes require a new version")
        old_rule_core = old.config.model_copy(update={"rules": [old.config.rules[0].model_copy(update={"enabled": True, "approval_status": "approved", "approved_by": None, "approved_at": None})]})
        new_rule_core = replacement.config.model_copy(update={"rules": [replacement.config.rules[0].model_copy(update={"enabled": True, "approval_status": "approved", "approved_by": None, "approved_at": None})]})
        if old_rule_core != new_rule_core:
            raise ValueError("policy rule criteria changes require a new version")
    if replacement.state == GovernanceState.APPROVED:
        if authenticated_subject != replacement.approver_reference or authenticated_subject not in authorized_approvers:
            raise ValueError("trusted checker approval required")
        if replacement.approved_at != recorded_at:
            raise ValueError("approval clock mismatch")
    elif authenticated_subject != replacement.owner_reference:
        raise ValueError("authenticated owner required")
    if (
        registry_version in {registry.version, *(e.registry_version for e in registry.history)}
        or not registry_version.strip()
        or (registry.history and recorded_at < registry.history[-1].recorded_at)
    ):
        raise ValueError("new ordered registry revision required")
    event = ReadinessRegistryEvent(
        subject=authenticated_subject,
        recorded_at=recorded_at,
        previous_digest=registry.digest,
        registry_version=registry_version,
        before_snapshot=snapshot_json(old) if old is not None else None,
        after_snapshot=snapshot_json(replacement),
    )
    bundles = (
        tuple(replacement if b == old else b for b in registry.bundles)
        if old is not None
        else (*registry.bundles, replacement)
    )
    return ReadinessPolicyRegistry(version=registry_version, bundles=bundles, history=(*registry.history, event))


def _evaluate_exemptions(
    bundle: ReadinessPolicyBundle,
    app_inputs: ReadinessApplicabilityInputs,
    records,
    trusted_scope,
    evidence_verifier,
    evaluation_at,
    subject_reference: str,
) -> tuple[dict[Dimension, str], list[str]]:
    exemptions: dict[Dimension, str] = {}
    issues: list[str] = []
    if not bundle.exemptions:
        return exemptions, issues
    facts = {f.factor: f for f in app_inputs.facts}
    for rule in bundle.exemptions:
        if rule.dimension in MANDATORY_SAFETY_DIMENSIONS:
            issues.append(f"mandatory_dimension_exemption_forbidden:{rule.dimension.value}")
            continue
        matched = True
        used_refs: set[str] = set()
        for cond in rule.conditions:
            fact = facts.get(cond.factor)
            if fact is None:
                matched = False
                break
            if fact.availability == "conflict":
                issues.append(f"exemption_evidence_conflict:{rule.exemption_id}:{cond.factor}")
                matched = False
                break
            if fact.availability != "available" or fact.value not in cond.accepted_values:
                matched = False
                break
            if not fact.evidence_references or not set(fact.evidence_references) <= app_inputs.verified_evidence_references:
                issues.append(f"exemption_evidence_unverified:{rule.exemption_id}:{cond.factor}")
                matched = False
                break
            used_refs.update(fact.evidence_references)
        if matched and used_refs:
            frozen = frozenset(used_refs)
            if not check_document_visibility(records, trusted_scope, frozen) or (
                evidence_verifier(subject_reference, trusted_scope, frozen, evaluation_at) is not True
            ):
                issues.append(f"exemption_evidence_access_denied:{rule.exemption_id}")
            else:
                exemptions[rule.dimension] = f"{bundle.bundle_id}@{bundle.version}:{rule.exemption_id}"
    return exemptions, issues


def run_governed_py16(payload, *, governance, registry=None, policy_verifier=None, **scoped_args) -> ReadinessEvaluationSnapshot:
    """Select one released approved policy bundle, evaluate governed exemptions, and snapshot replayable audit."""
    context = clone(TrustedReadinessGovernanceContext, governance)
    registry = clone(ReadinessPolicyRegistry, registry or PRODUCTION_READINESS_REGISTRY)
    if "config" in scoped_args:
        raise ValueError("governed execution cannot accept a caller policy configuration")
    raw_payload = payload.model_dump(mode="python", warnings=False) if hasattr(payload, "model_dump") else payload
    request = PY16Request.model_validate(raw_payload)
    request = PY16Request.model_validate(request.model_dump(mode="python"))

    trusted = scoped_args["context"]
    if isinstance(trusted, dict):
        trusted = clone(TrustedReadinessContext, trusted)

    app_inputs_raw = scoped_args.get("applicability_inputs")
    app_inputs = (
        ReadinessApplicabilityInputs()
        if app_inputs_raw is None
        else clone(ReadinessApplicabilityInputs, app_inputs_raw)
    )

    baseline = run_scoped_py16(request, config=PY16Config(), **scoped_args)
    codes: list[str] = []
    selected: ReadinessPolicyBundle | None = None
    exempt_map: dict[Dimension, str] = {}

    if context.evaluation_at != baseline.evaluation_at or context.canonical_scope_digest != snapshot_digest(trusted.scope):
        codes.append("governance_scope_or_clock_mismatch")
    if context.expected_registry_digest != registry.digest:
        codes.append("registry_digest_mismatch")

    from .canonical_adapter import read_canonical_records
    from .integration_schemas import CanonicalReadinessRecords
    from .upstream_adapter import verify_py13 as _verify_py13, verify_py15 as _verify_py15

    records_raw = restore_snapshot(baseline.canonical_snapshot).get("records") if baseline.canonical_snapshot else None
    records_obj = (
        CanonicalReadinessRecords.model_validate(records_raw)
        if records_raw is not None
        else scoped_args.get("records")
    )
    if records_obj is None and scoped_args.get("session") is not None:
        try:
            records_obj = read_canonical_records(scoped_args["session"], trusted.scope)
        except Exception:
            records_obj = None

    upstream_snapshot = restore_snapshot(baseline.upstream_snapshot) if baseline.upstream_snapshot else {}
    assessments_map = upstream_snapshot.get("assessments", {}) if isinstance(upstream_snapshot, dict) else {}
    pathway_fact = next((f for f in app_inputs.facts if f.factor == "idr_pathway"), None)
    observed_pathway = pathway_fact.value if pathway_fact and pathway_fact.availability == "available" else None
    py15_strategy = None
    if "PY-15" in assessments_map:
        py15_strategy = assessments_map["PY-15"]["assessment"]["assessment"].get("strategy")
    blocking_findings = [f for f in baseline.findings if f.status in {"UNKNOWN", "CONFLICT"}]
    negotiation_missing_only = (
        baseline.status != "READY"
        and bool(blocking_findings)
        and all(f.code == "py15_outcome_missing" for f in blocking_findings)
    )
    if baseline.status != "READY" and not negotiation_missing_only:
        codes.append("trusted_integration_unavailable")

    facts = {f.field: f for f in context.scope_facts}
    active: list[ReadinessPolicyBundle] = []
    tier_candidate = baseline.handling_tier
    if tier_candidate is None and "PY-13" in assessments_map:
        tier_candidate = assessments_map["PY-13"]["assessment"].get("handling_tier")
    if negotiation_missing_only and records_obj is not None:
        # Resolve trusted PY-13 tier and PY-15 strategy when baseline stopped only on missing negotiation outcome.
        if tier_candidate is None and scoped_args.get("py13") is not None:
            py13_env, _ = _verify_py13(
                trusted, records_obj, scoped_args["py13"], scoped_args.get("provider_verifier"), scoped_args.get("evidence_verifier"), {}
            )
            if py13_env is not None:
                tier_candidate = py13_env.assessment.handling_tier
        if py15_strategy is None and scoped_args.get("py15") is not None:
            py15_env, _ = _verify_py15(
                trusted, records_obj, scoped_args["py15"], scoped_args.get("provider_verifier"), scoped_args.get("evidence_verifier"), {}
            )
            if py15_env is not None:
                py15_strategy = py15_env.assessment.assessment.strategy

    for bundle in registry.bundles:
        today = context.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone)).date()
        if (
            (str(trusted.scope.caller_organization_id) not in bundle.payer_references and "*" not in bundle.payer_references)
            or today < bundle.effective_from
            or (bundle.effective_to is not None and today > bundle.effective_to)
            or (tier_candidate is None or tier_candidate not in bundle.handling_tiers)
            or authority_issues(bundle, context)
        ):
            continue
        if "*" not in bundle.allowed_pathways:
            if observed_pathway not in bundle.allowed_pathways and py15_strategy not in bundle.allowed_pathways:
                continue
        applies = True
        for constraint in bundle.scope.constraints:
            fact = facts.get(constraint.field)
            if (
                fact is None
                or fact.availability != "available"
                or fact.value not in constraint.accepted_values
                or fact.observed_at is None
                or fact.valid_until is None
                or not fact.observed_at <= context.evaluation_at < fact.valid_until
                or not fact.evidence_references
                or not set(fact.evidence_references) <= context.verified_scope_evidence_references
            ):
                applies = False
        if applies:
            active.append(bundle)

    superseded = {
        (b.bundle_id, v)
        for b in registry.bundles
        if b.state in {GovernanceState.APPROVED, GovernanceState.RETIRED}
        for v in b.supersedes
    }
    active = [b for b in active if (b.bundle_id, b.version) not in superseded]

    if len(active) != 1:
        codes.append("ambiguous_policy" if active else "approved_applicable_policy_unavailable")
    elif context.requested_bundle is not None and (
        active[0].bundle_id,
        active[0].version,
    ) != (context.requested_bundle.bundle_id, context.requested_bundle.version):
        codes.append("requested_policy_not_applicable")

    if not codes:
        candidate = active[0]
        evidence_cb = scoped_args.get("evidence_verifier")
        exempt_map, ex_issues = _evaluate_exemptions(
            candidate,
            app_inputs,
            records_obj,
            trusted.scope,
            evidence_cb,
            context.evaluation_at,
            trusted.subject_reference,
        )
        codes.extend(ex_issues)
        if negotiation_missing_only and Dimension.NEGOTIATION not in exempt_map:
            codes.append("trusted_integration_unavailable")

    if not codes:
        candidate = active[0]

        def verified() -> bool:
            try:
                scope_refs = frozenset(ref for fact in context.scope_facts for ref in fact.evidence_references)
                app_refs = frozenset(ref for fact in app_inputs.facts for ref in fact.evidence_references)
                all_refs = scope_refs | app_refs
                return policy_verifier is not None and (
                    policy_verifier(
                        trusted.subject_reference,
                        trusted.scope,
                        candidate.digest,
                        snapshot_digest(context),
                        context.evaluation_at,
                    )
                    is True
                ) and (
                    not all_refs
                    or (
                        scoped_args.get("evidence_verifier") is not None
                        and scoped_args["evidence_verifier"](
                            trusted.subject_reference, trusted.scope, all_refs, context.evaluation_at
                        )
                        is True
                    )
                )
            except Exception:
                return False

        if verified():
            evaluated = run_scoped_py16(
                request,
                config=candidate.config,
                _governed_exemptions=exempt_map,
                **scoped_args,
            )
            if evaluated.status == "READY" and verified():
                selected = candidate
                baseline = evaluated
            else:
                codes.append("policy_or_evidence_revoked")
        else:
            codes.append("policy_authority_unavailable")

    applied_exemptions: tuple[Dimension, ...] = ()
    if selected is not None and exempt_map:
        applied_exemptions = tuple(
            dim
            for dim in sorted(exempt_map, key=lambda d: d.value)
            if any(d.dimension == dim and d.status.value == "NOT_APPLICABLE" for d in baseline.assessment.dimensions)
        )
    if selected is None and baseline.assessment.overall_status in {
        baseline.assessment.overall_status.READY_FOR_NEXT_STAGE,
        baseline.assessment.overall_status.READY_FOR_HUMAN_REVIEW,
    }:
        from .graph import _fallback
        from .schemas import PY16Response

        blocked_resp = PY16Response.model_validate(_fallback({"payload": request}, codes))
        baseline = ScopedReadinessResult(
            status="CONFLICT" if "ambiguous_policy" in codes else "UNKNOWN",
            evaluation_at=blocked_resp.assessment_timestamp,
            handling_tier=None,
            verified_negotiation_outcome=None,
            findings=baseline.findings,
            assessment_snapshot=snapshot_json(blocked_resp),
            assessment_digest=snapshot_digest(blocked_resp),
            canonical_snapshot=snapshot_json({}),
            canonical_digest=snapshot_digest({}),
            upstream_snapshot=snapshot_json({}),
            upstream_digest=snapshot_digest({}),
            applicability_snapshot=snapshot_json({}),
            applicability_digest=snapshot_digest({}),
        )

    values = {
        "input": request,
        "registry": registry,
        "governance": context,
        "selected_bundle": selected,
        "scoped": baseline,
    }
    return ReadinessEvaluationSnapshot(
        evaluation_at=context.evaluation_at,
        status="SELECTED" if selected else ("CONFLICT" if any("conflict" in c or "ambiguous" in c for c in codes) else "UNKNOWN"),
        exempted_dimensions=applied_exemptions,
        explanation=tuple(codes or ["independently approved released readiness policy applied; no IDR filing authorized"]),
        **{n + "_snapshot": snapshot_json(v) if v is not None else None for n, v in values.items()},
        **{n + "_digest": snapshot_digest(v) if v is not None else None for n, v in values.items()},
    )


def verify_readiness_evaluation_replay(snapshot) -> ReadinessEvaluationSnapshot:
    """Verify retained readiness calculation deterministically; does not renew authority."""
    audit = (
        snapshot
        if isinstance(snapshot, ReadinessEvaluationSnapshot)
        else ReadinessEvaluationSnapshot.model_validate(snapshot)
    )
    audit = ReadinessEvaluationSnapshot.model_validate(audit.model_dump(mode="python"))
    if audit.status != "SELECTED":
        return audit
    from .integration_schemas import (
        PY05ReadinessContext,
        PY07ReadinessContext,
        PY08ReadinessContext,
        PY11ReadinessContext,
        PY12ReadinessContext,
        PY13ReadinessContext,
        PY15ReadinessContext,
    )
    from .service import assess_readiness
    from ..py13_dispute_triage.upstream_adapter import describe

    raw_req = restore_snapshot(audit.input_snapshot)
    envelopes = restore_snapshot(audit.scoped.upstream_snapshot)["assessments"]
    models = {
        "PY-05": (PY05ReadinessContext, "py05_qpa_result"),
        "PY-07": (PY07ReadinessContext, "py07_eligibility_result"),
        "PY-08": (PY08ReadinessContext, "py08_deadline_result"),
        "PY-11": (PY11ReadinessContext, "py11_batching_result"),
        "PY-12": (PY12ReadinessContext, "py12_financial_result"),
    }
    for source, (model, field) in models.items():
        raw_req[field] = describe(source, clone(model, envelopes[source]))["output"]
    raw_req["py13_triage_result"] = clone(PY13ReadinessContext, envelopes["PY-13"]).assessment.assessment
    raw_req["py15_negotiation_result"] = clone(PY15ReadinessContext, envelopes["PY-15"]).assessment.assessment
    req = PY16Request.model_validate(raw_req)
    bundle = clone(ReadinessPolicyBundle, restore_snapshot(audit.selected_bundle_snapshot))
    verified_refs = frozenset(item.reference for item in req.evidence if item.reference)
    exempt_map = {
        dim: f"{bundle.bundle_id}@{bundle.version}:"
        + next(ex.exemption_id for ex in bundle.exemptions if ex.dimension == dim)
        for dim in audit.exempted_dimensions
    }
    expected = assess_readiness(
        req,
        bundle.config,
        _verified_outcome=audit.scoped.verified_negotiation_outcome,
        _verified_evidence_refs=verified_refs,
        _governed_exemptions=exempt_map or None,
    )
    if snapshot_digest(expected) != audit.scoped.assessment_digest:
        raise ValueError("readiness calculation replay mismatch")
    return audit
