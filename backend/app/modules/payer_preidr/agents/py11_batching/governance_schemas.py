"""Versioned batching policy records; no production criteria or approvals."""
from datetime import date, datetime
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence, FrozenGovernanceModel, GovernanceState,
    snapshot_json, snapshot_digest, restore_snapshot,
)
from ..py08_deadline_compliance.governance_schemas import (
    ApprovalMetadata, SourceReference, DeadlineScope, aware, zone,
)
from .schemas import BatchingRule, BatchAssessmentRequest, BatchAssessmentResponse, ApplicabilityDateBasis
from .integration_schemas import TrustedBatchContext, ScopedBatchResult


class BatchScope(DeadlineScope):
    """Explicit plan/jurisdiction scope; no implicit universal applicability."""


class BatchRuleSnapshot(FrozenGovernanceModel):
    rule_payload: str
    source: SourceReference

    @property
    def rule(self):
        return BatchingRule.model_validate(restore_snapshot(self.rule_payload))

    @model_validator(mode='after')
    def canonical_source_binding(self):
        import re
        rule = self.rule
        if snapshot_json(rule) != self.rule_payload:
            raise ValueError('batch rules require canonical validated snapshots')
        if rule.source_reference != str(self.source.source_url) or rule.source_pinpoint != self.source.pinpoint:
            raise ValueError('rule source identity does not match its reviewed reference')
        if rule.effective_from is None:
            raise ValueError('governed rules require an explicit effective start')
        if any(not re.fullmatch(r'(plan|jurisdiction)\.[A-Za-z][A-Za-z0-9_]*', path)
                or type(value) not in {str,bool,int} for path,value in rule.applicability_conditions.items()):
            raise ValueError('governed applicability requires explicit supported scalar facts')
        return self


class BatchRuleBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')
    jurisdiction: StrictStr = Field(pattern=r'^(\*|[A-Z]{2})$')
    scope: BatchScope
    effective_from: date
    effective_to: date | None = None
    applicability_date_basis: ApplicabilityDateBasis
    governing_timezone: StrictStr
    rules: tuple[BatchRuleSnapshot, ...] = Field(min_length=1, max_length=100)
    supersedes: tuple[StrictStr, ...] = ()
    retired_at: datetime | None = None

    _zone = field_validator('governing_timezone')(zone)
    _retirement_time = field_validator('retired_at')(aware)

    @model_validator(mode='after')
    def coherent_bundle(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError('invalid bundle effective interval')
        if len(set(self.supersedes)) != len(self.supersedes) or self.version in self.supersedes:
            raise ValueError('duplicate/self supersession')
        if any(not version.strip() or version != version.strip() for version in self.supersedes):
            raise ValueError('supersession requires exact nonblank version identities')
        ids = [item.rule.rule_id for item in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError('a bundle cannot contain ambiguous rule identities')
        if (self.state == GovernanceState.RETIRED) != (self.retired_at is not None):
            raise ValueError('retired bundles require an explicit retirement time')
        if self.retired_at and self.approved_at and self.retired_at < self.approved_at:
            raise ValueError('retirement cannot precede approval')
        for item in self.rules:
            rule = item.rule
            if (rule.applicability_date_basis != self.applicability_date_basis
                    or rule.effective_from < self.effective_from
                    or self.effective_to and (rule.effective_to is None or rule.effective_to > self.effective_to)):
                raise ValueError('rule effective basis/coverage must agree with its bundle')
            if self.state == GovernanceState.APPROVED:
                if not rule.enabled or rule.approval_status != 'approved':
                    raise ValueError('approved bundles require enabled approved rule bodies')
                if not rule.fixture_only and (rule.owner != self.owner_reference or rule.approver != self.approver_reference):
                    raise ValueError('rule approval identity must match bundle approval')
                if item.source.publication_date > self.approved_at.date():
                    raise ValueError('approval cannot precede source publication')
        return self


class BatchRegistryEvent(FrozenGovernanceModel):
    subject: StrictStr = Field(min_length=1)
    recorded_at: datetime
    previous_registry_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    registry_version: StrictStr = Field(min_length=1)
    before_snapshot: str | None = None
    after_snapshot: str

    _time = field_validator('recorded_at')(aware)

    @model_validator(mode='after')
    def coherent_event(self):
        after = BatchRuleBundle.model_validate(restore_snapshot(self.after_snapshot))
        if snapshot_json(after) != self.after_snapshot:
            raise ValueError('noncanonical transition snapshot')
        if self.before_snapshot is not None:
            before = BatchRuleBundle.model_validate(restore_snapshot(self.before_snapshot))
            if snapshot_json(before) != self.before_snapshot or (before.bundle_id, before.version) != (after.bundle_id, after.version):
                raise ValueError('transition identities disagree')
        return self


class BatchRuleRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default='py11-empty-governance-v1', min_length=1)
    bundles: tuple[BatchRuleBundle, ...] = Field(default=(), max_length=100)
    history: tuple[BatchRegistryEvent, ...] = ()

    @property
    def digest(self):
        return snapshot_digest(self)

    @model_validator(mode='after')
    def unique_definitions(self):
        keys = {(bundle.bundle_id, bundle.version) for bundle in self.bundles}
        if len(keys) != len(self.bundles):
            raise ValueError('duplicate batching bundle versions')
        definitions = {}
        edges = {}
        for bundle in self.bundles:
            edges[(bundle.bundle_id, bundle.version)] = [(bundle.bundle_id, version) for version in bundle.supersedes]
            if any(key not in keys for key in edges[(bundle.bundle_id, bundle.version)]):
                raise ValueError('superseded versions must exist in the registry')
            for item in bundle.rules:
                rule = item.rule
                body = rule.model_dump(exclude={'approval_status', 'approver', 'enabled'})
                key = (rule.rule_id, rule.rule_version)
                digest = snapshot_digest((body, item.source))
                if key in definitions and definitions[key] != digest:
                    raise ValueError('inconsistent definitions of one batching rule ID/version')
                definitions[key] = digest
        visited, active = set(), set()
        def visit(key):
            if key in active:
                raise ValueError('cyclic version supersession')
            if key in visited:
                return
            active.add(key)
            for parent in edges[key]:
                visit(parent)
            active.remove(key)
            visited.add(key)
        for key in edges:
            visit(key)
        return self


class BatchBundleVersion(FrozenGovernanceModel):
    bundle_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)


