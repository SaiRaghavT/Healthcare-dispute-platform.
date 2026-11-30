
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.evidence_validator import (
    EvidenceValidationResult,
)

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.service_line_evidence_adapter import (
    adapt_service_line_evidence,
)


# ---------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------

ANALYSIS_ID = str(uuid4())
ANALYSIS_VERSION = 1
SNAPSHOT_HASH = "a" * 64

SERVICE_DATE = "2026-10-15"
TRANSACTION_CONTROL_NUMBER = "000012345"


def _source_reference(
    *,
    scope="SERVICE_LINE",
    artifact_id="artifact-001",
    segment_id="SVC",
    segment_ordinal=10,
    transaction_control_number=TRANSACTION_CONTROL_NUMBER,
):
    return {
        "artifact_id": artifact_id,
        "scope": scope,
        "segment_id": segment_id,
        "segment_ordinal": segment_ordinal,
        "transaction_control_number": transaction_control_number,
    }


def _money_evidence(
    amount="150.00",
    *,
    currency="USD",
    basis="REPORTED",
    source_ref=None,
    formula=None,
    input_evidence_ids=None,
):
    return {
        "amount": amount,
        "currency": currency,
        "basis": basis,
        "formula": formula,
        "input_evidence_ids": input_evidence_ids,
        "source_ref": (
            _source_reference()
            if source_ref is None
            else source_ref
        ),
    }


def _service_line(
    *,
    service_line_id="SL-001",
    procedure_code="99213",
    service_date=SERVICE_DATE,
    allowed_amount="150.00",
    paid_amount="120.00",
    allowed_currency="USD",
    paid_currency="USD",
    allowed_basis="REPORTED",
    allowed_source_ref=None,
    paid_source_ref=None,
    modifiers=None,
):
    line = {
        "service_line_adjudication_id": service_line_id,
        "service_identifier": {
            "procedure_code": procedure_code,
            "modifiers": [] if modifiers is None else modifiers,
        },
        "dates": [
            {
                "qualifier": "472",
                "value": service_date,
            }
        ],
        "payer_reported_allowed_amount": (
            _money_evidence(
                allowed_amount,
                currency=allowed_currency,
                basis=allowed_basis,
                source_ref=allowed_source_ref,
            )
            if allowed_amount is not None
            else None
        ),
        "payer_paid_amount": (
            _money_evidence(
                paid_amount,
                currency=paid_currency,
                source_ref=paid_source_ref,
            )
            if paid_amount is not None
            else None
        ),
        "source_refs": [],
    }

    return line


def _accepted_adjudication(
    *,
    service_lines=None,
    adjudication_id="ADJ-001",
    transaction_id="TXN-001",
    transaction_control_number=TRANSACTION_CONTROL_NUMBER,
    matching_status="MATCHED",
    acceptance_status="ACCEPTED",
    active_for_payment=True,
    lineage_status="VALIDATED",
):
    if service_lines is None:
        service_lines = [_service_line()]

    return {
        "matching": {
            "status": matching_status,
            "acceptance_status": acceptance_status,
        },
        "transaction": {
            "transaction_id": transaction_id,
            "transaction_control_number": transaction_control_number,
        },
        "adjudication": {
            "adjudication_id": adjudication_id,
            "active_for_payment": active_for_payment,
            "lineage_validation": {
                "status": lineage_status,
            },
            "evidence": {
                "service_lines": service_lines,
            },
        },
    }


def _analysis(
    *,
    analysis_id=ANALYSIS_ID,
    analysis_version=ANALYSIS_VERSION,
    source_snapshot_hash=SNAPSHOT_HASH,
    lines=None,
    source_type="STAGED_INTAKE",
    payer_identifier="PAYER-001",
):
    if lines is None:
        lines = [
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": SERVICE_DATE,
                "currency": "USD",
            }
        ]

    return {
        "analysis_id": analysis_id,
        "analysis_version": analysis_version,
        "source_snapshot_hash": source_snapshot_hash,
        "source_snapshot": {
            "source_type": source_type,
            "claim": {
                "payer_organization_id": (
                    payer_identifier
                    if source_type == "STAGED_INTAKE"
                    else None
                ),
                "opposing_organization_id": (
                    payer_identifier
                    if source_type == "CANONICAL_DISPUTE"
                    else None
                ),
            },
            "lines": lines,
        },
    }


