
"""Structural X12 835 reader.

This module performs lexical parsing only. It does not assign 835 loop
semantics, interpret monetary elements, or infer correction relationships.

Guide-dependent semantic mapping belongs in the next parser layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


class X12ParseError(ValueError):
    """Raised when an X12 interchange is structurally malformed."""


@dataclass(frozen=True, slots=True)
class X12Delimiters:
    element: str
    component: str
    segment: str
    repetition: str | None = None


@dataclass(frozen=True, slots=True)
class X12Segment:
    ordinal: int
    segment_id: str
    elements: tuple[str, ...]
    raw_segment: str

    def element(self, position: int) -> str | None:
        """Return a 1-based X12 element position."""
        if position < 1:
            raise ValueError("Element positions are 1-based")
        index = position - 1
        return self.elements[index] if index < len(self.elements) else None


@dataclass(frozen=True, slots=True)
class X12Transaction:
    transaction_control_number: str
    transaction_type: str
    implementation_version: str | None
    segments: tuple[X12Segment, ...]


@dataclass(frozen=True, slots=True)
class X12FunctionalGroup:
    functional_identifier_code: str
    group_control_number: str
    version: str
    transactions: tuple[X12Transaction, ...]


@dataclass(frozen=True, slots=True)
class X12Interchange:
    delimiters: X12Delimiters
    interchange_control_number: str
    functional_groups: tuple[X12FunctionalGroup, ...]
    segments: tuple[X12Segment, ...]


def _detect_delimiters(content: str) -> X12Delimiters:
    """Detect delimiters from the fixed-width ISA header."""
    if not content.startswith("ISA"):
        raise X12ParseError("X12 interchange must begin with ISA")

    # ISA is fixed-width. The element separator is at offset 3,
    # component separator at offset 104, and segment terminator
    # at offset 105 (zero-based offsets).
    if len(content) < 106:
        raise X12ParseError("ISA header is shorter than 106 characters")

    element = content[3]
    component = content[104]
    segment = content[105]

    if len({element, component, segment}) != 3:
        raise X12ParseError("ISA delimiters must be distinct")

    # ISA11 is the repetition separator in 00501.
    repetition = content[82] if len(content) > 82 else None

    if repetition in {element, component, segment}:
        raise X12ParseError("Invalid repetition separator")

    return X12Delimiters(
        element=element,
        component=component,
        segment=segment,
        repetition=repetition,
    )


def _split_segments(
    content: str,
    delimiters: X12Delimiters,
) -> list[str]:
    """Split interchange into raw segments without losing element text."""
    raw_segments = content.split(delimiters.segment)

    # Permit whitespace after the final terminator, but do not silently
    # discard non-whitespace trailing data.
    if raw_segments and raw_segments[-1].strip():
        raise X12ParseError(
            "Interchange contains data after the final segment terminator"
        )

    return [segment for segment in raw_segments if segment]


def _parse_segments(
    raw_segments: Sequence[str],
    delimiters: X12Delimiters,
) -> tuple[X12Segment, ...]:
    parsed: list[X12Segment] = []

    for ordinal, raw in enumerate(raw_segments, start=1):
        if not raw:
            continue

        parts = raw.split(delimiters.element)
        segment_id = parts[0].strip()

        if not segment_id or len(segment_id) > 3:
            raise X12ParseError(
                f"Invalid segment identifier at ordinal {ordinal}"
            )

        parsed.append(
            X12Segment(
                ordinal=ordinal,
                segment_id=segment_id,
                elements=tuple(parts[1:]),
                raw_segment=raw,
            )
        )

    return tuple(parsed)


def _required_element(segment: X12Segment, position: int) -> str:
    value = segment.element(position)
    if value is None or not value.strip():
        raise X12ParseError(
            f"{segment.segment_id} element {position} is required"
        )
    return value.strip()


def _validate_element_count(segment: X12Segment, expected: int) -> None:
    if len(segment.elements) != expected:
        raise X12ParseError(
            f"{segment.segment_id} must contain exactly {expected} data elements"
        )


def _validate_envelope(
    segments: tuple[X12Segment, ...],
) -> tuple[str, tuple[X12FunctionalGroup, ...]]:
    """Validate ISA/GS/ST/SE/GE/IEA structural control relationships.

    This is structural validation, not complete HIPAA 835 semantic
    validation. Segment usage and loop semantics must be checked against
    the applicable implementation guide.
    """
    if not segments or segments[0].segment_id != "ISA":
        raise X12ParseError("ISA must be the first segment")

    if segments[-1].segment_id != "IEA":
        raise X12ParseError("IEA must be the final segment")
    if sum(segment.segment_id == "ISA" for segment in segments) != 1:
        raise X12ParseError("Interchange must contain exactly one ISA segment")
    if sum(segment.segment_id == "IEA" for segment in segments) != 1:
        raise X12ParseError("Interchange must contain exactly one IEA segment")

    isa = segments[0]
    _validate_element_count(isa, 16)
    _validate_element_count(segments[-1], 2)
    interchange_control = _required_element(isa, 13)

    groups: list[X12FunctionalGroup] = []
    current_group_code: str | None = None
    current_group_control: str | None = None
    current_group_version: str | None = None
    current_transactions: list[X12Transaction] = []
    current_transaction_segments: list[X12Segment] | None = None

    expected_group_count = 0
    expected_transaction_count = 0

    for segment in segments[1:]:
        sid = segment.segment_id

        if sid == "ISA":
            raise X12ParseError("ISA may only appear as the first interchange segment")

        if sid == "GS":
            if current_group_code is not None:
                raise X12ParseError("Nested GS functional groups are invalid")
            _validate_element_count(segment, 8)
            current_group_code = _required_element(segment, 1)
            current_group_control = _required_element(segment, 6)
            current_group_version = _required_element(segment, 8)
            current_transactions = []
            expected_group_count += 1

        elif sid == "ST":
            if current_group_code is None:
                raise X12ParseError("ST transaction found outside GS/GE")
            if current_transaction_segments is not None:
                raise X12ParseError("Nested ST transactions are invalid")
            if len(segment.elements) not in (2, 3):
                raise X12ParseError("ST must contain two or three data elements")

            current_transaction_segments = [segment]
            expected_transaction_count += 1

        elif sid == "SE":
            if current_transaction_segments is None:
                raise X12ParseError("SE found without an open ST transaction")
            _validate_element_count(segment, 2)

            current_transaction_segments.append(segment)
            st = current_transaction_segments[0]

            st_control = _required_element(st, 2)
            st_type = _required_element(st, 1)
            se_control = _required_element(segment, 2)

            if st_control != se_control:
                raise X12ParseError("ST/SE transaction control numbers differ")

            se_count = _required_element(segment, 1)
            try:
                declared_count = int(se_count)
            except ValueError as exc:
                raise X12ParseError("SE segment count is not numeric") from exc

            actual_count = len(current_transaction_segments)
            if declared_count != actual_count:
                raise X12ParseError(
                    f"SE segment count mismatch: declared {declared_count}, "
                    f"found {actual_count}"
                )

            version = None
            if len(st.elements) >= 3:
                version = st.elements[2]

            current_transactions.append(
                X12Transaction(
                    transaction_control_number=st_control,
                    transaction_type=st_type,
                    implementation_version=version,
                    segments=tuple(current_transaction_segments),
                )
            )
            current_transaction_segments = None

        elif sid == "GE":
            if current_group_code is None:
                raise X12ParseError("GE found without an open GS group")
            if current_transaction_segments is not None:
                raise X12ParseError("GE encountered before transaction SE")
            _validate_element_count(segment, 2)

            declared_transactions = _required_element(segment, 1)
            ge_control = _required_element(segment, 2)

            try:
                declared_count = int(declared_transactions)
            except ValueError as exc:
                raise X12ParseError("GE transaction count is not numeric") from exc

            if declared_count != len(current_transactions):
                raise X12ParseError(
                    "GE transaction count does not match parsed ST/SE pairs"
                )

            if ge_control != current_group_control:
                raise X12ParseError("GS/GE group control numbers differ")

            groups.append(
                X12FunctionalGroup(
                    functional_identifier_code=current_group_code,
                    group_control_number=current_group_control or "",
                    version=current_group_version or "",
                    transactions=tuple(current_transactions),
                )
            )

            current_group_code = None
            current_group_control = None
            current_group_version = None
            current_transactions = []

        elif sid == "IEA":
            if current_transaction_segments is not None:
                raise X12ParseError("IEA encountered before transaction SE")
            if current_group_code is not None:
                raise X12ParseError("IEA encountered before functional group GE")
            continue

        elif current_transaction_segments is not None:
            current_transaction_segments.append(segment)

        elif current_group_code is not None:
            raise X12ParseError(
                f"{sid} segment occurs outside an ST/SE transaction"
            )
        else:
            raise X12ParseError(
                f"{sid} segment occurs outside a GS/GE functional group"
            )

    if current_transaction_segments is not None:
        raise X12ParseError("Transaction is missing SE")

    if current_group_code is not None:
        raise X12ParseError("Functional group is missing GE")

    iea = segments[-1]
    declared_groups = _required_element(iea, 1)
    iea_control = _required_element(iea, 2)

    try:
        group_count = int(declared_groups)
    except ValueError as exc:
        raise X12ParseError("IEA group count is not numeric") from exc

    if group_count != len(groups):
        raise X12ParseError("IEA group count does not match parsed GS/GE pairs")

    if iea_control != interchange_control:
        raise X12ParseError("ISA/IEA interchange control numbers differ")

    return interchange_control, tuple(groups)


def parse_x12_interchange(content: str) -> X12Interchange:
    """Parse an X12 interchange into loss-preserving structural records."""
    if not isinstance(content, str):
        raise TypeError("content must be a string")

    if content.startswith("\ufeff"):
        content = content.lstrip("\ufeff")

    content = content.strip("\r\n")

    delimiters = _detect_delimiters(content)
    raw_segments = _split_segments(content, delimiters)
    segments = _parse_segments(raw_segments, delimiters)

    interchange_control, groups = _validate_envelope(segments)

    return X12Interchange(
        delimiters=delimiters,
        interchange_control_number=interchange_control,
        functional_groups=groups,
        segments=segments,
    )


def parse_x12_835_interchange(content: str) -> X12Interchange:
    """Parse an X12 835 interchange for the supported 005010X221A1 guide.

    This validates transaction family and implementation-guide identity only;
    it does not interpret 835 claim, service-line, adjustment, or payment
    semantics.
    """
    interchange = parse_x12_interchange(content)

    unsupported_groups = [
        group
        for group in interchange.functional_groups
        if group.functional_identifier_code != "HP"
        or group.version != "005010X221A1"
    ]
    if unsupported_groups:
        identities = sorted(
            {
                f"{group.functional_identifier_code}/{group.version}"
                for group in unsupported_groups
            }
        )
        raise X12ParseError(
            "835 interchange contains an unsupported functional group "
            "identifier or implementation-guide version: "
            + ", ".join(identities)
        )

    transactions = [
        transaction
        for group in interchange.functional_groups
        for transaction in group.transactions
    ]

    if not transactions:
        raise X12ParseError("Interchange contains no transaction sets")

    unsupported = [
        transaction.transaction_type
        for transaction in transactions
        if transaction.transaction_type != "835"
    ]
    if unsupported:
        raise X12ParseError(
            "Interchange contains non-835 transaction types: "
            + ", ".join(sorted(set(unsupported)))
        )

    return interchange

