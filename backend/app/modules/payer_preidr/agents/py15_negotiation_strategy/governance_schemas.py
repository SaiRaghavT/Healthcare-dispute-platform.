"""Versioned negotiation policies, independent releases and immutable evaluation records."""
from datetime import date
from typing import Literal

from pydantic import AwareDatetime, Field, StrictStr, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    FrozenGovernanceModel, GovernanceState, snapshot_digest, snapshot_json, restore_snapshot,
)
from ..py08_deadline_compliance.governance_schemas import ApprovalMetadata, SourceReference, zone
from ..py13_dispute_triage.governance_schemas import (
    HandlingTier, TriageScope, TrustedTriageGovernanceContext,
)
from .integration_schemas import ScopedNegotiationResult
from .schemas import PY15Config


class NegotiationPolicyBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(min_length=1, max_length=256)
    payer_references: tuple[StrictStr, ...] = Field(min_length=1)
    scope: TriageScope
    handling_tiers: tuple[HandlingTier, ...] = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None
    governing_timezone: StrictStr
    config_snapshot: str
    sources: tuple[SourceReference, ...] = Field(min_length=1, max_length=100)
    supersedes: tuple[StrictStr, ...] = ()
    retired_at: AwareDatetime | None = None

    _zone = field_validator('governing_timezone')(zone)

    @property
    def config(self):
        return PY15Config.model_validate(restore_snapshot(self.config_snapshot))

    @model_validator(mode='after')
    def integrity(self):
        config = self.config
        if snapshot_json(config) != self.config_snapshot or config.governing_timezone != self.governing_timezone:
            raise ValueError('canonical configuration and governing timezone required')
        if len(set(self.payer_references)) != len(self.payer_references) or any(not x.strip() for x in self.payer_references):
            raise ValueError('unique explicit payer identities required')
        if '*' in self.payer_references and len(self.payer_references) != 1:
            raise ValueError('wildcard cannot coexist with payer identities')
        if len(set(self.handling_tiers)) != len(self.handling_tiers):
            raise ValueError('duplicate handling tiers')
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError('invalid bundle interval')
        if len(set(self.supersedes)) != len(self.supersedes) or self.version in self.supersedes:
            raise ValueError('invalid supersession')
        if (self.state == GovernanceState.RETIRED) != (self.retired_at is not None):
            raise ValueError('retirement requires explicit timestamp')
        if self.owner_reference.strip().casefold() == (self.approver_reference or '').strip().casefold():
            raise ValueError('maker and checker must be independent')
        if self.retired_at is not None and self.approved_at is not None and self.retired_at < self.approved_at:
            raise ValueError('retirement precedes approval')
        rules = [*config.negotiation_rules, *config.offer_range_rules, *config.concession_rules]
        source_keys = {(str(s.source_url), s.pinpoint) for s in self.sources}
        if len(source_keys) != len(self.sources):
            raise ValueError('duplicate sources')
        for rule in rules:
            if (rule.source_reference, rule.source_pinpoint) not in source_keys:
                raise ValueError('rule source not reviewed')
            if rule.effective_from is None or rule.effective_from < self.effective_from or (
                self.effective_to is not None and (rule.effective_to is None or rule.effective_to > self.effective_to)
            ):
                raise ValueError('rule interval must fit inside bundle')
            if self.state == GovernanceState.APPROVED and (
                not rule.enabled or rule.approval_status != 'approved'
                or rule.owner != self.owner_reference or rule.approver != self.approver_reference
            ):
                raise ValueError('approved bundle requires independently approved matching rules')
            authority = getattr(rule, 'financial_authority', None)
            if authority is not None and self.state == GovernanceState.APPROVED and (
                authority.owner != self.owner_reference or authority.approved_by != self.approver_reference
                or authority.approval_status != 'approved' or not authority.source_reference
                or authority.source_reference not in {str(s.source_url) for s in self.sources}
            ):
                raise ValueError('financial authority lacks reviewed independent approval')
        if self.state == GovernanceState.APPROVED and any(s.publication_date > self.approved_at.date() for s in self.sources):
            raise ValueError('approval precedes source publication')
        return self


class NegotiationRegistryEvent(FrozenGovernanceModel):
    subject: StrictStr
    recorded_at: AwareDatetime
    previous_digest: StrictStr
    registry_version: StrictStr
    before_snapshot: str | None = None
    after_snapshot: str


