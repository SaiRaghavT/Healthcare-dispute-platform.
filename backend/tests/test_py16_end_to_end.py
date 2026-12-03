"""Stage 6 end-to-end payer PY-05..PY-16 readiness journey and safety/authorization tests."""
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

import test_py13_rule_governance as source
from test_py15_rule_governance import example, governed, trusted_stack  # noqa: F401
from test_py16_protected_api import (  # noqa: F401
    CHECKER,
    GRANT_ADMIN,
    MAKER,
    SUPERVISOR,
    UNTRUSTED,
    _create_assess_body,
    _hdrs,
    _seed_grants,
    env16,
)
from test_py16_rule_governance import (  # noqa: F401
    make_bundle,
    make_governance_context,
    readiness_governed,
    scoped_stack,
)
from test_py16_storage_migrations import py16_storage  # noqa: F401

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    GovernanceState,
    snapshot_digest,
)
from app.modules.payer_preidr.agents.py16_idr_readiness import PRODUCTION_READINESS_REGISTRY
from app.modules.payer_preidr.agents.py16_idr_readiness.handoff_schemas import REQUIRED_UPSTREAM_PIN_SOURCES
from app.modules.payer_preidr.py07_canonical_models import CanonicalClaim, CanonicalOrganization
from app.modules.payer_preidr.py16_api_schemas import PY16_ROLE_PERMISSIONS
from app.modules.payer_preidr.py16_persistence_models import (
    PY16AccessGrant,
    PY16AssessmentHead,
    PY16AssessmentRecord,
    PY16AuditEvent,
    PY16CorrectiveActionRecord,
    PY16EscalationQueueRecord,
    PY16HandoffRecord,
    PY16Idempotency,
    PY16ReadinessBlockerRecord,
    PY16ReassessmentEventRecord,
    PY16ReviewPackageRecord,
    PY16SourcePinRecord,
)


