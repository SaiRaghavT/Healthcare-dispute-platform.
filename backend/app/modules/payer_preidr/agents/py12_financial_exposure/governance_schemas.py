"""Versioned financial-rule governance schemas and immutable evaluation snapshots; no production rules."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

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
from .integration_schemas import ScopedFinancialResult, TrustedFinancialContext
from .schemas import (
    MAX_DECIMAL_DIGITS,
    FinancialAssessmentRequest,
    FinancialAssessmentResponse,
    FinancialRule,
    ScenarioType,
    _validate_currency,
    _validate_nonnegative_decimal,
)

FinancialPolicyCategory = Literal[
    "administrative_fee_schedule",
    "idre_fee_schedule",
    "interest_and_penalty",
    "other_authorized",
]
FinancialEvidenceClass = Literal[
    "VERIFIED_HISTORICAL_FACT",
    "GOVERNED_FINANCIAL_RULE",
    "ILLUSTRATIVE_SCENARIO_ASSUMPTION",
    "UNAVAILABLE_OR_CONFLICTING_EVIDENCE",
]
FinancialApplicabilityDateBasis = Literal["assessment_date", "service_date"]
IDREAllocationMode = Literal["payer_full", "fixed_payer_share", "loser_pays_reconciled"]


class IDREFeeAllocation(FrozenGovernanceModel):
    allocation_mode: IDREAllocationMode
    payer_share_ratio: Decimal | None = None

    @field_validator("payer_share_ratio", mode="before")
    @classmethod
    def valid_ratio(cls, value) -> Decimal | None:
        if value is None:
            return None
        dec = _validate_nonnegative_decimal(value, field_label="payer_share_ratio")
        if dec > Decimal("1"):
            raise ValueError("payer_share_ratio must be between 0 and 1")
        if len(dec.as_tuple().digits) > 12:
            raise ValueError("payer_share_ratio exceeds maximum supported ratio precision")
        return dec

    @model_validator(mode="after")
    def coherent_allocation(self):
        if self.allocation_mode == "payer_full" and self.payer_share_ratio not in (None, Decimal("1")):
            raise ValueError("payer_full allocation cannot set a fractional payer_share_ratio")
        if self.allocation_mode == "loser_pays_reconciled" and self.payer_share_ratio is not None:
            raise ValueError("loser_pays_reconciled cannot set payer_share_ratio")
        return self


class FinancialScopeConstraint(FrozenGovernanceModel):
    field: StrictStr = Field(
        pattern=r"^(jurisdiction_context|plan_context|payer_context|financial_context)\.[A-Za-z][A-Za-z0-9_]*$"
    )
    accepted_values: tuple[StrictStr | StrictBool | StrictInt, ...] = Field(min_length=1)

    @field_validator("accepted_values")
    @classmethod
    def nonblank_values(cls, values):
        for val in values:
            if isinstance(val, str) and (not val.strip() or val != val.strip()):
                raise ValueError("scope accepted_values require nonblank canonical strings")
        return values


class FinancialScope(FrozenGovernanceModel):
    """Explicit jurisdiction/payer/plan/financial applicability scope; no implicit universal defaults."""

    description: StrictStr = Field(min_length=1)
    universal: StrictBool = False
    constraints: tuple[FinancialScopeConstraint, ...] = ()

    @model_validator(mode="after")
    def explicit_scope(self):
        if self.universal == bool(self.constraints):
            raise ValueError("financial scope must declare universal or explicit constraints")
        if len({c.field for c in self.constraints}) != len(self.constraints):
            raise ValueError("duplicate scope constraint fields")
        return self


class FinancialApplicabilityFact(FrozenGovernanceModel):
    field: StrictStr = Field(
        pattern=r"^(jurisdiction_context|plan_context|payer_context|financial_context)\.[A-Za-z][A-Za-z0-9_]*$"
    )
    availability: Literal["available", "missing", "conflict"]
    value: StrictStr | StrictBool | StrictInt | None = None
    source_reference: StrictStr = Field(min_length=1)
    evidence_references: tuple[StrictStr, ...] = ()
    observed_at: datetime | None = None
    valid_until: datetime | None = None

    _times = field_validator("observed_at", "valid_until")(aware)

    @model_validator(mode="after")
    def coherent_fact(self):
        if self.availability == "available":
            if self.value is None or (isinstance(self.value, str) and not self.value.strip()):
                raise ValueError("available applicability facts require a nonblank scalar value")
        elif self.value is not None:
            raise ValueError("missing or conflicting applicability facts cannot carry a chosen value")
        if any(not ref.strip() or ref != ref.strip() for ref in self.evidence_references):
            raise ValueError("evidence references must be exact nonblank strings")
        return self


class FinancialRuleSnapshot(FrozenGovernanceModel):
    rule_payload: str
    source: SourceReference
    policy_category: FinancialPolicyCategory
    applicable_scenario_types: tuple[ScenarioType, ...] = Field(min_length=1)
    idre_allocation: IDREFeeAllocation | None = None
    day_count_basis: Literal[365] | None = None

    @property
    def rule(self) -> FinancialRule:
        return FinancialRule.model_validate(restore_snapshot(self.rule_payload))

    @model_validator(mode="after")
    def canonical_rule_binding(self):
        rule = self.rule
        if snapshot_json(rule) != self.rule_payload:
            raise ValueError("financial rule snapshots require canonical validated encoding")
        if rule.source_reference != str(self.source.source_url) or rule.source_pinpoint != self.source.pinpoint:
            raise ValueError("rule source identity does not match reviewed SourceReference")
        if rule.effective_from is None:
            raise ValueError("governed financial rules require explicit effective_from")
        if len(set(self.applicable_scenario_types)) != len(self.applicable_scenario_types):
            raise ValueError("duplicate applicable_scenario_types on financial rule snapshot")
        for path, value in rule.applicability_conditions.items():
            if not re.fullmatch(r"(jurisdiction|plan|payer|financial)\.[A-Za-z][A-Za-z0-9_]*", path):
                raise ValueError("unsupported governed rule applicability path")
            if type(value) not in {str, bool, int} or (isinstance(value, str) and not value.strip()):
                raise ValueError("governed applicability conditions require nonblank str, bool, or int scalars")
        if self.policy_category == "administrative_fee_schedule":
            if rule.rule_kind not in {"fee_schedule", "other"} or self.idre_allocation is not None or self.day_count_basis is not None:
                raise ValueError("administrative_fee_schedule requires fee_schedule/other rule without IDRE or interest policy")
        elif self.policy_category == "idre_fee_schedule":
            if rule.rule_kind not in {"fee_schedule", "other"} or self.day_count_basis is not None:
                raise ValueError("idre_fee_schedule requires fee_schedule/other rule without day_count_basis")
        elif self.policy_category == "interest_and_penalty":
            if rule.rule_kind != "interest_penalty" or self.idre_allocation is not None:
                raise ValueError("interest_and_penalty requires rule_kind='interest_penalty' without idre_allocation")
        elif self.policy_category == "other_authorized":
            if rule.rule_kind != "other" or self.idre_allocation is not None:
                raise ValueError("other_authorized requires rule_kind='other' without idre_allocation")
        return self


class FinancialRuleBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    jurisdiction: StrictStr = Field(pattern=r"^(\*|[A-Z]{2})$")
    currency: StrictStr = Field(min_length=3, max_length=3)
    payer_references: tuple[StrictStr, ...] = Field(default=("*",), min_length=1)
    scope: FinancialScope
    effective_from: date
    effective_to: date | None = None
    applicability_date_basis: FinancialApplicabilityDateBasis
    governing_timezone: StrictStr
    rules: tuple[FinancialRuleSnapshot, ...] = Field(min_length=1, max_length=100)
    supersedes: tuple[StrictStr, ...] = ()
    retired_at: datetime | None = None

    _zone = field_validator("governing_timezone")(zone)
    _retired_time = field_validator("retired_at")(aware)

    @field_validator("currency")
    @classmethod
    def valid_bundle_currency(cls, value: str) -> str:
        return _validate_currency(value)

    @field_validator("payer_references")
    @classmethod
    def valid_payers(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not v.strip() or v != v.strip() for v in values):
            raise ValueError("payer_references require exact nonblank identifiers")
        if len(set(values)) != len(values):
            raise ValueError("duplicate payer_references in bundle")
        if "*" in values and len(values) > 1:
            raise ValueError("wildcard '*' cannot be combined with specific payer_references")
        return values

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def coherent_bundle(self):
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("invalid financial bundle effective interval")
        if len(set(self.supersedes)) != len(self.supersedes) or self.version in self.supersedes:
            raise ValueError("duplicate or self-referential bundle supersession")
        if any(not ver.strip() or ver != ver.strip() for ver in self.supersedes):
            raise ValueError("supersedes entries require exact nonblank versions")
        ids = [item.rule.rule_id for item in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate financial rule_id values within one bundle")
        if (self.state == GovernanceState.RETIRED) != (self.retired_at is not None):
            raise ValueError("retired financial bundles require an explicit retired_at timestamp")
        if self.retired_at is not None and self.approved_at is not None and self.retired_at < self.approved_at:
            raise ValueError("bundle retirement cannot precede approval")
        for item in self.rules:
            rule = item.rule
            if rule.currency != self.currency:
                raise ValueError("financial rule currency must match bundle currency")
            if rule.effective_from < self.effective_from or (
                self.effective_to is not None and (rule.effective_to is None or rule.effective_to > self.effective_to)
            ):
                raise ValueError("financial rule effective interval must fit within bundle interval")
            if self.state == GovernanceState.APPROVED:
                if not rule.enabled or rule.approval_status != "approved":
                    raise ValueError("approved financial bundles require enabled approved rule bodies")
                if not rule.fixture_only and (
                    rule.owner != self.owner_reference
                    or rule.approver != self.approver_reference
                    or rule.approval_reference != self.approval_reference
                    or rule.approved_at is None
                    or rule.approved_at > self.approved_at
                ):
                    raise ValueError("rule approval identity and timestamp must align with bundle approval")
                if item.source.publication_date > self.approved_at.date():
                    raise ValueError("bundle approval cannot precede rule source publication")
        return self


class FinancialRegistryEvent(FrozenGovernanceModel):
    subject: StrictStr = Field(min_length=1)
    recorded_at: datetime
    previous_registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_version: StrictStr = Field(min_length=1)
    before_snapshot: str | None = None
    after_snapshot: str

    _time = field_validator("recorded_at")(aware)

    @model_validator(mode="after")
    def coherent_event(self):
        after = FinancialRuleBundle.model_validate(restore_snapshot(self.after_snapshot))
        if snapshot_json(after) != self.after_snapshot:
            raise ValueError("financial registry history requires canonical snapshots")
        if self.before_snapshot is not None:
            before = FinancialRuleBundle.model_validate(restore_snapshot(self.before_snapshot))
            if snapshot_json(before) != self.before_snapshot or (before.bundle_id, before.version) != (
                after.bundle_id,
                after.version,
            ):
                raise ValueError("financial registry transition identities disagree")
        return self


class FinancialRuleRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default="py12-empty-governance-v1", min_length=1)
    bundles: tuple[FinancialRuleBundle, ...] = Field(default=(), max_length=100)
    history: tuple[FinancialRegistryEvent, ...] = ()

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def unique_and_acyclic(self):
        keys = {(b.bundle_id, b.version) for b in self.bundles}
        if len(keys) != len(self.bundles):
            raise ValueError("duplicate financial rule bundle versions")
        definitions: dict[tuple[str, str], str] = {}
        edges: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for bundle in self.bundles:
            key = (bundle.bundle_id, bundle.version)
            edges[key] = [(bundle.bundle_id, ver) for ver in bundle.supersedes]
            if any(parent not in keys for parent in edges[key]):
                raise ValueError("superseded financial bundle versions must exist in the registry")
            for item in bundle.rules:
                rule = item.rule
                body = rule.model_dump(exclude={"approval_status", "approver", "approval_reference", "approved_at", "enabled"})
                rkey = (rule.rule_id, rule.rule_version)
                digest = snapshot_digest(
                    (body, item.source, item.policy_category, item.applicable_scenario_types, item.idre_allocation, item.day_count_basis)
                )
                if rkey in definitions and definitions[rkey] != digest:
                    raise ValueError("inconsistent definitions for one financial rule_id/rule_version")
                definitions[rkey] = digest
        visited: set[tuple[str, str]] = set()
        active: set[tuple[str, str]] = set()

        def visit(node: tuple[str, str]) -> None:
            if node in active:
                raise ValueError("cyclic financial bundle supersession")
            if node in visited:
                return
            active.add(node)
            for parent in edges[node]:
                visit(parent)
            active.remove(node)
            visited.add(node)

        for key in edges:
            visit(key)
        return self


class FinancialBundleVersion(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)


class FinancialReleaseRecord(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)
    bundle_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    released_by_reference: StrictStr = Field(min_length=1)
    release_reference: StrictStr = Field(min_length=1)
    released_at: datetime

    _time = field_validator("released_at")(aware)


class TrustedFinancialGovernanceContext(FrozenGovernanceModel):
    evaluation_at: datetime
    governing_timezone: StrictStr | None = None
    expected_registry_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    canonical_scope_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    released_bundle_digests: frozenset[StrictStr] = frozenset()
    release_records: tuple[FinancialReleaseRecord, ...] = ()
    authorized_approver_references: frozenset[StrictStr] = frozenset()
    authorized_release_references: frozenset[StrictStr] = frozenset()
    authorized_source_reviewer_references: frozenset[StrictStr] = frozenset()
    source_evidence: tuple[ArchivedSourceEvidence, ...] = ()
    allow_test_fixtures: StrictBool = False
    requested_bundle: FinancialBundleVersion | None = None
    scope_facts: tuple[FinancialApplicabilityFact, ...] = ()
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
            raise ValueError("released_bundle_digests must contain 64-hex SHA-256 digests")
        return values

    @field_validator("source_evidence")
    @classmethod
    def safe_archive_locations(cls, values: tuple[ArchivedSourceEvidence, ...]):
        if any(item.source_url.scheme != "https" or item.source_url.username is not None or item.source_url.password is not None for item in values):
            raise ValueError("archive source evidence requires HTTPS without embedded credentials")
        return values

    @model_validator(mode="after")
    def unique_facts_and_releases(self):
        if len({f.field for f in self.scope_facts}) != len(self.scope_facts):
            raise ValueError("duplicate scope_facts paths are not allowed")
        release_keys = [(r.bundle_id, r.version, r.bundle_digest) for r in self.release_records]
        if len(release_keys) != len(set(release_keys)):
            raise ValueError("duplicate release_records for the same bundle digest")
        for key in self.caller_scope_hints:
            if not re.fullmatch(r"(jurisdiction_context|plan_context|payer_context|financial_context)\.[A-Za-z][A-Za-z0-9_]*", key):
                raise ValueError("unsupported caller_scope_hints path")
        return self


class ClassifiedFinancialItem(FrozenGovernanceModel):
    classification: FinancialEvidenceClass
    item_key: StrictStr = Field(min_length=1)
    scenario_id: StrictStr | None = None
    amount: Decimal | None = None
    currency: StrictStr | None = None
    source_references: tuple[StrictStr, ...] = ()
    rule_reference: StrictStr | None = None
    source_sha256: StrictStr | None = None
    note: StrictStr | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def valid_amount(cls, value) -> Decimal | None:
        if value is None:
            return None
        dec = _validate_nonnegative_decimal(value, field_label="classified item amount")
        if len(dec.as_tuple().digits) > MAX_DECIMAL_DIGITS:
            raise ValueError("amount precision exceeded")
        return dec


class FinancialGovernanceFinding(FrozenGovernanceModel):
    code: str
    status: Literal["INFO", "UNKNOWN", "CONFLICT"] = "UNKNOWN"
    bundle_id: str | None = None
    bundle_version: str | None = None
    rule_id: str | None = None
    references: tuple[str, ...] = ()


class FinancialEvaluationSnapshot(FrozenGovernanceModel):
    evaluation_at: datetime
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    evaluation_status: Literal["PASS", "NEEDS_REVIEW", "UNKNOWN", "CONFLICT"]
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
    applied_assumptions_snapshot: str
    applied_assumptions_digest: str
    scoped_result_snapshot: str | None = None
    scoped_result_digest: str | None = None
    result_snapshot: str
    result_digest: str
    findings: tuple[FinancialGovernanceFinding, ...] = ()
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
            "applied_assumptions",
            "scoped_result",
            "result",
        ):
            raw = getattr(self, f"{name}_snapshot")
            dig = getattr(self, f"{name}_digest")
            if raw is None:
                if dig is not None:
                    raise ValueError(f"{name}_digest supplied without snapshot")
            elif snapshot_json(restore_snapshot(raw)) != raw or snapshot_digest(restore_snapshot(raw)) != dig:
                raise ValueError(f"{name} evaluation snapshot integrity verification failed")

        result = FinancialAssessmentResponse.model_validate(restore_snapshot(self.result_snapshot))
        policy = TrustedFinancialGovernanceContext.model_validate(restore_snapshot(self.policy_snapshot))
        registry = FinancialRuleRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        if policy.evaluation_at != self.evaluation_at:
            raise ValueError("governed evaluation timestamp mismatch")
        assumptions = tuple(
            ClassifiedFinancialItem.model_validate(item) for item in restore_snapshot(self.applied_assumptions_snapshot)
        )
        _ = assumptions  # validated elements

        input_data = restore_snapshot(self.input_snapshot)
        if not input_data.get("rejected_input", False):
            request = FinancialAssessmentRequest.model_validate(input_data)
            if (request.dispute_id, request.assessment_id, request.correlation_id) != (
                result.dispute_id,
                result.assessment_id,
                result.correlation_id,
            ):
                raise ValueError("snapshot request and result identities disagree")
        elif self.selection_status == "SELECTED":
            raise ValueError("rejected inputs cannot yield SELECTED governance evaluation")

        if self.selection_status == "SELECTED":
            if self.selected_bundle_snapshot is None or self.scoped_result_snapshot is None:
                raise ValueError("SELECTED evaluations require both selected_bundle and scoped_result snapshots")
            bundle = FinancialRuleBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            from .governance_service import authority_and_completeness_codes, select_financial_bundle

            if (
                bundle.digest not in {b.digest for b in registry.bundles}
                or registry.digest != policy.expected_registry_digest
                or bool(authority_and_completeness_codes(bundle, policy))
            ):
                raise ValueError("selected bundle lacks trusted registry, approval, release, or source verification")
            scoped = ScopedFinancialResult.model_validate(restore_snapshot(self.scoped_result_snapshot))
            if scoped.assessment != result:
                raise ValueError("scoped assessment disagrees with retained governed result")
            scoped_canonical = restore_snapshot(scoped.canonical_snapshot)
            settings = scoped_canonical.get("config")
            if settings is None or snapshot_digest(settings["rules"]) != snapshot_digest(
                [item.rule.model_dump(mode="python") for item in bundle.rules]
            ):
                raise ValueError("scoped PY12Config rules differ from selected bundle rules")
            if (
                settings["allow_test_fixtures"] != policy.allow_test_fixtures
                or settings["ruleset_version"] != f"{bundle.bundle_id}@{bundle.version}"
            ):
                raise ValueError("scoped config metadata disagrees with selected bundle and policy")
            outer_canonical = restore_snapshot(self.canonical_snapshot)
            outer_upstream = restore_snapshot(self.upstream_snapshot)
            context = TrustedFinancialContext.model_validate(outer_upstream["context"])
            if context.evaluation_at != self.evaluation_at or snapshot_digest(context.scope) != policy.canonical_scope_digest:
                raise ValueError("canonical scope or evaluation clock binding mismatch")
            if (
                snapshot_digest(outer_canonical.get("scoped")) != snapshot_digest(scoped_canonical)
                or snapshot_digest(outer_upstream.get("scoped_upstream"))
                != snapshot_digest(restore_snapshot(scoped.upstream_snapshot))
            ):
                raise ValueError("outer canonical/upstream provenance disagrees with scoped companion snapshots")
            from .canonical_adapter import prepare_canonical_financials

            preflight_records = outer_canonical["preflight"]["records"]
            prepared, canonical_data, canonical_findings, canonical_records = prepare_canonical_financials(
                request, context.scope, preflight_records
            )
            if prepared is None or any(f.status == "CONFLICT" for f in canonical_findings):
                selected_bundle_check = None
            else:
                selected_bundle_check, _ = select_financial_bundle(
                    registry, policy, prepared, context.scope, canonical_records
                )
            if selected_bundle_check is None or selected_bundle_check.digest != bundle.digest:
                raise ValueError("recorded bundle selection fails deterministic replay verification")
        else:
            if result.applied_rule_references:
                raise ValueError("unselected governed evaluation cannot report applied_rule_references")
            if self.scoped_result_snapshot is not None:
                raise ValueError("unselected governed evaluation cannot carry a scoped_result_snapshot")
        return self


class GovernedFinancialResult(FrozenGovernanceModel):
    audit: FinancialEvaluationSnapshot
    is_legal_determination: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False

    @property
    def status(self) -> Literal["PASS", "NEEDS_REVIEW", "UNKNOWN", "CONFLICT"]:
        return self.audit.evaluation_status

    @property
    def assessment(self) -> FinancialAssessmentResponse:
        return FinancialAssessmentResponse.model_validate(restore_snapshot(self.audit.result_snapshot))

    @property
    def scoped(self) -> ScopedFinancialResult | None:
        if self.audit.scoped_result_snapshot is None:
            return None
        return ScopedFinancialResult.model_validate(restore_snapshot(self.audit.scoped_result_snapshot))

    @property
    def summary(self):
        return self.scoped.summary if self.scoped is not None else None

    @property
    def classified_assumptions(self) -> tuple[ClassifiedFinancialItem, ...]:
        return tuple(
            ClassifiedFinancialItem.model_validate(item)
            for item in restore_snapshot(self.audit.applied_assumptions_snapshot)
        )

    @property
    def human_review_required(self) -> bool:
        return self.assessment.human_review_required
