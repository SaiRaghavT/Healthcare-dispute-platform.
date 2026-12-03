"""Stage 4 governed PY-16 readiness policies, exemptions, lifecycle, and replay verification tests."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256

import pytest

import test_py13_rule_governance as source
from test_py15_rule_governance import URL, CONTENT, governed, example, trusted_stack  # noqa: F401
from test_py16_idr_readiness import config as py16_config, passing_context, py11 as make_py11, run_py16
from test_py16_scoped_integration import _build_py15_stack, scoped_stack  # noqa: F401

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    GovernanceState,
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import SourceReference
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import clone
from app.modules.payer_preidr.agents.py16_idr_readiness import (
    MANDATORY_SAFETY_DIMENSIONS,
    PRODUCTION_READINESS_REGISTRY,
    DimensionExemptionRule,
    ExemptionCondition,
    ReadinessEvaluationSnapshot,
    ReadinessPolicyBundle,
    ReadinessPolicyRegistry,
    ReadinessReleaseRecord,
    ReadinessBundleVersion,
    TrustedReadinessGovernanceContext,
    run_governed_py16,
    transition_readiness_bundle,
    verify_readiness_evaluation_replay,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.integration_schemas import (
    ApplicabilityFact,
    ReadinessApplicabilityInputs,
    UpstreamReadinessPin,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import (
    Dimension,
    DimensionStatus,
    PY16Config,
    ReadinessStatus,
)

EXEMPTION_URL = "https://policy.example.gov/readiness-exemptions"
EXEMPTION_CONTENT = sha256(b"synthetic readiness exemption policy").hexdigest()


def make_bundle(**changes):
    approved = source.NOW - timedelta(days=5)
    rule_base = py16_config()["rules"][0]
    rule = {
        **rule_base,
        "source_reference": URL,
        "enabled": True,
        "approval_status": "approved",
        "approved_by": "checker",
        "approved_at": approved,
        "fixture_only": False,
        "required_approval_ids": [],
    }
    cfg = PY16Config.model_validate(
        py16_config(allow_test_fixtures=False, rules=[rule])
    )
    values = dict(
        bundle_id="readiness-test",
        version="1",
        state=GovernanceState.APPROVED,
        owner_reference="author",
        approver_reference="checker",
        approval_reference="approval-1",
        approved_at=approved,
        review_due_at=source.NOW + timedelta(days=30),
        payer_references=(str(source.PAYER_ORG),),
        scope=dict(
            description="Synthetic payer jurisdiction and plan scope",
            constraints=(
                dict(field="jurisdiction_context.state", accepted_values=("TX",)),
                dict(field="plan_context.type", accepted_values=("PPO",)),
            ),
        ),
        allowed_pathways=("*",),
        handling_tiers=("TIER_1",),
        effective_from=date(2026, 1, 1),
        governing_timezone="UTC",
        config_snapshot=snapshot_json(cfg),
        sources=(
            SourceReference(
                source_url=URL,
                source_sha256=CONTENT,
                pinpoint="Section 1",
                publication_date=date(2026, 1, 1),
            ),
            SourceReference(
                source_url=EXEMPTION_URL,
                source_sha256=EXEMPTION_CONTENT,
                pinpoint="Exemption Clause 2",
                publication_date=date(2026, 1, 1),
            ),
        ),
    )
    values.update(changes)
    return ReadinessPolicyBundle(**values)


def make_release(bundle_obj, **changes):
    values = dict(
        bundle_id=bundle_obj.bundle_id,
        version=bundle_obj.version,
        bundle_digest=bundle_obj.digest,
        released_by_reference="releaser",
        release_reference=f"release-{bundle_obj.version}",
        released_at=source.NOW - timedelta(days=4),
    )
    values.update(changes)
    return ReadinessReleaseRecord(**values)


def make_governance_context(stack, registry, bundles, releases=None, **changes):
    bundle_list = tuple(bundles)
    rel_list = tuple(releases if releases is not None else [make_release(b) for b in bundle_list])
    scope = stack["context"].scope
    shared_ref = str(source.DOC_SHARED)
    values = dict(
        evaluation_at=source.NOW,
        governing_timezone="UTC",
        canonical_scope_digest=snapshot_digest(scope),
        expected_registry_digest=registry.digest,
        released_bundle_digests=frozenset(b.digest for b in bundle_list),
        release_records=rel_list,
        authorized_approver_references=frozenset({"checker"}),
        authorized_release_references=frozenset({"releaser"}),
        authorized_source_reviewer_references=frozenset({"source-checker"}),
        source_evidence=(
            ArchivedSourceEvidence(
                source_url=URL,
                content_sha256=CONTENT,
                retrieved_at=source.NOW - timedelta(days=7),
                reviewed_at=source.NOW - timedelta(days=6),
                reviewed_by_reference="source-checker",
                available=True,
            ),
            ArchivedSourceEvidence(
                source_url=EXEMPTION_URL,
                content_sha256=EXEMPTION_CONTENT,
                retrieved_at=source.NOW - timedelta(days=7),
                reviewed_at=source.NOW - timedelta(days=6),
                reviewed_by_reference="source-checker",
                available=True,
            ),
        ),
        scope_facts=tuple(
            dict(
                field=field_name,
                value=field_val,
                availability="available",
                source_reference=shared_ref,
                evidence_references=(shared_ref,),
                observed_at=source.NOW - timedelta(hours=1),
                valid_until=source.NOW + timedelta(hours=1),
            )
            for field_name, field_val in [("jurisdiction_context.state", "TX"), ("plan_context.type", "PPO")]
        ),
        verified_scope_evidence_references=frozenset({shared_ref}),
    )
    values.update(changes)
    return TrustedReadinessGovernanceContext(**values)


@pytest.fixture
def readiness_governed(scoped_stack):
    b = make_bundle()
    reg = ReadinessPolicyRegistry(version="synthetic-py16-v1", bundles=(b,))
    gov = make_governance_context(scoped_stack, reg, (b,))
    return {**scoped_stack, "bundle": b, "registry": reg, "governance": gov}


def _execute_governed(stack, **changes):
    pv, ev = source._verifiers(changes.pop("auths", stack["auths"]))
    expected_bundle = changes.pop("expected_bundle", stack["bundle"])
    gov = changes.get("governance", stack["governance"])
    pv_policy = changes.pop(
        "policy_verifier",
        lambda subject, scope, digest, ctx_digest, now: (
            subject == source.SUBJECT
            and scope == stack["context"].scope
            and now == source.NOW
            and digest == expected_bundle.digest
            and ctx_digest == snapshot_digest(gov)
        ),
    )
    args = dict(
        context=stack["context"],
        records=stack["records"],
        governance=gov,
        registry=stack["registry"],
        provider_verifier=pv,
        evidence_verifier=ev,
        policy_verifier=pv_policy,
        py05=stack["values"]["PY-05"],
        py07=stack["values"]["PY-07"],
        py08=stack["values"]["PY-08"],
        py11=stack["values"]["PY-11"],
        py12=stack["values"]["PY-12"],
        py13=stack["values"]["PY-13"],
        py15=stack["values"]["PY-15"],
        py15_history=stack["values"]["PY-15-HISTORY"],
    )
    payload = changes.pop("payload", stack["payload"])
    args.update(changes)
    return run_governed_py16(payload, **args)


def test_production_registry_is_empty_and_fails_closed(readiness_governed):
    assert PRODUCTION_READINESS_REGISTRY.version == "py16-empty-production-v1"
    assert PRODUCTION_READINESS_REGISTRY.bundles == ()
    gov = make_governance_context(
        readiness_governed,
        PRODUCTION_READINESS_REGISTRY,
        (),
        releases=(),
        released_bundle_digests=frozenset(),
    )
    result = _execute_governed(readiness_governed, registry=PRODUCTION_READINESS_REGISTRY, governance=gov)
    assert result.status == "UNKNOWN"
    assert result.selected_bundle_snapshot is None
    assert "approved_applicable_policy_unavailable" in result.explanation
    assert result.scoped.assessment.overall_status == ReadinessStatus.UNKNOWN
    assert not result.scoped.assessment.is_submission_authorization


def test_governed_readiness_evaluation_digest_and_replay(readiness_governed):
    result = _execute_governed(readiness_governed)
    assert result.status == "SELECTED", result.explanation
    assert result.scoped.status == "READY"
    assert result.scoped.handling_tier == "TIER_1"
    assert result.exempted_dimensions == ()
    assert result.scoped.assessment.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert not result.scoped.assessment.is_submission_authorization
    assert ReadinessEvaluationSnapshot.model_validate(result.model_dump()).digest == result.digest
    assert _execute_governed(readiness_governed).digest == result.digest
    assert verify_readiness_evaluation_replay(result).digest == result.digest


def test_bundle_lifecycle_transitions_and_immutability_and_hash_chain():
    draft_rule = {
        **py16_config()["rules"][0],
        "source_reference": URL,
        "enabled": False,
        "approval_status": "draft",
        "fixture_only": False,
        "required_approval_ids": [],
    }
    draft_cfg = PY16Config.model_validate(py16_config(allow_test_fixtures=False, rules=[draft_rule]))
    draft = ReadinessPolicyBundle(
        bundle_id="readiness-life",
        version="1",
        state=GovernanceState.DRAFT,
        owner_reference="author",
        review_due_at=source.NOW + timedelta(days=30),
        payer_references=(str(source.PAYER_ORG),),
        scope=dict(description="Life cycle", universal=True, constraints=()),
        allowed_pathways=("*",),
        handling_tiers=("TIER_1",),
        effective_from=date(2026, 1, 1),
        governing_timezone="UTC",
        config_snapshot=snapshot_json(draft_cfg),
        sources=(SourceReference(source_url=URL, source_sha256=CONTENT, pinpoint="Sec 1", publication_date=date(2026, 1, 1)),),
    )
    reg0 = ReadinessPolicyRegistry()
    t1 = source.NOW - timedelta(days=6)
    reg1 = transition_readiness_bundle(reg0, draft, registry_version="v1", authenticated_subject="author", recorded_at=t1)

    pending = ReadinessPolicyBundle(**{**draft.model_dump(), "state": GovernanceState.PENDING_APPROVAL})
    reg2 = transition_readiness_bundle(reg1, pending, registry_version="v2", authenticated_subject="author", recorded_at=t1 + timedelta(hours=1))

    t_app = source.NOW - timedelta(days=5)
    app_rule = {**draft_rule, "enabled": True, "approval_status": "approved", "approved_by": "checker", "approved_at": t_app}
    app_cfg = PY16Config.model_validate(py16_config(allow_test_fixtures=False, rules=[app_rule]))
    approved = ReadinessPolicyBundle(
        **{
            **pending.model_dump(),
            "state": GovernanceState.APPROVED,
            "approver_reference": "checker",
            "approval_reference": "app-1",
            "approved_at": t_app,
            "config_snapshot": snapshot_json(app_cfg),
        }
    )
    # Maker cannot self-approve, unauthorized approver blocked
    with pytest.raises(ValueError):
        transition_readiness_bundle(reg2, approved, registry_version="v3", authenticated_subject="author", recorded_at=t_app, authorized_approvers=frozenset({"checker"}))
    with pytest.raises(ValueError):
        transition_readiness_bundle(reg2, approved, registry_version="v3", authenticated_subject="stranger", recorded_at=t_app, authorized_approvers=frozenset({"checker"}))

    # Mutating rule criteria across approval transition is rejected
    changed_rule = {**app_rule, "required_evidence_types": ["eob"]}
    changed_cfg = PY16Config.model_validate(py16_config(allow_test_fixtures=False, rules=[changed_rule]))
    tampered = ReadinessPolicyBundle(**{**approved.model_dump(), "config_snapshot": snapshot_json(changed_cfg)})
    with pytest.raises(ValueError, match="require a new version"):
        transition_readiness_bundle(reg2, tampered, registry_version="v3", authenticated_subject="checker", recorded_at=t_app, authorized_approvers=frozenset({"checker"}))

    reg3 = transition_readiness_bundle(reg2, approved, registry_version="v3", authenticated_subject="checker", recorded_at=t_app, authorized_approvers=frozenset({"checker"}))
    retired = ReadinessPolicyBundle(**{**approved.model_dump(), "state": GovernanceState.RETIRED, "retired_at": source.NOW - timedelta(days=2)})
    reg4 = transition_readiness_bundle(reg3, retired, registry_version="v4", authenticated_subject="author", recorded_at=source.NOW - timedelta(days=2), authorized_approvers=frozenset({"checker"}))
    assert len(reg4.history) == 4
    assert reg4.bundles[0].state == GovernanceState.RETIRED

    # Corrupting hash chain in registry history fails closed
    bad_ev = {**reg4.history[1].model_dump(), "previous_digest": "0" * 64}
    with pytest.raises(ValueError):
        ReadinessPolicyRegistry(version="v4", bundles=reg4.bundles, history=(reg4.history[0], bad_ev, reg4.history[2], reg4.history[3]))


def test_unauthorized_approval_release_and_review_expiry(readiness_governed):
    b = readiness_governed["bundle"]
    # Self-release by owner or approver blocked
    for actor in ("author", "checker"):
        rel = make_release(b, released_by_reference=actor)
        gov = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), releases=(rel,), authorized_release_references=frozenset({actor}))
        res = _execute_governed(readiness_governed, governance=gov)
        assert res.status == "UNKNOWN"

    # Missing release or unauthorized releaser/approver blocked
    gov_no_rel = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), releases=(), released_bundle_digests=frozenset())
    assert _execute_governed(readiness_governed, governance=gov_no_rel).status == "UNKNOWN"

    gov_unauth_rel = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), authorized_release_references=frozenset({"other"}))
    assert _execute_governed(readiness_governed, governance=gov_unauth_rel).status == "UNKNOWN"

    gov_unauth_app = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), authorized_approver_references=frozenset({"other"}))
    assert _execute_governed(readiness_governed, governance=gov_unauth_app).status == "UNKNOWN"

    # Expired review_due_at and future approval blocked
    expired = make_bundle(review_due_at=source.NOW - timedelta(minutes=1))
    reg_exp = ReadinessPolicyRegistry(version="v-exp", bundles=(expired,))
    gov_exp = make_governance_context(readiness_governed, reg_exp, (expired,))
    assert _execute_governed(readiness_governed, registry=reg_exp, governance=gov_exp, expected_bundle=expired).status == "UNKNOWN"

    future_b = make_bundle(approved_at=source.NOW + timedelta(days=1), config_snapshot=snapshot_json(PY16Config.model_validate(py16_config(allow_test_fixtures=False, rules=[{**py16_config()["rules"][0], "source_reference": URL, "enabled": True, "approval_status": "approved", "approved_by": "checker", "approved_at": source.NOW + timedelta(days=1), "fixture_only": False, "required_approval_ids": []}]))))
    reg_fut = ReadinessPolicyRegistry(version="v-fut", bundles=(future_b,))
    gov_fut = make_governance_context(readiness_governed, reg_fut, (future_b,))
    assert _execute_governed(readiness_governed, registry=reg_fut, governance=gov_fut, expected_bundle=future_b).status == "UNKNOWN"


def test_source_citation_integrity_urls_digests_and_reviewer(readiness_governed):
    with pytest.raises(ValueError):
        SourceReference(source_url="http://policy.example.gov/readiness", source_sha256=CONTENT, pinpoint="Sec 1", publication_date=date(2026, 1, 1))
    with pytest.raises(ValueError):
        SourceReference(source_url="https://user:pass@policy.example.gov/readiness", source_sha256=CONTENT, pinpoint="Sec 1", publication_date=date(2026, 1, 1))

    # Publication date after approval rejected
    with pytest.raises(ValueError, match="publication"):
        make_bundle(
            sources=(
                SourceReference(source_url=URL, source_sha256=CONTENT, pinpoint="Sec 1", publication_date=date(2026, 12, 31)),
            )
        )

    # Wrong SHA-256 or unreviewed archived evidence fails closed
    b = readiness_governed["bundle"]
    bad_ev = ArchivedSourceEvidence(
        source_url=URL,
        content_sha256="f" * 64,
        retrieved_at=source.NOW - timedelta(days=7),
        reviewed_at=source.NOW - timedelta(days=6),
        reviewed_by_reference="source-checker",
        available=True,
    )
    gov_sha = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), source_evidence=(bad_ev,))
    assert _execute_governed(readiness_governed, governance=gov_sha).status == "UNKNOWN"

    unauth_rev = ArchivedSourceEvidence(
        source_url=URL,
        content_sha256=CONTENT,
        retrieved_at=source.NOW - timedelta(days=7),
        reviewed_at=source.NOW - timedelta(days=6),
        reviewed_by_reference="stranger",
        available=True,
    )
    gov_rev = make_governance_context(readiness_governed, readiness_governed["registry"], (b,), source_evidence=(unauth_rev,))
    assert _execute_governed(readiness_governed, governance=gov_rev).status == "UNKNOWN"


def test_supersession_retirement_rollback_and_overlap_conflict(readiness_governed):
    b1 = readiness_governed["bundle"]
    b2 = make_bundle(version="2", supersedes=("1",))
    reg = ReadinessPolicyRegistry(version="v2", bundles=(b1, b2))
    gov = make_governance_context(readiness_governed, reg, (b1, b2))
    res = _execute_governed(readiness_governed, registry=reg, governance=gov, expected_bundle=b2)
    assert res.status == "SELECTED"
    assert restore_snapshot(res.selected_bundle_snapshot)["version"] == "2"

    # Retiring replacement does NOT reactivate superseded v1
    b2_ret = make_bundle(version="2", state=GovernanceState.RETIRED, supersedes=("1",), retired_at=source.NOW - timedelta(days=1))
    reg_ret = ReadinessPolicyRegistry(version="v2-ret", bundles=(b1, b2_ret))
    gov_ret = make_governance_context(readiness_governed, reg_ret, (b1, b2_ret))
    res_ret = _execute_governed(readiness_governed, registry=reg_ret, governance=gov_ret)
    assert res_ret.status == "UNKNOWN"
    assert "approved_applicable_policy_unavailable" in res_ret.explanation

    # Rollback requires new approved + released v3
    b3 = make_bundle(version="3", supersedes=("1", "2"))
    reg_rb = ReadinessPolicyRegistry(version="v3", bundles=(b1, b2_ret, b3))
    gov_rb = make_governance_context(readiness_governed, reg_rb, (b1, b2_ret, b3))
    res_rb = _execute_governed(readiness_governed, registry=reg_rb, governance=gov_rb, expected_bundle=b3)
    assert res_rb.status == "SELECTED"
    assert restore_snapshot(res_rb.selected_bundle_snapshot)["version"] == "3"

    # Overlapping non-superseding active approved bundles fail closed as CONFLICT
    b_dup = make_bundle(bundle_id="readiness-overlap", version="1")
    reg_ov = ReadinessPolicyRegistry(version="v-ov", bundles=(b1, b_dup))
    gov_ov = make_governance_context(readiness_governed, reg_ov, (b1, b_dup))
    res_ov = _execute_governed(readiness_governed, registry=reg_ov, governance=gov_ov)
    assert res_ov.status == "CONFLICT"
    assert "ambiguous_policy" in res_ov.explanation

    # Requested bundle mismatch rejected
    gov_req = make_governance_context(
        readiness_governed,
        readiness_governed["registry"],
        (b1,),
        requested_bundle=ReadinessBundleVersion(bundle_id="readiness-test", version="99"),
    )
    res_req = _execute_governed(readiness_governed, governance=gov_req)
    assert res_req.status == "UNKNOWN"
    assert "requested_policy_not_applicable" in res_req.explanation


def test_scope_payer_tier_pathway_and_timezone_matching(readiness_governed):
    # Wrong payer
    b_payer = make_bundle(payer_references=("99999999-9999-9999-9999-999999999999",))
    reg_p = ReadinessPolicyRegistry(version="v-p", bundles=(b_payer,))
    gov_p = make_governance_context(readiness_governed, reg_p, (b_payer,))
    assert _execute_governed(readiness_governed, registry=reg_p, governance=gov_p, expected_bundle=b_payer).status == "UNKNOWN"

    # Wrong handling tier
    b_tier = make_bundle(handling_tiers=("TIER_3",))
    reg_t = ReadinessPolicyRegistry(version="v-t", bundles=(b_tier,))
    gov_t = make_governance_context(readiness_governed, reg_t, (b_tier,))
    assert _execute_governed(readiness_governed, registry=reg_t, governance=gov_t, expected_bundle=b_tier).status == "UNKNOWN"

    # Wrong allowed pathway vs matching pathway
    b_path = make_bundle(allowed_pathways=("ARBITRATION_OTHER",))
    reg_pa = ReadinessPolicyRegistry(version="v-pa", bundles=(b_path,))
    gov_pa = make_governance_context(readiness_governed, reg_pa, (b_path,))
    assert _execute_governed(readiness_governed, registry=reg_pa, governance=gov_pa, expected_bundle=b_path).status == "UNKNOWN"

    # Scope fact expired or unverified fails closed
    shared_ref = str(source.DOC_SHARED)
    gov_exp_fact = make_governance_context(
        readiness_governed,
        readiness_governed["registry"],
        (readiness_governed["bundle"],),
        scope_facts=(
            dict(
                field="jurisdiction_context.state",
                value="TX",
                availability="available",
                source_reference=shared_ref,
                evidence_references=(shared_ref,),
                observed_at=source.NOW - timedelta(hours=3),
                valid_until=source.NOW - timedelta(minutes=1),
            ),
            dict(
                field="plan_context.type",
                value="PPO",
                availability="available",
                source_reference=shared_ref,
                evidence_references=(shared_ref,),
                observed_at=source.NOW - timedelta(hours=1),
                valid_until=source.NOW + timedelta(hours=1),
            ),
        ),
    )
    assert _execute_governed(readiness_governed, governance=gov_exp_fact).status == "UNKNOWN"

    # Governing timezone controls effective date boundaries (2026-11-15T12:00Z -> Nov 16 in Pacific/Auckland vs Nov 15 in UTC)
    b_tz_active = make_bundle(effective_to=source.NOW.date(), governing_timezone="UTC")
    reg_tza = ReadinessPolicyRegistry(version="v-tza", bundles=(b_tz_active,))
    gov_tza = make_governance_context(readiness_governed, reg_tza, (b_tz_active,))
    assert _execute_governed(readiness_governed, registry=reg_tza, governance=gov_tza, expected_bundle=b_tz_active).status == "SELECTED"

    b_tz_expired = make_bundle(effective_to=source.NOW.date(), governing_timezone="Pacific/Auckland")
    reg_tze = ReadinessPolicyRegistry(version="v-tze", bundles=(b_tz_expired,))
    gov_tze = make_governance_context(readiness_governed, reg_tze, (b_tz_expired,))
    assert _execute_governed(readiness_governed, registry=reg_tze, governance=gov_tze, expected_bundle=b_tz_expired).status == "UNKNOWN"


def test_mandatory_safety_dimensions_cannot_be_exempted():
    for mandatory_dim in MANDATORY_SAFETY_DIMENSIONS:
        with pytest.raises(ValueError, match="mandatory safety dimension"):
            DimensionExemptionRule(
                exemption_id=f"exempt-{mandatory_dim.value}",
                dimension=mandatory_dim,
                conditions=(ExemptionCondition(factor="jurisdiction", accepted_values=("TX",)),),
                source_reference=EXEMPTION_URL,
                source_pinpoint="Exemption Clause 2",
                rationale="Should never be permitted",
            )


def test_governed_batching_exemption_and_replay_and_fail_protection(readiness_governed):
    shared_ref = str(source.DOC_SHARED)
    batch_exemption = DimensionExemptionRule(
        exemption_id="ex-batching-erisa",
        dimension=Dimension.BATCHING,
        conditions=(ExemptionCondition(factor="erisa_status", accepted_values=("ERISA_SELF_FUNDED",)),),
        source_reference=EXEMPTION_URL,
        source_pinpoint="Exemption Clause 2",
        rationale="Batching optional/exempt under governed ERISA rule criteria",
    )
    b = make_bundle(exemptions=(batch_exemption,))
    reg = ReadinessPolicyRegistry(version="v-ex-batch", bundles=(b,))
    gov = make_governance_context(readiness_governed, reg, (b,))
    app_inputs = ReadinessApplicabilityInputs(
        facts=(
            ApplicabilityFact(
                factor="erisa_status",
                value="ERISA_SELF_FUNDED",
                availability="available",
                evidence_references=(shared_ref,),
            ),
        ),
        verified_evidence_references=frozenset({shared_ref}),
    )

    # Governed BATCHING exemption backed by verified applicability evidence sets NOT_APPLICABLE + replays cleanly
    res = _execute_governed(
        readiness_governed,
        registry=reg,
        governance=gov,
        expected_bundle=b,
        applicability_inputs=app_inputs,
    )
    assert res.status == "SELECTED", res.explanation
    assert Dimension.BATCHING in res.exempted_dimensions
    batch_dim = next(d for d in res.scoped.assessment.dimensions if d.dimension == Dimension.BATCHING)
    assert batch_dim.status == DimensionStatus.NOT_APPLICABLE
    assert verify_readiness_evaluation_replay(res).digest == res.digest
    assert not res.scoped.assessment.is_submission_authorization

    # Underlying FAIL on BATCHING is NEVER hidden by an exemption!
    from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Request
    from app.modules.payer_preidr.agents.py16_idr_readiness.service import assess_readiness
    from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
    from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import StrategyClass

    py15_res = run_py15({"dispute_id": "D-16", "claim_id": "CL-16", "claim_number": "CL-16"}).model_copy(
        update={
            "recommendation_status": "RECOMMENDED",
            "strategy": StrategyClass.NEGOTIATE,
            "should_consider_negotiating": True,
            "human_review_required": False,
            "human_review_reasons": [],
            "missing_information": [],
        }
    )
    fail_req = PY16Request.model_validate(
        {
            "dispute_id": "D-16",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00",
            **passing_context(
                py11_batching_result=make_py11("FAIL"),
                py15_negotiation_result=py15_res,
                evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "ev://1"}],
            ),
        }
    )
    res_fail = assess_readiness(
        fail_req,
        b.config,
        _verified_evidence_refs=frozenset({"ev://1"}),
        _governed_exemptions={Dimension.BATCHING: "readiness-test@1:ex-batching-erisa"},
    )
    batch_fail_dim = next(d for d in res_fail.dimensions if d.dimension == Dimension.BATCHING)
    assert batch_fail_dim.status == DimensionStatus.FAIL
    assert res_fail.overall_status == ReadinessStatus.NOT_READY


def test_governed_negotiation_exemption_when_outcome_missing_and_ev_security(governed):
    no_out_stack = _build_py15_stack(governed, include_outcome=False)
    shared_ref = str(source.DOC_SHARED)
    neg_exemption = DimensionExemptionRule(
        exemption_id="ex-neg-pathway",
        dimension=Dimension.NEGOTIATION,
        conditions=(ExemptionCondition(factor="negotiation_exemption", accepted_values=("OPEN_NEGOTIATION_EXEMPT_POLICY",)),),
        source_reference=EXEMPTION_URL,
        source_pinpoint="Exemption Clause 2",
        rationale="Governed exception allows readiness evaluation without recorded negotiation outcome",
    )
    b = make_bundle(exemptions=(neg_exemption,))
    reg = ReadinessPolicyRegistry(version="v-ex-neg", bundles=(b,))
    gov = make_governance_context(no_out_stack, reg, (b,))
    no_out_stack.update(bundle=b, registry=reg, governance=gov)

    app_inputs = ReadinessApplicabilityInputs(
        facts=(
            ApplicabilityFact(
                factor="negotiation_exemption",
                value="OPEN_NEGOTIATION_EXEMPT_POLICY",
                availability="available",
                evidence_references=(shared_ref,),
            ),
        ),
        verified_evidence_references=frozenset({shared_ref}),
    )
    res = _execute_governed(no_out_stack, applicability_inputs=app_inputs)
    assert res.status == "SELECTED", res.explanation
    assert res.exempted_dimensions == (Dimension.NEGOTIATION,)
    neg_dim = next(d for d in res.scoped.assessment.dimensions if d.dimension == Dimension.NEGOTIATION)
    assert neg_dim.status == DimensionStatus.NOT_APPLICABLE
    assert verify_readiness_evaluation_replay(res).digest == res.digest
    assert not res.scoped.assessment.is_submission_authorization

    # Unverified exemption evidence reference fails closed
    bad_inputs = ReadinessApplicabilityInputs(
        facts=(
            ApplicabilityFact(
                factor="negotiation_exemption",
                value="OPEN_NEGOTIATION_EXEMPT_POLICY",
                availability="available",
                evidence_references=(shared_ref,),
            ),
        ),
        verified_evidence_references=frozenset(),
    )
    res_unver = _execute_governed(no_out_stack, applicability_inputs=bad_inputs)
    assert res_unver.status == "UNKNOWN"
    assert any(c.startswith("exemption_evidence_unverified") for c in res_unver.explanation)

    # Conflicting applicability evidence fails closed as CONFLICT
    conf_inputs = ReadinessApplicabilityInputs(
        facts=(
            ApplicabilityFact(
                factor="negotiation_exemption",
                value=None,
                availability="conflict",
                evidence_references=(shared_ref,),
            ),
        ),
        verified_evidence_references=frozenset({shared_ref}),
    )
    res_conf = _execute_governed(no_out_stack, applicability_inputs=conf_inputs)
    assert res_conf.status == "CONFLICT"


def test_caller_metadata_exemptions_and_tampered_snapshots_rejected(readiness_governed):
    # Caller case_metadata.dimension_applicability must always be rejected
    bad_payload = {
        **readiness_governed["payload"],
        "case_metadata": {"dimension_applicability": {"batching": "NOT_APPLICABLE"}},
    }
    res_bypass = _execute_governed(readiness_governed, payload=bad_payload)
    assert res_bypass.status == "UNKNOWN"

    # Caller supplying config directly must be rejected
    with pytest.raises(ValueError, match="caller policy configuration"):
        _execute_governed(readiness_governed, config=readiness_governed["config"])

    # Tampered evaluation snapshot / replay mismatch rejected
    good = _execute_governed(readiness_governed)
    tampered_scoped = good.scoped.model_copy(update={"handling_tier": "TIER_3"})
    with pytest.raises(ValueError):
        ReadinessEvaluationSnapshot(
            **{**good.model_dump(), "scoped_snapshot": snapshot_json(tampered_scoped)}
        )
    with pytest.raises(ValueError, match="replay mismatch"):
        forged_assessment = good.scoped.assessment.model_copy(
            update={"overall_status": ReadinessStatus.READY_FOR_NEXT_STAGE}
        )
        forged_scoped = good.scoped.model_copy(
            update={
                "assessment_snapshot": snapshot_json(forged_assessment),
                "assessment_digest": snapshot_digest(forged_assessment),
            }
        )
        verify_readiness_evaluation_replay(
            ReadinessEvaluationSnapshot(
                **{
                    **good.model_dump(),
                    "scoped_snapshot": snapshot_json(forged_scoped),
                    "scoped_digest": snapshot_digest(forged_scoped),
                }
            )
        )

    # Post-evaluation policy/evidence revocation fails closed
    calls = {"n": 0}

    def flaky_policy(subject, scope, digest, ctx_digest, now):
        calls["n"] += 1
        return calls["n"] == 1

    res_rev = _execute_governed(readiness_governed, policy_verifier=flaky_policy)
    assert res_rev.status == "UNKNOWN"
    assert "policy_or_evidence_revoked" in res_rev.explanation


def test_missing_evidence_never_false_ready_and_legacy_compatible(readiness_governed):
    # Missing required evidence never yields READY_FOR_NEXT_STAGE
    missing_ev_payload = {**readiness_governed["payload"], "evidence": []}
    missing_ev = _execute_governed(readiness_governed, payload=missing_ev_payload)
    assert missing_ev.status == "SELECTED"
    assert missing_ev.scoped.assessment.overall_status != ReadinessStatus.READY_FOR_NEXT_STAGE
    assert missing_ev.scoped.assessment.is_submission_authorization is False

    # Legacy run_py16 remains compatible
    from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
    from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import StrategyClass

    py15_result = run_py15({"dispute_id": "D-16", "claim_id": "CL-16", "claim_number": "CL-16"}).model_copy(
        update={
            "recommendation_status": "RECOMMENDED",
            "strategy": StrategyClass.NEGOTIATE,
            "should_consider_negotiating": True,
            "human_review_required": False,
            "human_review_reasons": [],
            "missing_information": [],
        }
    )
    legacy = run_py16(
        {
            "dispute_id": "D-16",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00",
            **passing_context(
                py15_negotiation_result=py15_result,
                evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "ev://1"}],
            ),
        },
        config=py16_config(),
    )
    assert legacy.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert legacy.is_submission_authorization is False