class BatchApplicabilityFact(FrozenGovernanceModel):
    field: StrictStr = Field(pattern=r'^(plan_context|jurisdiction_context)\.[A-Za-z][A-Za-z0-9_]*$')
    availability: Literal['available', 'missing', 'conflict']
    value: StrictStr | StrictBool | StrictInt | None = None
    source_reference: StrictStr = Field(min_length=1)
    evidence_references: tuple[StrictStr, ...] = ()
    observed_at: datetime | None = None
    valid_until: datetime | None = None

    _observed = field_validator('observed_at', 'valid_until')(aware)

    @model_validator(mode='after')
    def explicit_value(self):
        if self.availability == 'available' and (self.value is None or isinstance(self.value,str) and not self.value.strip()):
            raise ValueError('available applicability facts require an explicit value')
        if self.availability != 'available' and self.value is not None:
            raise ValueError('uncertain applicability cannot choose a value')
        if any(not reference.strip() for reference in self.evidence_references):
            raise ValueError('evidence identities cannot be blank')
        return self


class TrustedBatchGovernanceContext(FrozenGovernanceModel):
    evaluation_at: datetime
    governing_timezone: StrictStr | None = None
    expected_registry_digest: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    canonical_scope_digest: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    released_bundle_digests: frozenset[StrictStr] = frozenset()
    authorized_approver_references: frozenset[StrictStr] = frozenset()
    authorized_source_reviewer_references: frozenset[StrictStr] = frozenset()
    source_evidence: tuple[ArchivedSourceEvidence, ...] = ()
    allow_test_fixtures: StrictBool = False
    requested_bundle: BatchBundleVersion | None = None
    scope_facts: tuple[BatchApplicabilityFact, ...] = ()
    verified_scope_evidence_references: frozenset[StrictStr] = frozenset()

    _time = field_validator('evaluation_at')(aware)

    @field_validator('governing_timezone')
    @classmethod
    def optional_zone(cls, value):
        return zone(value) if value is not None else None

    @field_validator('released_bundle_digests', 'authorized_approver_references', 'authorized_source_reviewer_references')
    @classmethod
    def exact_identities(cls, values, info):
        import re
        if any(not value.strip() or value != value.strip() for value in values):
            raise ValueError('trusted bindings require exact nonblank identities')
        if info.field_name == 'released_bundle_digests' and any(not re.fullmatch(r'[0-9a-f]{64}', value) for value in values):
            raise ValueError('release bindings require SHA-256 digests')
        return values

    @model_validator(mode='after')
    def unique_scope_facts(self):
        if len({fact.field for fact in self.scope_facts}) != len(self.scope_facts):
            raise ValueError('duplicate/contradictory trusted scope facts')
        return self

    @field_validator('source_evidence')
    @classmethod
    def safe_archive_locations(cls, values):
        if any(item.source_url.scheme != 'https' or item.source_url.username is not None
                or item.source_url.password is not None for item in values):
            raise ValueError('archive evidence requires HTTPS without embedded credentials')
        return values


class BatchGovernanceFinding(FrozenGovernanceModel):
    code: str
    status: Literal['INFO', 'UNKNOWN', 'CONFLICT'] = 'UNKNOWN'
    bundle_id: str | None = None
    bundle_version: str | None = None


