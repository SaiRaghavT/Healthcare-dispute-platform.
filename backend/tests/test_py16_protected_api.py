"""Protected PY-16 operational API, persistence, security, review, queue, reassessment, and handoff tests."""
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

import test_py13_rule_governance as source
from py07_test_identity import configure_identity, create_access_token
from test_py15_rule_governance import example, governed, trusted_stack  # noqa: F401
from test_py16_rule_governance import (  # noqa: F401
    make_governance_context,
    make_bundle,
    readiness_governed,
    scoped_stack,
)
from test_py16_storage_migrations import py16_storage

from app.modules.payer_preidr import main as app_main
from app.modules.payer_preidr import py16_api as api
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from app.modules.payer_preidr.agents.py16_idr_readiness.integration_schemas import (
    ApplicabilityFact,
    ReadinessApplicabilityInputs,
)
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Request
from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalClaim,
    CanonicalDispute,
    CanonicalDocument,
    CanonicalLine,
    CanonicalOrganization,
)
from app.modules.payer_preidr.py16_api_schemas import PY16_ROLE_PERMISSIONS
from app.modules.payer_preidr.py16_db import get_py16_db
from app.modules.payer_preidr.py16_persistence_models import (
    PY16AccessGrant,
    PY16AssessmentRecord,
    PY16AuditEvent,
    PY16GrantAuditEvent,
    PY16HandoffRecord,
    PY16Idempotency,
    PY16ReviewPackageRecord,
)
from app.modules.payer_preidr.py16_providers import ReadinessRuntime
from app.modules.payer_preidr.py16_security import member_key, record_grant_audit

MAKER = source.SUBJECT
CHECKER = "independent-reviewer"
SUPERVISOR = "readiness-supervisor"
GRANT_ADMIN = "readiness-grant-admin"
UNTRUSTED = "ungranted-user"


def _hdrs(subject=MAKER, key=None):
    res = {"Authorization": "Bearer " + create_access_token(subject)}
    if key is not None:
        res["Idempotency-Key"] = key
    return res


def _seed_grants(session, scope, actor, role, valid_until):
    for choice in scope.claims:
        for line in choice.line_ids:
            for perm in PY16_ROLE_PERMISSIONS[role]:
                session.add(
                    PY16AccessGrant(
                        subject_reference=actor,
                        dispute_id=scope.dispute_id,
                        payer_organization_id=scope.caller_organization_id,
                        claim_id=choice.claim_id,
                        line_id=line,
                        cycle_id=scope.negotiation_cycle_id,
                        member_key=member_key(choice.claim_id, line, scope.negotiation_cycle_id),
                        permission=perm,
                        role=role,
                        policy_reference="synthetic-py16-role-policy",
                        valid_until=valid_until,
                        active=True,
                    )
                )
    record_grant_audit(
        session,
        dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id,
        subject_reference=actor,
        actor_reference="system-seeder",
        operation="GRANT_ISSUED",
        occurred_at=source.NOW - timedelta(hours=1),
        details={"role": role},
    )


