"""Synthetic Stage 3 canonical ownership, upstream pins, and protected outcome integration tests."""
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

import test_py13_rule_governance as source
from test_py13_protected_api import env as canonical_env
from test_py15_rule_governance import execute as run_governed_py15_fixture, governed, example, trusted_stack  # noqa: F401
from test_py16_idr_readiness import config as py16_config
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    snapshot_digest,
    snapshot_json,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import (
    evidence_references,
)
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_governed_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import (
    PY16Config,
    ReadinessStatus,
    run_py16,
    run_scoped_py16,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.canonical_adapter import (
    read_canonical_records,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.integration_schemas import (
    CanonicalReadinessRecords,
    PY15AssessmentView,
    PY15OutcomeHistoryContext,
    PY15ReadinessContext,
    ReadinessApplicabilityInputs,
    TrustedReadinessContext,
    UpstreamReadinessPin,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import Dimension, DimensionStatus
from app.modules.payer_preidr.py15_security import scope_key as py15_scope_key


def _make_event(session_id, dispute_id, assessment_id, rev, event_type, actor, created_at, prev_digest, body, gov_digest):
    data = dict(
        id=uuid4(),
        session_id=session_id,
        dispute_id=dispute_id,
        assessment_id=assessment_id,
        revision=rev,
        event_type=event_type,
        actor_reference=actor,
        created_at=created_at,
        previous_digest=prev_digest,
        body=body,
        details={"current_governance_digest": gov_digest},
        execution_authorized=False,
        payment_authorized=False,
        send_authorized=False,
    )
    digest = snapshot_digest(data)
    return {**data, "digest": digest}


def _build_py15_stack(governed, outcome="UNRESOLVED", include_outcome=True, include_offer=True, approve_offer=True):
    audit = run_governed_py15_fixture(governed)
    assert audit.status == "SELECTED", audit.explanation
    scope = governed["context"].scope
    bundle = governed["bundle"]
    view_unsigned = dict(
        assessment_id=audit.assessment.assessment_id,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope=scope,
        scope_key=py15_scope_key(scope),
        revision=1,
        actor_reference="maker-assessor",
        created_at=source.NOW,
        governance_digest=audit.digest,
        selection_status=audit.status,
        assessment=audit.assessment,
        execution_authorized=False,
        payment_authorized=False,
    )
    py15_view = PY15AssessmentView(**view_unsigned, digest=snapshot_digest(view_unsigned))
    py15_env = PY15ReadinessContext(
        contract_version="py15-assessment-v1",
        source_reference="py15://synthetic-assessment",
        assessment=py15_view,
        evaluation_snapshot=audit,
    )
    py15_pin = UpstreamReadinessPin(
        source="PY-15",
        provider_reference="prov-PY-15",
        contract_version=py15_env.contract_version,
        assessment_id=str(py15_view.assessment_id),
        scope_digest=snapshot_digest(scope),
        payload_digest=snapshot_digest(py15_env),
        snapshot_digest=py15_view.digest,
        versions={
            "registry": audit.registry_digest,
            "governance": py15_view.governance_digest,
            "bundle": audit.selected_bundle_digest or "UNSELECTED",
            "scoped": audit.scoped_digest,
        },
        valid_until=source.NOW + timedelta(hours=1),
        verified_evidence_references=evidence_references(py15_env),
    )

    session_id = uuid4()
    shared_ref = str(source.DOC_SHARED)
    events = []
    prev = "0" * 64
    e1 = _make_event(
        session_id,
        scope.dispute_id,
        py15_view.assessment_id,
        1,
        "SESSION_OPEN",
        "maker-assessor",
        source.NOW - timedelta(minutes=10),
        prev,
        {"assessment_id": str(py15_view.assessment_id), "assessment_digest": py15_view.digest, "evidence_references": [shared_ref]},
        audit.digest,
    )
    events.append(e1)
    prev = e1["digest"]
    rev = 2

    if include_offer:
        e2 = _make_event(
            session_id,
            scope.dispute_id,
            py15_view.assessment_id,
            rev,
            "ROUND_OPEN",
            "maker-assessor",
            source.NOW - timedelta(minutes=8),
            prev,
            {"round_id": "r1", "round_number": 1, "rationale": "Open negotiation round", "evidence_references": [shared_ref]},
            audit.digest,
        )
        events.append(e2)
        prev = e2["digest"]
        rev += 1

        offer_ev = _make_event(
            session_id,
            scope.dispute_id,
            py15_view.assessment_id,
            rev,
            "OFFER_RECORDED",
            "maker-assessor",
            source.NOW - timedelta(minutes=6),
            prev,
            {
                "round_id": "r1",
                "round_number": 1,
                "amount": {"proposed_amount": "20", "currency": "USD"},
                "rationale": "Initial offer within policy",
                "evidence_references": [shared_ref],
            },
            audit.digest,
        )
        events.append(offer_ev)
        prev = offer_ev["digest"]
        rev += 1

        if approve_offer:
            dec_ev = _make_event(
                session_id,
                scope.dispute_id,
                py15_view.assessment_id,
                rev,
                "HUMAN_DECISION",
                "independent-checker",
                source.NOW - timedelta(minutes=4),
                prev,
                {
                    "target_event_id": str(offer_ev["id"]),
                    "decision": "APPROVE",
                    "rationale": "Verified offer within authority",
                    "evidence_references": [shared_ref],
                },
                audit.digest,
            )
            events.append(dec_ev)
            prev = dec_ev["digest"]
            rev += 1

    if include_outcome:
        out_ev = _make_event(
            session_id,
            scope.dispute_id,
            py15_view.assessment_id,
            rev,
            "OUTCOME_RECORDED",
            "maker-assessor",
            source.NOW - timedelta(minutes=1),
            prev,
            {
                "outcome": outcome,
                "external_reference": "ext-negotiation-record-1",
                "rationale": f"Recorded protected outcome {outcome}",
                "evidence_references": [shared_ref],
            },
            audit.digest,
        )
        events.append(out_ev)
        prev = out_ev["digest"]

    hist_env = PY15OutcomeHistoryContext(
        contract_version="py15-history-v1",
        source_reference="py15://synthetic-session-history",
        session_id=session_id,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        scope=scope,
        scope_key=py15_scope_key(scope),
        assessment_id=py15_view.assessment_id,
        assessment_digest=py15_view.digest,
        created_at=e1["created_at"],
        created_by="maker-assessor",
        current_revision=len(events),
        head_digest=prev,
        events=tuple(events),
        evaluation_snapshots=(audit,),
    )
    hist_pin = UpstreamReadinessPin(
        source="PY-15-HISTORY",
        provider_reference="prov-PY-15-HISTORY",
        contract_version=hist_env.contract_version,
        assessment_id=str(hist_env.session_id),
        scope_digest=snapshot_digest(scope),
        payload_digest=snapshot_digest(hist_env),
        snapshot_digest=hist_env.head_digest,
        versions={
            "session_revision": str(hist_env.current_revision),
            "head_digest": hist_env.head_digest,
            "assessment_id": str(hist_env.assessment_id),
            "assessment_digest": hist_env.assessment_digest,
        },
        valid_until=source.NOW + timedelta(hours=1),
        verified_evidence_references=evidence_references(hist_env) | {shared_ref},
    )
    auths = deepcopy(governed["auths"])
    auths["PY-15"] = (py15_pin.provider_reference, py15_pin.assessment_id, py15_pin.payload_digest, py15_pin.snapshot_digest)
    auths["PY-15-HISTORY"] = (
        hist_pin.provider_reference,
        hist_pin.assessment_id,
        hist_pin.payload_digest,
        hist_pin.snapshot_digest,
    )
    context = TrustedReadinessContext(
        **governed["context"].model_dump(exclude={"pins"}),
        pins=tuple(p.model_dump() for p in (*governed["context"].pins, py15_pin, hist_pin)),
        verified_evidence_references=frozenset({shared_ref}),
    )
    rule = {**py16_config()["rules"][0], "required_approval_ids": []}
    cfg = PY16Config.model_validate({**py16_config(rules=[rule]), "allow_test_fixtures": True})
    payload = {
        "dispute_id": str(scope.dispute_id),
        "assessment_id": "11111111-1111-1111-1111-111111111116",
        "assessment_timestamp": source.NOW.isoformat(),
        "correlation_id": "py16-stage3-test",
        "evidence": [{"evidence_type": "remittance", "status": "AVAILABLE", "reference": shared_ref}],
        "approvals": [],
    }
    return dict(
        payload=payload,
        context=context,
        records=governed["records"],
        auths=auths,
        values={**governed["values"], "PY-15": py15_env, "PY-15-HISTORY": hist_env},
        config=cfg,
        audit=audit,
    )


@pytest.fixture
def scoped_stack(governed):
    return _build_py15_stack(governed)


def _execute(stack, **changes):
    pv, ev = source._verifiers(stack["auths"])
    payload = changes.pop("payload", stack["payload"])
    args = dict(
        context=stack["context"],
        records=stack["records"],
        config=stack["config"],
        provider_verifier=pv,
        evidence_verifier=ev,
        py05=stack["values"]["PY-05"],
        py07=stack["values"]["PY-07"],
        py08=stack["values"]["PY-08"],
        py11=stack["values"]["PY-11"],
        py12=stack["values"]["PY-12"],
        py13=stack["values"]["PY-13"],
        py15=stack["values"]["PY-15"],
        py15_history=stack["values"]["PY-15-HISTORY"],
    )
    args.update(changes)
    return run_scoped_py16(payload, **args)


def _dim(result, name):
    return next(d for d in result.assessment.dimensions if d.dimension == name)


def test_valid_scoped_readiness_verifies_eight_sources_tier_and_outcome(scoped_stack):
    app_inputs = ReadinessApplicabilityInputs(
        facts=(
            {
                "factor": "jurisdiction",
                "availability": "available",
                "value": "TX",
                "source_reference": "canonical",
                "evidence_references": (str(source.DOC_SHARED),),
            },
            {
                "factor": "negotiation_exemption",
                "availability": "missing",
            },
        ),
        verified_evidence_references=frozenset({str(source.DOC_SHARED)}),
    )
    result = _execute(scoped_stack, applicability_inputs=app_inputs)
    assert result.status == "READY", result.findings
    assert result.handling_tier == "TIER_1"
    assert result.verified_negotiation_outcome is not None
    assert result.verified_negotiation_outcome.status == "COMPLETE_TERMINAL"
    assert result.verified_negotiation_outcome.outcome == "UNRESOLVED"
    assert _dim(result, Dimension.NEGOTIATION).status == DimensionStatus.PASS
    assert _dim(result, Dimension.EVIDENCE).status == DimensionStatus.PASS
    assert result.assessment.is_submission_authorization is False
    assert result.assessment.is_legal_determination is False
    assert _execute(scoped_stack, applicability_inputs=app_inputs).model_dump() == result.model_dump()


def test_legacy_run_py16_cannot_fabricate_negotiation_completion(scoped_stack):
    legacy_payload = {
        **scoped_stack["payload"],
        "py05_qpa_result": scoped_stack["values"]["PY-05"].output,
        "py07_eligibility_result": scoped_stack["values"]["PY-07"].assessment.eligibility,
        "py08_deadline_result": scoped_stack["values"]["PY-08"].assessment.assessment,
        "py11_batching_result": scoped_stack["values"]["PY-11"].assessment.assessment,
        "py12_financial_result": scoped_stack["values"]["PY-12"].assessment.assessment,
        "py13_triage_result": scoped_stack["values"]["PY-13"].assessment.assessment,
        "py15_negotiation_result": scoped_stack["values"]["PY-15"].assessment.assessment,
    }
    legacy = run_py16(legacy_payload, scoped_stack["config"])
    assert legacy.overall_status != ReadinessStatus.READY_FOR_NEXT_STAGE
    assert any("negotiation_completion_unverified" in item for item in legacy.missing_requirements)


def test_canonical_reader_uses_selects_only_and_rejects_pending_writes(canonical_env):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute

    statements = []
    engine = canonical_env["engine"]

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        with Session(engine) as session:
            rows = read_canonical_records(session, source._scope())
            assert rows.provider.dispute_id == source.DISPUTE_ID
            assert rows.provider.is_active
            session.add(CanonicalDispute(dispute_id=UUID(int=999)))
            with pytest.raises(ValueError, match="pending_writes"):
                read_canonical_records(session, source._scope())
        assert statements and all(stmt.lstrip().upper().startswith("SELECT") for stmt in statements)
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.mark.parametrize("kind", ["payer", "provider_same_org", "inactive_provider", "claim", "line", "cycle"])
def test_canonical_ownership_and_cycle_mismatches_fail_closed(scoped_stack, kind):
    rows = scoped_stack["records"]
    changes = {}
    if kind == "payer":
        changes["records"] = rows.model_copy(
            update={"disputes": (rows.disputes[0].model_copy(update={"organization_id": UUID(int=123)}),)}
        )
    elif kind == "provider_same_org":
        changes["records"] = rows.model_copy(
            update={
                "provider": rows.provider.model_copy(
                    update={"provider_organization_id": scoped_stack["context"].scope.caller_organization_id}
                )
            }
        )
    elif kind == "inactive_provider":
        raw = rows.model_dump(mode="python")
        raw["provider"]["is_active"] = False
        with pytest.raises(Exception):
            CanonicalReadinessRecords.model_validate(raw)
        return
    elif kind == "claim":
        changes["records"] = rows.model_copy(
            update={"claims": (rows.claims[0].model_copy(update={"dispute_id": UUID(int=123)}),)}
        )
    elif kind == "line":
        changes["records"] = rows.model_copy(
            update={"lines": (rows.lines[0].model_copy(update={"dispute_claim_id": UUID(int=123)}),)}
        )
    else:
        bad_scope = scoped_stack["context"].scope.model_copy(update={"negotiation_cycle_id": "other-cycle"})
        changes["context"] = scoped_stack["context"].model_copy(update={"scope": bad_scope})

    res = _execute(scoped_stack, **changes)
    assert res.status in {"CONFLICT", "UNKNOWN"}
    assert res.handling_tier is None
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


@pytest.mark.parametrize(
    "source_name",
    ["PY-05", "PY-07", "PY-08", "PY-11", "PY-12", "PY-13", "PY-15", "PY-15-HISTORY"],
)
@pytest.mark.parametrize("mode", ["missing", "revoked", "expired", "tampered", "version"])
def test_all_eight_upstream_pins_fail_closed_on_faults(scoped_stack, source_name, mode):
    changes = {}
    if mode == "missing":
        kw = "py15_history" if source_name == "PY-15-HISTORY" else source_name.lower().replace("-", "")
        changes[kw] = None
    elif mode == "revoked":
        scoped_stack["auths"].pop(source_name)
    else:
        field, value = {
            "expired": ("valid_until", source.NOW),
            "tampered": ("payload_digest", "0" * 64),
            "version": ("versions", {"obsolete": "version"}),
        }[mode]
        scoped_stack["context"] = scoped_stack["context"].model_copy(
            update={
                "pins": tuple(
                    p.model_copy(update={field: value}) if p.source == source_name else p
                    for p in scoped_stack["context"].pins
                )
            }
        )
    res = _execute(scoped_stack, **changes)
    assert res.status in {"UNKNOWN", "CONFLICT"}
    assert res.handling_tier is None
    assert res.verified_negotiation_outcome is None
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


def test_tampered_py13_handling_tier_or_unassigned_tier_blocks_ready(scoped_stack):
    from app.modules.payer_preidr.agents.py13_dispute_triage.governance_schemas import HandlingTier

    env13 = scoped_stack["values"]["PY-13"]
    tampered_view = env13.assessment.model_copy(update={"handling_tier": HandlingTier.TIER_3})
    tampered_view = tampered_view.model_copy(
        update={"digest": snapshot_digest(tampered_view.model_dump(mode="python", exclude={"digest"}))}
    )
    tampered_env = env13.model_copy(update={"assessment": tampered_view})
    pin13 = next(p for p in scoped_stack["context"].pins if p.source == "PY-13")
    new_pin = pin13.model_copy(
        update={"payload_digest": snapshot_digest(tampered_env), "snapshot_digest": tampered_view.digest}
    )
    scoped_stack["auths"]["PY-13"] = (
        new_pin.provider_reference,
        new_pin.assessment_id,
        new_pin.payload_digest,
        new_pin.snapshot_digest,
    )
    res = _execute(
        scoped_stack,
        py13=tampered_env,
        context=scoped_stack["context"].model_copy(
            update={"pins": tuple(new_pin if p.source == "PY-13" else p for p in scoped_stack["context"].pins)}
        ),
    )
    assert res.status == "CONFLICT"
    assert res.handling_tier is None


@pytest.mark.parametrize("mode", ["unverified_ref", "other_org_private", "revoked_evidence", "revoked_provider"])
def test_evidence_visibility_and_provider_authority_enforced(scoped_stack, mode):
    if mode == "unverified_ref":
        payload = {
            **scoped_stack["payload"],
            "evidence": [{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "caller-invented-ref"}],
        }
        res = _execute(scoped_stack, payload=payload)
    elif mode == "other_org_private":
        private_doc_id = UUID("77777777-7777-7777-7777-777777777779")
        private_doc = scoped_stack["records"].documents[0].model_copy(
            update={
                "document_id": private_doc_id,
                "organization_id": UUID(int=999),
                "visibility": "ORGANIZATION_PRIVATE",
            }
        )
        rows = scoped_stack["records"].model_copy(
            update={"documents": (*scoped_stack["records"].documents, private_doc)}
        )
        payload = {
            **scoped_stack["payload"],
            "evidence": [{"evidence_type": "remittance", "status": "AVAILABLE", "reference": str(private_doc_id)}],
        }
        ctx = scoped_stack["context"].model_copy(
            update={"verified_evidence_references": frozenset({str(source.DOC_SHARED), str(private_doc_id)})}
        )
        res = _execute(scoped_stack, payload=payload, context=ctx, records=rows)
    elif mode == "revoked_evidence":
        res = _execute(scoped_stack, evidence_verifier=lambda *_a: False)
    else:
        res = _execute(scoped_stack, provider_verifier=lambda *_a: False)

    assert res.status == "UNKNOWN"
    assert res.handling_tier is None
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


@pytest.mark.parametrize("target", ["PY-15", "PY-15-HISTORY", "canonical"])
def test_concurrent_revocation_between_pre_and_post_check_fails_closed(scoped_stack, target):
    pv, ev = source._verifiers(scoped_stack["auths"])
    calls = []

    def flipping_pv(*args):
        if args[1] == target:
            calls.append(args)
            return len(calls) == 1 and pv(*args)
        return pv(*args)

    res = _execute(scoped_stack, provider_verifier=flipping_pv)
    assert len(calls) == 2
    assert res.status == "UNKNOWN"
    assert res.handling_tier is None
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


def test_missing_outcome_in_protected_history_blocks_ready(governed):
    stack = _build_py15_stack(governed, include_outcome=False)
    res = _execute(stack)
    assert res.status == "UNKNOWN"
    assert any(f.code == "py15_outcome_missing" for f in res.findings)
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


@pytest.mark.parametrize("tamper", ["broken_chain", "post_outcome_mutation", "self_approved_decision"])
def test_tampered_or_self_approved_outcome_history_returns_conflict(governed, tamper):
    stack = _build_py15_stack(governed, outcome="HUMAN_REPORTED_AGREEMENT" if tamper == "post_outcome_mutation" else "UNRESOLVED")
    hist = stack["values"]["PY-15-HISTORY"]
    events = [e.model_dump(mode="python") for e in hist.events]
    if tamper == "broken_chain":
        events[-1]["body"]["rationale"] = "Tampered rationale"
        hist = hist.model_copy(update={"events": tuple(events)})
    elif tamper == "post_outcome_mutation":
        extra = _make_event(
            hist.session_id,
            hist.dispute_id,
            hist.assessment_id,
            len(events) + 1,
            "COMMUNICATION_RECORDED",
            "maker-assessor",
            source.NOW,
            hist.head_digest,
            {"round_id": "r1", "round_number": 1, "direction": "INBOUND", "communication_reference": "c1", "rationale": "late", "evidence_references": [str(source.DOC_SHARED)]},
            stack["audit"].digest,
        )
        events.append(extra)
        hist = hist.model_copy(
            update={"events": tuple(events), "current_revision": len(events), "head_digest": extra["digest"]}
        )
    else:
        events[3]["actor_reference"] = "maker-assessor"
        unsigned = {k: v for k, v in events[3].items() if k != "digest"}
        events[3]["digest"] = snapshot_digest(unsigned)
        events[4]["previous_digest"] = events[3]["digest"]
        u4 = {k: v for k, v in events[4].items() if k != "digest"}
        events[4]["digest"] = snapshot_digest(u4)
        hist = hist.model_copy(update={"events": tuple(events), "head_digest": events[4]["digest"]})

    old_pin = next(p for p in stack["context"].pins if p.source == "PY-15-HISTORY")
    new_pin = old_pin.model_copy(
        update={
            "payload_digest": snapshot_digest(hist),
            "snapshot_digest": hist.head_digest,
            "versions": {
                **old_pin.versions,
                "session_revision": str(hist.current_revision),
                "head_digest": hist.head_digest,
            },
        }
    )
    stack["auths"]["PY-15-HISTORY"] = (
        new_pin.provider_reference,
        new_pin.assessment_id,
        new_pin.payload_digest,
        new_pin.snapshot_digest,
    )
    stack["context"] = stack["context"].model_copy(
        update={"pins": tuple(new_pin if p.source == "PY-15-HISTORY" else p for p in stack["context"].pins)}
    )
    res = _execute(stack, py15_history=hist)
    assert res.status == "CONFLICT"
    assert res.handling_tier is None


@pytest.mark.parametrize("outcome", ["HUMAN_REPORTED_AGREEMENT", "WITHDRAWN", "CLOSED"])
def test_non_unresolved_outcomes_require_human_review_without_inventing_exemptions(governed, outcome):
    stack = _build_py15_stack(governed, outcome=outcome)
    res = _execute(stack)
    assert res.status == "READY"
    assert res.verified_negotiation_outcome.outcome == outcome
    assert _dim(res, Dimension.NEGOTIATION).status == DimensionStatus.REQUIRES_REVIEW
    assert res.assessment.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW


def test_caller_exemption_attempt_is_rejected_even_in_scoped_mode(scoped_stack):
    bad_payload = {**scoped_stack["payload"], "case_metadata": {"dimension_applicability": {"qpa": "NOT_APPLICABLE"}}}
    res = _execute(scoped_stack, payload=bad_payload)
    assert res.status == "CONFLICT"
    assert any(f.code == "caller_exemption_untrusted" for f in res.findings)
    assert res.assessment.overall_status == ReadinessStatus.UNKNOWN


def test_unapproved_offer_conflicts_on_agreement_and_requires_review_on_unresolved(governed):
    agreement_stack = _build_py15_stack(governed, outcome="HUMAN_REPORTED_AGREEMENT", approve_offer=False)
    res_agree = _execute(agreement_stack)
    assert res_agree.status == "CONFLICT"
    assert any(f.code == "human_reported_agreement_lacks_independent_approval" for f in res_agree.findings)

    unresolved_stack = _build_py15_stack(governed, outcome="UNRESOLVED", approve_offer=False)
    res_unres = _execute(unresolved_stack)
    assert res_unres.status == "READY"
    assert any(f.code == "py15_undecided_financial_proposals" for f in res_unres.findings)
    assert _dim(res_unres, Dimension.NEGOTIATION).status == DimensionStatus.REQUIRES_REVIEW
    assert res_unres.assessment.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW


def test_applicability_conflict_and_legacy_payload_replacement_fail_closed(scoped_stack):
    app_conflict = ReadinessApplicabilityInputs(
        facts=({"factor": "idr_pathway", "availability": "conflict", "source_reference": "feed"},)
    )
    res1 = _execute(scoped_stack, applicability_inputs=app_conflict)
    assert res1.status == "CONFLICT"
    assert any(f.code == "applicability_conflict:idr_pathway" for f in res1.findings)

    forged_legacy = {
        **scoped_stack["payload"],
        "py15_negotiation_result": scoped_stack["values"]["PY-15"].assessment.assessment.model_copy(
            update={"warnings": ["tampered"]}
        ),
    }
    res2 = _execute(scoped_stack, payload=forged_legacy)
    assert res2.status == "CONFLICT"
    assert any(f.code == "legacy_upstream_context_mismatch" for f in res2.findings)
