"""Synthetic payer journeys through real graph, migrated storage and protected HTTP.

No production database, real patient information or regulatory rule is used.
The only approved-rule journey explicitly installs existing artificial test fixtures.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from test_py07_secure_api import (
    api_db, ACTOR, CASE, PREFIX, counts, headers, transition, payload as transition_body,
    synthetic_governed_executor, synthetic_verifier,
)
from test_py07_controlled_execution import graph_request, trusted
from app.modules.payer_preidr import py07_persistence_service as storage
from app.modules.payer_preidr.graph import orchestrator
from app.modules.payer_preidr.py07_api import py07_app, get_py07_evidence_provider
from app.modules.payer_preidr.py07_persistence_models import (
    PY07Assessment, PY07AssessmentHead, PY07AuditEvent, PY07ReviewRevision,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import PRODUCTION_RULE_BUNDLE_REGISTRY
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import restore_snapshot
from app.modules.payer_preidr.agents.py07_eligibility_pathway.review_schemas import PY07HumanReviewPackage


def assertion(path, value=None, *, availability="available", document="synthetic-eob", reason=None):
    return {"fact_path": path, "raw_value": value, "availability": availability, "reason": reason,
            "evidence": [{"evidence_id": f"{document}/{path}",
                          "document": {"document_id": document, "filename": document + ".pdf"},
                          "location": {"page_number": 2, "start_offset": 10, "end_offset": 45}}]}


SCENARIOS = {
    "emergency_out_of_network": [
        assertion("service.emergency", True), assertion("provider.participating", False),
        assertion("service.facility_participating", False), assertion("provider.npi", "0000000001"),
        assertion("plan.funding_type", "self-funded"), assertion("jurisdiction.state", "NY"),
        assertion("negotiation.initial_payment_amount", "123.123456789123456789"),
        assertion("negotiation.currency", "USD"),
    ],
    "in_network_dispute": [
        assertion("service.emergency", False), assertion("provider.participating", True),
        assertion("plan.coverage_type", "group"), assertion("jurisdiction.state", "CA"),
    ],
    "missing_plan_and_jurisdiction": [
        assertion("provider.participating", False),
        assertion("plan.funding_type", availability="missing", reason="Plan documentation was not supplied."),
        assertion("jurisdiction.state", availability="missing", reason="Applicable state has not been verified."),
    ],
    "conflicting_network_information": [
        assertion("provider.participating", True, document="synthetic-network-roster"),
        assertion("provider.participating", False, document="synthetic-remittance"),
        assertion("service.emergency", True),
    ],
    "failed_negotiation_incomplete_evidence": [
        assertion("negotiation.open_negotiation_start_date", "2026-07-15"),
        assertion("negotiation.open_negotiation_end_date", "2026-08-14"),
        assertion("negotiation.negotiation_resolution_date", availability="missing",
                  reason="Synthetic notice asserts no agreement; no verified resolution evidence is supplied."),
    ],
    "no_approved_production_rules": [],
}


def scenario_request(name, mode="GOVERNED"):
    observations = deepcopy(SCENARIOS[name])
    request = graph_request()
    # Match the actual isolated dispute's claim across every agent context.
    request["py05_input"]["claim"]["claim_number"] = "000701"
    request["py13_context"]["claim_number"] = "000701"
    request["py15_context"]["claim_number"] = "000701"
    request["py07_execution_mode"] = mode
    if mode == "GOVERNED":
        request["py07_submission"] = {"observations": observations}
    else:
        request["py07_idempotency_key"] = None
        context = {}
        # Use the existing legacy FactValue contract; references stay unverified.
        for item in observations:
            group, field = item["fact_path"].split(".", 1)
            facts = context.setdefault(group, {})
            refs = [e["evidence_id"] for e in item["evidence"]]
            if field in facts and facts[field]["value"] != item["raw_value"]:
                context.setdefault("conflicts", []).append({"fact_path": item["fact_path"],
                    "values": [facts[field]["value"], item["raw_value"]],
                    "evidence_refs": facts[field]["evidence_refs"] + refs,
                    "explanation": "Synthetic network documents disagree."})
            else:
                facts[field] = {"value": item["raw_value"], "availability": item["availability"],
                                "source": "synthetic-legacy-submission", "evidence_refs": refs, "reason": item["reason"]}
        request["py07_input"]["context"] = context
    return request


def current_review(client, review):
    response = client.get(f"{PREFIX}/reviews/{review['review_id']}", headers=headers())
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("scenario", list(SCENARIOS))
@pytest.mark.parametrize("mode", ["LEGACY_COMPATIBLE", "GOVERNED"])
def test_realistic_disputes_do_not_become_legal_eligibility_decisions(api_db, scenario, mode):
    client, engine = api_db
    request = scenario_request(scenario, mode)
    result = orchestrator.run_payer_orchestrator(request, py07_context=trusted(engine))
    eligibility = result.py07_result
    assert eligibility is not None
    conflict = scenario == "conflicting_network_information"
    assert eligibility.assessment_status == ("CONFLICT" if conflict and mode == "LEGACY_COMPATIBLE" else "UNKNOWN")
    assert eligibility.potential_federal_idr_eligibility is None
    assert eligibility.human_review_required and result.human_review_required
    assert not eligibility.is_legal_determination
    assert eligibility.assessment_id == request["py07_input"]["assessment_id"]
    assert eligibility.correlation_id == request["correlation_id"]
    assert eligibility.ruleset_version
    assert result.py08_result is not None and result.py11_result is not None
    assert PRODUCTION_RULE_BUNDLE_REGISTRY.bundles == ()
    if conflict:
        assert "provider.participating" in eligibility.conflicting_information
        assert {"synthetic-network-roster/provider.participating", "synthetic-remittance/provider.participating"}.issubset(
            eligibility.evidence_references)
    if mode == "LEGACY_COMPATIBLE":
        assert result.py07_execution is None
        assert result.py13_result is not None and result.py15_result is not None and result.py16_result is not None
        assert counts(engine) == (0, 0, 0, 0, 0, 0)
        return
    execution = result.py07_execution
    assert execution.eligibility == eligibility
    assert execution.candidate_pathways.scope.claim_number == result.py05_result.claim_number == "000701"
    assert execution.candidate_pathways.status == ("CONFLICT" if conflict else "UNKNOWN")
    assert all(c.legal_eligibility == "NOT_ASSESSED" for c in execution.candidate_pathways.candidates)
    assert result.py13_result is None and result.py15_result is None and result.py16_result is None
    package = execution.persisted.review.package
    assert package.state == "PENDING" and not package.history and package.active_reviewer is None
    assert package.assessment.dispute_id == str(CASE)
    assert package.assessment.eligibility == eligibility
    audit = restore_snapshot(package.assessment.governance_payload)
    assert audit["selected_bundle_digest"] is None
    assert "no_approved_applicable_bundle" in {f["code"] for f in audit["findings"]}
    assert restore_snapshot(audit["registry_snapshot"])["bundles"] == ()
    facts = {f.fact_path: f for f in execution.persisted.assessment.preparation.facts}
    assert any(o.original.provenance.source_system == "dispute_db"
               for o in facts["service.service_date"].observations)
    for item in SCENARIOS[scenario]:
        evidence = [e for o in facts[item["fact_path"]].observations for e in o.original.provenance.evidence]
        assert any(e.document.document_id == item["evidence"][0]["document"]["document_id"]
                   and e.location.page_number == 2 and e.location.start_offset == 10
                   and e.verification_status == "unverified" for e in evidence)
    if scenario == "emergency_out_of_network":
        assert facts["negotiation.initial_payment_amount"].value == Decimal("123.123456789123456789")
        assert facts["provider.npi"].value == "0000000001"
    if scenario == "missing_plan_and_jurisdiction":
        assert facts["plan.funding_type"].availability == "missing"
        assert facts["jurisdiction.state"].availability == "missing"
        # Intake completeness is not a production eligibility profile.
        assert not execution.persisted.assessment.preparation.completeness.is_eligibility_determination
    read = client.get(f"{PREFIX}/assessments/{eligibility.assessment_id}", headers=headers())
    assert read.status_code == 200 and read.json() == execution.persisted.assessment.model_dump(mode="json")
    review = execution.persisted.review.model_dump(mode="json")
    assert current_review(client, review) == review
    retry = orchestrator.run_payer_orchestrator(request, py07_context=trusted(engine))
    assert retry.py07_execution == execution
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


@pytest.mark.parametrize("actor", [None, "actor-without-dispute-grants"])
def test_unauthorized_review_of_graph_created_assessment_changes_nothing(api_db, actor):
    client, engine = api_db
    result = orchestrator.run_payer_orchestrator(scenario_request("emergency_out_of_network"), py07_context=trusted(engine))
    review = result.py07_execution.persisted.review.model_dump(mode="json")
    before = counts(engine)
    supplied = {"Idempotency-Key": "unauthorized"} if actor is None else headers("unauthorized", actor)
    response = client.post(f"{PREFIX}/reviews/{review['review_id']}/transitions",
                           json=transition_body(review), headers=supplied)
    assert response.status_code == (401 if actor is None else 403)
    assert counts(engine) == before and current_review(client, review) == review


def test_unresolved_negotiation_cannot_be_completed_without_trusted_evidence(api_db):
    client, engine = api_db
    result = orchestrator.run_payer_orchestrator(scenario_request("failed_negotiation_incomplete_evidence"),
                                                py07_context=trusted(engine))
    review = result.py07_execution.persisted.review.model_dump(mode="json")
    active = transition(client, review).json()
    assert active["package"]["state"] == "IN_REVIEW"
    requested = transition(client, active, "REQUEST_INFORMATION", key="more-information").json()
    assert requested["package"]["state"] == "NEEDS_MORE_INFORMATION"
    restarted = transition(client, requested, key="restart").json()
    before = counts(engine)
    response = transition(client, restarted, "COMPLETE", key="cannot-complete",
                          evidence_references=["unverified-resolution-assertion"])
    assert response.status_code == 503
    assert counts(engine) == before
    unchanged = current_review(client, review)
    assert unchanged["package"]["state"] == "IN_REVIEW"
    original_digest = result.py07_execution.persisted.assessment.assessment_digest
    assert PY07HumanReviewPackage.model_validate(unchanged["package"]).assessment.digest == original_digest


def test_concurrent_review_updates_after_graph_execution_preserve_one_audit_chain(api_db):
    client, engine = api_db
    result = orchestrator.run_payer_orchestrator(scenario_request("conflicting_network_information"), py07_context=trusted(engine))
    review = result.py07_execution.persisted.review.model_dump(mode="json")
    barrier = Barrier(2)
    def start(index):
        barrier.wait(timeout=10)
        return transition(client, review, key=f"e2e-concurrent-{index}")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(start, range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    current = PY07HumanReviewPackage.model_validate(current_review(client, review)["package"])
    assert current.revision == 1 and len(current.history) == 1
    assert current.history[0].previous_package_digest == result.py07_execution.persisted.review.package_digest
    assert current.history[0].command.actor_reference == ACTOR
    assert current.assessment.conflicting_facts
    assert counts(engine) == (1, 1, 1, 2, 3, 2)
    with Session(engine) as session:
        events = session.scalars(select(PY07AuditEvent).order_by(PY07AuditEvent.occurred_at)).all()
        assert [e.operation for e in events] == ["assessment.execute", "review.create", "review.transition"]
    with pytest.raises(IntegrityError, match="PY07 immutable record"):
        with engine.begin() as connection:
            connection.execute(PY07AuditEvent.__table__.delete())
    assert counts(engine) == (1, 1, 1, 2, 3, 2)


def test_review_audit_failure_rolls_back_graph_snapshots_and_retry_recovers(api_db, monkeypatch):
    _, engine = api_db
    original = storage._audit
    def fail_review_audit(*args, **kwargs):
        if args[3] == "review.create":
            raise RuntimeError("Synthetic audit storage failure")
        return original(*args, **kwargs)
    request = scenario_request("emergency_out_of_network")
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_audit", fail_review_audit)
        failed = orchestrator.run_payer_orchestrator(request, py07_context=trusted(engine))
    assert failed.py07_result is None and failed.py07_execution is None
    assert failed.py08_result is not None and failed.py11_result is not None
    assert failed.py13_result is None
    assert counts(engine) == (0, 0, 0, 0, 0, 0)
    with Session(engine) as session:
        assert session.get(PY07AssessmentHead, CASE) is None
    recovered = orchestrator.run_payer_orchestrator(request, py07_context=trusted(engine))
    assert recovered.py07_execution.persisted.review.package.state == "PENDING"
    assert counts(engine) == (1, 1, 1, 1, 2, 1)


def test_test_only_approved_fixture_reaches_downstream_and_human_review_without_rewriting_automation(api_db, monkeypatch):
    client, engine = api_db
    # This artificial rule only tests claim-number presence. It is not an IDR rule.
    monkeypatch.setattr(storage, "_run_assessment", synthetic_governed_executor)
    py07_app.dependency_overrides[get_py07_evidence_provider] = lambda: synthetic_verifier
    received = {}
    for name in ("run_py13", "run_py15", "run_py16"):
        original = getattr(orchestrator, name)
        def spy(request, config=None, name=name, original=original):
            received[name] = request
            return original(request, config)
        monkeypatch.setattr(orchestrator, name, spy)
    # No submitted document evidence: the existing synthetic verifier attests only
    # to its own test artifact, never to documents that it has not verified.
    result = orchestrator.run_payer_orchestrator(scenario_request("no_approved_production_rules"), py07_context=trusted(engine))
    execution = result.py07_execution
    assert execution.eligibility.assessment_status == "PASS"  # Explicit artificial fixture only.
    assert execution.candidate_pathways.status == "UNKNOWN" and result.human_review_required
    assert received["run_py13"].py07_eligibility_context == result.py07_result
    assert received["run_py15"].py07_eligibility_context == result.py07_result
    assert received["run_py16"].py07_eligibility_result == result.py07_result
    original_snapshot = execution.persisted.assessment.model_dump(mode="json")
    review = execution.persisted.review.model_dump(mode="json")
    active = transition(client, review).json()
    completed = transition(client, active, "COMPLETE", key="explicit-completion",
                           evidence_references=["synthetic-review-artifact"])
    assert completed.status_code == 200, completed.text
    final = PY07HumanReviewPackage.model_validate(completed.json()["package"])
    assert final.state == "COMPLETED" and final.revision == 2
    assert all(event.command.actor_reference == ACTOR for event in final.history)
    stored = client.get(f"{PREFIX}/assessments/{result.py07_result.assessment_id}", headers=headers())
    assert stored.status_code == 200 and stored.json() == original_snapshot
    with Session(engine) as session:
        revisions = session.scalars(select(PY07ReviewRevision).order_by(PY07ReviewRevision.revision)).all()
        assert [r.revision for r in revisions] == [0, 1, 2]
        assert session.get(PY07Assessment, result.py07_result.assessment_id).ruleset_version == "synthetic-only@fixture-v1"
    assert PRODUCTION_RULE_BUNDLE_REGISTRY.bundles == ()