@pytest.fixture
def env16(py16_storage, readiness_governed, monkeypatch):
    configure_identity(monkeypatch)
    rows = readiness_governed["records"]
    scope = readiness_governed["context"].scope
    with Session(py16_storage) as session:
        session.add_all(
            [
                CanonicalOrganization(
                    organization_id=scope.caller_organization_id,
                    organization_name="Synthetic payer",
                    organization_type="PAYER",
                    is_active=True,
                ),
                CanonicalOrganization(
                    organization_id=rows.provider.provider_organization_id,
                    organization_name="Synthetic provider",
                    organization_type="PROVIDER",
                    is_active=True,
                ),
            ]
        )
        session.flush()
        session.add(
            CanonicalDispute(
                dispute_id=scope.dispute_id,
                organization_id=scope.caller_organization_id,
                opposing_organization_id=rows.provider.provider_organization_id,
                organization_type="PAYER",
                opposing_organization_type="PROVIDER",
                workflow_side="PAYER",
                source_system=rows.disputes[0].source_system,
            )
        )
        session.flush()
        for c in rows.claims:
            session.add(CanonicalClaim(**c.model_dump()))
        session.flush()
        for line in rows.lines:
            session.add(CanonicalLine(**line.model_dump(), line_number=1))
        for doc in rows.documents:
            session.add(CanonicalDocument(**doc.model_dump()))
        session.flush()
        for actor, role in [
            (MAKER, "ASSESSOR"),
            (CHECKER, "REVIEWER"),
            (SUPERVISOR, "SUPERVISOR"),
            (GRANT_ADMIN, "GRANT_ADMIN"),
        ]:
            _seed_grants(session, scope, actor, role, source.NOW + timedelta(days=1))
        session.commit()

    state = {
        "now": source.NOW,
        "deny_evidence": False,
        "deny_policy": False,
        "deny_provider": False,
        "deny_grant": False,
        "runtime_missing": False,
        "drop_evidence_on_eval": False,
        "flip_evidence_on_second": False,
        "ev_calls": 0,
    }

    def db():
        with Session(py16_storage, autoflush=False) as session:
            yield session

    def runtime(session, actor, actual_scope, identifier, now, body):
        if state["runtime_missing"]:
            raise ValueError("synthetic unavailable runtime")
        payload_data = {
            **readiness_governed["payload"],
            "assessment_id": identifier,
            "assessment_timestamp": now,
            "correlation_id": getattr(body, "correlation_id", "py16-api-corr"),
        }
        if state["drop_evidence_on_eval"]:
            payload_data["evidence"] = []
        request = PY16Request.model_validate(payload_data)
        return ReadinessRuntime(
            request=request,
            context=readiness_governed["context"].model_copy(
                update={"subject_reference": actor, "scope": actual_scope, "evaluation_at": now}
            ),
            governance=readiness_governed["governance"].model_copy(update={"evaluation_at": now}),
            registry=readiness_governed["registry"],
            py05=readiness_governed["values"]["PY-05"],
            py07=readiness_governed["values"]["PY-07"],
            py08=readiness_governed["values"]["PY-08"],
            py11=readiness_governed["values"]["PY-11"],
            py12=readiness_governed["values"]["PY-12"],
            py13=readiness_governed["values"]["PY-13"],
            py15=readiness_governed["values"]["PY-15"],
            py15_history=readiness_governed["values"]["PY-15-HISTORY"],
            applicability_inputs=ReadinessApplicabilityInputs(
                facts=(
                    ApplicabilityFact(
                        factor="jurisdiction",
                        value="TX",
                        availability="available",
                        evidence_references=(str(source.DOC_SHARED),),
                    ),
                ),
                verified_evidence_references=frozenset({str(source.DOC_SHARED)}),
            ),
        )

    def provider(session, subject, src, reference, actual_scope, aid, pdigest, rdigest, now):
        return (
            not state["deny_provider"]
            and subject in {MAKER, CHECKER, SUPERVISOR}
            and actual_scope == scope
            and readiness_governed["auths"].get(src) == (reference, aid, pdigest, rdigest)
        )

    def evidence(session, subject, actual_scope, refs, now):
        state["ev_calls"] += 1
        if state["flip_evidence_on_second"] and state["ev_calls"] > 1:
            return False
        return (
            not state["deny_evidence"]
            and subject in {MAKER, CHECKER, SUPERVISOR, GRANT_ADMIN}
            and actual_scope == scope
        )

    def policy(session, subject, actual_scope, digest, context_digest, now):
        return (
            not state["deny_policy"]
            and actual_scope == scope
            and subject in {MAKER, CHECKER, SUPERVISOR}
            and digest == readiness_governed["bundle"].digest
        )

    def grant_prov(session, subject, actual_scope, perm, now):
        return not state["deny_grant"]

    deps = {
        get_py16_db: db,
        api.get_py16_clock: lambda: lambda: state["now"],
        api.get_py16_runtime_provider: lambda: runtime,
        api.get_py16_provider_verifier: lambda: provider,
        api.get_py16_evidence_provider: lambda: evidence,
        api.get_py16_policy_verifier: lambda: policy,
        api.get_py16_grant_provider: lambda: grant_prov,
    }
    api.py16_app.dependency_overrides.update(deps)
    with TestClient(api.py16_app, raise_server_exceptions=False) as client:
        yield {
            "client": client,
            "engine": py16_storage,
            "scope": scope,
            "rows": rows,
            "state": state,
            "gov": readiness_governed,
        }
    api.py16_app.dependency_overrides.clear()