def _validation(
    *,
    status="REMITTANCE_VERIFIED",
    is_reliable=True,
    accepted_adjudications=None,
    limitations=(),
    errors=(),
    analysis_id=ANALYSIS_ID,
    analysis_version=ANALYSIS_VERSION,
    source_snapshot_hash=SNAPSHOT_HASH,
):
    if accepted_adjudications is None:
        accepted_adjudications = (
            _accepted_adjudication(),
        )

    return EvidenceValidationResult(
        status=status,
        is_reliable=is_reliable,
        accepted_adjudications=tuple(accepted_adjudications),
        excluded_evidence_count=0,
        limitations=tuple(limitations),
        errors=tuple(errors),
        analysis_id=analysis_id,
        analysis_version=analysis_version,
        source_snapshot_hash=source_snapshot_hash,
    )


# ---------------------------------------------------------------------
# Successful extraction
# ---------------------------------------------------------------------


def test_extracts_verified_service_line_allowed_amount():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(),
    )

    assert result.is_successful
    assert result.evidence_count == 1

    evidence = result.payment_evidence[0]

    assert evidence.line_number == 1
    assert evidence.service_code == "99213"
    assert evidence.actual_allowed_amount == Decimal("150.00")
    assert evidence.actual_paid_amount == Decimal("120.00")
    assert evidence.currency == "USD"
    assert evidence.adjudication_id == "ADJ-001"
    assert evidence.acceptance_status == "ACCEPTED"
    assert evidence.active_for_payment is True
    assert evidence.correction_lineage_status == "VALIDATED"
    assert evidence.is_service_line_level is True


def test_preserves_original_allowed_amount_source_reference():
    original_reference = _source_reference(
        artifact_id="original-artifact",
        segment_id="SVC",
        segment_ordinal=25,
    )

    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(
                allowed_source_ref=original_reference,
            )
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 1

    preserved = result.source_references[0][
        "allowed_amount_source_ref"
    ]

    assert preserved == original_reference
    assert preserved["artifact_id"] == "original-artifact"
    assert preserved["segment_ordinal"] == 25


def test_paid_amount_is_optional_when_allowed_amount_is_valid():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(paid_amount=None),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.is_successful
    assert result.evidence_count == 1
    assert result.payment_evidence[0].actual_allowed_amount == (
        Decimal("150.00")
    )
    assert result.payment_evidence[0].actual_paid_amount is None


def test_supports_canonical_dispute_payer_identifier():
    analysis = _analysis(
        source_type="CANONICAL_DISPUTE",
        payer_identifier="PAYER-CANONICAL",
    )

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 1
    assert result.payment_evidence[0].payer_identifier == (
        "PAYER-CANONICAL"
    )


# ---------------------------------------------------------------------
# Evidence validation gate
# ---------------------------------------------------------------------


def test_rejects_source_only_evidence():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(
            status="SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
            is_reliable=True,
            accepted_adjudications=(),
        ),
    )

    assert result.evidence_count == 0
    assert result.errors
    assert any(
        "REMITTANCE_VERIFIED" in error
        for error in result.errors
    )


def test_rejects_unreliable_remittance_evidence():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(
            status="NOT_RELIABLE_INCOMPLETE",
            is_reliable=False,
            accepted_adjudications=(),
        ),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_invalid_validation_result_type():
    result = adapt_service_line_evidence(
        _analysis(),
        {"status": "REMITTANCE_VERIFIED"},
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_analysis_id_provenance_mismatch():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(analysis_id=str(uuid4())),
    )

    assert result.evidence_count == 0
    assert any(
        "provenance" in error.lower()
        for error in result.errors
    )


