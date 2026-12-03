"""Versioned readiness policy bundles, governed exemptions, and replayable evaluation snapshots."""
from datetime import date
import re
from typing import Literal

from pydantic import AnyHttpUrl, AwareDatetime, Field, StrictStr, field_validator, model_validator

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
from ..py13_dispute_triage.governance_schemas import (
    HandlingTier,
    TriageApplicabilityFact,
    TriageScope,
    TrustedTriageGovernanceContext,
)
from .integration_schemas import ScopedReadinessResult
from .schemas import Dimension, PY16Config, ReadinessStatus

MANDATORY_SAFETY_DIMENSIONS = frozenset(
    {
        Dimension.ELIGIBILITY,
        Dimension.DEADLINE,
        Dimension.EVIDENCE,
        Dimension.APPROVAL,
    }
)


class ExemptionCondition(FrozenGovernanceModel):
    factor: Literal[
        "jurisdiction",
        "plan_type",
        "erisa_status",
        "service_category",
        "idr_pathway",
        "batching_applicability",
        "negotiation_exemption",
        "state_vs_federal",
    ]
    accepted_values: tuple[StrictStr, ...] = Field(min_length=1)

    @field_validator("accepted_values")
    @classmethod
    def valid_values(cls, values):
        if any(not val.strip() or val != val.strip() for val in values) or len(set(values)) != len(values):
            raise ValueError("exemption accepted_values require unique nonblank exact strings")
        return values


class DimensionExemptionRule(FrozenGovernanceModel):
    exemption_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    dimension: Dimension
    conditions: tuple[ExemptionCondition, ...] = Field(min_length=1)
    source_reference: AnyHttpUrl
    source_pinpoint: StrictStr = Field(min_length=1)
    rationale: StrictStr = Field(min_length=1)

    @field_validator("source_reference")
    @classmethod
    def https_source(cls, value):
        if value.scheme != "https" or value.username is not None or value.password is not None:
            raise ValueError("exemption source requires HTTPS without embedded credentials")
        return value

    @model_validator(mode="after")
    def protect_mandatory_dimensions(self):
        if self.dimension in MANDATORY_SAFETY_DIMENSIONS:
            raise ValueError(f"mandatory safety dimension {self.dimension.value} cannot be exempted")
        factors = [c.factor for c in self.conditions]
        if len(factors) != len(set(factors)):
            raise ValueError("duplicate applicability factor conditions in exemption rule")
        return self


class ReadinessPolicyBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(min_length=1, max_length=256)
    payer_references: tuple[StrictStr, ...] = Field(min_length=1)
    scope: TriageScope
    allowed_pathways: tuple[StrictStr, ...] = Field(min_length=1)
    handling_tiers: tuple[HandlingTier, ...] = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None
    governing_timezone: StrictStr
    config_snapshot: str
    exemptions: tuple[DimensionExemptionRule, ...] = ()
    sources: tuple[SourceReference, ...] = Field(min_length=1, max_length=100)
    supersedes: tuple[StrictStr, ...] = ()
    retired_at: AwareDatetime | None = None

    _zone = field_validator("governing_timezone")(zone)
    _retired_time = field_validator("retired_at")(aware)

    @property
    def config(self) -> PY16Config:
        return PY16Config.model_validate(restore_snapshot(self.config_snapshot))

    @model_validator(mode="after")
    def integrity(self):
        config = self.config
        if snapshot_json(config) != self.config_snapshot or len(config.rules) != 1:
            raise ValueError("readiness bundle requires one canonical validated rule")
        if len(set(self.payer_references)) != len(self.payer_references) or any(
            not x.strip() or x != x.strip() for x in self.payer_references
        ):
            raise ValueError("unique exact payer identities required")
        if "*" in self.payer_references and len(self.payer_references) != 1:
            raise ValueError("wildcard payer cannot coexist with explicit payer identities")
        if len(set(self.allowed_pathways)) != len(self.allowed_pathways) or any(
            not x.strip() or x != x.strip() for x in self.allowed_pathways
        ):
            raise ValueError("unique exact pathway constraints required")
        if "*" in self.allowed_pathways and len(self.allowed_pathways) != 1:
            raise ValueError("wildcard pathway cannot coexist with explicit pathway values")
        if len(set(self.handling_tiers)) != len(self.handling_tiers):
            raise ValueError("duplicate handling tiers")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("invalid bundle effective interval")
        if len(set(self.supersedes)) != len(self.supersedes) or self.version in self.supersedes:
            raise ValueError("invalid supersession")
        if (self.state == GovernanceState.RETIRED) != (self.retired_at is not None):
            raise ValueError("retirement requires explicit timestamp")
        if self.owner_reference.strip().casefold() == (self.approver_reference or "").strip().casefold():
            raise ValueError("maker and checker must be independent")
        if self.retired_at is not None and self.approved_at is not None and self.retired_at < self.approved_at:
            raise ValueError("retirement precedes approval")

        source_urls = {str(s.source_url) for s in self.sources}
        source_keys = {(str(s.source_url), s.pinpoint) for s in self.sources}
        if len(source_keys) != len(self.sources):
            raise ValueError("duplicate reviewed source references")

        ex_ids = [ex.exemption_id for ex in self.exemptions]
        ex_dims = [ex.dimension for ex in self.exemptions]
        if len(set(ex_ids)) != len(ex_ids) or len(set(ex_dims)) != len(ex_dims):
            raise ValueError("duplicate exemption identifier or dimension")
        for ex in self.exemptions:
            if (str(ex.source_reference), ex.source_pinpoint) not in source_keys:
                raise ValueError("exemption source citation not in reviewed bundle sources")

        rule = config.rules[0]
        if rule.source_reference not in source_urls:
            raise ValueError("readiness rule source not in reviewed bundle sources")
        if self.state == GovernanceState.APPROVED:
            if (
                not rule.enabled
                or rule.approval_status != "approved"
                or rule.approved_by != self.approver_reference
                or rule.approved_at != self.approved_at
            ):
                raise ValueError("approved bundle requires matching independently approved readiness rule")
            if any(s.publication_date > self.approved_at.date() for s in self.sources):
                raise ValueError("approval precedes source publication")
        return self


class ReadinessRegistryEvent(FrozenGovernanceModel):
    subject: StrictStr
    recorded_at: AwareDatetime
    previous_digest: StrictStr
    registry_version: StrictStr
    before_snapshot: str | None = None
    after_snapshot: str


class ReadinessPolicyRegistry(FrozenGovernanceModel):
    version: StrictStr = "py16-empty-production-v1"
    bundles: tuple[ReadinessPolicyBundle, ...] = Field(default=(), max_length=100)
    history: tuple[ReadinessRegistryEvent, ...] = ()

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @model_validator(mode="after")
    def acyclic_and_valid_history(self):
        keys = {(b.bundle_id, b.version) for b in self.bundles}
        if len(keys) != len(self.bundles):
            raise ValueError("duplicate bundle version")
        graph = {(b.bundle_id, b.version): [(b.bundle_id, v) for v in b.supersedes] for b in self.bundles}
        visited, active = set(), set()

        def visit(key):
            if key not in keys or key in active:
                raise ValueError("missing or cyclic supersession")
            if key in visited:
                return
            active.add(key)
            for parent in graph[key]:
                visit(parent)
            active.remove(key)
            visited.add(key)

        for key in graph:
            visit(key)

        if self.history:
            replay = ReadinessPolicyRegistry()
            last_time = None
            for index, event in enumerate(self.history):
                after = ReadinessPolicyBundle.model_validate(restore_snapshot(event.after_snapshot))
                before = next(
                    (b for b in replay.bundles if (b.bundle_id, b.version) == (after.bundle_id, after.version)),
                    None,
                )
                prev_digest = snapshot_digest(
                    {"version": replay.version, "bundles": replay.bundles, "history": self.history[:index]}
                )
                if (
                    event.previous_digest != prev_digest
                    or event.before_snapshot != (snapshot_json(before) if before is not None else None)
                    or (last_time is not None and event.recorded_at < last_time)
                ):
                    raise ValueError("registry history chain mismatch")
                values = (
                    tuple(after if b == before else b for b in replay.bundles)
                    if before is not None
                    else (*replay.bundles, after)
                )
                replay = ReadinessPolicyRegistry(version=event.registry_version, bundles=values)
                last_time = event.recorded_at
            if replay.bundles != self.bundles or replay.version != self.version:
                raise ValueError("registry history does not match current definitions")
        return self


