from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    _build_analysis_details,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    serialize_claim_analysis,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_orchestrator import (
    _financial_warning_messages,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.schemas.warnings import (
    AnalysisWarning,
    build_a02_typed_warnings,
    deduplicate_typed_warnings,
    make_typed_warnings,
)


def test_warning_codes_are_stable_and_deduplicate_by_evidence_identity():
    warning_a = make_typed_warnings(
        ["Claim-record comparison residual: $123.45", "Claim-record comparison residual: $999.00"],
        category="CLAIM_RECORD_ADJUSTMENT_COMPARISON",
        evidence_source="A01 claim_adjustment records",
    )
    warning_b = make_typed_warnings(
        ["Claim-record comparison residual: $123.45"],
        category="CLAIM_RECORD_ADJUSTMENT_COMPARISON",
        evidence_source="A01 claim_adjustment records",
    )
    warning_other_source = make_typed_warnings(
        ["Claim-record comparison residual: $123.45"],
        category="CLAIM_RECORD_ADJUSTMENT_COMPARISON",
        evidence_source="accepted remittance CAS",
    )

    deduped = deduplicate_typed_warnings(
        [warning_a[0], warning_b[0], warning_other_source[0]]
    )

    assert len(warning_a) == 1
    assert warning_a[0].code == warning_b[0].code
    assert len(deduped) == 2
    assert deduped[0].category == "CLAIM_RECORD_ADJUSTMENT_COMPARISON"
    assert deduped[1].evidence_source == "accepted remittance CAS"


def test_a02_warning_categories_follow_evidence_producer_for_synthetic_claims():
    warnings = build_a02_typed_warnings(
        claim_record_adjustment_messages=[
            "Claim-record comparison residual: $143.20 for synthetic SYN-301."
        ],
        # No accepted remittance means there is no CAS warning to infer.
        accepted_remittance_messages=[],
        segmentation_messages=["POS_CONFLICT: POS 11 and 22 for SYN-301."],
        anomaly_messages=["Payer cohort insufficient; fell back to procedure cohort."],
    )
    by_category = {warning.category: warning for warning in warnings}
    assert by_category["CLAIM_RECORD_ADJUSTMENT_COMPARISON"].evidence_source == "A01 claim_adjustment records"
    assert "REMITTANCE_RECONCILIATION" not in by_category
    assert by_category["SEGMENTATION_LIMITATIONS"].evidence_source == "service-code taxonomy and POS input"
    assert by_category["ANOMALY_DETECTION_LIMITATIONS"].evidence_source == "MAD cohorts and CMS PUF benchmark"

    cas_warnings = build_a02_typed_warnings(
        accepted_remittance_messages=[
            "Accepted remittance CAS is missing for synthetic SYN-302.",
            "Accepted CAS discrepancy is $87.00 for synthetic SYN-302.",
        ]
    )
    assert len(cas_warnings) == 2
    assert all(w.category == "REMITTANCE_RECONCILIATION" for w in cas_warnings)


def test_typed_warning_fields_survive_details_persistence_and_api_hydration(monkeypatch):
    warning = AnalysisWarning(
        code="REMITTANCE_RECONCILIATION:accepted_cas_gap",
        category="REMITTANCE_RECONCILIATION",
        severity="ERROR",
        affected_metric="claim_paid_amount",
        evidence_source="accepted remittance CAS",
        explanation="Accepted CAS values do not reconcile for synthetic claim SYN-209.",
        financial_impact="$87.00 unreconciled",
        recommended_action="Review the accepted remittance evidence.",
    )
    details = _build_analysis_details(
        None, None, None, None, None,
        {"structured_warnings": [warning.model_dump(mode="json")]},
        analysis_version=3,
    )

    # Hydration delegates unrelated result payloads to their own helpers.
    import backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries as queries
    monkeypatch.setattr(queries, "_hydrate_financial", lambda *_: None)
    monkeypatch.setattr(queries, "_hydrate_consistency", lambda *_: None)
    monkeypatch.setattr(queries, "_hydrate_remittance", lambda *_: None)
    monkeypatch.setattr(queries, "_hydrate_segmentation", lambda *_: None)
    monkeypatch.setattr(queries, "_hydrate_anomaly", lambda *_: None)
    source_id = uuid4()
    row = SimpleNamespace(
        intake_id=source_id,
        dispute_claim_id=None,
        analysis_id=uuid4(),
        dispute_id=None,
        analysis_version=3,
        is_latest=True,
        analysis_status="COMPLETED",
        source_snapshot_hash="synthetic-hash",
        currency_consistent=True,
        analysis_details=details,
        lines=[],
        created_at=datetime.now(timezone.utc),
    )

    response = serialize_claim_analysis(row)

    assert len(response.structured_warnings) == 1
    hydrated = response.structured_warnings[0]
    assert hydrated.model_dump() == warning.model_dump()


def test_line_financial_warnings_are_typed_and_equivalent_claim_warnings_deduplicate():
    scenarios = [
        (
            ClaimFinancialInput(
                claim_id="SYN-FIN-OVERPAY",
                billed_amount="100.00",
                paid_amount="150.00",
                lines=[LineFinancialInput(line_number=1, billed_amount="100.00", paid_amount="150.00")],
            ),
            "Paid amount",
        ),
        (
            ClaimFinancialInput(
                claim_id="SYN-FIN-NEG-DISALLOWED",
                billed_amount="100.00",
                allowed_amount="120.00",
                lines=[LineFinancialInput(line_number=1, billed_amount="100.00", allowed_amount="120.00")],
            ),
            "Allowed amount",
        ),
        (
            ClaimFinancialInput(
                claim_id="SYN-FIN-ZERO-DENOM",
                billed_amount="0.00",
                allowed_amount="0.00",
                paid_amount="0.00",
                lines=[LineFinancialInput(
                    line_number=1,
                    billed_amount="0.00",
                    allowed_amount="0.00",
                    paid_amount="0.00",
                )],
            ),
            "zero billed amount",
        ),
    ]

    for claim, expected_text in scenarios:
        financial = calculate_claim_financials(claim)
        messages = _financial_warning_messages(financial, SimpleNamespace(issues=[]))
        assert any(expected_text in message.explanation for message in messages)
        warnings = build_a02_typed_warnings(financial_messages=messages)
        matching = [warning for warning in warnings if expected_text.lower() in warning.explanation.lower()]
        # The existing message-derived identity collapses the same issue reported
        # at line and claim scope while preserving its established evidence source.
        assert len(matching) == 1
        assert matching[0].category == "FINANCIAL_DATA_COMPLETENESS"
        assert matching[0].evidence_source == "A02 financial calculation and consistency check"
        assert matching[0].severity == "WARNING"
        assert matching[0].recommended_action

    zero_claim = calculate_claim_financials(scenarios[2][0])
    zero_messages = _financial_warning_messages(zero_claim, SimpleNamespace(issues=[]))
    zero_warnings = build_a02_typed_warnings(financial_messages=zero_messages)
    assert sum("zero allowed amount" in warning.explanation.lower() for warning in zero_warnings) == 1


def test_warning_identity_preserves_line_scope_source_and_metadata():
    from backend.app.modules.provider_preidr.schemas.warnings import WarningEvidence

    warnings = build_a02_typed_warnings(financial_messages=[
        WarningEvidence(
            explanation="OVERPAYMENT: Line 1: Paid amount exceeds billed amount.",
            code="OVERPAYMENT",
            scope="SERVICE_LINE",
            line_number=1,
            evidence_identity="SERVICE_LINE:1:OVERPAYMENT",
        ),
        WarningEvidence(
            explanation="OVERPAYMENT: Line 2: Paid amount exceeds billed amount.",
            code="OVERPAYMENT",
            scope="SERVICE_LINE",
            line_number=2,
            evidence_identity="SERVICE_LINE:2:OVERPAYMENT",
        ),
    ])
    assert len(warnings) == 2
    assert [warning.line_number for warning in warnings] == [1, 2]
    assert all(warning.scope == "SERVICE_LINE" for warning in warnings)
    assert all(warning.category == "FINANCIAL_DATA_COMPLETENESS" for warning in warnings)
    assert all(warning.evidence_source == "A02 financial calculation and consistency check" for warning in warnings)
    assert all(warning.severity == "WARNING" and warning.recommended_action for warning in warnings)


def test_warning_type_code_is_stable_across_explanation_rewording_and_scopes():
    from backend.app.modules.provider_preidr.schemas.warnings import warning_code

    code_a = warning_code(
        "FINANCIAL_DATA_COMPLETENESS",
        "OVERPAYMENT: Line 1: Paid amount ($150) exceeds billed amount ($100); net exposure is zero",
    )
    code_b = warning_code(
        "FINANCIAL_DATA_COMPLETENESS",
        "OVERPAYMENT: Line 1: Payment was greater than charges; net exposure is zero",
    )
    assert code_a == code_b == "FINANCIAL_DATA_COMPLETENESS:OVERPAYMENT"


def test_single_line_equivalent_claim_and_line_warning_share_identity_only_when_amounts_match():
    claim = ClaimFinancialInput(
        claim_id="SYN-FIN-EQUIVALENT",
        billed_amount="100.00",
        paid_amount="150.00",
        lines=[LineFinancialInput(line_number=1, billed_amount="100.00", paid_amount="150.00")],
    )
    financial = calculate_claim_financials(claim)
    warnings = build_a02_typed_warnings(
        financial_messages=_financial_warning_messages(financial, SimpleNamespace(issues=[]))
    )
    overpayments = [warning for warning in warnings if warning.code.endswith(":OVERPAYMENT")]
    assert len(overpayments) == 1
    assert overpayments[0].scope == "CLAIM_AND_LINE"
    assert overpayments[0].line_number == 1
    assert set(overpayments[0].legacy_identity_keys) == {
        "FINANCIAL_DATA_COMPLETENESS:OVERPAYMENT:CLAIM:",
        "FINANCIAL_DATA_COMPLETENESS:OVERPAYMENT:SERVICE_LINE:1",
    }


def test_same_warning_type_different_evidence_sources_remain_distinct():
    from backend.app.modules.provider_preidr.schemas.warnings import WarningEvidence

    built = build_a02_typed_warnings(
        financial_messages=[WarningEvidence(
            explanation="OVERPAYMENT: Line 1: Paid amount exceeds billed amount.",
            code="OVERPAYMENT",
            scope="SERVICE_LINE",
            line_number=1,
            evidence_identity="SERVICE_LINE:1:OVERPAYMENT",
        )],
        accepted_remittance_messages=["OVERPAYMENT: Accepted remittance paid amount exceeds billed amount."],
    )
    assert len(built) == 2
    assert len({warning.evidence_source for warning in built}) == 2


def test_same_warning_type_at_distinct_scopes_remains_distinct_without_equivalence_evidence():
    from backend.app.modules.provider_preidr.schemas.warnings import WarningEvidence

    built = build_a02_typed_warnings(financial_messages=[
        WarningEvidence(
            explanation="OVERPAYMENT: Claim-level payment exceeds billed total.",
            code="OVERPAYMENT",
            scope="CLAIM",
        ),
        WarningEvidence(
            explanation="OVERPAYMENT: Line 1: Payment exceeds billed amount.",
            code="OVERPAYMENT",
            scope="SERVICE_LINE",
            line_number=1,
        ),
    ])
    assert len(built) == 2
    assert {warning.scope for warning in built} == {"CLAIM", "SERVICE_LINE"}
