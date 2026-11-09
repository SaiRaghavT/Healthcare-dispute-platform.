from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py05_qpa_validation import run_py05
from app.modules.payer_preidr.graph import py05 as py05_graph
from app.modules.payer_preidr.graph.py05 import build_py05_graph
from app.modules.payer_preidr.qpa_schemas import (
    ClaimContext,
    QPAObservation,
    QPAValidationConfig,
    QPAValidationInput,
    QPAValidationOutput,
)


def claim_input(*observations, currency="USD", **claim_overrides):
    claim_data = {"claim_number": "CLM-100", "service_date": date(2026, 1, 2), "currency": currency}
    claim_data.update(claim_overrides)
    return QPAValidationInput(claim=ClaimContext(**claim_data), observations=list(observations))


def valid_observation(**overrides):
    values = dict(amount=Decimal("1200.00"), currency="USD", source="payer-file",
                  methodology="allowed-amount", methodology_version="v1", evidence_refs=["doc-1"])
    values.update(overrides)
    return QPAObservation(**values)


def config(**overrides):
    values = dict(allowed_sources={"payer-file"}, allowed_methodologies={"allowed-amount"},
                  allowed_versions={"v1"}, require_evidence_reference=True)
    values.update(overrides)
    return QPAValidationConfig(**values)


def test_complete_qpa_passes_with_scoped_structured_output_and_configured_rule_version():
    result = run_py05(claim_input(valid_observation()), config(rule_version="payer-qpa-2026.2"))
    assert result.agent_id == "PY-05"
    assert result.agent_name == "QPA Validation"
    assert result.status == "pass"
    assert result.validated_qpa == Decimal("1200.00")
    assert result.findings == []
    assert result.rule_version == "payer-qpa-2026.2"
    assert result.validation_scope == "data_quality_only"
    assert result.human_review_required is True
    assert result.evidence_refs == ["doc-1"]
    assert result.evidence_verification.status == "unavailable"


@pytest.mark.parametrize("observation,expected_code", [
    (valid_observation(amount=None), "qpa_value_missing"),
    (valid_observation(amount=Decimal("-0.01")), "qpa_value_invalid"),
    (valid_observation(amount=Decimal("NaN")), "qpa_value_invalid"),
    (valid_observation(amount=Decimal("Infinity")), "qpa_value_invalid"),
    (valid_observation(currency=None), "currency_missing"),
    (valid_observation(source=None), "source_missing"),
    (valid_observation(methodology=None), "methodology_missing"),
    (valid_observation(methodology_version=None), "methodology_version_missing"),
    (valid_observation(evidence_refs=[]), "evidence_reference_missing"),
])
def test_missing_or_invalid_required_values_require_human_review(observation, expected_code):
    result = run_py05(claim_input(observation), config())
    assert expected_code in {finding.code for finding in result.findings}
    assert result.human_review_required is True
    assert result.validated_qpa is None


@pytest.mark.parametrize("observation,expected_code", [
    (valid_observation(source="unlisted"), "source_unsupported"),
    (valid_observation(methodology="unlisted"), "methodology_unsupported"),
    (valid_observation(methodology_version="v0"), "methodology_version_unsupported"),
])
def test_unsupported_metadata_is_a_failure(observation, expected_code):
    result = run_py05(claim_input(observation), config())
    assert result.status == "fail"
    assert expected_code in {finding.code for finding in result.findings}
    assert result.human_review_required is True


def test_currency_mismatch_is_conflict_and_references_are_attached_to_finding():
    result = run_py05(claim_input(valid_observation(currency="CAD")))
    conflict = next(finding for finding in result.findings if finding.code == "currency_conflict")
    assert result.status == "conflict"
    assert conflict.evidence_refs == ["doc-1"]
    assert result.validated_qpa is None


def test_missing_claim_currency_is_unknown_when_comparison_is_required():
    result = run_py05(claim_input(valid_observation(), currency=None))
    assert result.status == "unknown"
    assert "claim_currency_missing" in {finding.code for finding in result.findings}
    assert result.validated_qpa is None


def test_different_qpa_values_conflict_without_selecting_an_amount():
    result = run_py05(claim_input(valid_observation(), valid_observation(amount=Decimal("1300"), evidence_refs=["doc-2"])))
    conflict = next(finding for finding in result.findings if finding.code == "qpa_values_conflict")
    assert result.status == "conflict"
    assert result.validated_qpa is None
    assert conflict.evidence_refs == ["doc-1", "doc-2"]


def test_multiple_observations_with_same_amount_pass_and_deduplicate_refs():
    result = run_py05(claim_input(valid_observation(evidence_refs=["doc-1", "doc-1"]),
                                  valid_observation(evidence_refs=["doc-2"])), config())
    assert result.status == "pass"
    assert result.validated_qpa == Decimal("1200.00")
    assert result.evidence_refs == ["doc-1", "doc-2"]


def test_empty_observations_return_unknown_not_a_calculated_value():
    result = run_py05(claim_input())
    assert result.status == "unknown"
    assert result.validated_qpa is None
    assert result.findings[0].code == "qpa_missing"
    assert result.human_review_required is True


def test_claim_number_required_but_unused_context_is_not_inferred():
    with pytest.raises(ValidationError):
        ClaimContext(claim_number="  ")
    with pytest.raises(ValidationError):
        ClaimContext(service_date=date(2026, 1, 2))

    payload = QPAValidationInput(
        claim=ClaimContext(claim_number="CLM-200"),
        observations=[valid_observation(currency=None)],
    )
    result = run_py05(payload, config(require_currency=False, require_evidence_reference=False))
    assert result.status == "pass"
    assert result.validated_qpa == Decimal("1200.00")


def test_old_output_constructor_remains_compatible():
    result = QPAValidationOutput(status="pass", claim_number="CLM-100", validated_qpa=Decimal("5"))
    assert result.human_review_required is False
    assert result.rule_version == "py05-qpa-v1"
    assert result.evidence_refs == []

    inconclusive = QPAValidationOutput(status="unknown", claim_number="CLM-100")
    assert inconclusive.human_review_required is True
    with pytest.raises(ValidationError):
        QPAValidationOutput(status="fail", claim_number="CLM-100", validated_qpa=Decimal("5"))


def test_langgraph_returns_contract_and_classifies_invalid_input():
    graph = build_py05_graph()
    valid = graph.invoke({"qpa_validation_input": claim_input(valid_observation()), "qpa_validation_config": config()})
    assert valid["qpa_validation_result"]["status"] == "pass"
    assert valid["qpa_validation_result"]["rule_version"] == "py05-qpa-v1"
    assert valid["qpa_validation_result"]["agent_id"] == "PY-05"
    assert "error" not in valid

    invalid = graph.invoke({"qpa_validation_input": {"claim": {"claim_number": " "}}})
    assert invalid["error"] == {
        "category": "validation_error",
        "message": "PY-05 input or configuration failed schema validation.",
    }
    assert invalid["qpa_validation_result"]["status"] == "unknown"
    assert invalid["qpa_validation_result"]["findings"][0]["code"] == "input_invalid"


def test_langgraph_system_errors_are_generic_and_distinguished(monkeypatch):
    def fail_validation(*_args, **_kwargs):
        raise RuntimeError("database password must not be exposed")

    monkeypatch.setattr(py05_graph, "run_py05", fail_validation)
    result = build_py05_graph().invoke({"qpa_validation_input": claim_input(valid_observation())})
    assert result["error"]["category"] == "system_error"
    assert "database password" not in result["error"]["message"]
    assert result["qpa_validation_result"]["human_review_required"] is True