def test_rejects_analysis_version_provenance_mismatch():
    result = adapt_service_line_evidence(
        _analysis(analysis_version=2),
        _validation(analysis_version=1),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_snapshot_hash_provenance_mismatch():
    result = adapt_service_line_evidence(
        _analysis(source_snapshot_hash="b" * 64),
        _validation(source_snapshot_hash=SNAPSHOT_HASH),
    )

    assert result.evidence_count == 0
    assert result.errors


@pytest.mark.parametrize(
    "invalid_analysis_id",
    [
        None,
        "",
        "not-a-uuid",
    ],
)
def test_rejects_invalid_analysis_id(invalid_analysis_id):
    result = adapt_service_line_evidence(
        _analysis(analysis_id=invalid_analysis_id),
        _validation(analysis_id=str(invalid_analysis_id)),
    )

    assert result.evidence_count == 0
    assert result.errors


@pytest.mark.parametrize(
    "invalid_version",
    [
        None,
        0,
        -1,
        True,
        "1",
    ],
)
def test_rejects_invalid_analysis_version(invalid_version):
    result = adapt_service_line_evidence(
        _analysis(analysis_version=invalid_version),
        _validation(analysis_version=invalid_version),
    )

    assert result.evidence_count == 0
    assert result.errors


@pytest.mark.parametrize(
    "invalid_hash",
    [
        None,
        "",
        "abc",
        "g" * 64,
        "A" * 63,
    ],
)
def test_rejects_invalid_snapshot_hash(invalid_hash):
    result = adapt_service_line_evidence(
        _analysis(source_snapshot_hash=invalid_hash),
        _validation(source_snapshot_hash=invalid_hash),
    )

    assert result.evidence_count == 0
    assert result.errors


# ---------------------------------------------------------------------
# Accepted adjudication checks
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"matching_status": "UNMATCHED"},
        {"acceptance_status": "REJECTED"},
        {"active_for_payment": False},
        {"lineage_status": "REVIEW_REQUIRED"},
    ],
)
def test_rejects_invalid_adjudication(overrides):
    adjudication = _accepted_adjudication(**overrides)

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations or result.errors


def test_does_not_use_excluded_evidence():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(
            accepted_adjudications=(),
            limitations=("One excluded adjudication was retained.",),
        ),
    )

    assert result.evidence_count == 0
    assert result.payment_evidence == ()


# ---------------------------------------------------------------------
# Service-line matching
# ---------------------------------------------------------------------


def test_rejects_service_date_mismatch():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(service_date="2026-10-16"),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_service_code_mismatch():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(procedure_code="99214"),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_ambiguous_source_line_match():
    analysis = _analysis(
        lines=[
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": SERVICE_DATE,
                "currency": "USD",
            },
            {
                "line_number": 2,
                "service_code": "99213",
                "service_date": SERVICE_DATE,
                "currency": "USD",
            },
        ]
    )

    adjudication = _accepted_adjudication()

    result = adapt_service_line_evidence(
        analysis,
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert any(
        "AMBIGUOUS_SERVICE_LINE_MATCH" in limitation
        for limitation in result.limitations
    )


def test_rejects_multiple_accepted_records_for_same_source_line():
    first = _accepted_adjudication(
        adjudication_id="ADJ-001",
        service_lines=[
            _service_line(service_line_id="SL-001"),
        ],
    )

    second = _accepted_adjudication(
        adjudication_id="ADJ-002",
        service_lines=[
            _service_line(service_line_id="SL-002"),
        ],
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(
            accepted_adjudications=[first, second],
        ),
    )

    assert result.evidence_count == 0
    assert any(
        "multiple accepted" in limitation.lower()
        for limitation in result.limitations
    )


# ---------------------------------------------------------------------
# Monetary evidence validation
# ---------------------------------------------------------------------


def test_rejects_missing_allowed_amount():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(allowed_amount=None),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


@pytest.mark.parametrize(
    "invalid_amount",
    [
        "not-a-number",
        "-10.00",
        float("150.00"),
        True,
        "NaN",
        "Infinity",
    ],
)
def test_rejects_invalid_allowed_amount(invalid_amount):
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(allowed_amount=invalid_amount),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_derived_allowed_amount():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(allowed_basis="DERIVED"),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_claim_level_allowed_amount_reference():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(
                allowed_source_ref=_source_reference(
                    scope="CLAIM",
                ),
            )
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_wrong_transaction_source_reference():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(
                allowed_source_ref=_source_reference(
                    transaction_control_number="WRONG-CONTROL",
                ),
            )
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_missing_source_reference():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(
                allowed_source_ref={},
            )
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_currency_mismatch():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(allowed_currency="EUR"),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_paid_allowed_currency_mismatch():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(
                allowed_currency="USD",
                paid_currency="EUR",
            )
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert result.limitations


def test_rejects_service_line_modifiers():
    adjudication = _accepted_adjudication(
        service_lines=[
            _service_line(modifiers=["25"]),
        ]
    )

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(accepted_adjudications=[adjudication]),
    )

    assert result.evidence_count == 0
    assert any(
        "modifiers" in limitation.lower()
        for limitation in result.limitations
    )


# ---------------------------------------------------------------------
# Invalid source snapshot
# ---------------------------------------------------------------------


