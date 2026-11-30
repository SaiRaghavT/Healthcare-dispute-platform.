"""Project accepted normalized remittance evidence into A02 without losing provenance."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.app.modules.provider_preidr.schemas.analysis import ClaimFinancialInput


FINANCIAL_EVIDENCE_CONTRACT_VERSION = "1.1"
CAS_ROUNDING_TOLERANCE = Decimal("0.05")


@dataclass(frozen=True)
class RemittancePaymentProjection:
    financial_input: ClaimFinancialInput
    details: dict[str, Any]
    warnings: tuple[str, ...]


def project_accepted_remittance_payments(
    *,
    source_snapshot: dict[str, Any],
    financial_input: ClaimFinancialInput,
    source_type: str,
    source_id: str,
) -> RemittancePaymentProjection:
    """Select complete claim/line payment and allowed amounts from accepted active leaves.

    Claim totals and service-line amounts are parallel evidence. A claim total is never
    added to its line components. Ambiguous line matches, unsupported modifiers, partial
    evidence and currency conflicts are retained in details and do not replace
    calculation inputs. Validated active payment leaves are summed as signed
    Decimal amounts. CAS is reconciled separately by scope and never changes
    paid or allowed amounts; PLB remains provider-level evidence.

    Service lines match on exact normalized procedure code, plus exact procedure
    qualifier, service date (qualified 472 DTM), or unit count only when those
    attributes can be verified against A01 line data. A unique procedure-code
    candidate is the fallback; duplicate candidates without a verified tie-breaker
    remain unmatched. Modifiers and qualified line references are not used because
    A01 does not retain contractually comparable values for them.
    """
    section = source_snapshot.get("accepted_remittance") or {}
    history = section.get("adjudications") or []
    active = section.get("active_adjudications") or []
    excluded_evidence = section.get("excluded_evidence") or []
    evidence_statuses = section.get("evidence_statuses") or []
    source_lines = source_snapshot.get("lines") or []
    details: dict[str, Any] = {
        "financial_evidence_contract_version": FINANCIAL_EVIDENCE_CONTRACT_VERSION,
        "evidence_status": "NOT_PRESENT",
        "source_claim_financials": _source_values(financial_input),
        "remittance_reported": {
            "claim": [],
            "service_lines": [],
            "patient_responsibility": [],
        },
        "selected_for_calculation": _source_values(financial_input),
        "correction_history": [],
        "accepted_adjudication_ids": [],
        "matching_confidence": [],
        "claim_payment_status": "NOT_PRESENT",
        "claim_allowed_status": "NOT_PRESENT",
        "service_line_payment_status": "NOT_PRESENT",
        "service_line_allowed_status": "NOT_PRESENT",
        "adjustments": {"claim": [], "service_lines": [], "provider_level": []},
        "adjustment_calculation_status": "NO_ACTIVE_CAS_EVIDENCE",
        "cas_reconciliation": {
            "claim": {
                "status": "NOT_EVALUATED",
                "equation": "billed - paid - signed_claim_CAS",
            },
            "service_lines": [],
            "allowed_amount_changed": False,
            "paid_amount_changed": False,
        },
        "source_remittance_conflicts": [],
        "source_remittance_differences": [],
        "reported_claim_line_differences": [],
        "calculation_reliability": {
            "claim_payment": "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
            "service_line_payment": "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED",
        },
        "currency_consistent": True,
        "limitations": [],
        "excluded_remittance_evidence": excluded_evidence,
        "remittance_evidence_statuses": evidence_statuses,
    }
    warnings: list[str] = []
    if excluded_evidence:
        details["limitations"].append(
            f"{len(excluded_evidence)} remittance adjudication(s) were excluded by batch eligibility or correction-lineage policy."
        )
    if not history:
        if excluded_evidence:
            details.update(
                evidence_status="NO_ACCEPTED_EVIDENCE",
                claim_payment_status="NO_ACCEPTED_EVIDENCE",
                claim_allowed_status="NO_ACCEPTED_EVIDENCE",
                service_line_payment_status="NO_ACCEPTED_EVIDENCE",
                service_line_allowed_status="NO_ACCEPTED_EVIDENCE",
            )
        return RemittancePaymentProjection(financial_input, details, ())

    target_key = {"STAGED": "claim_intake_id", "CANONICAL": "dispute_claim_id", "CANONICAL_CLAIM": "canonical_claim_id"}[source_type]
    accepted_history = [
        item for item in history
        if _accepted_target(item, source_type, source_id, target_key)
    ]
    details["correction_history"] = _correction_history(accepted_history)
    unresolved = [
        (item.get("adjudication") or {}).get("adjudication_id")
        for item in accepted_history
        if ((item.get("adjudication") or {}).get("lineage_validation") or {}).get("status") != "VALIDATED"
    ]
    if unresolved:
        details.update(
            evidence_status="INCOMPLETE_LINEAGE",
            claim_payment_status="INCOMPLETE",
            claim_allowed_status="INCOMPLETE",
            service_line_payment_status="INCOMPLETE",
            service_line_allowed_status="INCOMPLETE",
            limitations=["Accepted adjudication lineage is unresolved or conflicting; no amounts were applied."],
            calculation_reliability={
                "claim_payment": "NOT_RELIABLE_UNRESOLVED_LINEAGE",
                "service_line_payment": "NOT_RELIABLE_UNRESOLVED_LINEAGE",
            },
        )
        warnings.append("Accepted remittance evidence has unresolved correction lineage and was not applied.")
        return RemittancePaymentProjection(financial_input, details, tuple(warnings))

    active_items, duplicate_evidence = _active_items(
        active, source_type=source_type, source_id=source_id, target_key=target_key
    )
    if not active_items:
        status = "NO_ACTIVE_EVIDENCE" if accepted_history else "NO_ACCEPTED_EVIDENCE"
        details.update(
            evidence_status=status,
            claim_payment_status=status,
            claim_allowed_status=status,
            service_line_payment_status=status,
            service_line_allowed_status=status,
        )
        if duplicate_evidence:
            details["limitations"].append("Duplicate adjudication identity was ignored.")
        return RemittancePaymentProjection(financial_input, details, ())

    details["accepted_adjudication_ids"] = sorted(
        str((item.get("adjudication") or {}).get("adjudication_id")) for item in active_items
    )
    details["matching_confidence"] = sorted({
        str((item.get("matching") or {}).get("confidence") or "NOT_RECORDED")
        for item in active_items
    })
    if duplicate_evidence:
        details["limitations"].append("Duplicate adjudication identity was ignored.")

    source_meta = {
        int(line.get("line_number")): line
        for line in source_lines
        if line.get("line_number") is not None
    }
    adjustment_ids: set[tuple[str, str]] = set()
    duplicate_adjustments = False
    provider_adjustment_ids: set[tuple[str, str]] = set()
    claim_cas: list[dict[str, Any]] = []
    line_cas: dict[int, list[dict[str, Any]]] = defaultdict(list)
    unmatched_line_cas = False
    all_claim: dict[str, list[tuple[Decimal, str]]] = {"paid": [], "allowed": []}
    line_complete = {"paid": True, "allowed": True}
    line_totals: dict[str, dict[int, Decimal]] = {
        "paid": defaultdict(Decimal), "allowed": defaultdict(Decimal)
    }
    allowed_line_values: dict[int, list[tuple[Decimal, str]]] = defaultdict(list)
    line_currency: dict[str, dict[int, str]] = {"paid": {}, "allowed": {}}
    line_event_amount_presence: dict[str, list[bool]] = {"paid": [], "allowed": []}
    reported_claim: list[dict[str, Any]] = []
    reported_lines: list[dict[str, Any]] = []
    line_match_records: list[dict[str, Any]] = []

    for item in active_items:
        adj = item.get("adjudication") or {}
        evidence = adj.get("evidence") or {}
        adjudication_id = str(adj.get("adjudication_id", ""))
        transaction = item.get("transaction") or {}
        transaction_id = str(transaction.get("transaction_id", ""))
        for provider_adjustment in transaction.get("provider_adjustments") or []:
            provider_adjustment_id = str(provider_adjustment.get("provider_adjustment_id", ""))
            identity = transaction_id, provider_adjustment_id
            if identity in provider_adjustment_ids:
                duplicate_adjustments = True
                details["adjustments"]["provider_level"].append({
                    "transaction_id": transaction_id,
                    "provider_adjustment_id": provider_adjustment_id,
                    "reason_code": provider_adjustment.get("reason_code"),
                    "reference_id": provider_adjustment.get("reference_id"),
                    "amount": _reported_money(_money(provider_adjustment.get("amount"))),
                    "effective_date": provider_adjustment.get("effective_date"),
                    "source_refs": provider_adjustment.get("source_refs", []),
                    "calculation_status": "DUPLICATE_IDENTITY_NOT_APPLIED",
                })
                continue
            provider_adjustment_ids.add(identity)
            details["adjustments"]["provider_level"].append({
                "transaction_id": transaction_id,
                "provider_adjustment_id": provider_adjustment_id,
                "reason_code": provider_adjustment.get("reason_code"),
                "reference_id": provider_adjustment.get("reference_id"),
                "amount": _reported_money(_money(provider_adjustment.get("amount"))),
                "effective_date": provider_adjustment.get("effective_date"),
                "source_refs": provider_adjustment.get("source_refs", []),
                "calculation_status": "PRESERVED_PROVIDER_LEVEL_NOT_APPLIED_TO_CLAIM",
            })
        claim_amounts = {
            "paid": _money(evidence.get("payer_paid_amount")),
            "allowed": _money(evidence.get("payer_reported_allowed_amount")),
        }
        reported_claim.append({
            "adjudication_id": adjudication_id,
            "payer_reported_submitted_charge": _reported_money(
                _money(evidence.get("payer_reported_submitted_charge"))
            ),
            "payer_paid_amount": _reported_money(claim_amounts["paid"]),
            "payer_reported_allowed_amount": _reported_money(claim_amounts["allowed"]),
            "rarcs": evidence.get("rarcs") or [],
        })
        patient_responsibility = _money(evidence.get("patient_responsibility_amount"))
        if patient_responsibility is not None:
            details["remittance_reported"]["patient_responsibility"].append({
                "adjudication_id": adjudication_id,
                "amount": _reported_money(patient_responsibility),
            })

        event_lines: dict[str, dict[int, tuple[Decimal, str]]] = {
            "paid": {}, "allowed": {}
        }
        event_line_amount_present = {"paid": False, "allowed": False}
        for rem_line in evidence.get("service_lines") or []:
            line_number, match_status, match_basis = _match_service_line(
                rem_line, financial_input, source_meta
            )
            line_match_records.append({
                "adjudication_id": adjudication_id,
                "service_line_adjudication_id": rem_line.get("service_line_adjudication_id"),
                "procedure_code": (rem_line.get("service_identifier") or {}).get("procedure_code"),
                "line_number": line_number,
                "status": match_status,
                "basis": match_basis,
                "rarcs": rem_line.get("rarcs") or [],
            })
            for adjustment in rem_line.get("adjustments") or []:
                entry, duplicate, amount = _append_adjustment(
                    details, adjustment_ids, adjustment, adjudication_id,
                    service_line_id=rem_line.get("service_line_adjudication_id"),
                    line_number=line_number if match_status == "MATCHED" else None,
                )
                duplicate_adjustments |= duplicate
                if not duplicate and adjustment.get("scope") == "SERVICE_LINE":
                    if line_number is None:
                        unmatched_line_cas = True
                        entry["calculation_status"] = (
                            "PRESERVED_UNMATCHED_SERVICE_LINE_NOT_RECONCILED"
                        )
                        line_cas[-1].append(_cas_record(adjustment, amount))
                    else:
                        line_cas[line_number].append(_cas_record(adjustment, amount))
                elif not duplicate and adjustment.get("scope") == "CLAIM":
                    unmatched_line_cas = True
                    entry["calculation_status"] = "PRESERVED_SCOPE_CONTEXT_CONFLICT"
                    line_cas[-1].append(_cas_record(adjustment, amount))
            if match_status != "MATCHED" or line_number is None:
                for dimension in ("paid", "allowed"):
                    money = _service_money(rem_line, dimension)
                    if money is not None:
                        line_complete[dimension] = False
                        event_line_amount_present[dimension] = True
                        details["limitations"].append(
                            f"Remittance service-line {dimension} amount was not applied because matching status is {match_status} ({match_basis})."
                        )
                        reported_lines.append({
                            "adjudication_id": adjudication_id,
                            "service_line_adjudication_id": rem_line.get("service_line_adjudication_id"),
                            "line_number": None,
                            "dimension": dimension,
                            "amount": _decimal(money[0]),
                            "currency": money[1],
                            "matching_status": match_status,
                            "matching_basis": match_basis,
                            "calculation_status": "PRESERVED_NOT_APPLIED_UNMATCHED",
                        })
                continue
            for dimension in ("paid", "allowed"):
                money = _service_money(rem_line, dimension)
                if money is None:
                    continue
                event_line_amount_present[dimension] = True
                if line_number in event_lines[dimension]:
                    line_complete[dimension] = False
                    details["limitations"].append(
                        f"Duplicate {dimension} service-line evidence for adjudication {adjudication_id} was not applied."
                    )
                    reported_lines.append({
                        "adjudication_id": adjudication_id,
                        "service_line_adjudication_id": rem_line.get("service_line_adjudication_id"),
                        "line_number": line_number,
                        "dimension": dimension,
                        "amount": _decimal(money[0]),
                        "currency": money[1],
                        "matching_status": match_status,
                        "matching_basis": match_basis,
                        "calculation_status": "DUPLICATE_LINE_NOT_APPLIED",
                    })
                    continue
                event_lines[dimension][line_number] = money
                reported_lines.append({
                    "adjudication_id": adjudication_id,
                    "service_line_adjudication_id": rem_line.get("service_line_adjudication_id"),
                    "line_number": line_number,
                    "dimension": dimension,
                    "amount": _decimal(money[0]),
                    "currency": money[1],
                    "matching_status": match_status,
                    "matching_basis": match_basis,
                    "calculation_status": "AVAILABLE_FOR_PROJECTION",
                })

        for adjustment in evidence.get("adjustments") or []:
            entry, duplicate, amount = _append_adjustment(
                details, adjustment_ids, adjustment, adjudication_id,
                service_line_id=None, line_number=None,
            )
            duplicate_adjustments |= duplicate
            if not duplicate and adjustment.get("scope") == "CLAIM":
                claim_cas.append(_cas_record(adjustment, amount))
            elif not duplicate and adjustment.get("scope") == "SERVICE_LINE":
                unmatched_line_cas = True
                entry["calculation_status"] = "PRESERVED_SCOPE_CONTEXT_CONFLICT"
                line_cas[-1].append(_cas_record(adjustment, amount))

        for dimension in ("paid", "allowed"):
            line_event_amount_presence[dimension].append(event_line_amount_present[dimension])
        for dimension in ("paid", "allowed"):
            supplied_claim = claim_amounts[dimension]
            mapped_lines = event_lines[dimension]
            if supplied_claim is None:
                if financial_input.lines and len(mapped_lines) == len(financial_input.lines):
                    currencies = {currency for _, currency in mapped_lines.values()}
                    if len(currencies) == 1:
                        supplied_claim = (
                            sum((amount for amount, _ in mapped_lines.values()), Decimal("0")),
                            next(iter(currencies)),
                        )
            if supplied_claim is not None:
                all_claim[dimension].append(supplied_claim)
            if financial_input.lines and len(mapped_lines) != len(financial_input.lines):
                if mapped_lines or any(
                    _service_money(line, dimension) is not None
                    for line in (evidence.get("service_lines") or [])
                ):
                    line_complete[dimension] = False
            for line_number, (amount, currency) in mapped_lines.items():
                prior_currency = line_currency[dimension].setdefault(line_number, currency)
                if prior_currency != currency:
                    line_complete[dimension] = False
                if dimension == "allowed":
                    allowed_line_values[line_number].append((amount, currency))
                else:
                    line_totals[dimension][line_number] += amount

    for line_number, values in allowed_line_values.items():
        distinct_values = set(values)
        if len(distinct_values) == 1:
            line_totals["allowed"][line_number] = values[0][0]
        else:
            line_complete["allowed"] = False
            details["limitations"].append(
                f"Multiple active allowed amounts disagree for service line {line_number}; they were not summed or applied."
            )

    for dimension, event_presence in line_event_amount_presence.items():
        if any(event_presence) and not all(event_presence):
            line_complete[dimension] = False

    details["remittance_reported"]["claim"] = reported_claim
    details["remittance_reported"]["service_lines"] = reported_lines
    details["service_line_matches"] = sorted(
        line_match_records,
        key=lambda row: (str(row["adjudication_id"]), str(row["service_line_adjudication_id"])),
    )
    details["service_line_payment_status"] = "NOT_PROVIDED"
    details["service_line_allowed_status"] = "NOT_PROVIDED"
    details["claim_payment_status"] = "INCOMPLETE"
    details["claim_allowed_status"] = "INCOMPLETE"

    selected_claim: dict[str, Decimal | None] = {"paid": None, "allowed": None}
    selected_lines: dict[str, dict[int, Decimal]] = {"paid": {}, "allowed": {}}
    reported_claim_line_differences: list[dict[str, Any]] = []
    dimensions = {
        "paid": (financial_input.paid_amount, "claim_payment_status", "service_line_payment_status"),
        "allowed": (financial_input.allowed_amount, "claim_allowed_status", "service_line_allowed_status"),
    }
    expected_currency = (financial_input.currency or "").upper()
    for dimension, (source_header, claim_status_key, line_status_key) in dimensions.items():
        claim_values = all_claim[dimension]
        claim_currency_values_ok = bool(expected_currency) and all(
            currency == expected_currency for _, currency in claim_values
        )
        claim_values_complete = len(claim_values) == len(active_items)
        claim_currency_ok = claim_currency_values_ok and claim_values_complete
        claim_allowed_ambiguous = (
            dimension == "allowed"
            and len(set(claim_values)) > 1
            and claim_currency_values_ok
        )
        if claim_allowed_ambiguous:
            claim_currency_ok = False
            details[claim_status_key] = "INCOMPLETE_OR_AMBIGUOUS"
            details["limitations"].append(
                "Multiple active payer-reported allowed totals disagree; values were not summed or applied."
            )
        if claim_values and any(currency != expected_currency for _, currency in claim_values):
            details["currency_consistent"] = False
        if not expected_currency:
            details["currency_consistent"] = False
        selected_line_values = line_totals[dimension]
        line_currency_ok = all(
            line_currency[dimension].get(number) == (
                source_meta.get(number, {}).get("currency") or expected_currency
            ).upper()
            for number in selected_line_values
        )
        line_values_complete = (
            bool(financial_input.lines)
            and line_complete[dimension]
            and len(selected_line_values) == len(financial_input.lines)
            and all(number in selected_line_values for number in _input_line_numbers(financial_input))
            and line_currency_ok
        )
        if not line_currency_ok:
            details["currency_consistent"] = False
        if claim_currency_ok:
            selected_claim[dimension] = (
                claim_values[0][0]
                if dimension == "allowed"
                else sum((amount for amount, _ in claim_values), Decimal("0"))
            )
            details[claim_status_key] = "COMPLETE"
            if line_values_complete:
                claim_total = selected_claim[dimension]
                line_total = sum(selected_line_values.values(), Decimal("0"))
                difference = claim_total - line_total
                reported_claim_line_differences.append({
                    "dimension": dimension,
                    "currency": expected_currency,
                    "claim_amount": _decimal(claim_total),
                    "service_line_total": _decimal(line_total),
                    "difference_claim_minus_lines": _decimal(difference),
                    "status": "AGREES" if difference == 0 else "DIFFERS",
                })
        elif claim_values and not claim_allowed_ambiguous and expected_currency and not claim_currency_values_ok:
            details[claim_status_key] = "CURRENCY_MISMATCH"
        elif claim_values and not claim_allowed_ambiguous:
            details[claim_status_key] = "INCOMPLETE"
        elif not claim_values and line_values_complete:
            selected_claim[dimension] = sum(selected_line_values.values(), Decimal("0"))
            details[claim_status_key] = "DERIVED_FROM_COMPLETE_LINES"
        if line_values_complete:
            selected_lines[dimension] = dict(selected_line_values)
            details[line_status_key] = "COMPLETE"
        elif any(row["dimension"] == dimension for row in reported_lines):
            details[line_status_key] = "INCOMPLETE_OR_AMBIGUOUS"
        else:
            details[line_status_key] = "NOT_PROVIDED"
        if selected_claim[dimension] is None and source_header is not None:
            warnings.append(f"Accepted remittance {dimension} evidence is incomplete; source {dimension} value was retained.")
        elif selected_claim[dimension] is None and claim_values:
            warnings.append(f"Accepted remittance {dimension} evidence was not applied because it is incomplete or currency-incompatible.")

    projected_lines = list(financial_input.lines)
    for index, line in enumerate(projected_lines):
        number = line.line_number
        updates: dict[str, Any] = {}
        if number in selected_lines["paid"]:
            updates["paid_amount"] = selected_lines["paid"][number]
        if number in selected_lines["allowed"]:
            updates["allowed_amount"] = selected_lines["allowed"][number]
        if updates:
            projected_lines[index] = line.model_copy(update=updates)

    projected_header: dict[str, Any] = {"lines": projected_lines}
    if selected_claim["paid"] is not None:
        projected_header["paid_amount"] = selected_claim["paid"]
    if selected_claim["allowed"] is not None:
        projected_header["allowed_amount"] = selected_claim["allowed"]
    projected = financial_input.model_copy(update=projected_header)
    details["selected_for_calculation"] = _source_values(projected)
    details["cas_reconciliation"] = _reconcile_cas(
        claim_adjustments=claim_cas,
        line_adjustments=line_cas,
        financial_input=financial_input,
        selected_claim_paid=selected_claim["paid"],
        selected_line_paid=selected_lines["paid"],
        expected_currency=expected_currency,
        unmatched_line_adjustments=unmatched_line_cas,
    )
    details["adjustment_calculation_status"] = (
        "SEPARATE_SCOPE_SPECIFIC_CAS_RECONCILIATION"
        if claim_cas or line_cas
        else "NO_ACTIVE_CAS_EVIDENCE"
    )
    details["source_remittance_conflicts"] = _conflicts(financial_input, projected)
    details["source_remittance_differences"] = _financial_differences(
        financial_input, projected, details
    )
    details["reported_claim_line_differences"] = reported_claim_line_differences
    details["calculation_reliability"] = _calculation_reliability(details)
    details["evidence_status"] = _overall_status(details)
    if details["source_remittance_conflicts"]:
        warnings.append(
            "Accepted remittance values differ from original claim values; the source values and selected calculation values are both retained."
        )
    if any(item["status"] == "DIFFERS" for item in reported_claim_line_differences):
        warnings.append(
            "Remittance claim totals differ from the complete service-line totals; both scopes remain separate and are not added."
        )
    if duplicate_adjustments:
        details["limitations"].append("Duplicate adjustment identity was ignored.")
    if any(details[key] == "INCOMPLETE_OR_AMBIGUOUS" for key in (
        "service_line_payment_status", "service_line_allowed_status"
    )):
        warnings.append("One or more remittance service-line amounts could not be mapped uniquely; source line amounts were retained for those dimensions.")
    if details["calculation_reliability"]["claim_payment"].startswith("NOT_RELIABLE"):
        warnings.append(
            "Claim payment evidence is incomplete, ambiguous, conflicting, or currency-incompatible; any retained source-based underpayment calculation is not remittance-verified."
        )
    return RemittancePaymentProjection(projected, details, tuple(sorted(set(warnings))))


def _accepted_target(item, source_type: str, source_id: str, target_key: str) -> bool:
    matching = item.get("matching") or {}
    target = matching.get("accepted_target") or {}
    return (
        matching.get("status") == "MATCHED"
        and target.get("source_type") == source_type
        and str(target.get(target_key)) == str(source_id)
    )


def _correction_history(items):
    history = []
    for item in items:
        adjudication = item.get("adjudication") or {}
        lineage = adjudication.get("correction_state") or {}
        validation = adjudication.get("lineage_validation") or {}
        history.append({
            "adjudication_id": adjudication.get("adjudication_id"),
            "event_type": lineage.get("event_type"),
            "chain_state": lineage.get("chain_state"),
            "active_for_payment": adjudication.get("active_for_payment") is True,
            "lineage_validation_status": validation.get("status"),
            "predecessor_event_ids": lineage.get("predecessor_event_ids") or [],
            "reverses_adjudication_id": lineage.get("reverses_adjudication_id"),
            "replaces_adjudication_id": lineage.get("replaces_adjudication_id"),
        })
    return sorted(history, key=lambda row: str(row["adjudication_id"]))


def _active_items(items, *, source_type, source_id, target_key):
    deduped = []
    seen: set[tuple[str, str, str]] = set()
    duplicate = False
    for item in items:
        adj = item.get("adjudication") or {}
        if (
            not _accepted_target(item, source_type, source_id, target_key)
            or adj.get("active_for_payment") is not True
            or (adj.get("lineage_validation") or {}).get("status") != "VALIDATED"
        ):
            continue
        identity = (
            str((item.get("batch") or {}).get("batch_id", "")),
            str((item.get("transaction") or {}).get("transaction_id", "")),
            str(adj.get("adjudication_id", "")),
        )
        if identity in seen:
            duplicate = True
            continue
        seen.add(identity)
        deduped.append(item)
    return deduped, duplicate


_PROCEDURE_QUALIFIER_ALIASES: dict[str, str] = {
    "hc": "hc",
    "cpt": "hc",
    "hcpcs": "hc",
    "http://www.ama-assn.org/go/cpt": "hc",
    "https://www.ama-assn.org/go/cpt": "hc",
    "http://www.cms.gov/medicare/coding/hcpcsreleasecodesets": "hc",
    "https://www.cms.gov/medicare/coding/hcpcsreleasecodesets": "hc",
    "urn:oid:2.16.840.1.113883.6.12": "hc",
    "urn:oid:2.16.840.1.113883.6.14": "hc",
    "urn:oid:2.16.840.1.113883.6.285": "hc",
    "nu": "nu",
    "revenue": "nu",
    "n4": "n4",
    "ndc": "n4",
    "http://hl7.org/fhir/sid/ndc": "n4",
}


def _normalize_procedure_qualifier(value: Any) -> str:
    norm = str(value or "").strip().casefold()
    if not norm:
        return ""
    return _PROCEDURE_QUALIFIER_ALIASES.get(norm, norm)


def _match_service_line(rem_line, financial_input, source_meta):
    identifier = rem_line.get("service_identifier") or {}
    procedure_code = identifier.get("procedure_code")
    if not procedure_code:
        return None, "UNMATCHED", "MISSING_PROCEDURE_CODE"
    if identifier.get("modifiers"):
        return None, "UNMATCHED", "SOURCE_MODIFIERS_UNAVAILABLE"
    candidates = [
        line for line in financial_input.lines
        if line.service_code and line.service_code.strip().casefold() == str(procedure_code).strip().casefold()
    ]
    if not candidates:
        return None, "UNMATCHED", "PROCEDURE_CODE_NOT_FOUND"

    qualifier = _normalize_procedure_qualifier(identifier.get("procedure_qualifier"))
    if qualifier:
        qualifier_candidates = []
        for line in candidates:
            source_qualifier = _normalize_procedure_qualifier(
                source_meta.get(line.line_number, {}).get("service_code_system")
            )
            if not source_qualifier or source_qualifier == qualifier:
                qualifier_candidates.append(line)
        candidates = qualifier_candidates
        if not candidates:
            return None, "UNMATCHED", "PROCEDURE_QUALIFIER_CONFLICT"

    service_date, date_status = _verified_service_date(rem_line)
    if date_status == "AMBIGUOUS":
        return None, "AMBIGUOUS", "MULTIPLE_472_SERVICE_DATES"
    if date_status == "INVALID":
        return None, "UNMATCHED", "INVALID_472_SERVICE_DATE"
    if service_date is not None:
        date_compatible = [
            line for line in candidates
            if line.service_date is None or line.service_date == service_date
        ]
        if not date_compatible:
            return None, "UNMATCHED", "SERVICE_DATE_CONFLICT"
        candidates = date_compatible

    rem_units = rem_line.get("service_units")
    if rem_units is not None and rem_line.get("unit_measure_code") is None:
        rem_units_decimal = Decimal(str(rem_units))
        unit_compatible = [
            line for line in candidates
            if line.units is None or line.units == rem_units_decimal
        ]
        if not unit_compatible:
            return None, "UNMATCHED", "SERVICE_UNITS_CONFLICT"
        candidates = unit_compatible

    if len(candidates) == 1:
        basis = ["PROCEDURE_CODE"]
        if qualifier:
            source_qualifier = _normalize_procedure_qualifier(
                source_meta.get(candidates[0].line_number, {}).get("service_code_system")
            )
            basis.append(
                "EXACT_PROCEDURE_QUALIFIER"
                if source_qualifier == qualifier
                else "SOURCE_PROCEDURE_QUALIFIER_UNAVAILABLE"
            )
        if service_date is not None and candidates[0].service_date == service_date:
            basis.append("EXACT_472_SERVICE_DATE")
        elif service_date is not None:
            basis.append("SOURCE_SERVICE_DATE_UNAVAILABLE")
        if (
            rem_units is not None
            and rem_line.get("unit_measure_code") is None
            and candidates[0].units == Decimal(str(rem_units))
        ):
            basis.append("EXACT_UNITLESS_NUMERIC_UNITS")
        elif rem_units is not None:
            basis.append("UNIT_MEASURE_OR_SOURCE_UNITS_UNVERIFIABLE")
        return candidates[0].line_number, "MATCHED", "+".join(basis)

    return None, "AMBIGUOUS", "DUPLICATE_PROCEDURE_CODE_NO_VERIFIED_TIE_BREAKER"


def _verified_service_date(rem_line):
    dates = [
        item.get("value")
        for item in rem_line.get("dates") or []
        if item.get("qualifier") == "472"
        and isinstance(item.get("source_ref"), dict)
        and item["source_ref"].get("segment_id") == "DTM"
        and item["source_ref"].get("scope") == "SERVICE_LINE"
        and item.get("value") is not None
    ]
    normalized: set[date] = set()
    for value in dates:
        if isinstance(value, date):
            normalized.add(value)
        elif isinstance(value, str):
            try:
                normalized.add(date.fromisoformat(value))
            except ValueError:
                return None, "INVALID"
        else:
            return None, "INVALID"
    if len(normalized) > 1:
        return None, "AMBIGUOUS"
    return (next(iter(normalized)), "EXACT") if normalized else (None, "MISSING")


def _money(value: Any) -> tuple[Decimal, str] | None:
    if not isinstance(value, dict) or value.get("amount") is None or not value.get("currency"):
        return None
    try:
        amount = Decimal(str(value["amount"]))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    return amount, str(value["currency"]).upper()


def _service_money(line, dimension):
    evidence_key = "payer_paid_amount" if dimension == "paid" else "payer_reported_allowed_amount"
    return _money(line.get(evidence_key))


def _cas_record(adjustment, amount):
    return {
        "amount": amount[0] if amount is not None else None,
        "currency": amount[1] if amount is not None else None,
        "group_code": adjustment.get("group_code"),
        "carc": adjustment.get("carc"),
        "adjustment_id": adjustment.get("adjustment_id"),
    }


def _reconcile_cas(
    *,
    claim_adjustments,
    line_adjustments,
    financial_input,
    selected_claim_paid,
    selected_line_paid,
    expected_currency,
    unmatched_line_adjustments,
):
    source_lines = {line.line_number: line for line in financial_input.lines}
    billed = financial_input.billed_amount
    billed_source = "HEADER"
    if billed is None and financial_input.lines and all(
        line.billed_amount is not None for line in financial_input.lines
    ):
        currencies = {
            (line.currency or expected_currency).upper()
            for line in financial_input.lines
        }
        if expected_currency and currencies == {expected_currency}:
            billed = sum(
                (line.billed_amount for line in financial_input.lines),
                Decimal("0"),
            )
            billed_source = "DERIVED_FROM_COMPLETE_LINES"
    claim_result = _reconcile_cas_scope(
        adjustments=claim_adjustments,
        billed=billed,
        paid=selected_claim_paid,
        expected_currency=expected_currency,
        billed_source=billed_source,
        scope="CLAIM",
    )

    line_results = []
    line_numbers = sorted(
        number for number in line_adjustments if number >= 0
    )
    if unmatched_line_adjustments:
        line_numbers.insert(0, -1)
    for line_number in line_numbers:
        if line_number == -1:
            line_results.append({
                "line_number": None,
                "status": "INCOMPLETE_OR_AMBIGUOUS",
                "equation": "line_billed - line_paid - signed_service_line_CAS",
                "adjustments": [
                    _cas_output_record(item) for item in line_adjustments[line_number]
                ],
            })
            continue
        line = source_lines.get(line_number)
        if line is None:
            continue
        currency = (line.currency or expected_currency or "").upper()
        line_results.append(_reconcile_cas_scope(
            adjustments=line_adjustments[line_number],
            billed=line.billed_amount,
            paid=selected_line_paid.get(line_number),
            expected_currency=currency,
            billed_source="SERVICE_LINE",
            scope="SERVICE_LINE",
            line_number=line_number,
        ))

    return {
        "contract_version": FINANCIAL_EVIDENCE_CONTRACT_VERSION,
        "claim": claim_result,
        "service_lines": line_results,
        "unmatched_service_line_adjustments": unmatched_line_adjustments,
        "allowed_amount_changed": False,
        "paid_amount_changed": False,
        "patient_responsibility_included": False,
        "provider_level_adjustments_included": False,
    }


def _reconcile_cas_scope(
    *,
    adjustments,
    billed,
    paid,
    expected_currency,
    billed_source,
    scope,
    line_number=None,
):
    equation = (
        "billed - paid - signed_claim_CAS"
        if scope == "CLAIM"
        else "line_billed - line_paid - signed_service_line_CAS"
    )
    result = {
        "scope": scope,
        "line_number": line_number,
        "equation": equation,
        "currency": expected_currency or None,
        "billed_amount": _decimal(billed),
        "billed_source": billed_source,
        "paid_amount": _decimal(paid),
        "signed_adjustment_total": None,
        "net_reduction": None,
        "unreconciled_delta": None,
        "status": "INCOMPLETE",
        "adjustment_count": len(adjustments),
        "group_totals": {},
        "carc_totals": {},
        "adjustments": [_cas_output_record(item) for item in adjustments],
    }
    if billed is None or paid is None or not expected_currency:
        result["status"] = "INCOMPLETE"
        return result
    if any(item["amount"] is None for item in adjustments):
        result["status"] = "INCOMPLETE"
        return result
    if any(item["currency"] != expected_currency for item in adjustments):
        result["status"] = "CURRENCY_CONFLICT"
        return result

    net_reduction = billed - paid
    result["net_reduction"] = _decimal(net_reduction)
    if not adjustments:
        result["status"] = (
            "BALANCED_NO_ADJUSTMENTS"
            if net_reduction == 0
            else "MISSING_CAS"
        )
        return result

    total = sum((item["amount"] for item in adjustments), Decimal("0"))
    group_totals: dict[str, Decimal] = defaultdict(Decimal)
    carc_totals: dict[str, Decimal] = defaultdict(Decimal)
    for item in adjustments:
        group_totals[str(item["group_code"])] += item["amount"]
        carc_totals[str(item["carc"])] += item["amount"]
    delta = net_reduction - total
    result.update(
        signed_adjustment_total=_decimal(total),
        unreconciled_delta=_decimal(delta),
        group_totals={
            key: _decimal(group_totals[key]) for key in sorted(group_totals)
        },
        carc_totals={
            key: _decimal(carc_totals[key]) for key in sorted(carc_totals)
        },
        status=(
            "BALANCED"
            if delta == 0
            else "ROUNDING_VARIANCE"
            if abs(delta) <= CAS_ROUNDING_TOLERANCE
            else "UNRECONCILED_GAP"
        ),
    )
    return result


def _cas_output_record(item):
    return {
        **item,
        "amount": _decimal(item["amount"]),
    }


def _append_adjustment(
    details,
    seen,
    adjustment,
    adjudication_id,
    *,
    service_line_id,
    line_number,
):
    adjustment_id = str(adjustment.get("adjustment_id", ""))
    identity = adjudication_id, adjustment_id
    amount = _money(adjustment.get("amount"))
    entry = {
        "adjudication_id": adjudication_id,
        "adjustment_id": adjustment_id,
        "scope": adjustment.get("scope"),
        "group_code": adjustment.get("group_code"),
        "carc": adjustment.get("carc"),
        "amount": _reported_money(amount),
        "quantity": adjustment.get("quantity"),
        "service_line_adjudication_id": service_line_id,
        "line_number": line_number,
        "source_refs": adjustment.get("source_refs", []),
        "calculation_status": (
            "DUPLICATE_IDENTITY_NOT_APPLIED"
            if identity in seen
            else "PRESERVED_INCOMPLETE_AMOUNT_NOT_RECONCILED"
            if amount is None
            else "PRESERVED_FOR_SEPARATE_CAS_RECONCILIATION"
        ),
    }
    target = "service_lines" if adjustment.get("scope") == "SERVICE_LINE" else "claim"
    details["adjustments"][target].append(entry)
    if identity in seen:
        return entry, True, amount
    seen.add(identity)
    return entry, False, amount


def _source_values(financial_input):
    return {
        "claim_header": {
            "billed": _decimal(financial_input.billed_amount),
            "allowed": _decimal(financial_input.allowed_amount),
            "paid": _decimal(financial_input.paid_amount),
            "currency": financial_input.currency,
        },
        "service_lines": [
            {
                "line_number": line.line_number,
                "service_code": line.service_code,
                "service_date": line.service_date.isoformat() if line.service_date else None,
                "units": _decimal(line.units),
                "billed": _decimal(line.billed_amount),
                "allowed": _decimal(line.allowed_amount),
                "paid": _decimal(line.paid_amount),
                "currency": line.currency,
            }
            for line in financial_input.lines
        ],
    }


def _reported_money(value):
    return {"amount": _decimal(value[0]), "currency": value[1]} if value else None


def _decimal(value):
    return format(value, "f") if value is not None else None


def _input_line_numbers(financial_input):
    return [line.line_number for line in financial_input.lines]


def _conflicts(source, selected):
    result = []
    for dimension in ("allowed", "paid"):
        source_value = getattr(source, f"{dimension}_amount")
        selected_value = getattr(selected, f"{dimension}_amount")
        if source_value is not None and selected_value is not None and source_value != selected_value:
            result.append({
                "scope": "CLAIM",
                "field": f"{dimension}_amount",
                "source_amount": _decimal(source_value),
                "remittance_selected_amount": _decimal(selected_value),
            })
    source_lines = {line.line_number: line for line in source.lines}
    for selected_line in selected.lines:
        source_line = source_lines[selected_line.line_number]
        for dimension in ("allowed", "paid"):
            source_value = getattr(source_line, f"{dimension}_amount")
            selected_value = getattr(selected_line, f"{dimension}_amount")
            if source_value is not None and selected_value is not None and source_value != selected_value:
                result.append({
                    "scope": "SERVICE_LINE",
                    "line_number": selected_line.line_number,
                    "field": f"{dimension}_amount",
                    "source_amount": _decimal(source_value),
                    "remittance_selected_amount": _decimal(selected_value),
                })
    return result


def _financial_differences(source, selected, details):
    differences = []
    for dimension, status_key in (
        ("paid", "claim_payment_status"),
        ("allowed", "claim_allowed_status"),
    ):
        if details[status_key] not in {"COMPLETE", "DERIVED_FROM_COMPLETE_LINES"}:
            continue
        source_value = getattr(source, f"{dimension}_amount")
        selected_value = getattr(selected, f"{dimension}_amount")
        difference = source_value - selected_value if source_value is not None else None
        differences.append({
            "scope": "CLAIM",
            "dimension": dimension,
            "source_amount": _decimal(source_value),
            "source_currency": source.currency,
            "remittance_selected_amount": _decimal(selected_value),
            "remittance_currency": selected.currency,
            "difference_source_minus_remittance": _decimal(difference),
            "status": (
                "SOURCE_MISSING"
                if source_value is None
                else "AGREES"
                if difference == 0
                else "DIFFERS"
            ),
        })

    source_lines = {line.line_number: line for line in source.lines}
    for dimension, status_key in (
        ("paid", "service_line_payment_status"),
        ("allowed", "service_line_allowed_status"),
    ):
        if details[status_key] != "COMPLETE":
            continue
        for line in selected.lines:
            source_line = source_lines[line.line_number]
            source_value = getattr(source_line, f"{dimension}_amount")
            selected_value = getattr(line, f"{dimension}_amount")
            difference = source_value - selected_value if source_value is not None else None
            differences.append({
                "scope": "SERVICE_LINE",
                "line_number": line.line_number,
                "dimension": dimension,
                "source_amount": _decimal(source_value),
                "source_currency": source_line.currency,
                "remittance_selected_amount": _decimal(selected_value),
                "remittance_currency": line.currency,
                "difference_source_minus_remittance": _decimal(difference),
                "status": (
                    "SOURCE_MISSING"
                    if source_value is None
                    else "AGREES"
                    if difference == 0
                    else "DIFFERS"
                ),
            })
    return differences


def _calculation_reliability(details):
    def reliability(status_key, scope, dimension):
        status = details[status_key]
        if not details["currency_consistent"]:
            return "NOT_RELIABLE_CURRENCY_CONFLICT"
        if status == "INCOMPLETE_OR_AMBIGUOUS":
            return "NOT_RELIABLE_AMBIGUOUS"
        if status == "INCOMPLETE":
            return "NOT_RELIABLE_INCOMPLETE"
        if status not in {"COMPLETE", "DERIVED_FROM_COMPLETE_LINES"}:
            return "SOURCE_ONLY_NOT_REMITTANCE_VERIFIED"
        has_source_conflict = any(
            item["scope"] == scope
            and item["field"] == f"{dimension}_amount"
            for item in details["source_remittance_conflicts"]
        )
        has_scope_total_conflict = any(
            item["status"] == "DIFFERS" and item["dimension"] == dimension
            for item in details["reported_claim_line_differences"]
        )
        if has_source_conflict or has_scope_total_conflict:
            return "NOT_RELIABLE_CONFLICTING_EVIDENCE"
        return "REMITTANCE_VERIFIED"

    return {
        "claim_payment": reliability("claim_payment_status", "CLAIM", "paid"),
        "service_line_payment": reliability(
            "service_line_payment_status", "SERVICE_LINE", "paid"
        ),
    }


def _overall_status(details):
    statuses = [
        details["claim_payment_status"],
        details["claim_allowed_status"],
        details["service_line_payment_status"],
        details["service_line_allowed_status"],
    ]
    if all(status in {"NOT_PROVIDED", "NOT_PRESENT", "NO_ACTIVE_EVIDENCE", "NO_ACCEPTED_EVIDENCE"} for status in statuses):
        return "NO_ACTIVE_EVIDENCE"
    if not details["currency_consistent"]:
        return "PARTIAL_CURRENCY_CONFLICT"
    if any(status == "INCOMPLETE_OR_AMBIGUOUS" for status in statuses):
        return "PARTIAL_AMBIGUOUS"
    if any(status == "INCOMPLETE" for status in statuses):
        return "PARTIAL_INCOMPLETE"
    if (
        details["source_remittance_conflicts"]
        or any(
            item.get("status") == "DIFFERS"
            for item in details["reported_claim_line_differences"]
        )
    ):
        return "APPLIED_WITH_FINANCIAL_CONFLICT"
    if any(status == "COMPLETE" or status == "DERIVED_FROM_COMPLETE_LINES" for status in statuses):
        return "APPLIED_WITH_REPORTED_EVIDENCE"
    return "PARTIAL"
