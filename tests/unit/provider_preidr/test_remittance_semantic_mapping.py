from decimal import Decimal

import pytest

from backend.app.modules.provider_preidr.services.remittance.remittance_semantic_mapping import (
    X12SemanticMappingError,
    project_835_transaction,
)
from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import (
    X12Segment,
    X12Transaction,
)


def transaction(*segments):
    parsed = tuple(
        X12Segment(
            ordinal=index,
            segment_id=segment_id,
            elements=tuple(elements),
            raw_segment=segment_id + "*" + "*".join(elements),
        )
        for index, (segment_id, *elements) in enumerate(segments, start=1)
    )
    return X12Transaction("0001", "835", "005010X221A1", parsed)


def test_clp_scopes_multiple_svc_and_cas_without_losing_occurrence_identity():
    projected = project_835_transaction(
        transaction(
            ("ST", "835", "0001"),
            ("CLP", "PAT-1", "1", "200.00", "120.00", "30.00", "CI", "PAY-1"),
            ("CAS", "CO", "45", "50.00", "1"),
            ("SVC", "HC:99213:25", "100.00", "60.00", "", "1"),
            ("CAS", "PR", "1", "20.00", "", "2", "10.00", "1"),
            ("SVC", "HC:99213:25", "100.00", "60.00", "", "1"),
            ("CAS", "PI", "97", "5.00"),
            ("CLP", "PAT-2", "22", "80.00", "-80.00", "0.00", "CI", "PAY-2"),
            ("PLB", "NPI-1", "20260131", "WO:REF-1", "-4.00"),
            ("SE", "10", "0001"),
        )
    )

    assert len(projected.claims) == 2
    first, second = projected.claims
    assert first.occurrence_id != second.occurrence_id
    assert first.payer_claim_control_number == "PAY-1"
    assert first.claim_adjustments[0].scope == "CLAIM"
    assert first.claim_adjustments[0].classification == "CONTRACTUAL_OBLIGATION"
    assert [line.service_ordinal for line in first.service_lines] == [1, 2]
    assert [line.procedure_code for line in first.service_lines] == ["99213", "99213"]
    assert first.service_lines[0].modifiers == ("25",)
    assert first.service_lines[0].adjustments[0].classification == "PATIENT_RESPONSIBILITY"
    assert first.service_lines[0].adjustments[1].classification == "PATIENT_RESPONSIBILITY"
    assert first.service_lines[1].adjustments[0].classification == "PAYER_INITIATED_REDUCTION"
    # CLP05 and PR CAS remain distinct evidence; this projection never totals them.
    assert first.patient_responsibility == Decimal("30.00")
    assert sum((a.amount for line in first.service_lines for a in line.adjustments if a.group_code == "PR"), Decimal("0")) == Decimal("30.00")
    assert first.patient_responsibility_raw == "30.00"
    assert first.mapping_status == projected.mapping_status == "UNVERIFIED"
    # Status 22 is preserved as raw CLP02; no reversal edge is inferred.
    assert second.claim_status_code == "22"
    assert projected.provider_adjustment_segments[0].segment_id == "PLB"
    assert projected.provider_adjustment_segments[0] not in first.source_segments


@pytest.mark.parametrize(
    "segments",
    [
        (("CLP", "P", "1", "bad", "0"),),
        (("SVC", "HC:99213", "1.00", "1.00"),),
        (("CLP", "P", "1", "1.00", "0.00"), ("SVC", "HC:99213", "oops", "1.00")),
        (("CLP", "P", "1", "1.00", "0.00"), ("CAS", "PR", "1", "bad")),
        (("CLP", "P", "1", "1.00", "0.00"), ("CAS", "PR", "1")),
    ],
)
def test_malformed_required_fields_and_adjustment_triplets_are_rejected(segments):
    with pytest.raises(X12SemanticMappingError):
        project_835_transaction(transaction(*segments))


def test_unknown_cas_group_stays_unsupported_and_projection_never_becomes_verified():
    projected = project_835_transaction(
        transaction(
            ("CLP", "PAT", "1", "10.00", "8.00"),
            ("CAS", "ZZ", "999", "2.00"),
        )
    )
    adjustment = projected.claims[0].claim_adjustments[0]
    assert adjustment.classification == "UNSUPPORTED"
    assert adjustment.mapping_status == "UNVERIFIED"
    assert projected.mapping_version.endswith("unverified")
    assert projected.mapping_status == "UNVERIFIED"


def test_clp_patient_amount_is_not_derived_from_pr_adjustment_or_used_as_a_total():
    projected = project_835_transaction(
        transaction(
            ("CLP", "PAT", "1", "100.00", "70.00", "15.00"),
            ("CAS", "PR", "1", "10.00"),
        )
    )
    claim = projected.claims[0]
    assert claim.patient_responsibility == Decimal("15.00")
    assert [item.amount for item in claim.claim_adjustments] == [Decimal("10.00")]
    assert not hasattr(claim, "payer_reported_allowed_amount")