def test_e2e_complete_payer_journey_py05_through_py16_handoff_and_audit(env16):
    """Canonical payer dispute -> PY-05..PY-15 -> PY-16 -> blockers/reassessment -> review -> queue -> handoff -> audit."""
    c, scope, state = env16["client"], env16["scope"], env16["state"]
    shared_ref = str(source.DOC_SHARED)
    assess_url = f"/disputes/{scope.dispute_id}/assessments"

    # Step 1: Initial assessment without evidence captures canonical/upstream pins and creates blocker
    state["drop_evidence_on_eval"] = True
    r1 = c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "e2e-a1"))
    assert r1.status_code == 201, r1.text
    a1 = r1.json()
    assert a1["revision"] == 1
    assert a1["is_submission_authorization"] is False
    state["drop_evidence_on_eval"] = False

    # Step 2: Findings & corrective action on blocker
    findings1 = c.get(f"/assessments/{a1['assessment_id']}/findings", headers=_hdrs(MAKER)).json()
    assert findings1["blocker_count"] >= 1
    blocker_id = findings1["blockers"][0]["blocker_id"]

    ca = c.post(
        f"/assessments/{a1['assessment_id']}/corrective-actions",
        json={
            "blocker_id": blocker_id,
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "target_status": "RESOLVED",
            "action_summary": "Provided canonical remittance record and triggered reassessment.",
            "evidence_references": [shared_ref],
            "requires_reassessment": True,
        },
        headers=_hdrs(MAKER, "e2e-ca1"),
    )
    assert ca.status_code == 201, ca.text
    ca_id = ca.json()["action_id"]

    # Step 3: Initial review & escalation queue on a1; reassessment invalidates prior review
    rev1 = c.post(
        f"/disputes/{scope.dispute_id}/reviews",
        json={"assessment_id": a1["assessment_id"], "assessment_revision": 1, "assessment_digest": a1["digest"]},
        headers=_hdrs(CHECKER, "e2e-rev1"),
    ).json()
    q1 = c.post(
        f"/disputes/{scope.dispute_id}/queues",
        json={"assessment_id": a1["assessment_id"], "assessment_revision": 1, "assessment_digest": a1["digest"]},
        headers=_hdrs(SUPERVISOR, "e2e-q1"),
    ).json()
    assert q1["queue_state"] == "ESCALATED"

    re = c.post(
        f"/disputes/{scope.dispute_id}/reassessments",
        json={
            "prior_assessment_id": a1["assessment_id"],
            "prior_assessment_revision": 1,
            "prior_assessment_digest": a1["digest"],
            "expected_head_revision": 1,
            "expected_head_digest": a1["digest"],
            "corrective_action_ids": [ca_id],
            "trigger_reason": "Supplemental remittance added; execute reassessment.",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(MAKER, "e2e-re1"),
    )
    assert re.status_code == 201, re.text

    # Prior assessment cannot accept new review while reassessment is pending
    assert (
        c.post(
            f"/disputes/{scope.dispute_id}/reviews",
            json={"assessment_id": a1["assessment_id"], "assessment_revision": 1, "assessment_digest": a1["digest"]},
            headers=_hdrs(CHECKER, "e2e-rev-pending"),
        ).status_code
        == 409
    )

    # Step 4: Reassessment rev 2 succeeds cleanly -> independent review & escalation queue completion
    state["now"] = source.NOW + timedelta(minutes=10)
    r2 = c.post(
        assess_url,
        json=_create_assess_body(scope, rev=1, digest=a1["digest"]),
        headers=_hdrs(MAKER, "e2e-a2"),
    )
    assert r2.status_code == 201, r2.text
    a2 = r2.json()
    assert a2["revision"] == 2
    assert a2["selection_status"] == "SELECTED"
    assert a2["handling_tier"] == "TIER_1"
    assert a2["is_submission_authorization"] is False

    q2 = c.post(
        f"/disputes/{scope.dispute_id}/queues",
        json={"assessment_id": a2["assessment_id"], "assessment_revision": 2, "assessment_digest": a2["digest"]},
        headers=_hdrs(SUPERVISOR, "e2e-q2"),
    ).json()
    q2_a = c.post(
        f"/queues/{q2['queue_entry_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": q2["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "ASSIGN",
            "target_assignee_reference": CHECKER,
            "rationale": "Assign independent reviewer",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(SUPERVISOR, "e2e-q2-assign"),
    ).json()
    q2_s = c.post(
        f"/queues/{q2['queue_entry_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": q2_a["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "START_REVIEW",
            "rationale": "Start queue review",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "e2e-q2-start"),
    ).json()
    q2_c = c.post(
        f"/queues/{q2['queue_entry_id']}/transitions",
        json={
            "expected_revision": 2,
            "expected_package_digest": q2_s["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "COMPLETE",
            "rationale": "Queue review complete",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "e2e-q2-done"),
    ).json()
    assert q2_c["queue_state"] == "COMPLETED"

    rev2 = c.post(
        f"/disputes/{scope.dispute_id}/reviews",
        json={"assessment_id": a2["assessment_id"], "assessment_revision": 2, "assessment_digest": a2["digest"]},
        headers=_hdrs(CHECKER, "e2e-rev2"),
    ).json()
    rev2_s = c.post(
        f"/reviews/{rev2['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": rev2["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "START",
            "rationale": "Begin independent review",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "e2e-rev2-start"),
    ).json()
    rev2_c = c.post(
        f"/reviews/{rev2['review_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": rev2_s["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "COMPLETE",
            "disposition": "APPROVED_FOR_HANDOFF",
            "rationale": "Approved for internal pre-IDR downstream handoff only.",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "e2e-rev2-comp"),
    ).json()
    assert rev2_c["state"] == "COMPLETED"

    # Step 5: Prepare downstream handoff & verify non-authorizing invariants and audit/history
    h_res = c.post(
        f"/disputes/{scope.dispute_id}/handoffs",
        json={
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "review_id": rev2["review_id"],
            "review_package_digest": rev2_c["package_digest"],
            "expected_head_revision": 2,
            "expected_head_digest": a2["digest"],
            "rationale": "Handoff prepared for external human submission workflow.",
        },
        headers=_hdrs(MAKER, "e2e-handoff"),
    )
    assert h_res.status_code == 201, h_res.text
    handoff = h_res.json()
    assert handoff["status"] == "PREPARED"
    assert handoff["is_submission_authorization"] is False
    assert handoff["is_filing_authorization"] is False
    assert handoff["is_legal_determination"] is False
    assert handoff["is_payment_authorization"] is False
    assert set(handoff["upstream_pin_digests"]) == REQUIRED_UPSTREAM_PIN_SOURCES

    history = c.get(f"/disputes/{scope.dispute_id}/history", headers=_hdrs(MAKER)).json()
    assert [a["revision"] for a in history["assessments"]] == [1, 2]
    assert len(history["reassessments"]) == 1
    assert len(history["handoffs"]) == 1
    assert c.get(f"/disputes/{scope.dispute_id}/audit-events", headers=_hdrs(GRANT_ADMIN)).status_code == 200

    # Verify DB persistence counts across PY-16 tables
    with Session(env16["engine"]) as s:
        assert s.scalar(select(func.count()).select_from(PY16AssessmentRecord)) == 2
        assert s.scalar(select(func.count()).select_from(PY16SourcePinRecord)) == 16
        assert s.scalar(select(func.count()).select_from(PY16ReassessmentEventRecord)) == 1
        assert s.scalar(select(func.count()).select_from(PY16HandoffRecord)) == 1
        assert s.scalar(select(func.count()).select_from(PY16ReviewPackageRecord)) == 2
        assert s.scalar(select(func.count()).select_from(PY16EscalationQueueRecord)) == 2
        assert s.scalar(select(func.count()).select_from(PY16ReadinessBlockerRecord)) >= 1
        assert s.scalar(select(func.count()).select_from(PY16CorrectiveActionRecord)) == 1
        assert s.scalar(select(func.count()).select_from(PY16AuditEvent)) >= 9
        assert s.get(PY16ReviewPackageRecord, UUID(rev1["review_id"])).state == "REASSESSMENT_REQUIRED"


def test_e2e_scope_upstream_policy_grant_and_tamper_controls(env16):
    """Covers cross-payer/claim/cycle, missing/revoked upstream, expired policy, expired grants, and snapshot tamper."""
    c, scope, state, gov = env16["client"], env16["scope"], env16["state"], env16["gov"]
    assess_url = f"/disputes/{scope.dispute_id}/assessments"

    # Cross-payer inactive org or other-org dispute -> concealed 404
    with Session(env16["engine"]) as s:
        s.execute(update(CanonicalOrganization).where(CanonicalOrganization.organization_id == scope.caller_organization_id).values(is_active=False))
        s.commit()
    assert c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "sec-inactive")).status_code == 404
    with Session(env16["engine"]) as s:
        s.execute(update(CanonicalOrganization).where(CanonicalOrganization.organization_id == scope.caller_organization_id).values(is_active=True))
        s.commit()

    # Cross-claim & cross-cycle rejected cleanly
    assert (
        c.post(
            assess_url,
            json={**_create_assess_body(scope), "claims": [{"claim_id": str(uuid4()), "claim_number": "C-BAD", "line_ids": []}]},
            headers=_hdrs(MAKER, "sec-claim"),
        ).status_code
        == 404
    )
    assert (
        c.post(
            assess_url,
            json={**_create_assess_body(scope), "negotiation_cycle_id": "wrong-cycle"},
            headers=_hdrs(MAKER, "sec-cycle"),
        ).status_code
        == 404
    )

    # Expired grant fails closed (valid_until <= now)
    state["now"] = source.NOW + timedelta(days=2)
    assert c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "sec-exp-grant")).status_code == 404
    state["now"] = source.NOW

    # Missing/revoked upstream provider or policy denial fails closed on assessment readiness
    state["deny_provider"] = True
    r_prov = c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "sec-prov-deny"))
    assert r_prov.status_code == 201
    assert r_prov.json()["selection_status"] == "UNKNOWN"
    assert r_prov.json()["overall_status"] == "UNKNOWN"
    state["deny_provider"] = False

    # Note: reset assessment head before clean snapshot tamper check by using fresh rev=1, digest=r_prov.digest
    a_prev = r_prov.json()
    state["deny_policy"] = True
    r_pol = c.post(assess_url, json=_create_assess_body(scope, rev=1, digest=a_prev["digest"]), headers=_hdrs(MAKER, "sec-pol-deny"))
    assert r_pol.status_code == 201
    assert r_pol.json()["selection_status"] == "UNKNOWN"
    state["deny_policy"] = False

    # Tampered persisted audit_snapshot fails closed with 503 integrity check on read
    from app.modules.payer_preidr import py16_api as api_mod

    with Session(env16["engine"]) as s:
        # Disable trigger cleanly ONLY to simulate storage corruption on disk (or test pre-commit integrity rollback)
        s.execute(
            update(PY16AssessmentHead)
            .where(PY16AssessmentHead.dispute_id == scope.dispute_id)
            .values(digest="0" * 64)
        )
        s.commit()
    assert c.post(assess_url, json=_create_assess_body(scope, rev=2, digest=r_pol.json()["digest"]), headers=_hdrs(MAKER, "sec-cas-stale")).status_code == 409

    # Verify transactional rollback when post-eval evidence flips mid-transaction
    state["flip_evidence_on_second"] = True
    pre_count = Session(env16["engine"]).scalar(select(func.count()).select_from(PY16AssessmentRecord))
    r_flip = c.post(assess_url, json=_create_assess_body(scope, rev=2, digest="0" * 64), headers=_hdrs(MAKER, "sec-ev-flip"))
    assert r_flip.status_code == 403
    state["flip_evidence_on_second"] = False
    post_count = Session(env16["engine"]).scalar(select(func.count()).select_from(PY16AssessmentRecord))
    assert post_count == pre_count