class NegotiationPolicyRegistry(FrozenGovernanceModel):
    version: StrictStr = 'py15-empty-production-v1'
    bundles: tuple[NegotiationPolicyBundle, ...] = Field(default=(), max_length=100)
    history: tuple[NegotiationRegistryEvent, ...] = ()

    @property
    def digest(self):
        return snapshot_digest(self)

    @model_validator(mode='after')
    def acyclic_versions(self):
        keys = {(b.bundle_id,b.version) for b in self.bundles}
        if len(keys) != len(self.bundles):
            raise ValueError('duplicate bundle version')
        definitions = {}
        for bundle in self.bundles:
            config = bundle.config
            for rule in (*config.negotiation_rules, *config.offer_range_rules, *config.concession_rules):
                key = (type(rule).__name__, rule.rule_id, rule.rule_version)
                digest = snapshot_digest(rule)
                if key in definitions and definitions[key] != digest:
                    raise ValueError('one rule version has conflicting definitions')
                definitions[key] = digest
        graph = {(b.bundle_id,b.version):[(b.bundle_id,v) for v in b.supersedes] for b in self.bundles}
        visited, active = set(), set()
        def visit(key):
            if key not in keys or key in active:
                raise ValueError('missing or cyclic supersession')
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
            replay = NegotiationPolicyRegistry()
            last_time = None
            for index, event in enumerate(self.history):
                after = NegotiationPolicyBundle.model_validate(restore_snapshot(event.after_snapshot))
                before = next((b for b in replay.bundles if (b.bundle_id,b.version)==(after.bundle_id,after.version)),None)
                previous_digest = snapshot_digest({'version':replay.version,'bundles':replay.bundles,'history':self.history[:index]})
                if (event.previous_digest != previous_digest
                    or event.before_snapshot != (snapshot_json(before) if before is not None else None)
                    or last_time is not None and event.recorded_at < last_time):
                    raise ValueError('registry history chain mismatch')
                values = tuple(after if b==before else b for b in replay.bundles) if before is not None else (*replay.bundles,after)
                # History is added only after replay so nested validation remains bounded.
                replay = NegotiationPolicyRegistry(version=event.registry_version,bundles=values)
                last_time = event.recorded_at
            if replay.bundles != self.bundles or replay.version != self.version:
                raise ValueError('registry history does not match current definitions')
        return self


class NegotiationReleaseRecord(FrozenGovernanceModel):
    bundle_id: StrictStr
    version: StrictStr
    bundle_digest: StrictStr = Field(pattern=r'^[0-9a-f]{64}$')
    released_by_reference: StrictStr
    release_reference: StrictStr
    released_at: AwareDatetime


class TrustedNegotiationGovernanceContext(TrustedTriageGovernanceContext):
    release_records: tuple[NegotiationReleaseRecord, ...] = ()


class NegotiationEvaluationSnapshot(FrozenGovernanceModel):
    evaluation_at: AwareDatetime
    status: Literal['SELECTED','UNKNOWN','CONFLICT']
    input_snapshot: str
    input_digest: str
    registry_snapshot: str
    registry_digest: str
    governance_snapshot: str
    governance_digest: str
    selected_bundle_snapshot: str | None = None
    selected_bundle_digest: str | None = None
    scoped_snapshot: str
    scoped_digest: str
    explanation: tuple[StrictStr, ...]

    @property
    def digest(self):
        return snapshot_digest(self)

    @property
    def scoped(self):
        return ScopedNegotiationResult.model_validate(restore_snapshot(self.scoped_snapshot))

    @property
    def assessment(self):
        return self.scoped.assessment

    @model_validator(mode='after')
    def integrity(self):
        for name in ('input','registry','governance','selected_bundle','scoped'):
            raw, digest = getattr(self,name+'_snapshot'),getattr(self,name+'_digest')
            if raw is None:
                if digest is not None:
                    raise ValueError('digest without snapshot')
            elif snapshot_json(restore_snapshot(raw)) != raw or snapshot_digest(restore_snapshot(raw)) != digest:
                raise ValueError('evaluation snapshot tampered')
        registry = NegotiationPolicyRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        context = TrustedNegotiationGovernanceContext.model_validate(restore_snapshot(self.governance_snapshot))
        if context.evaluation_at != self.evaluation_at or self.scoped.evaluation_at != self.evaluation_at:
            raise ValueError('evaluation clock mismatch')
        if self.status == 'SELECTED':
            bundle = NegotiationPolicyBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            if (bundle.digest not in {b.digest for b in registry.bundles} or self.scoped.status != 'READY'
                or context.expected_registry_digest != registry.digest):
                raise ValueError('selected bundle or scoped result missing')
            from .governance_service import authority_issues
            if authority_issues(bundle,context):
                raise ValueError('selected policy lacks trusted authority')
        elif self.selected_bundle_snapshot is not None or self.assessment.strategy != 'NO_RECOMMENDATION':
            raise ValueError('blocked evaluation contains selected policy or strategy')
        return self
