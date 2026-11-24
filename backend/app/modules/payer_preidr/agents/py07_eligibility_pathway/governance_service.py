"""Fail-closed, caller-authorized rule governance around existing PY-07 engines."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import re

from .agent import run_py07
from .fact_normalizer import normalize_value
from .fact_reconciler import equivalent
from .fact_schemas import EligibilityPreparationResult, PreparationScope
from .governance_schemas import (
    ArchivedSourceEvidence, GovernedPY07Result, GovernanceAudit, GovernanceFinding,
    GovernanceMetadata, GovernanceState, RegulatoryRuleMetadata, RegulatoryRuleSnapshot,
    RegistryEvent, RuleBundle, RuleBundleRegistry, RuleEvaluationAudit,
    snapshot_digest, snapshot_json,
)
from .graph import _fallback_response
from .pathway_schemas import PathwayScreeningConfig, PathwayRule
from .pathway_service import screen_candidate_pathways
from .schemas import EligibilityAssessmentRequest, EligibilityAssessmentResponse, PY07Config, RuleDefinition


PRODUCTION_RULE_BUNDLE_REGISTRY = RuleBundleRegistry()


def _validated(model, value):
    return model.model_validate(deepcopy(value.model_dump(mode="python", warnings=False)
                                         if isinstance(value, model) else value))


@dataclass(frozen=True)
class TrustedGovernanceContext:
    """Trusted service arguments, never authorization obtained from a request body.

    The caller supplies an authenticated approval policy/release manifest and an
    archive availability snapshot. This module authenticates no external source.
    All default permissions are empty; approval metadata alone grants no execution.
    """
    evaluation_at: datetime
    authorized_approver_references: frozenset[str] = frozenset()
    approved_bundle_digests: frozenset[str] = frozenset()
    source_evidence: tuple[ArchivedSourceEvidence, ...] = ()
    allow_test_fixtures: bool = False

    def __post_init__(self):
        if not isinstance(self.evaluation_at, datetime):
            raise TypeError("evaluation_at must be an explicit aware timestamp")
        GovernanceMetadata.aware(self.evaluation_at)
        for values in (self.authorized_approver_references, self.approved_bundle_digests):
            if not isinstance(values, frozenset) or any(not isinstance(v, str) or not v.strip() for v in values):
                raise TypeError("trusted policies require frozensets of nonblank identifiers")
        if any(re.fullmatch(r"[0-9a-f]{64}", v) is None for v in self.approved_bundle_digests):
            raise ValueError("release manifest requires SHA-256 bundle digests")
        if type(self.allow_test_fixtures) is not bool or not isinstance(self.source_evidence, tuple):
            raise TypeError("trusted fixture flag and evidence tuple must have explicit types")
        keys = []
        for evidence in self.source_evidence:
            checked = _validated(ArchivedSourceEvidence, evidence)
            keys.append((str(checked.source_url), checked.content_sha256))
        if len(keys) != len(set(keys)):
            raise ValueError("archive availability snapshots must not contain duplicate or conflicting source revisions")


def freeze_regulatory_rule(rule, metadata, *, pathway=None) -> RegulatoryRuleSnapshot:
    """Validate and freeze an explicitly supplied body; create no legal content."""
    rule = _validated(RuleDefinition, rule)
    metadata = _validated(RegulatoryRuleMetadata, metadata)
    return RegulatoryRuleSnapshot(metadata=metadata, rule_payload=snapshot_json(rule), pathway=pathway)


def _authority(subject, authorized):
    if (not isinstance(authorized, frozenset) or not isinstance(subject, str) or not subject.strip()
            or subject not in authorized):
        raise PermissionError("authenticated subject is not authorized for this governance action")


def _check_action(bundle, subject, authorized, recorded_at, registry):
    if not isinstance(recorded_at, datetime):
        raise TypeError("an explicit action timestamp is required")
    GovernanceMetadata.aware(recorded_at)
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError("governance action timestamps cannot move backwards")
    if bundle.approval_timestamp is not None and bundle.approval_timestamp > recorded_at:
        raise ValueError("approval cannot be recorded in the future")
    if bundle.approval_status in {GovernanceState.APPROVED, GovernanceState.RETIRED}:
        _authority(subject, authorized)
        if bundle.approval_status == GovernanceState.APPROVED and subject != bundle.approver_reference:
            raise PermissionError("authenticated approver does not match the bundle approval")
        if any(r.metadata.approver_reference not in authorized for r in bundle.rules
               if r.metadata.approval_status == GovernanceState.APPROVED):
            raise PermissionError("constituent rule approver is not authorized")
    elif subject != bundle.owner_reference or not isinstance(subject, str) or not subject.strip():
        raise PermissionError("draft governance changes require the authenticated owner")


def register_rule_bundle(registry, bundle, *, registry_version, authenticated_subject,
                         authorized_approver_references=frozenset(), recorded_at):
    registry, bundle = _validated(RuleBundleRegistry, registry), _validated(RuleBundle, bundle)
    if registry_version == registry.version:
        raise ValueError("registry revisions require a new version")
    if any((b.bundle_id, b.version) == (bundle.bundle_id, bundle.version) for b in registry.bundles):
        raise ValueError("bundle ID/version already exists; use an explicit state transition")
    _check_action(bundle, authenticated_subject, authorized_approver_references, recorded_at, registry)
    event = RegistryEvent(action="register", bundle_id=bundle.bundle_id, bundle_version=bundle.version,
                          authenticated_subject=authenticated_subject, recorded_at=recorded_at,
                          previous_registry_digest=registry.digest, after_bundle_snapshot=snapshot_json(bundle))
    return RuleBundleRegistry(version=registry_version, bundles=(*registry.bundles, bundle),
                              history=(*registry.history, event))


def _criteria(snapshot):
    metadata = snapshot.metadata.model_dump(mode="python")
    for key in ("approval_status", "approver_reference", "approval_reference", "approval_timestamp", "review_due_at"):
        metadata.pop(key)
    body = snapshot.rule.model_dump(mode="python")
    for key in ("approval_status", "approver", "enabled"):
        body.pop(key)
    return snapshot_json((metadata, body, snapshot.pathway))


def transition_rule_bundle(registry, replacement, *, registry_version, authenticated_subject,
                           authorized_approver_references=frozenset(), recorded_at):
    """Return a new registry revision, retaining immutable before/after snapshots."""
    registry, replacement = _validated(RuleBundleRegistry, registry), _validated(RuleBundle, replacement)
    old = next((b for b in registry.bundles if (b.bundle_id, b.version) ==
                (replacement.bundle_id, replacement.version)), None)
    if old is None:
        raise ValueError("no existing bundle version to transition")
    allowed = {("DRAFT", "PENDING_APPROVAL"), ("PENDING_APPROVAL", "DRAFT"),
               ("PENDING_APPROVAL", "APPROVED"), ("DRAFT", "RETIRED"),
               ("PENDING_APPROVAL", "RETIRED"), ("APPROVED", "RETIRED")}
    if (old.approval_status.value, replacement.approval_status.value) not in allowed:
        raise ValueError("unsupported bundle state transition")
    if registry_version == registry.version:
        raise ValueError("registry revisions require a new version")
    before, after = old.model_dump(mode="python"), replacement.model_dump(mode="python")
    for payload in (before, after):
        for key in ("approval_status", "approver_reference", "approval_reference", "approval_timestamp", "review_due_at", "rules"):
            payload.pop(key)
    if before != after or tuple(_criteria(r) for r in old.rules) != tuple(_criteria(r) for r in replacement.rules):
        raise ValueError("rule criteria or applicability changes require a new bundle/rule version")
    _check_action(replacement, authenticated_subject, authorized_approver_references, recorded_at, registry)
    event = RegistryEvent(action="transition", bundle_id=old.bundle_id, bundle_version=old.version,
                          authenticated_subject=authenticated_subject, recorded_at=recorded_at,
                          previous_registry_digest=registry.digest, before_bundle_snapshot=snapshot_json(old),
                          after_bundle_snapshot=snapshot_json(replacement))
    return RuleBundleRegistry(version=registry_version,
                              bundles=tuple(replacement if b == old else b for b in registry.bundles),
                              history=(*registry.history, event))


def _metadata_findings(metadata, request, context, bundle, rule_id=None):
    codes = []
    if metadata.approval_status != GovernanceState.APPROVED:
        codes.append("not_approved")
    if metadata.approver_reference not in context.authorized_approver_references:
        codes.append("approver_not_authorized")
    if metadata.approval_timestamp is None or metadata.approval_timestamp > context.evaluation_at:
        codes.append("approval_unavailable_or_future")
    if metadata.review_due_at is None or metadata.review_due_at <= context.evaluation_at:
        codes.append("rule_review_overdue")
    paths = [(metadata.applicable_date_basis, "date")]
    if metadata.jurisdiction != "*":
        paths.append(("jurisdiction.state", "jurisdiction"))
    for path, kind in paths:
        fact = request.context.fact(path)
        if fact is None or fact.availability == "missing":
            codes.append("applicability_fact_missing")
        elif fact.availability == "conflict":
            codes.append("applicability_fact_conflict")
        else:
            try:
                value = normalize_value(path, fact.value)
                if kind == "date" and (value < metadata.effective_from or
                                        (metadata.effective_to is not None and value > metadata.effective_to)):
                    codes.append("outside_effective_interval")
                elif kind == "jurisdiction" and value != metadata.jurisdiction:
                    codes.append("jurisdiction_not_applicable")
            except (ValueError, TypeError):
                codes.append("applicability_fact_invalid")
    for condition in metadata.applicability_scope.constraints:
        fact = request.context.fact(condition.fact_path)
        if fact is None or fact.availability == "missing":
            codes.append("scope_fact_missing")
        elif fact.availability == "conflict":
            codes.append("scope_fact_conflict")
        else:
            try:
                value = normalize_value(condition.fact_path, fact.value)
                if not any(equivalent(value, normalize_value(condition.fact_path, expected))
                           for expected in condition.accepted_values):
                    codes.append("scope_not_applicable")
            except (ValueError, TypeError):
                codes.append("scope_fact_invalid")
    return [GovernanceFinding(code=code, bundle_id=bundle.bundle_id, bundle_version=bundle.version,
                               rule_id=rule_id, explanation="Rule governance or applicability requirement was not satisfied.")
            for code in dict.fromkeys(codes)]


def _source_available(metadata, context):
    for raw in context.source_evidence:
        evidence = _validated(ArchivedSourceEvidence, raw)
        if (str(evidence.source_url) == str(metadata.source_url)
                and evidence.content_sha256 == metadata.source_sha256 and evidence.available
                and evidence.reviewed_by_reference in context.authorized_approver_references
                and evidence.reviewed_at is not None
                and evidence.retrieved_at <= evidence.reviewed_at <= context.evaluation_at):
            return True
    return False


def select_governed_bundle(request, registry, context):
    """Select exactly one explicitly released effective bundle; never prefer latest."""
    if not isinstance(context, TrustedGovernanceContext):
        raise TypeError("trusted governance context is required")
    request, registry = _validated(EligibilityAssessmentRequest, request), _validated(RuleBundleRegistry, registry)
    findings, eligible = [], []
    for bundle in registry.bundles:
        rejected = _metadata_findings(bundle, request, context, bundle)
        if bundle.digest not in context.approved_bundle_digests:
            rejected.append(GovernanceFinding(code="bundle_not_in_release_manifest", bundle_id=bundle.bundle_id,
                                               bundle_version=bundle.version, explanation="Bundle digest is not explicitly authorized for execution."))
        for snapshot in bundle.rules:
            rejected.extend(_metadata_findings(snapshot.metadata, request, context, bundle, snapshot.metadata.rule_id))
            if not _source_available(snapshot.metadata, context):
                rejected.append(GovernanceFinding(code="source_evidence_unavailable", bundle_id=bundle.bundle_id,
                                                   rule_id=snapshot.metadata.rule_id,
                                                   explanation="Matching reviewed source archive evidence is unavailable."))
            if not snapshot.rule.enabled or (snapshot.rule.fixture_only and not context.allow_test_fixtures):
                rejected.append(GovernanceFinding(code="rule_disabled_or_fixture_blocked", bundle_id=bundle.bundle_id,
                                                   rule_id=snapshot.metadata.rule_id, explanation="Rule is disabled or fixture execution is not authorized."))
        if rejected:
            findings.extend(rejected)
        else:
            eligible.append(bundle)
    if request.requested_ruleset_version:
        eligible = [b for b in eligible if f"{b.bundle_id}@{b.version}" == request.requested_ruleset_version]
        if not eligible:
            findings.append(GovernanceFinding(code="requested_bundle_unavailable", explanation="Requested bundle revision is not available for execution."))
    if len(eligible) > 1:
        findings.append(GovernanceFinding(code="conflicting_bundle_versions", explanation="Multiple approved applicable bundles exist; no bundle was preferred."))
        return None, "CONFLICT", tuple(findings)
    if not eligible:
        findings.append(GovernanceFinding(code="no_approved_applicable_bundle", explanation="No approved, released, effective bundle is available."))
        status = "CONFLICT" if any(f.code in {"scope_fact_conflict", "applicability_fact_conflict"} for f in findings) else "UNKNOWN"
        return None, status, tuple(findings)
    return eligible[0], "SELECTED", tuple(findings)


def run_governed_py07(request, *, context: TrustedGovernanceContext,
                      registry=PRODUCTION_RULE_BUNDLE_REGISTRY, preparation=None, scope=None) -> GovernedPY07Result:
    """Opt-in governed execution. Existing run_py07 and orchestrator remain unchanged."""
    request = _validated(EligibilityAssessmentRequest, request)
    registry = _validated(RuleBundleRegistry, registry)
    bundle, status, findings = select_governed_bundle(request, registry, context)
    prepared = None
    if preparation is not None:
        try:
            prepared = _validated(EligibilityPreparationResult, preparation)
            scope = _validated(PreparationScope, scope)
            if (prepared.request != request or prepared.report.errors
                    or any(s.status != "available" for s in prepared.report.source_results)):
                raise ValueError("preparation mismatch")
            from .pathway_service import _scope_errors
            if _scope_errors(prepared, scope):
                raise ValueError("scope mismatch")
        except Exception:
            bundle, status = None, "UNKNOWN"
            findings = (*findings, GovernanceFinding(code="preparation_mismatch", explanation="Prepared input and governed request do not match."))
    config_version = f"{bundle.bundle_id}@{bundle.version}" if bundle else registry.version
    if bundle is None:
        eligibility = EligibilityAssessmentResponse.model_validate(_fallback_response(
            {"payload": request}, ["governance_blocked: no approved applicable rule bundle was selected"],
            internal=True, code="governance_blocked"))
        pathways = None
    else:
        eligibility = run_py07(request, PY07Config(ruleset_version=config_version,
                              rules=[r.rule for r in bundle.rules if r.pathway is None],
                              allow_test_fixtures=context.allow_test_fixtures))
        pathways = screen_candidate_pathways(prepared, scope, PathwayScreeningConfig(
            version=config_version, rules=[PathwayRule(pathway=r.pathway, rule=r.rule)
                                          for r in bundle.rules if r.pathway is not None],
            allow_test_fixtures=context.allow_test_fixtures,
        )) if prepared is not None else None
    evaluations = []
    snapshots = (tuple((bundle, r) for r in bundle.rules) if bundle else
                 tuple((b, r) for b in registry.bundles for r in b.rules))
    for rule_bundle, snapshot in snapshots:
        outcome, rule_status = None, "NOT_RUN"
        if snapshot.pathway is None:
            matches = [r for r in eligibility.rule_evaluations if r.rule_id == snapshot.metadata.rule_id]
            if matches:
                outcome, rule_status = snapshot_json(matches[0]), matches[0].status.value
        elif pathways is not None:
            matches = [c for c in pathways.candidates if c.rule_evaluation is not None
                       and c.rule_evaluation.rule_id == snapshot.metadata.rule_id]
            if matches:
                outcome, rule_status = snapshot_json(matches[0]), matches[0].rule_evaluation.status.value
        evaluations.append(RuleEvaluationAudit(bundle_id=rule_bundle.bundle_id, bundle_version=rule_bundle.version,
                           rule_id=snapshot.metadata.rule_id,
                           rule_version=snapshot.metadata.version, rule_snapshot_digest=snapshot.digest,
                           purpose="eligibility" if snapshot.pathway is None else "candidate_pathway",
                           status=rule_status, outcome_snapshot=outcome))
    policy = {
        "evaluation_at": context.evaluation_at,
        "authorized_approver_references": context.authorized_approver_references,
        "approved_bundle_digests": context.approved_bundle_digests,
        "source_evidence": context.source_evidence, "allow_test_fixtures": context.allow_test_fixtures,
    }
    # Evaluation time is caller-supplied in the audit. Exclude the core response's
    # incidental wall-clock timestamp from the reproducible outcome snapshot.
    eligibility_outcome = eligibility.model_dump(mode="python")
    eligibility_outcome.pop("assessment_timestamp")
    outcome = {"eligibility": eligibility_outcome, "pathway_screening": pathways}
    evaluation_errors = tuple(eligibility.validation_errors)
    if pathways is not None:
        evaluation_errors += tuple(error.code for error in pathways.errors)
    audit = GovernanceAudit(selection_status=status, evaluation_at=context.evaluation_at,
                            registry_snapshot=snapshot_json(registry), registry_digest=registry.digest,
                            input_snapshot=snapshot_json(request), input_digest=snapshot_digest(request),
                            policy_snapshot=snapshot_json(policy), policy_digest=snapshot_digest(policy),
                            selected_bundle_snapshot=snapshot_json(bundle) if bundle else None,
                            selected_bundle_digest=bundle.digest if bundle else None,
                            findings=findings, rule_evaluations=tuple(evaluations), evaluation_errors=evaluation_errors,
                            output_snapshot=snapshot_json(outcome), output_digest=snapshot_digest(outcome))
    return GovernedPY07Result(eligibility=eligibility, pathway_screening=pathways, audit=audit,
                              human_review_required=eligibility.human_review_required or pathways is not None or bundle is None)
