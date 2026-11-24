"""Synthetic governance fixtures only; no federal/state legal criteria or approvals."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    ApplicabilityScope, ArchivedSourceEvidence, GovernanceAudit, RegulatoryRuleMetadata, RegulatoryRuleSnapshot,
    RuleBundle, RuleBundleRegistry, restore_snapshot, snapshot_digest, snapshot_json,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_service import (
    PRODUCTION_RULE_BUNDLE_REGISTRY, TrustedGovernanceContext, freeze_regulatory_rule,
    register_rule_bundle, run_governed_py07, select_governed_bundle, transition_rule_bundle,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentRequest
from app.modules.payer_preidr.graph import orchestrator


UTC = timezone.utc
APPROVED = datetime(2026, 1, 4, tzinfo=UTC)
NOW = datetime(2026, 7, 1, tzinfo=UTC)
OWNER, APPROVER = "synthetic-owner", "synthetic-legal-reviewer"
SOURCE = "https://example.invalid/synthetic-source"
HASH = "1" * 64


def common(state="APPROVED", **changes):
    return {
        "version": "1.0", "jurisdiction": "NY",
        "applicability_scope": {"description": "Artificial test scope", "constraints": [
            {"fact_path": "service.service_type", "accepted_values": ["synthetic"]},
        ]},
        "publication_date": date(2026, 1, 1), "effective_from": date(2026, 1, 1),
        "approval_status": state, "owner_reference": OWNER,
        "approver_reference": APPROVER if state in {"APPROVED", "RETIRED"} else None,
        "approval_reference": "synthetic-approval-record" if state in {"APPROVED", "RETIRED"} else None,
        "approval_timestamp": APPROVED if state in {"APPROVED", "RETIRED"} else None,
        "review_due_at": datetime(2027, 1, 1, tzinfo=UTC), **changes,
    }


def rule(state="APPROVED", *, rule_id="SYNTH-1", pathway=None, metadata_changes=None, body_changes=None):
    metadata = {**common(state), "rule_id": rule_id, "source_url": SOURCE,
                "source_sha256": HASH, **(metadata_changes or {})}
    body = {
        "rule_id": rule_id, "name": "Synthetic condition, not legal criteria", "rule_version": metadata["version"],
        "source_reference": SOURCE, "jurisdiction": None if metadata["jurisdiction"] == "*" else metadata["jurisdiction"],
        "applicable_date_basis": metadata.get("applicable_date_basis", "service.service_date"),
        "effective_from": metadata["effective_from"], "effective_to": metadata.get("effective_to"),
        "owner": metadata["owner_reference"], "approver": metadata["approver_reference"], "fixture_only": True,
        "approval_status": {"DRAFT": "draft", "PENDING_APPROVAL": "pending_approval", "APPROVED": "approved", "RETIRED": "revoked"}[state],
        "enabled": state == "APPROVED", "evaluation": {"conditions": [
            {"fact_path": "service.service_type", "operator": "eq", "expected_value": "synthetic"},
        ], "human_review_required": False}, **(body_changes or {}),
    }
    return freeze_regulatory_rule(body, metadata, pathway=pathway)


def bundle(state="APPROVED", *, rules=None, **changes):
    return RuleBundle(bundle_id="synthetic-bundle", rules=rules or (rule(state),), **common(state, **changes))


def request(**changes):
    return EligibilityAssessmentRequest.model_validate({
        "dispute_id": "SYNTH-GOVERNANCE", "assessment_id": "00000000-0000-0000-0000-000000000501",
        "correlation_id": "synthetic-correlation", "context": {
            "service": {"service_date": {"value": date(2026, 7, 1), "availability": "available"},
                        "service_type": {"value": "synthetic", "availability": "available", "evidence_refs": ["synthetic-fact"]}},
            "jurisdiction": {"state": {"value": "NY", "availability": "available"}},
        }, **changes,
    })


def archive(**changes):
    return ArchivedSourceEvidence(**{
        "source_url": SOURCE, "content_sha256": HASH, "available": True,
        "retrieved_at": datetime(2026, 1, 1, tzinfo=UTC), "reviewed_by_reference": APPROVER,
        "reviewed_at": datetime(2026, 1, 2, tzinfo=UTC), **changes,
    })


def context(*bundles, **changes):
    return TrustedGovernanceContext(**{
        "evaluation_at": NOW, "authorized_approver_references": frozenset({APPROVER}),
        "approved_bundle_digests": frozenset(b.digest for b in bundles),
        "source_evidence": (archive(),), "allow_test_fixtures": True, **changes,
    })


def registry(*bundles):
    return RuleBundleRegistry(version="synthetic-registry-v1", bundles=bundles)


def codes(result):
    return {f.code for f in result.audit.findings}


def test_empty_production_registry_is_fail_closed_with_audit():
    assert PRODUCTION_RULE_BUNDLE_REGISTRY.bundles == ()
    result = run_governed_py07(request(), context=TrustedGovernanceContext(evaluation_at=NOW))
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.eligibility.validation_errors
    assert result.human_review_required
    assert result.audit.selection_status == "UNKNOWN"
    assert "no_approved_applicable_bundle" in codes(result)
    assert restore_snapshot(result.audit.input_snapshot)["dispute_id"] == request().dispute_id


def test_explicit_approved_released_effective_fixture_uses_existing_engine():
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    assert result.audit.selection_status == "SELECTED"
    assert result.eligibility.assessment_status == "PASS"
    assert result.eligibility.rule_evaluations[0].source_reference == SOURCE
    assert result.eligibility.ruleset_version == "synthetic-bundle@1.0"
    assert result.audit.rule_evaluations[0].status == "PASS"
    assert result.audit.selected_bundle_digest == b.digest
    assert not result.is_legal_determination


@pytest.mark.parametrize("state", ["DRAFT", "PENDING_APPROVAL", "RETIRED"])
def test_unapproved_or_retired_bundles_never_execute(state):
    b = bundle(state)
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert not result.eligibility.rule_evaluations
    assert result.audit.rule_evaluations[0].status == "NOT_RUN"
    assert "not_approved" in codes(result)


@pytest.mark.parametrize("field", ["approver_reference", "approval_reference", "approval_timestamp", "review_due_at"])
def test_missing_approval_metadata_is_rejected(field):
    with pytest.raises(ValidationError):
        RegulatoryRuleMetadata(**{**common(), "rule_id": "SYNTH", "source_url": SOURCE,
                                  "source_sha256": HASH, field: None})


@pytest.mark.parametrize("changes", [
    {"effective_to": date(2025, 1, 1)}, {"approval_timestamp": datetime(2026, 1, 4)},
    {"approval_timestamp": datetime(2025, 1, 1, tzinfo=UTC)}, {"review_due_at": APPROVED},
    {"source_url": "not-a-url"}, {"source_url": "https://user:private@example.invalid/rule"},
    {"source_sha256": "bad-hash"}, {"jurisdiction": "ny"}, {"version": " "},
    {"applicable_date_basis": "negotiation.initial_payment_timestamp"},
])
def test_invalid_metadata_and_date_ranges_are_rejected(changes):
    with pytest.raises(ValidationError):
        RegulatoryRuleMetadata(**{**common(), "rule_id": "SYNTH", "source_url": SOURCE,
                                  "source_sha256": HASH, **changes})


@pytest.mark.parametrize("changes,code", [
    ({"approved_bundle_digests": frozenset()}, "bundle_not_in_release_manifest"),
    ({"authorized_approver_references": frozenset()}, "approver_not_authorized"),
    ({"source_evidence": ()}, "source_evidence_unavailable"),
    ({"allow_test_fixtures": False}, "rule_disabled_or_fixture_blocked"),
    ({"evaluation_at": datetime(2028, 1, 1, tzinfo=UTC)}, "rule_review_overdue"),
    ({"evaluation_at": datetime(2026, 1, 1, tzinfo=UTC)}, "approval_unavailable_or_future"),
])
def test_authorization_release_source_and_review_gates_fail_closed(changes, code):
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b, **changes))
    assert code in codes(result)
    assert not result.eligibility.rule_evaluations
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.human_review_required


@pytest.mark.parametrize("evidence", [
    archive(available=False), archive(content_sha256="2" * 64),
    archive(reviewed_by_reference=None, reviewed_at=None), archive(reviewed_by_reference="unauthorized"),
    archive(source_url="https://example.invalid/another"),
    archive(reviewed_at=datetime(2027, 1, 1, tzinfo=UTC)),
])
def test_unavailable_unreviewed_wrong_hash_or_future_source_is_blocked(evidence):
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b, source_evidence=(evidence,)))
    assert "source_evidence_unavailable" in codes(result)
    assert result.eligibility.assessment_status == "UNKNOWN"


@pytest.mark.parametrize("day,selected", [
    (date(2025, 12, 31), False), (date(2026, 1, 1), True),
    (date(2026, 12, 31), True), (date(2027, 1, 1), False),
])
def test_service_date_effective_boundaries_are_inclusive(day, selected):
    b = bundle(effective_to=date(2026, 12, 31))
    req = request()
    req.context.service["service_date"].value = day
    result = run_governed_py07(req, registry=registry(b), context=context(b))
    assert (result.audit.selection_status == "SELECTED") == selected


@pytest.mark.parametrize("field,value,availability,code", [
    ("service_date", None, "missing", "applicability_fact_missing"),
    ("service_date", None, "conflict", "applicability_fact_conflict"),
    ("service_date", "not-a-date", "available", "applicability_fact_invalid"),
    ("service_type", "other", "available", "scope_not_applicable"),
    ("service_type", None, "missing", "scope_fact_missing"),
    ("service_type", None, "conflict", "scope_fact_conflict"),
])
def test_missing_conflicting_or_out_of_scope_applicability_is_not_executed(field, value, availability, code):
    b, req = bundle(), request()
    req.context.service[field].value = value
    req.context.service[field].availability = availability
    result = run_governed_py07(req, registry=registry(b), context=context(b))
    assert code in codes(result)
    assert not result.eligibility.rule_evaluations
    assert result.human_review_required


def test_jurisdiction_mismatch_is_not_implicitly_federal():
    b, req = bundle(), request()
    req.context.jurisdiction["state"].value = "CA"
    result = run_governed_py07(req, registry=registry(b), context=context(b))
    assert "jurisdiction_not_applicable" in codes(result)
    assert result.eligibility.assessment_status == "UNKNOWN"


def test_overlapping_versions_conflict_and_explicit_pin_selects_no_latest_default():
    first, second = bundle(), bundle(version="2.0")
    reg, policy = registry(first, second), context(first, second)
    result = run_governed_py07(request(), registry=reg, context=policy)
    assert result.audit.selection_status == "CONFLICT"
    assert "conflicting_bundle_versions" in codes(result)
    assert result.eligibility.assessment_status == "UNKNOWN"
    pinned = run_governed_py07(request(requested_ruleset_version="synthetic-bundle@1.0"), registry=reg, context=policy)
    assert pinned.audit.selected_bundle_digest == first.digest
    unavailable = run_governed_py07(request(requested_ruleset_version="missing@1.0"), registry=reg, context=policy)
    assert "requested_bundle_unavailable" in codes(unavailable)


def test_duplicate_ids_and_inconsistent_rule_versions_are_rejected():
    b = bundle()
    with pytest.raises(ValidationError):
        registry(b, b)
    with pytest.raises(ValidationError):
        bundle(rules=(rule(), rule()))
    with pytest.raises(ValidationError):
        bundle(rules=(rule(), rule(metadata_changes={"version": "2.0"})))
    changed = rule(body_changes={"description": "different immutable content"})
    with pytest.raises(ValidationError):
        registry(b, bundle(version="2.0", rules=(changed,)))
    with pytest.raises(ValidationError):
        rule(body_changes={"rule_version": "wrong"})


def test_snapshots_are_deeply_immutable_and_thawed_rules_are_copies():
    b = bundle()
    before = b.digest
    with pytest.raises(ValidationError):
        b.rules[0].metadata.version = "other"
    with pytest.raises(ValidationError):
        b.applicability_scope.constraints[0].fact_path = "provider.participating"
    with pytest.raises(TypeError):
        b.rules[0] = rule()
    thawed = b.rules[0].rule
    thawed.evaluation.conditions[0].expected_value = "tampered"
    assert b.rules[0].rule.evaluation.conditions[0].expected_value == "synthetic"
    assert b.digest == before


def test_decimal_snapshot_preserves_any_field_types_and_precision():
    expected = Decimal("100.000000000000000000000000000001")
    frozen = rule(body_changes={"evaluation": {"conditions": [
        {"fact_path": "negotiation.initial_payment_amount", "operator": "eq", "expected_value": expected},
    ]}})
    restored = RegulatoryRuleSnapshot.model_validate_json(frozen.model_dump_json())
    assert restored.rule.evaluation.conditions[0].expected_value == expected
    assert type(restored.rule.evaluation.conditions[0].expected_value) is Decimal
    assert restored.digest == frozen.digest


def test_deterministic_audit_retains_input_registry_policy_and_rule_outcomes():
    b, req = bundle(), request()
    reg, policy = registry(b), context(b)
    before = snapshot_json((reg, req))
    first = run_governed_py07(req, registry=reg, context=policy)
    second = run_governed_py07(req, registry=reg, context=policy)
    assert first.audit == second.audit
    assert first.audit.input_digest == snapshot_digest(req)
    assert first.audit.registry_digest == reg.digest
    assert snapshot_digest(restore_snapshot(first.audit.policy_snapshot)) == first.audit.policy_digest
    assert first.audit.rule_evaluations[0].rule_snapshot_digest == b.rules[0].digest
    assert restore_snapshot(first.audit.rule_evaluations[0].outcome_snapshot)["status"] == "PASS"
    assert snapshot_json((reg, req)) == before


def test_authorized_registration_and_lifecycle_preserve_before_after_history():
    draft = bundle("DRAFT")
    empty = registry()
    first = register_rule_bundle(empty, draft, registry_version="registry-2", authenticated_subject=OWNER, recorded_at=APPROVED)
    pending = bundle("PENDING_APPROVAL")
    second = transition_rule_bundle(first, pending, registry_version="registry-3", authenticated_subject=OWNER, recorded_at=APPROVED)
    approved = bundle()
    third = transition_rule_bundle(second, approved, registry_version="registry-4", authenticated_subject=APPROVER,
                                   authorized_approver_references=frozenset({APPROVER}), recorded_at=APPROVED)
    retired = bundle("RETIRED", rules=approved.rules)
    fourth = transition_rule_bundle(third, retired, registry_version="registry-5", authenticated_subject=APPROVER,
                                    authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)
    assert empty.bundles == () and first.bundles[0].approval_status == "DRAFT"
    assert third.bundles[0].approval_status == "APPROVED"
    assert fourth.bundles[0].approval_status == "RETIRED"
    assert fourth.history[-1].previous_registry_digest == third.digest
    assert restore_snapshot(fourth.history[-1].before_bundle_snapshot)["approval_status"] == "APPROVED"
    assert restore_snapshot(fourth.history[-1].after_bundle_snapshot)["approval_status"] == "RETIRED"
    result = run_governed_py07(request(), registry=fourth, context=context(approved))
    assert not result.eligibility.rule_evaluations


@pytest.mark.parametrize("subject,authorized", [("intruder", frozenset()), (OWNER, frozenset({APPROVER}))])
def test_approval_registration_requires_authenticated_authorized_matching_actor(subject, authorized):
    with pytest.raises(PermissionError):
        register_rule_bundle(registry(), bundle(), registry_version="registry-2", authenticated_subject=subject,
                             authorized_approver_references=authorized, recorded_at=APPROVED)


def test_transitions_cannot_change_criteria_or_reactivate_retired_bundle():
    pending = bundle("PENDING_APPROVAL")
    changed = bundle(rules=(rule(body_changes={"description": "different criterion"}),))
    with pytest.raises(ValueError):
        transition_rule_bundle(registry(pending), changed, registry_version="registry-2", authenticated_subject=APPROVER,
                                authorized_approver_references=frozenset({APPROVER}), recorded_at=APPROVED)
    retired = bundle("RETIRED", rules=bundle().rules)
    with pytest.raises(ValueError):
        transition_rule_bundle(registry(retired), bundle(), registry_version="registry-2", authenticated_subject=APPROVER,
                                authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)


def test_pathway_rules_reuse_governance_without_becoming_eligibility_rules():
    scope = PreparationScope(dispute_id=request().dispute_id, claim_number="000123")
    prepared = prepare_eligibility_request(scope, base_request=request())
    b = bundle(rules=(rule(pathway="FEDERAL_IDR"),))
    result = run_governed_py07(prepared.request, registry=registry(b), context=context(b), preparation=prepared, scope=scope)
    assert result.audit.selection_status == "SELECTED"
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.pathway_screening.candidates[0].pathway == "FEDERAL_IDR"
    assert result.pathway_screening.candidates[0].status == "UNKNOWN"
    assert result.audit.rule_evaluations[0].purpose == "candidate_pathway"
    assert result.audit.rule_evaluations[0].status == "PASS"
    assert result.human_review_required


def test_missing_pathway_preparation_is_audited_not_run():
    b = bundle(rules=(rule(pathway="STATE_PROCESS"),))
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    assert result.pathway_screening is None
    assert result.audit.rule_evaluations[0].status == "NOT_RUN"
    assert result.eligibility.assessment_status == "UNKNOWN"


def test_legacy_entry_point_and_response_contract_are_unchanged():
    req = request()
    legacy = run_py07(req)
    assert legacy.assessment_status == "UNKNOWN"
    assert "audit" not in legacy.model_dump()
    b = bundle()
    governed = run_governed_py07(req, registry=registry(b), context=context(b))
    assert type(governed.eligibility) is type(legacy)
    assert governed.eligibility.dispute_id == legacy.dispute_id
    assert governed.eligibility.correlation_id == legacy.correlation_id


def test_scope_definitions_and_context_types_are_explicit():
    with pytest.raises(ValidationError):
        ApplicabilityScope(description="not explicitly universal")
    assert ApplicabilityScope(description="explicit universal test scope", universal=True).constraints == ()
    with pytest.raises(TypeError):
        TrustedGovernanceContext(evaluation_at=NOW, authorized_approver_references={APPROVER})
    with pytest.raises(ValueError):
        TrustedGovernanceContext(evaluation_at=datetime(2026, 7, 1))


def test_constituent_effective_dates_and_disabled_flags_are_independent_gates():
    expired_rule = rule(metadata_changes={"effective_to": date(2026, 6, 30)})
    b = bundle(rules=(expired_rule,))
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    assert "outside_effective_interval" in codes(result)
    disabled = bundle(rules=(rule(body_changes={"enabled": False}),))
    result = run_governed_py07(request(), registry=registry(disabled), context=context(disabled))
    assert "rule_disabled_or_fixture_blocked" in codes(result)
    assert not result.eligibility.rule_evaluations


def test_scope_decimal_values_and_registry_snapshots_roundtrip_exactly():
    value = Decimal("100.000000000000000000000000000001")
    applicability = {"description": "synthetic decimal scope", "constraints": [
        {"fact_path": "negotiation.initial_payment_amount", "accepted_values": [value]},
    ]}
    b = bundle(applicability_scope=applicability,
               rules=(rule(metadata_changes={"applicability_scope": applicability}),))
    reg = registry(b)
    restored = RuleBundleRegistry.model_validate_json(reg.model_dump_json())
    assert restored.digest == reg.digest
    assert restored.bundles[0].applicability_scope.constraints[0].accepted_values == (value,)


def test_manifest_digest_binding_rejects_modified_rule_even_with_same_approver():
    original = bundle()
    modified = bundle(rules=(rule(body_changes={"description": "changed after release"}),))
    result = run_governed_py07(request(), registry=registry(modified), context=context(original))
    assert "bundle_not_in_release_manifest" in codes(result)
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert not result.eligibility.rule_evaluations


def test_core_node_failure_remains_visible_in_immutable_audit(monkeypatch):
    from app.modules.payer_preidr.agents.py07_eligibility_pathway import graph
    def fail(_state):
        raise RuntimeError("private exception")
    monkeypatch.setattr(graph, "_detect_conflicts", fail)
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert result.eligibility.human_review_required
    assert result.audit.evaluation_errors
    assert "private exception" not in result.audit.model_dump_json()
    assert restore_snapshot(result.audit.output_snapshot)["eligibility"]["assessment_status"] == "UNKNOWN"


def test_mismatched_preparation_cannot_execute_approved_rules():
    prepared = prepare_eligibility_request(PreparationScope(dispute_id="OTHER", claim_number="000123"))
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b), preparation=prepared,
                              scope=PreparationScope(dispute_id="OTHER", claim_number="000123"))
    assert "preparation_mismatch" in codes(result)
    assert not result.eligibility.rule_evaluations


def test_registration_rejects_version_reuse_duplicates_future_or_unauthorized_owner():
    b = bundle()
    with pytest.raises(ValueError):
        register_rule_bundle(registry(), b, registry_version="synthetic-registry-v1", authenticated_subject=APPROVER,
                             authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)
    with pytest.raises(ValueError):
        register_rule_bundle(registry(b), b, registry_version="registry-2", authenticated_subject=APPROVER,
                             authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)
    with pytest.raises(ValueError):
        register_rule_bundle(registry(), b, registry_version="registry-2", authenticated_subject=APPROVER,
                             authorized_approver_references=frozenset({APPROVER}), recorded_at=datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(PermissionError):
        register_rule_bundle(registry(), bundle("DRAFT"), registry_version="registry-2",
                             authenticated_subject="intruder", recorded_at=NOW)


def test_malformed_snapshot_is_revalidated_before_execution():
    b = bundle()
    altered = b.rules[0].model_copy(update={"rule_payload": snapshot_json({"rule_id": "private-invalid"})})
    forged_bundle = b.model_copy(update={"rules": (altered,)})
    with pytest.raises(ValidationError):
        run_governed_py07(request(), registry=registry().model_copy(update={"bundles": (forged_bundle,)}), context=context())


def test_governed_response_forwards_to_existing_orchestrator_and_consumers(monkeypatch):
    req = request()
    b = bundle()
    governed = run_governed_py07(req, registry=registry(b), context=context(b))
    identity = {"dispute_id": req.dispute_id, "correlation_id": req.correlation_id}
    payload = {
        **identity, "py05_input": {"claim": {"claim_number": "000123"}}, "py07_input": req,
        "py08_input": {**identity, "events": []}, "py11_input": {**identity, "line_items": [{"line_item_id": "synthetic"}]},
        "py12_input": {**identity, "financials": {"currency": "USD"}},
        "py13_context": {**identity, "claim_number": "000123"},
        "py15_context": {**identity, "claim_number": "000123"}, "py16_context": identity,
    }
    monkeypatch.setattr(orchestrator, "run_py07", lambda *args: governed.eligibility)
    received = {}
    for name, field in (("py13", "py07_eligibility_context"), ("py15", "py07_eligibility_context"),
                        ("py16", "py07_eligibility_result")):
        original = getattr(orchestrator, f"run_{name}")
        def spy(value, config=None, *, name=name, field=field, original=original):
            received[name] = getattr(value, field)
            return original(value, config)
        monkeypatch.setattr(orchestrator, f"run_{name}", spy)
    result = orchestrator.run_payer_orchestrator(payload)
    assert not result.agent_errors
    for name in ("py13", "py15", "py16"):
        assert received[name] == governed.eligibility
        assert getattr(result, f"{name}_result") is not None


def test_governance_rejection_preserves_original_evidence_and_conflict_findings():
    req = request()
    req.context.conflicts.append({"fact_path": "plan.funding_type", "values": ["a", "b"],
                                 "evidence_refs": ["original-evidence"], "explanation": "original conflict"})
    result = run_governed_py07(req, context=TrustedGovernanceContext(evaluation_at=NOW))
    assert result.eligibility.assessment_status == "UNKNOWN"
    assert "original-evidence" in result.eligibility.evidence_references
    assert any("original conflict" in f.explanation for f in result.eligibility.findings)
    assert result.eligibility.assessment_id == req.assessment_id
    assert result.eligibility.correlation_id == req.correlation_id


def test_conflicting_archive_availability_cannot_choose_a_preferred_record():
    with pytest.raises(ValueError):
        context(source_evidence=(archive(), archive(available=False)))


def test_audit_roundtrip_validates_digest_integrity():
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    restored = GovernanceAudit.model_validate_json(result.audit.model_dump_json())
    assert restored == result.audit
    altered = result.audit.model_dump(mode="python")
    altered["input_snapshot"] = snapshot_json({"tampered": True})
    with pytest.raises(ValidationError):
        GovernanceAudit.model_validate(altered)


def test_frozen_audit_outcome_does_not_change_when_consumer_mutates_response():
    b = bundle()
    result = run_governed_py07(request(), registry=registry(b), context=context(b))
    snapshot = result.audit.output_snapshot
    result.eligibility.findings.clear()
    result.eligibility.assessment_status = "FAIL"
    assert result.audit.output_snapshot == snapshot
    assert restore_snapshot(snapshot)["eligibility"]["assessment_status"] == "PASS"


@pytest.mark.parametrize("values", [None, "not-a-sequence", True, []])
def test_malformed_applicability_values_fail_schema_validation(values):
    with pytest.raises(ValidationError):
        ApplicabilityScope(description="synthetic", constraints=[{
            "fact_path": "service.service_type", "accepted_values": values,
        }])