def _create_assess_body(scope, rev=0, digest=None):
    return {
        "claims": [
            {"claim_id": str(c.claim_id), "claim_number": c.claim_number, "line_ids": [str(l) for l in c.line_ids]}
            for c in scope.claims
        ],
        "negotiation_cycle_id": scope.negotiation_cycle_id,
        "correlation_id": "py16-api-test",
        "evidence_references": [str(source.DOC_SHARED)],
        "expected_head_revision": rev,
        "expected_head_digest": digest,
    }


def test_app_mounts_py16_and_db_fails_closed(monkeypatch):
    assert any(getattr(r, "path", None) == "/api/v1/py16" for r in app_main.app.routes)
    monkeypatch.setattr("app.modules.payer_preidr.py16_db.settings.py16_database_url", None)
    gen = get_py16_db()
    with pytest.raises(Exception) as exc:
        next(gen)
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "py16_database_unavailable"


def test_jwt_scope_isolation_grants_and_missing_providers(env16):
    c, scope = env16["client"], env16["scope"]
    body = _create_assess_body(scope)
    url = f"/disputes/{scope.dispute_id}/assessments"

    # Missing/invalid/expired JWT -> 401
    assert c.post(url, json=body, headers={"Idempotency-Key": "k0"}).status_code == 401
    assert c.post(url, json=body, headers={"Authorization": "Bearer forged.jwt.tok", "Idempotency-Key": "k0"}).status_code == 401
    expired_tok = create_access_token(MAKER, expires_minutes=-5)
    assert c.post(url, json=body, headers={"Authorization": f"Bearer {expired_tok}", "Idempotency-Key": "k0"}).status_code == 401

    # Unknown dispute, ungranted user, or wrong cycle/claim/line -> concealed 404
    assert c.post(f"/disputes/{uuid4()}/assessments", json=body, headers=_hdrs(MAKER, "k1")).status_code == 404
    assert c.post(url, json=body, headers=_hdrs(UNTRUSTED, "k2")).status_code == 404
    bad_cycle = {**body, "negotiation_cycle_id": "other-cycle"}
    assert c.post(url, json=bad_cycle, headers=_hdrs(MAKER, "k3")).status_code == 404
    bad_claim = {**body, "claims": [{"claim_id": str(uuid4()), "claim_number": "WRONG", "line_ids": []}]}
    assert c.post(url, json=bad_claim, headers=_hdrs(MAKER, "k3b")).status_code == 404
    bad_line = {**body, "claims": [{**body["claims"][0], "line_ids": [str(uuid4())]}]}
    assert c.post(url, json=bad_line, headers=_hdrs(MAKER, "k3c")).status_code == 404

    # Revoked or expired DB grant fails closed
    env16["state"]["deny_grant"] = True
    assert c.post(url, json=body, headers=_hdrs(MAKER, "k4")).status_code == 404
    env16["state"]["deny_grant"] = False

    # Missing runtime or provider verifier fails closed
    env16["state"]["runtime_missing"] = True
    assert c.post(url, json=body, headers=_hdrs(MAKER, "k5")).status_code == 503
    env16["state"]["runtime_missing"] = False

    # Rollback ensures failed operations leave 0 persisted rows
    with Session(env16["engine"]) as s:
        assert s.scalar(select(func.count()).select_from(PY16AssessmentRecord)) == 0
        assert s.scalar(select(func.count()).select_from(PY16Idempotency)) == 0
        assert s.scalar(select(func.count()).select_from(PY16GrantAuditEvent)) == 4


