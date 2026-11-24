"""Synthetic candidate screening; no production eligibility or pathway predicates."""
from copy import deepcopy
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py07_eligibility_pathway import pathway_service
from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.data_completeness import prepare_eligibility_request
from app.modules.payer_preidr.agents.py07_eligibility_pathway.fact_schemas import PreparationScope
from app.modules.payer_preidr.agents.py07_eligibility_pathway.pathway_schemas import (
    CandidatePathway, PathwayScreeningConfig, PathwayScreeningResult,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.pathway_service import (
    PRODUCTION_PATHWAY_RULES, run_py07_with_pathways, screen_candidate_pathways,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.rules import PRODUCTION_RULES
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from app.modules.payer_preidr.graph import orchestrator


SCOPE = PreparationScope(dispute_id="SYNTH-PATHWAY", claim_number="000123")


def observation(path="service.service_type", value="synthetic-kind", refs=True):
    return {
        "scope": SCOPE, "fact_path": path, "raw_value": value,
        "provenance": {"source_system": "synthetic", "source_reference": "synthetic-record",
                       "evidence": [{"evidence_id": "synthetic-evidence", "document": {"document_id": "synthetic-doc"},
                                     "location": {"page_number": 2, "start_offset": 10, "end_offset": 20}}] if refs else []},
    }


def prepared(*observations):
    return prepare_eligibility_request(SCOPE, observations=[observation("service.service_date", "2026-01-02"),
                                                         *observations])


def config(pathway="FEDERAL_IDR", **rule_updates):
    return {
        "version": "synthetic-pathways-v1", "allow_test_fixtures": True, "rules": [{
            "pathway": pathway, "rule": {
                "rule_id": "SYNTH-1", "name": "Artificial screening fixture", "enabled": True,
                "approval_status": "approved", "fixture_only": True, "rule_version": "fixture-v1",
                "source_reference": "test-fixture://not-a-legal-rule",
                "evaluation": {"conditions": [{"fact_path": "service.service_type", "operator": "eq",
                                               "expected_value": "synthetic-kind"}], "human_review_required": False},
                **rule_updates,
            },
        }],
    }


def test_default_empty_registry_has_no_legal_or_pathway_rules():
    result = screen_candidate_pathways(prepared(observation()), SCOPE)
    assert PRODUCTION_PATHWAY_RULES == PRODUCTION_RULES == ()
    assert PathwayScreeningConfig().rules == []
    assert result.candidates[0].pathway == "UNDETERMINED"
    assert result.status == "UNKNOWN"
    assert "no_approved_pathway_rules" in result.explanation_codes
    assert result.human_review_required
    assert not result.is_legal_determination


@pytest.mark.parametrize("category", ["FEDERAL_IDR", "STATE_PROCESS", "ALL_PAYER", "OTHER"])
def test_each_configured_category_is_a_possibility_with_unknown_evidence(category):
    result = screen_candidate_pathways(prepared(observation()), SCOPE, config(category))
    candidate = result.candidates[0]
    assert candidate.pathway == category
    assert candidate.status == "UNKNOWN"
    assert candidate.rule_evaluation.status == "PASS"
    assert candidate.legal_eligibility == "NOT_ASSESSED"
    assert candidate.human_review_required
    assert "unverified_pathway_evidence" in candidate.explanation_codes
    assert candidate.assessment_scope == "candidate_pathway_screening_only"
    assert candidate.scope == SCOPE


def test_candidate_enum_covers_only_requested_categories():
    assert {p.value for p in CandidatePathway} == {"FEDERAL_IDR", "STATE_PROCESS", "ALL_PAYER", "OTHER", "UNDETERMINED"}


@pytest.mark.parametrize("update", [
    {"enabled": False}, {"approval_status": "draft"}, {"approval_status": "pending_approval"},
    {"approval_status": "revoked"},
])
def test_disabled_or_unapproved_rules_cannot_influence_categories(update):
    result = screen_candidate_pathways(prepared(observation()), SCOPE, config(**update))
    assert [c.pathway for c in result.candidates] == ["UNDETERMINED"]
    assert result.ignored_rule_ids == ["SYNTH-1"]


def test_fixture_requires_explicit_gate():
    cfg = config()
    cfg["allow_test_fixtures"] = False
    result = screen_candidate_pathways(prepared(observation()), SCOPE, cfg)
    assert result.candidates[0].pathway == "UNDETERMINED"


def test_unknown_fact_cannot_select_a_supported_candidate():
    result = screen_candidate_pathways(prepared(), SCOPE, config())
    candidate = result.candidates[0]
    assert candidate.status == "UNKNOWN"
    assert candidate.rule_evaluation.status == "UNKNOWN"
    assert "service.service_type" in candidate.rule_evaluation.missing_information
    assert "required_pathway_facts_missing" in candidate.explanation_codes


def test_failed_unverified_predicate_is_not_a_legal_exclusion():
    result = screen_candidate_pathways(prepared(observation(value="another-kind")), SCOPE, config())
    candidate = result.candidates[0]
    assert candidate.rule_evaluation.status == "FAIL"
    assert candidate.status == "UNKNOWN"
    assert candidate.legal_eligibility == "NOT_ASSESSED"


def test_no_evidence_is_explicitly_insufficient():
    candidate = screen_candidate_pathways(prepared(observation(refs=False)), SCOPE, config()).candidates[0]
    assert candidate.status == "UNKNOWN"
    assert "insufficient_pathway_evidence" in candidate.explanation_codes


def test_conflicting_observations_keep_competing_values_and_references():
    source = prepared(observation(), observation(value="different-kind"))
    result = screen_candidate_pathways(source, SCOPE, config())
    candidate = result.candidates[0]
    assert result.status == candidate.status == "CONFLICT"
    assert candidate.rule_evaluation.status == "CONFLICT"
    assert candidate.provenance[0].value is None
    assert candidate.provenance[0].competing_values == ["synthetic-kind", "different-kind"]
    assert len(candidate.provenance[0].observations) == 2
    assert candidate.evidence_references == ["synthetic-evidence"]
    assert result.candidates[-1].pathway == "UNDETERMINED"
    assert result.human_review_required


def test_conflicts_without_active_rules_remain_visible():
    result = screen_candidate_pathways(prepared(observation(), observation(value="different-kind")), SCOPE)
    assert result.status == "CONFLICT"
    assert result.candidates[0].pathway == "UNDETERMINED"
    assert result.candidates[0].provenance


def test_unrelated_material_conflict_is_not_discarded():
    source = prepared(observation(), observation("plan.funding_type", "a"), observation("plan.funding_type", "b"))
    result = screen_candidate_pathways(source, SCOPE, config())
    assert result.status == "CONFLICT"
    assert any("plan.funding_type" == f.fact_path for c in result.candidates for f in c.provenance)


@pytest.mark.parametrize("status", ["unavailable", "not_found", "access_denied", "malformed"])
def test_source_failure_requires_unknown_and_review(status):
    source = prepare_eligibility_request(SCOPE, sources=[{"scope": SCOPE, "source": "synthetic", "status": status}])
    result = screen_candidate_pathways(source, SCOPE, config())
    assert result.status == "UNKNOWN"
    assert result.candidates[0].pathway == "UNDETERMINED"
    assert result.errors and result.human_review_required
    assert run_py07_with_pathways(source, SCOPE).eligibility is None


def test_normalization_failure_is_not_a_candidate_match():
    source = prepared(observation("service.service_date", "private-invalid-value"))
    result = screen_candidate_pathways(source, SCOPE, config())
    assert result.status == "UNKNOWN"
    assert result.errors
    assert "private-invalid-value" not in str(result.errors)


@pytest.mark.parametrize("change", [{"dispute_id": "OTHER"}, {"claim_number": "OTHER"}, {"line_item_id": "line"}])
def test_identity_or_line_mismatch_blocks_classification(change):
    result = screen_candidate_pathways(prepared(observation()), SCOPE.model_copy(update=change), config())
    assert result.status == "UNKNOWN"
    assert result.errors
    assert result.candidates[0].pathway == "UNDETERMINED"


@pytest.mark.parametrize("cfg", [
    {"extra": "private"},
    config(approval_status="approved", fixture_only=False),
    config(evaluation={"conditions": [{"fact_path": "facility.unsupported", "operator": "eq", "expected_value": "a"}]}),
])
def test_invalid_configuration_is_safe_unknown_without_value_echo(cfg):
    result = screen_candidate_pathways(prepared(observation()), SCOPE, cfg)
    assert result.status == "UNKNOWN"
    assert result.errors[0].code == "invalid_pathway_input"
    assert "private" not in str(result.errors)


def test_invalid_condition_operand_cannot_be_silently_satisfied():
    cfg = config(evaluation={"conditions": [{"fact_path": "provider.participating", "operator": "eq", "expected_value": "true"}]})
    result = screen_candidate_pathways(prepared(observation("provider.participating", True)), SCOPE, cfg)
    assert result.status == "UNKNOWN"
    assert result.errors[0].code == "pathway_evaluation_failed"


def test_evaluator_failure_is_visible_and_does_not_return_prior_partial_matches(monkeypatch):
    def fail(*args):
        raise RuntimeError("private-internal-error")
    monkeypatch.setattr(pathway_service, "_evaluate_rule", fail)
    result = screen_candidate_pathways(prepared(observation()), SCOPE, config())
    assert result.status == "UNKNOWN"
    assert result.candidates[0].pathway == "UNDETERMINED"
    assert result.errors[0].code == "pathway_evaluation_failed"
    assert "private-internal-error" not in result.model_dump_json()


def test_multiple_possibilities_are_preserved_without_ranking():
    cfg = config()
    other = deepcopy(cfg["rules"][0])
    other["pathway"] = "STATE_PROCESS"
    other["rule"]["rule_id"] = "SYNTH-2"
    cfg["rules"].append(other)
    result = screen_candidate_pathways(prepared(observation()), SCOPE, cfg)
    assert [c.pathway for c in result.candidates] == ["FEDERAL_IDR", "STATE_PROCESS"]
    assert "multiple_configured_possibilities" in result.explanation_codes
    assert result.status == "UNKNOWN"


def test_evidence_locations_rule_sources_and_original_values_are_preserved():
    preparation, cfg = prepared(observation()), config()
    before, config_before = preparation.model_dump(mode="python"), deepcopy(cfg)
    result = screen_candidate_pathways(preparation, SCOPE, cfg)
    candidate = result.candidates[0]
    original = candidate.provenance[0].observations[0].original
    assert original.raw_value == "synthetic-kind"
    assert original.provenance.evidence[0].document.document_id == "synthetic-doc"
    assert original.provenance.evidence[0].location.page_number == 2
    assert original.provenance.evidence[0].verification_status == "unverified"
    assert candidate.rule_evaluation.rule_version == "fixture-v1"
    assert candidate.rule_evaluation.source_reference == "test-fixture://not-a-legal-rule"
    assert preparation.model_dump(mode="python") == before
    assert cfg == config_before


def test_decimal_precision_survives_screening_and_serialization():
    value = Decimal("100.000000000000000000000000000001")
    cfg = config(evaluation={"conditions": [{"fact_path": "negotiation.initial_payment_amount", "operator": "gt", "expected_value": "100"}]})
    result = screen_candidate_pathways(prepared(observation("negotiation.initial_payment_amount", value)), SCOPE, cfg)
    assert result.candidates[0].rule_evaluation.status == "PASS"
    restored = PathwayScreeningResult.model_validate_json(result.model_dump_json())
    assert restored.candidates[0].provenance[0].value == value
    assert restored.candidates[0].status == "UNKNOWN"


def test_eligibility_response_is_separate_and_unchanged():
    preparation = prepared(observation())
    original = run_py07(preparation.request).model_dump(mode="python")
    wrapped = run_py07_with_pathways(preparation, SCOPE, pathway_config=config())
    comparison = wrapped.eligibility.model_dump(mode="python")
    original.pop("assessment_timestamp")
    comparison.pop("assessment_timestamp")
    assert comparison == original
    assert wrapped.eligibility.assessment_status == "UNKNOWN"
    assert wrapped.pathway_screening.candidates[0].pathway == "FEDERAL_IDR"
    assert "candidates" not in wrapped.eligibility.model_dump()
    assert EligibilityAssessmentResponse.model_validate(wrapped.eligibility.model_dump()) == wrapped.eligibility
    assert wrapped.human_review_required


def test_existing_orchestrator_and_downstream_accept_legacy_response_without_pathway_fields(monkeypatch):
    preparation = prepared(observation())
    wrapped = run_py07_with_pathways(preparation, SCOPE, pathway_config=config())
    identity = {"dispute_id": SCOPE.dispute_id, "correlation_id": preparation.request.correlation_id}
    payload = {
        **identity, "py05_input": {"claim": {"claim_number": "000123"}}, "py07_input": preparation.request,
        "py08_input": {**identity, "events": []}, "py11_input": {**identity, "line_items": [{"line_item_id": "synth"}]},
        "py12_input": {**identity, "financials": {"currency": "USD"}},
        "py13_context": {**identity, "claim_number": "000123"},
        "py15_context": {**identity, "claim_number": "000123"}, "py16_context": identity,
    }
    # Forward only the declared legacy member. No shared orchestrator code changes.
    monkeypatch.setattr(orchestrator, "run_py07", lambda *args: wrapped.eligibility)
    received = {}
    for name, field in (("py13", "py07_eligibility_context"), ("py15", "py07_eligibility_context"),
                        ("py16", "py07_eligibility_result")):
        actual = getattr(orchestrator, f"run_{name}")
        def spy(value, config=None, *, name=name, field=field, actual=actual):
            received[name] = getattr(value, field)
            return actual(value, config)
        monkeypatch.setattr(orchestrator, f"run_{name}", spy)
    result = orchestrator.run_payer_orchestrator(payload)
    assert not result.agent_errors
    for name in ("py13", "py15", "py16"):
        assert received[name] == wrapped.eligibility
        assert getattr(result, f"{name}_result") is not None


def test_malformed_preparation_does_not_create_eligibility_result():
    result = run_py07_with_pathways({"private": "not-a-preparation"}, SCOPE)
    assert result.eligibility is None
    assert result.pathway_screening.errors


def test_configured_undetermined_and_duplicate_rules_are_rejected():
    with pytest.raises(ValidationError):
        PathwayScreeningConfig.model_validate(config("UNDETERMINED"))
    cfg = config()
    cfg["rules"].append(deepcopy(cfg["rules"][0]))
    with pytest.raises(ValidationError):
        PathwayScreeningConfig.model_validate(cfg)


def test_source_scope_mismatch_is_rechecked_before_screening_or_forwarding():
    preparation = prepared(observation())
    preparation.report.source_results.append({
        "source": "synthetic", "scope": {"dispute_id": "OTHER", "claim_number": "000123"},
    })
    result = run_py07_with_pathways(preparation, SCOPE, pathway_config=config())
    assert result.eligibility is None
    assert any(e.code == "pathway_scope_mismatch" for e in result.pathway_screening.errors)


def test_unavailable_source_cannot_be_forwarded_even_when_request_is_present():
    preparation = prepared(observation())
    preparation.report.source_results.append({"source": "synthetic", "scope": SCOPE, "status": "unavailable"})
    result = run_py07_with_pathways(preparation, SCOPE, pathway_config=config())
    assert result.eligibility is None
    assert result.pathway_screening.status == "UNKNOWN"
    assert result.pathway_screening.errors


def test_malformed_typed_payload_does_not_emit_source_values_in_serializer_warnings(recwarn):
    preparation = prepared(observation())
    preparation.report.source_results.append({"private": "sensitive-synthetic-value"})
    result = run_py07_with_pathways(preparation, SCOPE)
    assert result.eligibility is None
    assert result.pathway_screening.errors[0].code == "invalid_pathway_input"
    assert "sensitive-synthetic-value" not in result.model_dump_json()
    assert not recwarn