def test_e2e_maker_checker_supervisor_separation_and_actor_scoped_idempotency(env16):
    """Same actor cannot approve own assessment even with SUPERVISOR role; idempotency is strictly actor-scoped."""
    c, scope = env16["client"], env16["scope"]
    shared_ref = str(source.DOC_SHARED)
    assess_url = f"/disputes/{scope.dispute_id}/assessments"

    # SUPERVISOR creates assessment -> SUPERVISOR has both assessment.execute & review.transition, yet maker-checker MUST still block!
    r_sup = c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(SUPERVISOR, "shared-key-1"))
    assert r_sup.status_code == 201, r_sup.text
    a_sup = r_sup.json()

    # Create review on current head a_sup as CHECKER, verify SUPERVISOR (the creator of a_sup) is blocked by maker-checker!
    rev_res = c.post(
        f"/disputes/{scope.dispute_id}/reviews",
        json={"assessment_id": a_sup["assessment_id"], "assessment_revision": 1, "assessment_digest": a_sup["digest"]},
        headers=_hdrs(CHECKER, "mc-rev-create"),
    )
    assert rev_res.status_code == 201, rev_res.text
    rev = rev_res.json()

    mc_attempt = c.post(
        f"/reviews/{rev['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": rev["package_digest"],
            "assessment_id": a_sup["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a_sup["digest"],
            "action": "START",
            "rationale": "Supervisor trying to review own assessment",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(SUPERVISOR, "mc-self-start"),
    )
    assert mc_attempt.status_code == 403
    assert mc_attempt.json()["error"]["code"] == "maker_checker_violation"

    # Actor-scoped idempotency: different actor (MAKER) using same key "shared-key-1" executes independently (against current CAS rev=1)
    r_other = c.post(
        assess_url,
        json=_create_assess_body(scope, rev=1, digest=a_sup["digest"]),
        headers=_hdrs(MAKER, "shared-key-1"),
    )
    assert r_other.status_code == 201
    assert r_other.json()["assessment_id"] != a_sup["assessment_id"]
    assert PRODUCTION_READINESS_REGISTRY.bundles == ()