class BatchEvaluationSnapshot(FrozenGovernanceModel):
    evaluation_at: datetime
    selection_status: Literal['SELECTED', 'UNKNOWN', 'CONFLICT']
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
    scoped_result_snapshot: str | None = None
    scoped_result_digest: str | None = None
    result_snapshot: str
    result_digest: str
    findings: tuple[BatchGovernanceFinding, ...] = ()
    rejected_registry_digest: str | None = None

    _time = field_validator('evaluation_at')(aware)

    @model_validator(mode='after')
    def integrity(self):
        for name in ('input', 'registry', 'policy', 'canonical', 'upstream', 'selected_bundle', 'scoped_result', 'result'):
            raw, digest = getattr(self, name+'_snapshot'), getattr(self, name+'_digest')
            if raw is None:
                if digest is not None:
                    raise ValueError('digest without a snapshot')
            elif snapshot_json(restore_snapshot(raw)) != raw or snapshot_digest(restore_snapshot(raw)) != digest:
                raise ValueError('batch evaluation snapshot integrity failure')
        result = BatchAssessmentResponse.model_validate(restore_snapshot(self.result_snapshot))
        policy = TrustedBatchGovernanceContext.model_validate(restore_snapshot(self.policy_snapshot))
        registry = BatchRuleRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        if policy.evaluation_at != self.evaluation_at:
            raise ValueError('evaluation clock mismatch')
        input_data = restore_snapshot(self.input_snapshot)
        if not input_data.get('rejected_input', False):
            request = BatchAssessmentRequest.model_validate(input_data)
            if (request.dispute_id, request.assessment_id, request.correlation_id) != (result.dispute_id, result.assessment_id, result.correlation_id):
                raise ValueError('evaluation identities disagree')
        elif self.selection_status == 'SELECTED':
            raise ValueError('invalid inputs cannot authorize selection')
        if self.selection_status == 'SELECTED':
            if self.selected_bundle_snapshot is None or self.scoped_result_snapshot is None:
                raise ValueError('selected evaluations require a bundle and scoped execution')
            bundle = BatchRuleBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            from .governance_service import authority_codes, select_batch_bundle
            if (bundle.digest not in {b.digest for b in registry.bundles}
                    or registry.digest != policy.expected_registry_digest or authority_codes(bundle, policy)
                    or result.ruleset_version != f'{bundle.bundle_id}@{bundle.version}'):
                raise ValueError('selected evaluation lacks its trusted approval/release bindings')
            scoped = ScopedBatchResult.model_validate(restore_snapshot(self.scoped_result_snapshot))
            if scoped.assessment != result:
                raise ValueError('scoped execution result does not match the retained result')
            canonical = restore_snapshot(scoped.canonical_snapshot)
            settings = canonical.get('config')
            if settings is None or snapshot_digest(settings['rules']) != snapshot_digest([item.rule.model_dump(mode='python') for item in bundle.rules]):
                raise ValueError('scoped rule bodies differ from the approved bundle')
            if (settings['governing_timezone'] != bundle.governing_timezone
                    or settings['allow_test_fixtures'] != policy.allow_test_fixtures
                    or settings['ruleset_version'] != f'{bundle.bundle_id}@{bundle.version}'):
                raise ValueError('scoped governing timezone mismatch')
            context = TrustedBatchContext.model_validate(restore_snapshot(self.upstream_snapshot)['context'])
            if context.evaluation_at != self.evaluation_at or snapshot_digest(context.scope) != policy.canonical_scope_digest:
                raise ValueError('scoped trusted clock mismatch')
            outer_canonical = restore_snapshot(self.canonical_snapshot)
            outer_upstream = restore_snapshot(self.upstream_snapshot)
            if (snapshot_digest(outer_canonical.get('scoped')) != snapshot_digest(canonical)
                    or snapshot_digest(outer_upstream.get('scoped_upstream')) != snapshot_digest(restore_snapshot(scoped.upstream_snapshot))):
                raise ValueError('retained scoped provenance does not match its companion')
            upstream = restore_snapshot(scoped.upstream_snapshot)
            if 'evaluation' in upstream:
                evaluation = upstream['evaluation']
                if (evaluation['request_digest'] != snapshot_digest(canonical['prepared'])
                        or evaluation['config_digest'] != snapshot_digest(settings)
                        or snapshot_digest(restore_snapshot(evaluation['snapshot'])['context']) != snapshot_digest(context)):
                    raise ValueError('upstream evaluation bindings disagree with scoped inputs')
            elif result.proposed_groups:
                raise ValueError('scoped proposals require retained upstream verification')
            from .canonical_adapter import prepare_canonical_batch
            from .schemas import BatchingConfig
            prepared, findings, _ = prepare_canonical_batch(request,context.scope,canonical['records'],
                BatchingConfig(governing_timezone=policy.governing_timezone))
            if prepared is None or findings:
                raise ValueError('snapshot canonical ownership/facts are invalid')
            selected, _, _ = select_batch_bundle(registry,policy,prepared,request)
            if selected is None or selected.digest != bundle.digest:
                raise ValueError('recorded selection lacks current unique applicability')
        elif result.proposed_groups:
            raise ValueError('unselected evaluations cannot propose groups')
        return self


class GovernedBatchResult(FrozenGovernanceModel):
    audit: BatchEvaluationSnapshot
    is_legal_determination: Literal[False] = False
    is_submission_authorization: Literal[False] = False

    @property
    def assessment(self):
        return BatchAssessmentResponse.model_validate(restore_snapshot(self.audit.result_snapshot))

    @property
    def human_review_required(self):
        return self.assessment.human_review_required
