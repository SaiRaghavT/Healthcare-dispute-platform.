"""Immutable rule governance records. No regulatory criteria are defined here."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
import json
import math
from typing import Literal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator, model_validator

from .fact_schemas import FACT_TYPES, FactScalar
from .pathway_schemas import CandidatePathway, PathwayRule, PathwayScreeningResult
from .schemas import EligibilityAssessmentResponse, RuleDefinition


def _encode(value):
    """Canonical, non-executable encoding retaining Decimal/date types in Any fields."""
    if isinstance(value, BaseModel):
        return _encode(value.model_dump(mode="python", warnings=False))
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("snapshot mappings require string keys")
        return ["map", [[key, _encode(value[key])] for key in sorted(value)]]
    if isinstance(value, (list, tuple)):
        return ["tuple" if isinstance(value, tuple) else "list", [_encode(v) for v in value]]
    if isinstance(value, (set, frozenset)):
        return ["set", sorted((_encode(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))]
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("snapshots cannot contain nonfinite numbers")
        return ["decimal", str(value)]
    if isinstance(value, datetime):
        return ["datetime", value.isoformat()]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, UUID):
        return ["uuid", str(value)]
    if isinstance(value, AnyHttpUrl):
        return ["scalar", str(value)]
    if value is None or isinstance(value, (str, bool, int)):
        return ["scalar", value]
    if isinstance(value, float) and math.isfinite(value):
        return ["scalar", value]
    raise ValueError("unsupported snapshot value")


def _decode(node):
    kind, value = node
    if kind == "map": return {key: _decode(v) for key, v in value}
    if kind == "list": return [_decode(v) for v in value]
    if kind == "tuple": return tuple(_decode(v) for v in value)
    if kind == "set": return frozenset(_decode(v) for v in value)
    if kind == "decimal": return Decimal(value)
    if kind == "datetime": return datetime.fromisoformat(value)
    if kind == "date": return date.fromisoformat(value)
    if kind == "uuid": return UUID(value)
    if kind in {"str", "scalar"}: return value
    raise ValueError("unsupported snapshot tag")


def snapshot_json(value) -> str:
    return json.dumps(_encode(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def restore_snapshot(payload: str):
    return _decode(json.loads(payload))


def snapshot_digest(value) -> str:
    return sha256(snapshot_json(value).encode("utf-8")).hexdigest()


class FrozenGovernanceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class GovernanceState(StrEnum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    RETIRED = "RETIRED"


class ScopeConstraint(FrozenGovernanceModel):
    fact_path: str
    accepted_values: tuple[FactScalar, ...] = Field(min_length=1)

    @field_validator("accepted_values", mode="before")
    @classmethod
    def normalize_scope_values(cls, values, info):
        from .fact_normalizer import normalize_value
        if not isinstance(values, (list, tuple)):
            raise ValueError("applicability values require an explicit sequence")
        path = info.data.get("fact_path")
        if path not in FACT_TYPES:
            raise ValueError("unsupported applicability fact path")
        return tuple(normalize_value(path, value) for value in values)

    @model_validator(mode="after")
    def typed_scope(self):
        from .fact_normalizer import normalize_value
        if self.fact_path not in FACT_TYPES:
            raise ValueError("unsupported applicability fact path")
        for value in self.accepted_values:
            normalize_value(self.fact_path, value)
        return self


class ApplicabilityScope(FrozenGovernanceModel):
    description: StrictStr = Field(min_length=1)
    universal: StrictBool = False
    constraints: tuple[ScopeConstraint, ...] = ()

    @model_validator(mode="after")
    def explicit_scope(self):
        if self.universal == bool(self.constraints):
            raise ValueError("scope must explicitly be universal or contain constraints")
        paths = [item.fact_path for item in self.constraints]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate applicability fact paths")
        return self


class GovernanceMetadata(FrozenGovernanceModel):
    version: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    jurisdiction: StrictStr = Field(min_length=1)  # '*' explicitly means jurisdiction-independent.
    applicability_scope: ApplicabilityScope
    applicable_date_basis: str = "service.service_date"
    publication_date: date
    effective_from: date
    effective_to: date | None = None
    approval_status: GovernanceState = GovernanceState.DRAFT
    owner_reference: StrictStr = Field(min_length=1)
    approver_reference: StrictStr | None = Field(default=None, min_length=1)
    approval_reference: StrictStr | None = Field(default=None, min_length=1)
    approval_timestamp: datetime | None = None
    review_due_at: datetime | None = None

    @field_validator("approval_timestamp", "review_due_at")
    @classmethod
    def aware(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("governance timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def coherent_metadata(self):
        if self.jurisdiction != "*" and (len(self.jurisdiction) != 2 or not self.jurisdiction.isascii()
                                         or not self.jurisdiction.isalpha() or not self.jurisdiction.isupper()):
            raise ValueError("jurisdiction requires an uppercase two-letter code or explicit '*'")
        if FACT_TYPES.get(self.applicable_date_basis) != "date":
            raise ValueError("applicability date basis must be a supported calendar-date fact")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("invalid effective-date interval")
        if self.approval_status == GovernanceState.APPROVED and not all((
            self.approver_reference, self.approval_reference, self.approval_timestamp, self.review_due_at,
        )):
            raise ValueError("approved metadata requires approver, approval record/time and review deadline")
        if self.approval_timestamp is not None:
            if self.approval_timestamp.date() < self.publication_date:
                raise ValueError("approval cannot precede source publication")
            if self.review_due_at is not None and self.review_due_at <= self.approval_timestamp:
                raise ValueError("review deadline must follow approval")
        return self


class RegulatoryRuleMetadata(GovernanceMetadata):
    rule_id: StrictStr = Field(min_length=1)
    source_url: AnyHttpUrl
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("source_url")
    @classmethod
    def no_url_credentials(cls, value):
        if value.username is not None or value.password is not None:
            raise ValueError("source URLs must not contain credentials")
        return value


class RegulatoryRuleSnapshot(FrozenGovernanceModel):
    metadata: RegulatoryRuleMetadata
    rule_payload: str
    pathway: CandidatePathway | None = None

    @property
    def rule(self) -> RuleDefinition:
        return RuleDefinition.model_validate(restore_snapshot(self.rule_payload))

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def align_with_core(self):
        rule = self.rule
        meta = self.metadata
        expected_state = {"DRAFT": "draft", "PENDING_APPROVAL": "pending_approval",
                          "APPROVED": "approved", "RETIRED": "revoked"}[meta.approval_status.value]
        expected_jurisdiction = None if meta.jurisdiction == "*" else meta.jurisdiction
        if (rule.rule_id != meta.rule_id or rule.rule_version != meta.version
                or rule.source_reference != str(meta.source_url) or rule.jurisdiction != expected_jurisdiction
                or rule.applicable_date_basis != meta.applicable_date_basis
                or rule.effective_from != meta.effective_from or rule.effective_to != meta.effective_to
                or rule.owner != meta.owner_reference or rule.approver != meta.approver_reference
                or rule.approval_status.value != expected_state):
            raise ValueError("rule body and governance metadata are inconsistent")
        if snapshot_json(rule) != self.rule_payload:
            raise ValueError("rule payload must use canonical validated snapshot encoding")
        if self.pathway == CandidatePathway.UNDETERMINED:
            raise ValueError("UNDETERMINED cannot be configured as a rule outcome")
        if self.pathway is not None:
            PathwayRule(pathway=self.pathway, rule=rule)
        return self


class RuleBundle(GovernanceMetadata):
    bundle_id: StrictStr = Field(min_length=1)
    rules: tuple[RegulatoryRuleSnapshot, ...] = Field(min_length=1)

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def consistent_bundle(self):
        ids = [item.metadata.rule_id for item in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate rule IDs or multiple versions inside one bundle")
        if self.approval_status == GovernanceState.APPROVED:
            if any(item.metadata.approval_status != GovernanceState.APPROVED for item in self.rules):
                raise ValueError("approved bundles cannot contain unapproved rules")
            if any(item.metadata.approval_timestamp > self.approval_timestamp for item in self.rules):
                raise ValueError("bundle approval cannot precede constituent approvals")
        return self


class RegistryEvent(FrozenGovernanceModel):
    action: Literal["register", "transition"]
    bundle_id: str
    bundle_version: str
    authenticated_subject: str = Field(min_length=1)
    recorded_at: datetime
    previous_registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    before_bundle_snapshot: str | None = None
    after_bundle_snapshot: str

    @model_validator(mode="after")
    def coherent_event(self):
        GovernanceMetadata.aware(self.recorded_at)
        after = RuleBundle.model_validate(restore_snapshot(self.after_bundle_snapshot))
        if (after.bundle_id, after.version) != (self.bundle_id, self.bundle_version):
            raise ValueError("event identity does not match its bundle snapshot")
        if self.action == "transition" and self.before_bundle_snapshot is None:
            raise ValueError("transitions require their original bundle snapshot")
        if self.before_bundle_snapshot is not None:
            before = RuleBundle.model_validate(restore_snapshot(self.before_bundle_snapshot))
            if (before.bundle_id, before.version) != (after.bundle_id, after.version):
                raise ValueError("transition snapshots have different identities")
        return self


class RuleBundleRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default="py07-empty-registry-v1", min_length=1)
    bundles: tuple[RuleBundle, ...] = ()
    history: tuple[RegistryEvent, ...] = ()

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def no_ambiguous_ids(self):
        keys = [(b.bundle_id, b.version) for b in self.bundles]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate bundle ID/version")
        revisions = {}
        for bundle in self.bundles:
            for rule in bundle.rules:
                key = (rule.metadata.rule_id, rule.metadata.version)
                if key in revisions and revisions[key] != rule.digest:
                    raise ValueError("same rule ID/version has inconsistent snapshots")
                revisions[key] = rule.digest
        return self


class ArchivedSourceEvidence(FrozenGovernanceModel):
    source_url: AnyHttpUrl
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    available: StrictBool = False
    retrieved_at: datetime
    reviewed_by_reference: StrictStr | None = Field(default=None, min_length=1)
    reviewed_at: datetime | None = None

    @field_validator("retrieved_at", "reviewed_at")
    @classmethod
    def aware(cls, value):
        return GovernanceMetadata.aware(value)

    @model_validator(mode="after")
    def paired_review(self):
        if bool(self.reviewed_by_reference) != bool(self.reviewed_at):
            raise ValueError("source review identity and time must be supplied together")
        if self.reviewed_at is not None and self.reviewed_at < self.retrieved_at:
            raise ValueError("source review cannot precede archive retrieval")
        return self


class GovernanceFinding(FrozenGovernanceModel):
    code: str
    bundle_id: str | None = None
    bundle_version: str | None = None
    rule_id: str | None = None
    explanation: str


class RuleEvaluationAudit(FrozenGovernanceModel):
    bundle_id: str
    bundle_version: str
    rule_id: str
    rule_version: str
    rule_snapshot_digest: str
    purpose: Literal["eligibility", "candidate_pathway"]
    status: Literal["PASS", "FAIL", "UNKNOWN", "CONFLICT", "NOT_RUN"]
    outcome_snapshot: str | None = None


class GovernanceAudit(FrozenGovernanceModel):
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    evaluation_at: datetime
    registry_snapshot: str
    registry_digest: str
    input_snapshot: str
    input_digest: str
    policy_snapshot: str
    policy_digest: str
    selected_bundle_snapshot: str | None = None
    selected_bundle_digest: str | None = None
    findings: tuple[GovernanceFinding, ...] = ()
    rule_evaluations: tuple[RuleEvaluationAudit, ...] = ()
    evaluation_errors: tuple[str, ...] = ()
    output_snapshot: str
    output_digest: str

    @model_validator(mode="after")
    def snapshot_integrity(self):
        for payload, digest in (
            (self.registry_snapshot, self.registry_digest), (self.input_snapshot, self.input_digest),
            (self.policy_snapshot, self.policy_digest), (self.output_snapshot, self.output_digest),
            (self.selected_bundle_snapshot, self.selected_bundle_digest),
        ):
            if payload is None:
                if digest is not None:
                    raise ValueError("snapshot digest has no corresponding payload")
            elif digest != sha256(payload.encode("utf-8")).hexdigest() or snapshot_json(restore_snapshot(payload)) != payload:
                raise ValueError("audit snapshot integrity check failed")
        return self


class GovernedPY07Result(FrozenGovernanceModel):
    eligibility: EligibilityAssessmentResponse
    pathway_screening: PathwayScreeningResult | None = None
    audit: GovernanceAudit
    human_review_required: bool
    is_legal_determination: Literal[False] = False
