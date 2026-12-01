"""Governed triage-rule bundles, three-tier operational handling contracts, and immutable snapshots."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
import re
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    FrozenGovernanceModel,
    GovernanceState,
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py08_deadline_compliance.governance_schemas import (
    ApprovalMetadata,
    SourceReference,
    aware,
    zone,
)
from .integration_schemas import ScopedTriageResult, TrustedTriageContext
from .schemas import Dimension, PriorityLevel, TriageAssessmentRequest, TriageAssessmentResponse, TriageRule

Digest = StrictStr
HandlingFactorName = Literal[
    "amount",
    "fees",
    "eligibility",
    "deadline",
    "outcome",
    "provider",
    "service",
    "precedent",
    "effort",
    "evidence",
    "human_review_required",
    "escalation_required",
]


class HandlingTier(StrEnum):
    TIER_1 = "TIER_1"
    TIER_2 = "TIER_2"
    TIER_3 = "TIER_3"


class TriageScopeConstraint(FrozenGovernanceModel):
    field: StrictStr = Field(
        pattern=r"^(jurisdiction_context|plan_context|payer_context|service_context)\.[A-Za-z][A-Za-z0-9_]*$"
    )
    accepted_values: tuple[StrictStr | StrictBool | StrictInt, ...] = Field(min_length=1)

    @field_validator("accepted_values")
    @classmethod
    def nonblank_values(cls, values):
        for val in values:
            if isinstance(val, str) and (not val.strip() or val != val.strip()):
                raise ValueError("scope accepted_values require exact nonblank strings")
        return values


class TriageScope(FrozenGovernanceModel):
    description: StrictStr = Field(min_length=1)
    universal: StrictBool = False
    constraints: tuple[TriageScopeConstraint, ...] = ()

    @model_validator(mode="after")
    def explicit_scope(self):
        if self.universal == bool(self.constraints):
            raise ValueError("triage scope must declare universal or explicit constraints")
        if len({c.field for c in self.constraints}) != len(self.constraints):
            raise ValueError("duplicate scope constraint paths")
        return self


class TriageApplicabilityFact(FrozenGovernanceModel):
    field: StrictStr = Field(
        pattern=r"^(jurisdiction_context|plan_context|payer_context|service_context)\.[A-Za-z][A-Za-z0-9_]*$"
    )
    availability: Literal["available", "missing", "conflict"]
    value: StrictStr | StrictBool | StrictInt | None = None
    source_reference: StrictStr = Field(min_length=1)
    evidence_references: tuple[StrictStr, ...] = ()
    observed_at: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None

    _times = field_validator("observed_at", "valid_until")(aware)

    @model_validator(mode="after")
    def coherent_fact(self):
        if self.availability == "available":
            if self.value is None or (isinstance(self.value, str) and not self.value.strip()):
                raise ValueError("available applicability facts require a nonblank scalar value")
        elif self.value is not None:
            raise ValueError("missing or conflicting facts cannot carry a chosen value")
        if any(not ref.strip() or ref != ref.strip() for ref in self.evidence_references):
            raise ValueError("evidence references must be exact nonblank strings")
        return self


class VerifiedTierSignal(FrozenGovernanceModel):
    """Trusted non-upstream factor input (provider, service, precedent, outcome, or effort)."""

    factor: Literal["outcome", "provider", "service", "precedent", "effort"]
    availability: Literal["available", "missing", "conflict"]
    value: StrictStr | None = None
    source_reference: StrictStr = Field(min_length=1)
    evidence_references: tuple[StrictStr, ...] = ()
    observed_at: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None

    _times = field_validator("observed_at", "valid_until")(aware)

    @model_validator(mode="after")
    def coherent_signal(self):
        if self.availability == "available":
            if self.value is None or not self.value.strip() or self.value != self.value.strip():
                raise ValueError("available handling factor requires a nonblank canonical value")
        elif self.value is not None:
            raise ValueError("missing or conflicting handling factor cannot carry a value")
        if any(not ref.strip() or ref != ref.strip() for ref in self.evidence_references):
            raise ValueError("evidence references must be exact nonblank strings")
        return self


class TriageHandlingInputs(FrozenGovernanceModel):
    """Trusted server inputs supplementing canonical/upstream facts for FR-026 tier routing."""

    signals: tuple[VerifiedTierSignal, ...] = ()
    verified_evidence_references: frozenset[StrictStr] = frozenset()

    @model_validator(mode="after")
    def unique_factors(self):
        factors = [s.factor for s in self.signals]
        if len(factors) != len(set(factors)):
            raise ValueError("duplicate factor signals are not allowed")
        if any(not ref.strip() or ref != ref.strip() for ref in self.verified_evidence_references):
            raise ValueError("verified_evidence_references require nonblank identifiers")
        return self


class HandlingTierRule(FrozenGovernanceModel):
    """Explicit governed predicate mapping approved criteria to TIER_1, TIER_2, or TIER_3."""

    tier_rule_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    target_tier: HandlingTier
    rationale: StrictStr = Field(min_length=1)
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    min_fees: Decimal | None = None
    max_fees: Decimal | None = None
    eligibility_statuses: tuple[Literal["pass", "fail", "unknown", "conflict"], ...] | None = None
    deadline_categories: tuple[Literal["overdue", "due", "approaching", "on_track", "risk_flag", "unknown", "conflict"], ...] | None = None
    outcome_values: tuple[StrictStr, ...] | None = None
    provider_values: tuple[StrictStr, ...] | None = None
    service_values: tuple[StrictStr, ...] | None = None
    precedent_values: tuple[StrictStr, ...] | None = None
    effort_values: tuple[StrictStr, ...] | None = None
    evidence_categories: tuple[Literal["complete", "incomplete", "unverified", "conflict", "unknown"], ...] | None = None
    human_review_required: StrictBool | None = None
    escalation_required: StrictBool | None = None

    @field_validator("min_amount", "max_amount", "min_fees", "max_fees")
    @classmethod
    def valid_money(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("tier monetary boundaries must be finite and nonnegative")
        return value

    @model_validator(mode="after")
    def coherent_predicates(self):
        if self.min_amount is not None and self.max_amount is not None and self.max_amount < self.min_amount:
            raise ValueError("max_amount must be >= min_amount")
        if self.min_fees is not None and self.max_fees is not None and self.max_fees < self.min_fees:
            raise ValueError("max_fees must be >= min_fees")
        for attr in (
            "eligibility_statuses",
            "deadline_categories",
            "outcome_values",
            "provider_values",
            "service_values",
            "precedent_values",
            "effort_values",
            "evidence_categories",
        ):
            vals = getattr(self, attr)
            if vals is not None:
                if not vals or any(not str(v).strip() or str(v) != str(v).strip() for v in vals):
                    raise ValueError(f"{attr} must contain nonblank values when specified")
                if len(set(vals)) != len(vals):
                    raise ValueError(f"duplicate entries in {attr}")
        has_predicate = any(
            getattr(self, field) is not None
            for field in (
                "min_amount",
                "max_amount",
                "min_fees",
                "max_fees",
                "eligibility_statuses",
                "deadline_categories",
                "outcome_values",
                "provider_values",
                "service_values",
                "precedent_values",
                "effort_values",
                "evidence_categories",
                "human_review_required",
                "escalation_required",
            )
        )
        if not has_predicate:
            raise ValueError("tier rule must specify at least one explicit condition")
        return self

    def required_factors(self) -> set[HandlingFactorName]:
        req: set[HandlingFactorName] = set()
        if self.min_amount is not None or self.max_amount is not None:
            req.add("amount")
        if self.min_fees is not None or self.max_fees is not None:
            req.add("fees")
        if self.eligibility_statuses is not None:
            req.add("eligibility")
        if self.deadline_categories is not None:
            req.add("deadline")
        if self.outcome_values is not None:
            req.add("outcome")
        if self.provider_values is not None:
            req.add("provider")
        if self.service_values is not None:
            req.add("service")
        if self.precedent_values is not None:
            req.add("precedent")
        if self.effort_values is not None:
            req.add("effort")
        if self.evidence_categories is not None:
            req.add("evidence")
        if self.human_review_required is not None:
            req.add("human_review_required")
        if self.escalation_required is not None:
            req.add("escalation_required")
        return req


class HandlingTierPolicy(FrozenGovernanceModel):
    """Approved three-tier policy separate from CRITICAL/HIGH/MEDIUM/LOW scoring thresholds."""

    policy_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    policy_version: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    name: StrictStr = Field(min_length=1)
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    enabled: StrictBool = False
    fixture_only: StrictBool = False
    source_reference: StrictStr = Field(min_length=1)
    source_pinpoint: StrictStr | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    owner: StrictStr | None = None
    approver: StrictStr | None = None
    currency: StrictStr | None = None
    amount_basis: Literal["remaining_disputed_amount", "baseline_exposure"] | None = None
    fee_basis: Literal["first_scenario_costs", "max_scenario_costs"] | None = None
    tier_rules: tuple[HandlingTierRule, ...] = Field(min_length=1, max_length=100)

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        norm = value.strip().upper()
        if len(norm) != 3 or not norm.isascii() or not norm.isalpha():
            raise ValueError("currency must be a three-letter uppercase code")
        return norm

    @model_validator(mode="after")
    def validate_policy(self):
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.approval_status == "approved" and not self.fixture_only:
            if not self.owner or not self.approver or self.effective_from is None or not self.source_pinpoint:
                raise ValueError("approved production handling tier policies require owner, approver, effective_from, and source_pinpoint")
        rule_ids = [r.tier_rule_id for r in self.tier_rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("duplicate tier_rule_id values in handling policy")
        req_factors = set().union(*(r.required_factors() for r in self.tier_rules))
        if "amount" in req_factors and (not self.currency or not self.amount_basis):
            raise ValueError("currency and amount_basis are required when tier rules inspect amount")
        if "fees" in req_factors and (not self.currency or not self.fee_basis):
            raise ValueError("currency and fee_basis are required when tier rules inspect fees")
        return self


class TriageRuleSnapshot(FrozenGovernanceModel):
    rule_payload: str
    source: SourceReference

    @property
    def rule(self) -> TriageRule:
        return TriageRule.model_validate(restore_snapshot(self.rule_payload))

    @model_validator(mode="after")
    def aligned_rule(self):
        rule = self.rule
        if snapshot_json(rule) != self.rule_payload:
            raise ValueError("triage rule snapshots require canonical validated encoding")
        if rule.source_reference != str(self.source.source_url) or rule.source_pinpoint != self.source.pinpoint:
            raise ValueError("triage rule source does not match reviewed SourceReference")
        if rule.effective_from is None:
            raise ValueError("governed triage rules require explicit effective_from")
        return self


class HandlingTierPolicySnapshot(FrozenGovernanceModel):
    policy_payload: str
    source: SourceReference

    @property
    def policy(self) -> HandlingTierPolicy:
        return HandlingTierPolicy.model_validate(restore_snapshot(self.policy_payload))

    @model_validator(mode="after")
    def aligned_policy(self):
        policy = self.policy
        if snapshot_json(policy) != self.policy_payload:
            raise ValueError("handling tier policy snapshots require canonical validated encoding")
        if policy.source_reference != str(self.source.source_url) or policy.source_pinpoint != self.source.pinpoint:
            raise ValueError("handling tier policy source does not match reviewed SourceReference")
        if policy.effective_from is None:
            raise ValueError("governed handling tier policies require explicit effective_from")
        return self


class TriageRuleBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    jurisdiction: StrictStr = Field(pattern=r"^(\*|[A-Z]{2})$")
    payer_references: tuple[StrictStr, ...] = Field(default=("*",), min_length=1)
    scope: TriageScope
    effective_from: date
    effective_to: date | None = None
    applicability_date_basis: Literal["assessment_date", "service_date"]
    governing_timezone: StrictStr
    triage_rule: TriageRuleSnapshot
    handling_tier_policy: HandlingTierPolicySnapshot
    supersedes: tuple[StrictStr, ...] = ()
    retired_at: AwareDatetime | None = None

    _zone = field_validator("governing_timezone")(zone)
    _retired = field_validator("retired_at")(aware)

    @field_validator("payer_references")
    @classmethod
    def valid_payers(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not v.strip() or v != v.strip() for v in values):
            raise ValueError("payer_references require exact nonblank identifiers")
        if len(set(values)) != len(values):
            raise ValueError("duplicate payer_references")
        if "*" in values and len(values) > 1:
            raise ValueError("wildcard '*' cannot coexist with specific payer_references")
        return values

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def coherent_bundle(self):
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("invalid triage bundle effective interval")
        if len(set(self.supersedes)) != len(self.supersedes) or self.version in self.supersedes:
            raise ValueError("duplicate or self-referential bundle supersession")
        if any(not v.strip() or v != v.strip() for v in self.supersedes):
            raise ValueError("supersedes entries require nonblank version strings")
        if (self.state == GovernanceState.RETIRED) != (self.retired_at is not None):
            raise ValueError("retired bundles require explicit retired_at")
        if self.retired_at is not None and self.approved_at is not None and self.retired_at < self.approved_at:
            raise ValueError("retirement cannot precede approval")

        rule = self.triage_rule.rule
        tier_policy = self.handling_tier_policy.policy
        for item, pub_date in ((rule, self.triage_rule.source.publication_date), (tier_policy, self.handling_tier_policy.source.publication_date)):
            if item.effective_from < self.effective_from or (
                self.effective_to is not None and (item.effective_to is None or item.effective_to > self.effective_to)
            ):
                raise ValueError("constituent rule/policy effective window must fit inside bundle effective interval")
            if self.state == GovernanceState.APPROVED:
                if not item.enabled or item.approval_status != "approved":
                    raise ValueError("approved triage bundles require enabled approved scoring and handling policies")
                if not item.fixture_only and (
                    item.owner != self.owner_reference or item.approver != self.approver_reference
                ):
                    raise ValueError("constituent approval identity must match bundle approval")
                if pub_date > self.approved_at.date():
                    raise ValueError("bundle approval cannot precede source publication")
        if tier_policy.fixture_only != rule.fixture_only:
            raise ValueError("fixture_only flags must agree across bundle triage_rule and handling_tier_policy")
        return self


class TriageRegistryEvent(FrozenGovernanceModel):
    subject: StrictStr = Field(min_length=1)
    recorded_at: AwareDatetime
    previous_registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_version: StrictStr = Field(min_length=1)
    before_snapshot: str | None = None
    after_snapshot: str

    _time = field_validator("recorded_at")(aware)

    @model_validator(mode="after")
    def coherent_event(self):
        after = TriageRuleBundle.model_validate(restore_snapshot(self.after_snapshot))
        if snapshot_json(after) != self.after_snapshot:
            raise ValueError("triage registry history requires canonical snapshots")
        if self.before_snapshot is not None:
            before = TriageRuleBundle.model_validate(restore_snapshot(self.before_snapshot))
            if snapshot_json(before) != self.before_snapshot or (before.bundle_id, before.version) != (
                after.bundle_id,
                after.version,
            ):
                raise ValueError("triage registry transition identities disagree")
        return self


class TriageRuleRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default="py13-empty-governance-v1", min_length=1)
    bundles: tuple[TriageRuleBundle, ...] = Field(default=(), max_length=100)
    history: tuple[TriageRegistryEvent, ...] = ()

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def unique_and_acyclic(self):
        keys = {(b.bundle_id, b.version) for b in self.bundles}
        if len(keys) != len(self.bundles):
            raise ValueError("duplicate triage rule bundle versions")
        rule_defs: dict[tuple[str, str], str] = {}
        tier_defs: dict[tuple[str, str], str] = {}
        edges: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for bundle in self.bundles:
            key = (bundle.bundle_id, bundle.version)
            edges[key] = [(bundle.bundle_id, ver) for ver in bundle.supersedes]
            if any(parent not in keys for parent in edges[key]):
                raise ValueError("superseded triage bundle versions must exist in the registry")
            r = bundle.triage_rule.rule
            r_dig = snapshot_digest(
                (r.model_dump(exclude={"approval_status", "approver", "enabled"}), bundle.triage_rule.source)
            )
            rk = (r.rule_id, r.rule_version)
            if rk in rule_defs and rule_defs[rk] != r_dig:
                raise ValueError("inconsistent definitions for one triage rule_id/rule_version")
            rule_defs[rk] = r_dig

            tp = bundle.handling_tier_policy.policy
            tp_dig = snapshot_digest(
                (tp.model_dump(exclude={"approval_status", "approver", "enabled"}), bundle.handling_tier_policy.source)
            )
            tk = (tp.policy_id, tp.policy_version)
            if tk in tier_defs and tier_defs[tk] != tp_dig:
                raise ValueError("inconsistent definitions for one handling tier policy_id/policy_version")
            tier_defs[tk] = tp_dig

        visited: set[tuple[str, str]] = set()
        active: set[tuple[str, str]] = set()

        def visit(node: tuple[str, str]) -> None:
            if node in active:
                raise ValueError("cyclic triage bundle supersession")
            if node in visited:
                return
            active.add(node)
            for parent in edges[node]:
                visit(parent)
            active.remove(node)
            visited.add(node)

        for k in edges:
            visit(k)
        return self


class TriageBundleVersion(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)


class TriageReleaseRecord(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)
    bundle_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    released_by_reference: StrictStr = Field(min_length=1)
    release_reference: StrictStr = Field(min_length=1)
    released_at: AwareDatetime

    _time = field_validator("released_at")(aware)


class TrustedTriageGovernanceContext(FrozenGovernanceModel):
    evaluation_at: AwareDatetime
    governing_timezone: StrictStr | None = None
    expected_registry_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    canonical_scope_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    released_bundle_digests: frozenset[StrictStr] = frozenset()
    release_records: tuple[TriageReleaseRecord, ...] = ()
    authorized_approver_references: frozenset[StrictStr] = frozenset()
    authorized_release_references: frozenset[StrictStr] = frozenset()
    authorized_source_reviewer_references: frozenset[StrictStr] = frozenset()
    source_evidence: tuple[ArchivedSourceEvidence, ...] = ()
    allow_test_fixtures: StrictBool = False
    requested_bundle: TriageBundleVersion | None = None
    scope_facts: tuple[TriageApplicabilityFact, ...] = ()
    verified_scope_evidence_references: frozenset[StrictStr] = frozenset()
    caller_scope_hints: dict[str, StrictStr | StrictBool | StrictInt] = Field(default_factory=dict)

    _time = field_validator("evaluation_at")(aware)

    @field_validator("governing_timezone")
    @classmethod
    def optional_zone(cls, value: str | None) -> str | None:
        return zone(value) if value is not None else None

    @field_validator(
        "released_bundle_digests",
        "authorized_approver_references",
        "authorized_release_references",
        "authorized_source_reviewer_references",
        "verified_scope_evidence_references",
    )
    @classmethod
    def exact_identities(cls, values: frozenset[str], info):
        if any(not val.strip() or val != val.strip() for val in values):
            raise ValueError("trusted bindings require exact nonblank identifiers")
        if info.field_name == "released_bundle_digests" and any(not re.fullmatch(r"[0-9a-f]{64}", val) for val in values):
            raise ValueError("released_bundle_digests require 64-hex SHA-256 digests")
        return values

    @field_validator("source_evidence")
    @classmethod
    def safe_archive_urls(cls, values: tuple[ArchivedSourceEvidence, ...]):
        if any(
            item.source_url.scheme != "https" or item.source_url.username is not None or item.source_url.password is not None
            for item in values
        ):
            raise ValueError("archived source evidence requires HTTPS without embedded credentials")
        return values

    @model_validator(mode="after")
    def unique_facts_and_releases(self):
        if len({f.field for f in self.scope_facts}) != len(self.scope_facts):
            raise ValueError("duplicate scope_facts paths")
        keys = [(r.bundle_id, r.version, r.bundle_digest) for r in self.release_records]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate release_records")
        for key in self.caller_scope_hints:
            if not re.fullmatch(r"(jurisdiction_context|plan_context|payer_context|service_context)\.[A-Za-z][A-Za-z0-9_]*", key):
                raise ValueError("unsupported caller_scope_hints path")
        return self


class TierFactorEvaluation(FrozenGovernanceModel):
    factor: HandlingFactorName
    status: Literal["AVAILABLE", "MISSING", "CONFLICT"]
    value: StrictStr | None = None
    source_references: tuple[StrictStr, ...] = ()
    note: StrictStr | None = None


class TriageGovernanceFinding(FrozenGovernanceModel):
    code: str
    status: Literal["INFO", "UNKNOWN", "CONFLICT"] = "UNKNOWN"
    bundle_id: str | None = None
    bundle_version: str | None = None
    references: tuple[str, ...] = ()


class PriorityExplanation(FrozenGovernanceModel):
    priority_status: str
    priority: PriorityLevel | None = None
    overall_score: Decimal | None = None
    selected_rule_reference: StrictStr | None = None
    dimension_rationales: tuple[StrictStr, ...] = ()


class HandlingTierExplanation(FrozenGovernanceModel):
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    selected_tier: HandlingTier | None = None
    policy_reference: StrictStr | None = None
    matched_tier_rule_id: StrictStr | None = None
    matched_rationale: StrictStr | None = None
    factor_evaluations: tuple[TierFactorEvaluation, ...] = ()


class GovernanceLineageSummary(FrozenGovernanceModel):
    bundle_id: StrictStr | None = None
    bundle_version: StrictStr | None = None
    bundle_digest: str | None = None
    release_reference: StrictStr | None = None
    release_digest: str | None = None
    approver_reference: StrictStr | None = None
    approved_at: AwareDatetime | None = None
    source_references: tuple[StrictStr, ...] = ()
    source_sha256_hashes: tuple[StrictStr, ...] = ()


class TriageExplanationPackage(FrozenGovernanceModel):
    priority_explanation: PriorityExplanation
    handling_tier_explanation: HandlingTierExplanation
    missing_information: tuple[StrictStr, ...] = ()
    conflict_codes: tuple[StrictStr, ...] = ()
    governance_lineage: GovernanceLineageSummary
    human_review_required: StrictBool = True
    human_review_reasons: tuple[StrictStr, ...] = ()
    escalation_required: StrictBool = False
    escalation_reasons: tuple[StrictStr, ...] = ()


class TriageEvaluationSnapshot(FrozenGovernanceModel):
    evaluation_at: AwareDatetime
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    selected_handling_tier: HandlingTier | None = None
    input_snapshot: str
    input_digest: str
    registry_snapshot: str
    registry_digest: str
    policy_snapshot: str
    policy_digest: str
    canonical_snapshot: str
    canonical_digest: str
    upstream_snapshot: str
    upstream_digest: str
    selected_bundle_snapshot: str | None = None
    selected_bundle_digest: str | None = None
    handling_inputs_snapshot: str
    handling_inputs_digest: str
    explanation_snapshot: str
    explanation_digest: str
    scoped_result_snapshot: str | None = None
    scoped_result_digest: str | None = None
    result_snapshot: str
    result_digest: str
    findings: tuple[TriageGovernanceFinding, ...] = ()
    rejected_registry_digest: str | None = None

    _time = field_validator("evaluation_at")(aware)

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def integrity(self):
        for name in (
            "input",
            "registry",
            "policy",
            "canonical",
            "upstream",
            "selected_bundle",
            "handling_inputs",
            "explanation",
            "scoped_result",
            "result",
        ):
            raw = getattr(self, f"{name}_snapshot")
            dig = getattr(self, f"{name}_digest")
            if raw is None:
                if dig is not None:
                    raise ValueError(f"{name}_digest supplied without snapshot")
            elif snapshot_json(restore_snapshot(raw)) != raw or snapshot_digest(restore_snapshot(raw)) != dig:
                raise ValueError(f"{name} triage evaluation snapshot integrity failure")

        result = TriageAssessmentResponse.model_validate(restore_snapshot(self.result_snapshot))
        policy = TrustedTriageGovernanceContext.model_validate(restore_snapshot(self.policy_snapshot))
        registry = TriageRuleRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        explanation = TriageExplanationPackage.model_validate(restore_snapshot(self.explanation_snapshot))
        TriageHandlingInputs.model_validate(restore_snapshot(self.handling_inputs_snapshot))
        if policy.evaluation_at != self.evaluation_at:
            raise ValueError("governed triage evaluation timestamp mismatch")
        if explanation.handling_tier_explanation.tier_status != self.tier_status or (
            explanation.handling_tier_explanation.selected_tier != self.selected_handling_tier
        ):
            raise ValueError("handling tier snapshot disagrees with explanation")

        input_data = restore_snapshot(self.input_snapshot)
        if not input_data.get("rejected_input", False):
            request = TriageAssessmentRequest.model_validate(input_data)
            if (request.dispute_id, request.assessment_id, request.correlation_id) != (
                result.dispute_id,
                result.assessment_id,
                result.correlation_id,
            ):
                raise ValueError("triage snapshot request and result identities disagree")
        elif self.selection_status == "SELECTED" or self.selected_handling_tier is not None:
            raise ValueError("rejected inputs cannot select a triage bundle or assign a tier")

        if self.tier_status == "ASSIGNED":
            if self.selection_status != "SELECTED" or self.selected_handling_tier is None:
                raise ValueError("assigned handling tier requires verified bundle selection")
        elif self.selected_handling_tier is not None:
            raise ValueError("unassigned tier_status cannot carry a selected_handling_tier")

        if self.selection_status == "SELECTED":
            if self.selected_bundle_snapshot is None or self.scoped_result_snapshot is None:
                raise ValueError("SELECTED triage evaluations require bundle and scoped_result snapshots")
            bundle = TriageRuleBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            from .governance_service import authority_codes

            if (
                bundle.digest not in {b.digest for b in registry.bundles}
                or registry.digest != policy.expected_registry_digest
                or bool(authority_codes(bundle, policy))
            ):
                raise ValueError("selected triage bundle lacks trusted registry, approval, release, or source verification")
            scoped = ScopedTriageResult.model_validate(restore_snapshot(self.scoped_result_snapshot))
            if scoped.assessment != result:
                raise ValueError("scoped triage result disagrees with retained governed result")
            if self.tier_status == "ASSIGNED":
                if (
                    scoped.status != "READY"
                    or result.priority_status != "CONFIGURED"
                    or result.priority is None
                    or result.overall_score is None
                ):
                    raise ValueError("handling tier assignment requires READY verified scoped triage")
                if (
                    result.selected_rule_id != bundle.triage_rule.rule.rule_id
                    or result.selected_rule_version != bundle.triage_rule.rule.rule_version
                ):
                    raise ValueError("selected priority rule disagrees with bundle")
            outer_canonical = restore_snapshot(self.canonical_snapshot)
            outer_upstream = restore_snapshot(self.upstream_snapshot)
            context = TrustedTriageContext.model_validate(outer_upstream["context"])
            if context.evaluation_at != self.evaluation_at or snapshot_digest(context.scope) != policy.canonical_scope_digest:
                raise ValueError("triage canonical scope or evaluation clock mismatch")
            if (
                snapshot_digest(outer_canonical.get("scoped")) != snapshot_digest(restore_snapshot(scoped.canonical_snapshot))
                or snapshot_digest(outer_upstream.get("scoped_upstream"))
                != snapshot_digest(restore_snapshot(scoped.upstream_snapshot))
            ):
                raise ValueError("outer triage canonical/upstream provenance disagrees with scoped companion snapshots")
        else:
            if result.priority is not None or result.overall_score is not None or result.selected_rule_id is not None:
                raise ValueError("unselected governed triage cannot emit priority, score, or selected_rule_id")
            if self.selected_handling_tier is not None:
                raise ValueError("unselected governed triage cannot assign a handling tier")
        return self


class GovernedTriageResult(FrozenGovernanceModel):
    audit: TriageEvaluationSnapshot
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_legal_determination: Literal[False] = False
    is_filing_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False

    @property
    def selection_status(self) -> Literal["SELECTED", "UNKNOWN", "CONFLICT"]:
        return self.audit.selection_status

    @property
    def tier_status(self) -> Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]:
        return self.audit.tier_status

    @property
    def handling_tier(self) -> HandlingTier | None:
        return self.audit.selected_handling_tier

    @property
    def explanation(self) -> TriageExplanationPackage:
        return TriageExplanationPackage.model_validate(restore_snapshot(self.audit.explanation_snapshot))

    @property
    def assessment(self) -> TriageAssessmentResponse:
        return TriageAssessmentResponse.model_validate(restore_snapshot(self.audit.result_snapshot))

    @property
    def human_review_required(self) -> bool:
        return self.assessment.human_review_required
