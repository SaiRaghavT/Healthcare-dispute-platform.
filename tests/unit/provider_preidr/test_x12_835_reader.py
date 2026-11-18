import pytest

from backend.app.modules.provider_preidr.services.remittance.x12_835_reader import (
    X12ParseError,
    parse_x12_835_interchange,
    parse_x12_interchange,
)


def _isa(element: str = "*", component: str = ":", segment: str = "~") -> str:
    fields = [
        "00", "".ljust(10), "00", "".ljust(10), "ZZ", "SENDER".ljust(15),
        "ZZ", "RECEIVER".ljust(15), "260101", "1200", "^", "00501",
        "000000001", "0", "T", component,
    ]
    return "ISA" + element + element.join(fields) + segment


def _transaction(control: str = "0001", transaction_type: str = "835") -> str:
    body = [
        f"ST*{transaction_type}*{control}*005010X221A1",
        "BPR*I*0*C*CHK",
        "TRN*1*TRACE-1",
        "CLP*CLAIM-1*1*100.00*0.00",
        "SVC*HC:99213*100.00*0.00",
        "SE*6*" + control,
    ]
    return "~".join(body) + "~"


def _interchange(*transactions: str, group_control: str = "1") -> str:
    group = (
        f"GS*HP*SENDER*RECEIVER*20260101*1200*{group_control}*X*005010X221A1~"
        + "".join(transactions)
        + f"GE*{len(transactions)}*{group_control}~"
    )
    return _isa() + group + "IEA*1*000000001~"


def test_parses_835_envelope_and_preserves_segments_in_order():
    interchange = parse_x12_835_interchange(_interchange(_transaction()))
    assert interchange.interchange_control_number == "000000001"
    assert len(interchange.functional_groups) == 1
    transaction = interchange.functional_groups[0].transactions[0]
    assert transaction.transaction_control_number == "0001"
    assert [segment.segment_id for segment in transaction.segments] == [
        "ST", "BPR", "TRN", "CLP", "SVC", "SE"
    ]
    assert transaction.segments[3].element(1) == "CLAIM-1"
    assert interchange.segments[3].segment_id == "BPR"


def test_supports_multiple_transaction_sets_and_groups_without_interpreting_them():
    first = _transaction("0001")
    second = _transaction("0002").replace("TRACE-1", "TRACE-2")
    multi_transaction = parse_x12_835_interchange(_interchange(first, second))
    assert len(multi_transaction.functional_groups[0].transactions) == 2
    assert multi_transaction.functional_groups[0].transactions[1].segments[2].element(2) == "TRACE-2"

    second_group = (
        "GS*HP*SENDER*RECEIVER*20260101*1200*2*X*005010X221A1~"
        + _transaction("0003")
        + "GE*1*2~"
    )
    source = _interchange(first).replace(
        "IEA*1*000000001~", second_group + "IEA*2*000000001~"
    )
    multi_group = parse_x12_835_interchange(source)
    assert [group.group_control_number for group in multi_group.functional_groups] == ["1", "2"]


def test_supports_line_breaks_and_delimiters_from_isa():
    source = _interchange(_transaction()).replace("~", "~\r\n")
    parsed = parse_x12_835_interchange(source)
    assert parsed.functional_groups[0].transactions[0].segments[1].segment_id == "BPR"

    alternate = _interchange(_transaction()).replace("*", "|").replace("~", "!").replace(":", "?")
    parsed_alt = parse_x12_835_interchange(alternate)
    assert parsed_alt.delimiters.element == "|"
    assert parsed_alt.delimiters.segment == "!"
    assert parsed_alt.functional_groups[0].transactions[0].segments[4].element(1) == "HC?99213"


def test_unknown_segments_are_retained_as_opaque_source_evidence():
    tx = _transaction().replace("TRN*1*TRACE-1~", "ZZZ*OPAQUE*VALUE~TRN*1*TRACE-1~").replace("SE*6*0001~", "SE*7*0001~")
    parsed = parse_x12_835_interchange(_interchange(tx))
    segments = parsed.functional_groups[0].transactions[0].segments
    assert segments[2].segment_id == "ZZZ"
    assert segments[2].elements == ("OPAQUE", "VALUE")
    assert segments[2].raw_segment == "ZZZ*OPAQUE*VALUE"


@pytest.mark.parametrize(
    "source, message",
    [
        (_isa()[:-1], "shorter than 106"),
        (_isa().replace("*", "~", 1), "delimiters must be distinct"),
        (_interchange(_transaction()).replace("SE*6*0001~", "SE*5*0001~"), "count mismatch"),
        (_interchange(_transaction()).replace("SE*6*0001~", "SE*6*0099~"), "control numbers differ"),
        (_interchange(_transaction()).replace("GE*1*1~", "GE*2*1~"), "GE transaction count"),
        (_interchange(_transaction()).replace("IEA*1*000000001~", "IEA*2*000000001~"), "IEA group count"),
        (_interchange(_transaction()).replace("IEA*1*000000001~", "IEA*1*000000002~"), "ISA/IEA"),
    ],
)
def test_rejects_truncated_invalid_delimiters_and_control_count_mismatches(source, message):
    with pytest.raises(X12ParseError, match=message):
        parse_x12_835_interchange(source)


def test_rejects_duplicate_envelopes_and_segments_outside_transactions():
    valid = _interchange(_transaction())
    with pytest.raises(X12ParseError, match="exactly one ISA"):
        parse_x12_interchange(valid.replace("GS*", _isa() + "GS*"))
    with pytest.raises(X12ParseError, match="exactly one IEA"):
        parse_x12_interchange(valid + "IEA*1*000000001~")
    with pytest.raises(X12ParseError, match="outside an ST/SE"):
        parse_x12_interchange(valid.replace("GS*", "GS*").replace("ST*", "BPR*I*0*C*CHK~ST*", 1))


def test_835_entry_point_rejects_other_transaction_types():
    with pytest.raises(X12ParseError, match="non-835"):
        parse_x12_835_interchange(_interchange(_transaction(transaction_type="837")))


def test_parser_is_structural_and_does_not_claim_semantic_mapping():
    parsed = parse_x12_835_interchange(_interchange(_transaction()))
    assert parsed.functional_groups[0].transactions[0].segments[1].segment_id == "BPR"
    # BPR/CLP/CAS/SVC/PLB contents remain uninterpreted raw elements here.
    assert parsed.functional_groups[0].transactions[0].segments[1].elements[0] == "I"