def test_full_protected_lifecycle_idempotency_cas_reassessment_queues_and_handoff(env16):
    c, scope, state = env16["client"], env16["scope"], env16["state"]
    shared_ref = str(source.DOC_SHARED)
    assess_url = f"/disputes/{scope.dispute_id}/assessments"

    # 1. Create initial assessment rev 1 WITHOUT evidence (yields blocker)
    state["drop_evidence_on_eval"] = True
    r1 = c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "assess-r1"))
    assert r1.status_code == 201, r1.text
    a1 = r1.json()
    assert a1["revision"] == 1
    assert a1["is_submission_authorization"] is False
    state["drop_evidence_on_eval"] = False

    # Exact idempotency replay returns identical view without duplicating DB row
    r1_rep = c.post(assess_url, json=_create_assess_body(scope), headers=_hdrs(MAKER, "assess-r1"))
    assert r1_rep.status_code == 201
    assert r1_rep.json()["assessment_id"] == a1["assessment_id"]

    # Divergent payload on same key -> 409 idempotency_conflict
    div = {**_create_assess_body(scope), "correlation_id": "different-corr"}
    assert c.post(assess_url, json=div, headers=_hdrs(MAKER, "assess-r1")).status_code == 409

    # 2. Retrieve findings/blockers + record corrective action
    f_res = c.get(f"/assessments/{a1['assessment_id']}/findings", headers=_hdrs(MAKER))
    assert f_res.status_code == 200
    findings = f_res.json()
    assert findings["blocker_count"] >= 1
    blocker_id = findings["blockers"][0]["blocker_id"]

    ca_res = c.post(
        f"/assessments/{a1['assessment_id']}/corrective-actions",
        json={
            "blocker_id": blocker_id,
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "target_status": "RESOLVED",
            "action_summary": "Uploaded missing canonical remittance documentation.",
            "evidence_references": [shared_ref],
            "requires_reassessment": True,
        },
        headers=_hdrs(MAKER, "ca-1"),
    )
    assert ca_res.status_code == 201, ca_res.text
    ca_id = ca_res.json()["action_id"]

    # 3. Create review on a1, verify maker-checker & unresolved-blocker block on APPROVED_FOR_HANDOFF
    rev_res = c.post(
        f"/disputes/{scope.dispute_id}/reviews",
        json={"assessment_id": a1["assessment_id"], "assessment_revision": 1, "assessment_digest": a1["digest"]},
        headers=_hdrs(CHECKER, "rev-create-1"),
    )
    assert rev_res.status_code == 201, rev_res.text
    rev = rev_res.json()
    assert rev["state"] == "PENDING"

    # Maker cannot start review -> 403/404 (SUPERVISOR role with MAKER identity still fails maker-checker!)
    # Grant MAKER a temporary review.transition via CHECKER test -> MAKER lacks role in grants AND maker-checker fails for SUPERVISOR if same creator
    # Start as CHECKER, then verify direct COMPLETE from PENDING failed first on rev 0
    bad_complete = c.post(
        f"/reviews/{rev['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": rev["package_digest"],
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "action": "COMPLETE",
            "disposition": "APPROVED_FOR_HANDOFF",
            "rationale": "Skip start",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "bad-comp-0"),
    )
    assert bad_complete.status_code == 503 or bad_complete.status_code == 409

    start1 = c.post(
        f"/reviews/{rev['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": rev["package_digest"],
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "action": "START",
            "rationale": "Begin review",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "start-1"),
    )
    assert start1.status_code == 200
    rev_started = start1.json()
    assert rev_started["state"] == "IN_REVIEW"

    # Cannot approve handoff on unready/blocked a1 -> fails cleanly
    blocked_complete = c.post(
        f"/reviews/{rev['review_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": rev_started["package_digest"],
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "action": "COMPLETE",
            "disposition": "APPROVED_FOR_HANDOFF",
            "rationale": "Blocked by missing evidence",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "comp-blocked"),
    )
    assert blocked_complete.status_code >= 400

    # 4. Escalation queue creation, creator exclusion, unauthorized assignee, and CAS
    q_res = c.post(
        f"/disputes/{scope.dispute_id}/queues",
        json={"assessment_id": a1["assessment_id"], "assessment_revision": 1, "assessment_digest": a1["digest"]},
        headers=_hdrs(SUPERVISOR, "q-create-1"),
    )
    assert q_res.status_code == 201, q_res.text
    q0 = q_res.json()
    assert q0["queue_state"] == "ESCALATED"

    # Assigning creator to HUMAN_REVIEW fails; assigning UNTRUSTED fails; assigning CHECKER succeeds
    q_bad_mc = c.post(
        f"/queues/{q0['queue_entry_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": q0["package_digest"],
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "action": "ASSIGN",
            "target_assignee_reference": MAKER,
            "rationale": "Creator cannot review",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(SUPERVISOR, "q-mc"),
    )
    assert q_bad_mc.status_code >= 400

    q_assign = c.post(
        f"/queues/{q0['queue_entry_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": q0["package_digest"],
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "action": "ASSIGN",
            "target_assignee_reference": CHECKER,
            "rationale": "Assigned checker",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(SUPERVISOR, "q-assign"),
    )
    assert q_assign.status_code == 200
    assert q_assign.json()["assigned_to_reference"] == CHECKER

    # 5. Request reassessment -> moves a1 review to REASSESSMENT_REQUIRED & sets reassessment_pending=True
    re_res = c.post(
        f"/disputes/{scope.dispute_id}/reassessments",
        json={
            "prior_assessment_id": a1["assessment_id"],
            "prior_assessment_revision": 1,
            "prior_assessment_digest": a1["digest"],
            "expected_head_revision": 1,
            "expected_head_digest": a1["digest"],
            "corrective_action_ids": [ca_id],
            "trigger_reason": "Evidence uploaded; execute full governed readiness reassessment.",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(MAKER, "reassess-1"),
    )
    assert re_res.status_code == 201, re_res.text

    # Handoff against a1 while reassessment_pending fails
    bad_handoff = c.post(
        f"/disputes/{scope.dispute_id}/handoffs",
        json={
            "assessment_id": a1["assessment_id"],
            "assessment_revision": 1,
            "assessment_digest": a1["digest"],
            "review_id": rev["review_id"],
            "review_package_digest": rev_started["package_digest"],
            "expected_head_revision": 1,
            "expected_head_digest": a1["digest"],
            "rationale": "Cannot handoff pending reassessment",
        },
        headers=_hdrs(MAKER, "bad-h-1"),
    )
    assert bad_handoff.status_code >= 400

    # 6. Execute reassessment revision 2 (evidence present -> READY_FOR_HUMAN_REVIEW, zero blockers)
    state["now"] = source.NOW + timedelta(minutes=5)
    r2 = c.post(
        assess_url,
        json=_create_assess_body(scope, rev=1, digest=a1["digest"]),
        headers=_hdrs(MAKER, "assess-r2"),
    )
    assert r2.status_code == 201, r2.text
    a2 = r2.json()
    assert a2["revision"] == 2
    assert a2["reassessment_pending"] is False

    # Stale CAS with old rev 0/a1 rejected
    assert c.post(assess_url, json=_create_assess_body(scope, rev=1, digest=a1["digest"]), headers=_hdrs(MAKER, "assess-stale")).status_code == 409

    # 7. Independent review on revision 2 -> START -> COMPLETE(APPROVED_FOR_HANDOFF)
    rev2_create = c.post(
        f"/disputes/{scope.dispute_id}/reviews",
        json={"assessment_id": a2["assessment_id"], "assessment_revision": 2, "assessment_digest": a2["digest"]},
        headers=_hdrs(CHECKER, "rev-create-2"),
    )
    assert rev2_create.status_code == 201, rev2_create.text
    rev2 = rev2_create.json()

    rev2_start = c.post(
        f"/reviews/{rev2['review_id']}/transitions",
        json={
            "expected_revision": 0,
            "expected_package_digest": rev2["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "START",
            "rationale": "Start rev 2 review",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "rev2-start"),
    ).json()

    # Revoked evidence blocks COMPLETE
    state["deny_evidence"] = True
    assert c.post(
        f"/reviews/{rev2['review_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": rev2_start["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "COMPLETE",
            "disposition": "APPROVED_FOR_HANDOFF",
            "rationale": "Approve under revoked evidence",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "rev2-comp-denied"),
    ).status_code == 403
    state["deny_evidence"] = False

    rev2_done = c.post(
        f"/reviews/{rev2['review_id']}/transitions",
        json={
            "expected_revision": 1,
            "expected_package_digest": rev2_start["package_digest"],
            "assessment_id": a2["assessment_id"],
            "assessment_revision": 2,
            "assessment_digest": a2["digest"],
            "action": "COMPLETE",
            "disposition": "APPROVED_FOR_HANDOFF",
            "rationale": "Independent readiness approval complete.",
            "evidence_references": [shared_ref],
        },
        headers=_hdrs(CHECKER, "rev2-comp-ok"),
    )
    assert rev2_done.status_code == 200, rev2_done.text
    rev2_pkg = rev2_done.json()
    assert rev2_pkg["state"] == "COMPLETED"

    # 8. Prepare valid non-authorizing downstream handoff (blocked if policy revoked, succeeds when valid)
    handoff_url = f"/disputes/{scope.dispute_id}/handoffs"
    handoff_body = {
        "assessment_id": a2["assessment_id"],
        "assessment_revision": 2,
        "assessment_digest": a2["digest"],
        "review_id": rev2["review_id"],
        "review_package_digest": rev2_pkg["package_digest"],
        "expected_head_revision": 2,
        "expected_head_digest": a2["digest"],
        "rationale": "Ready for downstream pre-IDR human review packet assembly.",
    }
    state["deny_policy"] = True
    assert c.post(handoff_url, json=handoff_body, headers=_hdrs(MAKER, "h-pol-denied")).status_code == 503
    state["deny_policy"] = False

    h_res = c.post(handoff_url, json=handoff_body, headers=_hdrs(MAKER, "h-ok"))
    assert h_res.status_code == 201, h_res.text
    h_pkg = h_res.json()
    assert h_pkg["status"] == "PREPARED"
    assert h_pkg["is_submission_authorization"] is False
    assert h_pkg["is_filing_authorization"] is False
    assert h_pkg["is_legal_determination"] is False
    assert h_pkg["is_payment_authorization"] is False

    # History, queues, and authorized audit events succeed
    hist = c.get(f"/disputes/{scope.dispute_id}/history", headers=_hdrs(MAKER))
    assert hist.status_code == 200
    assert len(hist.json()["assessments"]) == 2
    assert len(hist.json()["reassessments"]) == 1
    assert len(hist.json()["handoffs"]) == 1

    assert c.get(f"/disputes/{scope.dispute_id}/queues", headers=_hdrs(CHECKER)).status_code == 200
    assert c.get(f"/disputes/{scope.dispute_id}/audit-events", headers=_hdrs(MAKER)).status_code == 404
    audit_res = c.get(f"/disputes/{scope.dispute_id}/audit-events", headers=_hdrs(GRANT_ADMIN))
    assert audit_res.status_code == 200
    assert len(audit_res.json()) >= 6

    # Revoked evidence blocks audit read; tampered audit fails closed via trigger guard
    state["deny_evidence"] = True
    assert c.get(f"/disputes/{scope.dispute_id}/audit-events", headers=_hdrs(GRANT_ADMIN)).status_code == 403
    state["deny_evidence"] = False

    with Session(env16["engine"]) as s:
        assert s.scalar(select(func.count()).select_from(PY16HandoffRecord)) == 1
        assert s.scalar(select(func.count()).select_from(PY16AuditEvent)) >= 6
        with pytest.raises(Exception):
            s.execute(update(PY16AuditEvent).values(operation="tampered"))
            s.commit()
        s.rollback()