def test_rejects_missing_source_snapshot():
    analysis = _analysis()
    analysis["source_snapshot"] = None

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_missing_source_lines():
    analysis = _analysis()
    analysis["source_snapshot"]["lines"] = None

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_duplicate_source_line_numbers():
    analysis = _analysis(
        lines=[
            {
                "line_number": 1,
                "service_code": "99213",
                "service_date": SERVICE_DATE,
                "currency": "USD",
            },
            {
                "line_number": 1,
                "service_code": "99214",
                "service_date": SERVICE_DATE,
                "currency": "USD",
            },
        ]
    )

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_unsupported_source_type():
    analysis = _analysis(source_type="UNKNOWN")

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 0
    assert result.errors


def test_rejects_missing_payer_identifier():
    analysis = _analysis(payer_identifier=None)

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 0
    assert result.errors


# ---------------------------------------------------------------------
# Limitations and result contract
# ---------------------------------------------------------------------


def test_carries_forward_evidence_validator_limitations():
    limitation = "A02 reported an excluded historical adjudication."

    result = adapt_service_line_evidence(
        _analysis(),
        _validation(limitations=(limitation,)),
    )

    assert limitation in result.limitations


def test_result_contains_immutable_tuples():
    result = adapt_service_line_evidence(
        _analysis(),
        _validation(),
    )

    assert isinstance(result.payment_evidence, tuple)
    assert isinstance(result.source_references, tuple)
    assert isinstance(result.limitations, tuple)
    assert isinstance(result.errors, tuple)


def test_does_not_use_claim_level_financial_totals_as_line_evidence():
    analysis = _analysis()

    # These are deliberately unrelated to the service-line amount.
    analysis["total_allowed_header"] = Decimal("999999.00")
    analysis["allowed_amount_effective"] = Decimal("888888.00")

    result = adapt_service_line_evidence(
        analysis,
        _validation(),
    )

    assert result.evidence_count == 1
    assert result.payment_evidence[0].actual_allowed_amount == (
        Decimal("150.00")
    )


def test_accepts_omitted_472_date_across_multiple_claims_when_unique_source_line_has_date():
    """When X12 SVC omits DTM*472, unique CPT lines with verified A02 dates resolve."""
    for idx, (code, amt_allowed, amt_paid) in enumerate(
        [("80053", "116.00", "92.80"), ("99223", "520.00", "416.00")], start=1
    ):
        analysis = _analysis(
            lines=[
                {
                    "line_number": 1,
                    "service_code": code,
                    "service_date": SERVICE_DATE,
                    "currency": "USD",
                }
            ]
        )
        svc_line = _service_line(
            procedure_code=code,
            allowed_amount=amt_allowed,
            paid_amount=amt_paid,
        )
        svc_line["service_line_adjudication_id"] = f"svc-no-date-{idx}"
        svc_line["dates"] = []
        adj = _accepted_adjudication(service_lines=[svc_line])

        result = adapt_service_line_evidence(
            analysis,
            _validation(accepted_adjudications=[adj]),
        )

        assert result.evidence_count == 1
        assert result.payment_evidence[0].service_code == code
        assert result.payment_evidence[0].service_date == date.fromisoformat(SERVICE_DATE)
        assert result.payment_evidence[0].actual_allowed_amount == Decimal(amt_allowed)


def test_rejects_omitted_472_date_when_duplicate_procedure_codes_on_claim():
    """Duplicate CPT lines on the same claim cannot be disambiguated without DTM*472."""
    analysis = _analysis(
        lines=[
            {"line_number": 1, "service_code": "99213", "service_date": SERVICE_DATE, "currency": "USD"},
            {"line_number": 2, "service_code": "99213", "service_date": SERVICE_DATE, "currency": "USD"},
        ]
    )
    svc_line = _service_line(procedure_code="99213")
    svc_line["dates"] = []
    adj = _accepted_adjudication(service_lines=[svc_line])

    result = adapt_service_line_evidence(
        analysis,
        _validation(accepted_adjudications=[adj]),
    )

    assert result.evidence_count == 0
    assert any("AMBIGUOUS_SERVICE_LINE_MATCH" in lim for lim in result.limitations)


def test_rejects_omitted_472_date_when_source_line_also_lacks_service_date():
    """If both remittance DTM*472 and A02 source service_date are missing, reject."""
    analysis = _analysis(
        lines=[
            {"line_number": 1, "service_code": "99213", "service_date": None, "currency": "USD"},
        ]
    )
    svc_line = _service_line(procedure_code="99213")
    svc_line["dates"] = []
    adj = _accepted_adjudication(service_lines=[svc_line])

    result = adapt_service_line_evidence(
        analysis,
        _validation(accepted_adjudications=[adj]),
    )

    assert result.evidence_count == 0
    assert result.errors