class ReadinessReleaseRecord(FrozenGovernanceModel):
    bundle_id: StrictStr
    version: StrictStr
    bundle_digest: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    released_by_reference: StrictStr
    release_reference: StrictStr
    released_at: AwareDatetime


class ReadinessBundleVersion(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)


class TrustedReadinessGovernanceContext(TrustedTriageGovernanceContext):
    release_records: tuple[ReadinessReleaseRecord, ...] = ()
    requested_bundle: ReadinessBundleVersion | None = None


class ReadinessEvaluationSnapshot(FrozenGovernanceModel):
    evaluation_at: AwareDatetime
    status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    input_snapshot: str
    input_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_snapshot: str
    registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    governance_snapshot: str
    governance_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_bundle_snapshot: str | None = None
    selected_bundle_digest: str | None = None
    scoped_snapshot: str
    scoped_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    exempted_dimensions: tuple[Dimension, ...] = ()
    explanation: tuple[StrictStr, ...]

    @property
    def digest(self) -> str:
        return snapshot_digest(self)

    @property
    def scoped(self) -> ScopedReadinessResult:
        return ScopedReadinessResult.model_validate(restore_snapshot(self.scoped_snapshot))

    @property
    def assessment(self):
        return self.scoped.assessment

    @model_validator(mode="after")
    def integrity(self):
        for name in ("input", "registry", "governance", "selected_bundle", "scoped"):
            raw, digest = getattr(self, name + "_snapshot"), getattr(self, name + "_digest")
            if raw is None:
                if digest is not None:
                    raise ValueError("digest without snapshot")
            elif snapshot_json(restore_snapshot(raw)) != raw or snapshot_digest(restore_snapshot(raw)) != digest:
                raise ValueError("evaluation snapshot tampered")
        registry = ReadinessPolicyRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        context = TrustedReadinessGovernanceContext.model_validate(restore_snapshot(self.governance_snapshot))
        if context.evaluation_at != self.evaluation_at or self.scoped.evaluation_at != self.evaluation_at:
            raise ValueError("evaluation clock mismatch")
        if any(dim in MANDATORY_SAFETY_DIMENSIONS for dim in self.exempted_dimensions):
            raise ValueError("mandatory safety dimension cannot appear in exempted_dimensions")
        if self.status == "SELECTED":
            bundle = ReadinessPolicyBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            if (
                bundle.digest not in {b.digest for b in registry.bundles}
                or self.scoped.status != "READY"
                or context.expected_registry_digest != registry.digest
            ):
                raise ValueError("selected bundle or scoped result missing")
            from .governance_service import authority_issues

            if authority_issues(bundle, context):
                raise ValueError("selected policy lacks trusted authority")
        elif (
            self.selected_bundle_snapshot is not None
            or self.exempted_dimensions
            or self.assessment.overall_status
            in {ReadinessStatus.READY_FOR_NEXT_STAGE, ReadinessStatus.READY_FOR_HUMAN_REVIEW}
        ):
            raise ValueError("blocked evaluation contains selected policy, exemption, or ready status")
        return self
