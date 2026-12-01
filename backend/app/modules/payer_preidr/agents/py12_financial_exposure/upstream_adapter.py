"""Typed upstream adapters for PY-05, PY-07, PY-08, and PY-11 with pin, freshness, and evidence checks."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel

from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json
from .integration_schemas import (
    BatchExposureSummary,
    CanonicalFinancialRecords,
    IntegrationFinding,
    LineFinancialSummary,
    PY05FinancialContext,
    PY07FinancialContext,
    PY08FinancialContext,
    PY11FinancialContext,
    QPAComparisonSummary,
    TrustedFinancialContext,
    UpstreamAdvisorySummary,
    UpstreamEvaluation,
)
from .schemas import MAX_REQUEST_BYTES, MAX_REQUEST_NODES

ZERO = Decimal("0")


def _check_budget(value, *, allow_urls: bool = False):
    pending, nodes, size = [value], 0, 0
    while pending:
        item = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES or size > MAX_REQUEST_BYTES:
            raise ValueError("upstream_payload_limit_exceeded")
        if isinstance(item, BaseModel):
            pending.append(dict(item))
        elif isinstance(item, dict):
            if len(item) * 2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("upstream_payload_limit_exceeded")
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            if len(item) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("upstream_payload_limit_exceeded")
            pending.extend(item)
        elif isinstance(item, str):
            if len(item) > MAX_REQUEST_BYTES:
                raise ValueError("upstream_payload_limit_exceeded")
            size += len(item.encode("utf-8")) + 2
        elif allow_urls and isinstance(item, AnyHttpUrl):
            size += len(str(item).encode("utf-8")) + 2
        elif item is None or isinstance(item, (date, UUID, Decimal, int, float, bool)):
            size += len(str(item)) + 2
        else:
            raise ValueError("unsupported_upstream_type")
    if size > MAX_REQUEST_BYTES:
        raise ValueError("upstream_payload_limit_exceeded")


def clone_upstream(model, value, *, allow_urls: bool = False):
    _check_budget(value, allow_urls=allow_urls)
    return model.model_validate(value.model_dump(mode="python") if isinstance(value, model) else value)


def upstream_evidence(value) -> frozenset[str]:
    """Collect declared evidence identities from upstream payloads."""
    raw = value.model_dump(mode="python") if isinstance(value, BaseModel) else value
    pending, refs = [raw], set()
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for key, val in item.items():
                if key in {"evidence_references", "evidence_refs"} and isinstance(val, (list, tuple)):
                    refs.update(val)
                elif key == "evidence_id" and isinstance(val, str):
                    refs.add(val)
                elif isinstance(val, (dict, list, tuple)):
                    pending.append(val)
        elif isinstance(item, (tuple, list)):
            pending.extend(item)
    if any(not isinstance(ref, str) or not ref.strip() for ref in refs):
        raise ValueError("invalid_evidence_identity")
    return frozenset(ref.strip() for ref in refs)


def _complete_sum(values: list[Decimal | None]) -> Decimal | None:
    if not values or any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), ZERO)


def evaluate_financial_upstream(
    request,
    config,
    context: TrustedFinancialContext,
    records: CanonicalFinancialRecords,
    line_summaries: dict[UUID, LineFinancialSummary],
    *,
    py05=(),
    py07=(),
    py08=(),
    py11=(),
    evidence_verifier=None,
):
    context = clone_upstream(TrustedFinancialContext, context)
    scope = context.scope
    now = context.evaluation_at
    findings: list[IntegrationFinding] = []
    retained = []
    observed = []

    def note(source: str, component: str, status: str, code: str, *, claim_id=None, line_id=None, refs=()):
        findings.append(
            IntegrationFinding(
                source=source,
                component=component,
                status=status,
                code=code,
                claim_id=claim_id,
                line_id=line_id,
                references=tuple(sorted(set(refs))),
            )
        )

    try:
        _check_budget((py05, py07, py08, py11))
    except Exception:
        note("integration", "integrity", "UNKNOWN", "upstream_collection_limit_exceeded")
        py05 = py07 = py08 = py11 = ()

    try:
        req_dispute = UUID(request.dispute_id)
    except ValueError:
        req_dispute = None
    if req_dispute != scope.dispute_id or request.assessment_timestamp != now:
        note("integration", "integrity", "CONFLICT", "trusted_evaluation_identity_mismatch")

    dispute_row = next((d for d in records.disputes if d.dispute_id == scope.dispute_id), None)
    payer_org_id = dispute_row.organization_id if dispute_row else None
    doc_map = {doc.document_id: doc for doc in records.documents}
    claim_map = {c.dispute_claim_id: c for c in records.claims}
    scope_claims = {c.claim_id: c for c in scope.claims}

    pins_by_key: dict[tuple[str, str], list] = defaultdict(list)
    pin_owners: dict[tuple[str, str], set] = defaultdict(set)
    for pin in context.pins:
        if pin.claim_id is not None and pin.claim_id not in scope_claims:
            note(pin.source, "integrity", "CONFLICT", "pin_outside_financial_scope", claim_id=pin.claim_id)
            continue
        if pin.line_id is not None and pin.line_id not in line_summaries and (
            pin.claim_id is not None and scope_claims[pin.claim_id].line_ids and pin.line_id not in scope_claims[pin.claim_id].line_ids
        ):
            note(pin.source, "integrity", "CONFLICT", "pin_outside_line_scope", claim_id=pin.claim_id, line_id=pin.line_id)
            continue
        pins_by_key[(pin.source, pin.assessment_id)].append(pin)
        pin_owners[(pin.source, pin.assessment_id)].add((pin.claim_id, pin.line_id, pin.negotiation_cycle_id))

    for (source, _aid), owners in pin_owners.items():
        if len(owners) > 1:
            note(source, "integrity", "CONFLICT", "pin_assessment_reused_across_scopes")

    matched_pins: set[tuple[str, str]] = set()
    py05_outputs: list[PY05FinancialContext] = []
    py07_outputs: list[PY07FinancialContext] = []
    py08_outputs: list[PY08FinancialContext] = []
    py11_outputs: list[PY11FinancialContext] = []

    def check_pin_and_evidence(source: str, value, model, assessment_id_str: str, created_at: datetime, valid_until: datetime | None, ruleset_version: str, *, claim_id=None, line_id=None, cycle_id=None, pathway_version=None):
        pins = pins_by_key.get((source, assessment_id_str), [])
        if len(pins) != 1:
            note(
                source,
                "integrity",
                "CONFLICT" if len(pins) > 1 else "UNKNOWN",
                "duplicate_upstream_pin" if len(pins) > 1 else "upstream_or_current_pin_missing",
                claim_id=claim_id,
                line_id=line_id,
            )
            return None
        pin = pins[0]
        matched_pins.add((source, assessment_id_str))
        try:
            refs = upstream_evidence(value)
        except Exception:
            note(source, "integrity", "UNKNOWN", "upstream_evidence_invalid", claim_id=claim_id, line_id=line_id)
            return None

        timestamps = [created_at, pin.valid_until] + ([valid_until] if valid_until is not None else [])
        if any(t.tzinfo is None or t.utcoffset() is None for t in timestamps):
            note(source, "integrity", "UNKNOWN", "upstream_time_unavailable", claim_id=claim_id, line_id=line_id, refs=refs)
            return None

        if (
            pin.contract_version != value.contract_version
            or pin.payload_digest != snapshot_digest(value)
            or pin.claim_id != claim_id
            or pin.line_id != line_id
            or pin.negotiation_cycle_id != cycle_id
        ):
            note(source, "integrity", "CONFLICT", "upstream_identity_or_digest_mismatch", claim_id=claim_id, line_id=line_id, refs=refs)
            return None

        if ruleset_version != pin.ruleset_version or (pin.pathway_version is not None and pathway_version != pin.pathway_version):
            note(source, "integrity", "UNKNOWN", "upstream_version_not_current", claim_id=claim_id, line_id=line_id, refs=refs)
            return None

        if created_at > now or pin.valid_until <= now or (valid_until is not None and valid_until <= now):
            note(source, "integrity", "UNKNOWN", "upstream_stale_or_future", claim_id=claim_id, line_id=line_id, refs=refs)
            return None

        if refs and not refs <= pin.verified_evidence_references:
            note(source, "integrity", "UNKNOWN", "upstream_evidence_unverified", claim_id=claim_id, line_id=line_id, refs=refs)
            return None
        if not refs and pin.verified_evidence_references:
            note(source, "integrity", "UNKNOWN", "upstream_evidence_missing", claim_id=claim_id, line_id=line_id)
            return None
        for ref in refs:
            try:
                doc_id = UUID(ref)
            except ValueError:
                continue
            doc = doc_map.get(doc_id)
            if doc is not None and (doc.dispute_id != scope.dispute_id or (doc.visibility != "SHARED" and doc.organization_id != payer_org_id)):
                note(source, "integrity", "UNKNOWN", "upstream_evidence_access_denied", claim_id=claim_id, line_id=line_id, refs=refs)
                return None
        if evidence_verifier is not None and refs:
            try:
                if evidence_verifier(refs) is not True:
                    note(source, "integrity", "UNKNOWN", "upstream_evidence_access_denied", claim_id=claim_id, line_id=line_id, refs=refs)
                    return None
            except Exception:
                note(source, "integrity", "UNKNOWN", "upstream_evidence_verifier_unavailable", claim_id=claim_id, line_id=line_id, refs=refs)
                return None
        return pin, refs

    # 1. PY-05
    if not isinstance(py05, (list, tuple)) or len(py05) > len(scope.claims) * 20:
        note("PY-05", "integrity", "UNKNOWN", "upstream_collection_invalid")
    else:
        seen_py05: dict[tuple[UUID, UUID | None], list[PY05FinancialContext]] = defaultdict(list)
        for raw in py05:
            try:
                val = clone_upstream(PY05FinancialContext, raw)
            except Exception:
                note("PY-05", "integrity", "UNKNOWN", "upstream_contract_invalid")
                continue
            observed.append({"source": "PY-05", "assessment_id": val.assessment_id, "payload_digest": snapshot_digest(val), "source_reference": val.source_reference})
            if val.dispute_id != scope.dispute_id or val.claim_id not in scope_claims:
                note("PY-05", "integrity", "CONFLICT", "py05_scope_mismatch", claim_id=val.claim_id, line_id=val.line_id)
                continue
            claim_rec = claim_map.get(val.claim_id)
            if claim_rec is None or val.output.claim_number != claim_rec.claim_number:
                note("PY-05", "integrity", "CONFLICT", "py05_claim_number_mismatch", claim_id=val.claim_id, line_id=val.line_id)
                continue
            if val.currency != request.financials.currency:
                note("PY-05", "integrity", "CONFLICT", "py05_currency_mismatch", claim_id=val.claim_id, line_id=val.line_id)
                continue
            if val.line_id is not None and val.line_id not in line_summaries:
                note("PY-05", "integrity", "CONFLICT", "py05_line_scope_mismatch", claim_id=val.claim_id, line_id=val.line_id)
                continue
            checked = check_pin_and_evidence(
                "PY-05", val, PY05FinancialContext, val.assessment_id, val.observed_at, val.valid_until,
                val.output.rule_version, claim_id=val.claim_id, line_id=val.line_id,
            )
            if checked is None:
                continue
            _, refs = checked
            seen_py05[(val.claim_id, val.line_id)].append(val)
            py05_outputs.append(val)
            retained.append(val)
            if val.output.status in {"conflict", "unknown", "fail"}:
                st = "CONFLICT" if val.output.status == "conflict" else "UNKNOWN" if val.output.status == "unknown" else "FAIL"
                note("PY-05", "qpa", st, f"py05_{val.output.status}", claim_id=val.claim_id, line_id=val.line_id, refs=refs)
            else:
                note("PY-05", "qpa", "READY", "py05_pass", claim_id=val.claim_id, line_id=val.line_id, refs=refs)
            if val.output.human_review_required:
                note("PY-05", "review", "REVIEW", "py05_human_review_required", claim_id=val.claim_id, line_id=val.line_id, refs=refs)
        for key, group in seen_py05.items():
            if len(group) > 1 and len({snapshot_digest(g) for g in group}) > 1:
                note("PY-05", "integrity", "CONFLICT", "duplicate_upstream_binding", claim_id=key[0], line_id=key[1])

    # 2. PY-07
    if not isinstance(py07, (list, tuple)) or len(py07) > len(scope.claims) * 20:
        note("PY-07", "integrity", "UNKNOWN", "upstream_collection_invalid")
    else:
        for raw in py07:
            try:
                val = clone_upstream(PY07FinancialContext, raw)
            except Exception:
                note("PY-07", "integrity", "UNKNOWN", "upstream_contract_invalid")
                continue
            a = val.assessment
            observed.append({"source": "PY-07", "assessment_id": str(a.assessment_id), "payload_digest": snapshot_digest(val), "source_reference": val.source_reference})
            if (
                a.dispute_id != scope.dispute_id
                or a.dispute_claim_id not in scope_claims
                or a.eligibility.dispute_id != str(scope.dispute_id)
                or a.eligibility.assessment_id != a.assessment_id
                or a.ruleset_version != a.eligibility.ruleset_version
            ):
                note("PY-07", "integrity", "CONFLICT", "py07_scope_or_identity_mismatch", claim_id=a.dispute_claim_id, line_id=a.line_item_id)
                continue
            if a.line_item_id is not None and a.line_item_id not in line_summaries:
                note("PY-07", "integrity", "CONFLICT", "py07_line_scope_mismatch", claim_id=a.dispute_claim_id, line_id=a.line_item_id)
                continue
            checked = check_pin_and_evidence(
                "PY-07", val, PY07FinancialContext, str(a.assessment_id), a.created_at, a.valid_until,
                a.ruleset_version, claim_id=a.dispute_claim_id, line_id=a.line_item_id,
                pathway_version=a.candidate_pathways.config_version,
            )
            if checked is None:
                continue
            _, refs = checked
            elig = a.eligibility
            status_str = str(elig.assessment_status)
            expected_elig = True if status_str == "PASS" else False if status_str == "FAIL" else None
            if elig.potential_federal_idr_eligibility is not expected_elig:
                note("PY-07", "integrity", "CONFLICT", "py07_eligibility_summary_conflict", claim_id=a.dispute_claim_id, line_id=a.line_item_id, refs=refs)
                continue
            py07_outputs.append(val)
            retained.append(val)
            if elig.conflicting_information or a.preparation.completeness.status == "conflict":
                eff = "CONFLICT"
            elif elig.validation_errors or elig.missing_information or not a.preparation.ready_for_assessment or a.preparation.completeness.status != "complete":
                eff = "UNKNOWN"
            else:
                eff = status_str if status_str in {"UNKNOWN", "CONFLICT"} else "READY"
            note("PY-07", "eligibility", eff, f"py07_{status_str.lower()}", claim_id=a.dispute_claim_id, line_id=a.line_item_id, refs=refs)
            if elig.human_review_required or a.candidate_pathways.human_review_required:
                note("PY-07", "review", "REVIEW", "py07_human_review_required", claim_id=a.dispute_claim_id, line_id=a.line_item_id, refs=refs)

    # 3. PY-08
    if not isinstance(py08, (list, tuple)) or len(py08) > len(scope.claims) * 20:
        note("PY-08", "integrity", "UNKNOWN", "upstream_collection_invalid")
    else:
        for raw in py08:
            try:
                val = clone_upstream(PY08FinancialContext, raw)
            except Exception:
                note("PY-08", "integrity", "UNKNOWN", "upstream_contract_invalid")
                continue
            v = val.assessment
            observed.append({"source": "PY-08", "assessment_id": str(v.assessment_id), "payload_digest": snapshot_digest(val), "source_reference": val.source_reference})
            claim_rec = claim_map.get(v.scope.claim_id)
            if (
                v.dispute_id != scope.dispute_id
                or v.scope.claim_id not in scope_claims
                or claim_rec is None
                or v.scope.claim_number != claim_rec.claim_number
                or (scope.negotiation_cycle_id is not None and v.scope.negotiation_cycle_id != scope.negotiation_cycle_id)
                or (v.scope.line_id is not None and v.scope.line_id not in line_summaries)
            ):
                note("PY-08", "integrity", "CONFLICT", "py08_scope_or_identity_mismatch", claim_id=v.scope.claim_id, line_id=v.scope.line_id)
                continue
            checked = check_pin_and_evidence(
                "PY-08", val, PY08FinancialContext, str(v.assessment_id), v.created_at, None,
                v.assessment.ruleset_version, claim_id=v.scope.claim_id, line_id=v.scope.line_id,
                cycle_id=v.scope.negotiation_cycle_id,
            )
            if checked is None:
                continue
            _, refs = checked
            py08_outputs.append(val)
            retained.append(val)
            overall = str(v.assessment.overall_assessment_status)
            if v.preparation_status == "CONFLICT" or overall == "CONFLICT" or v.assessment.conflicting_event_information:
                eff = "CONFLICT"
            elif v.preparation_status != "READY" or overall == "UNKNOWN" or not v.assessment.deadline_results:
                eff = "UNKNOWN"
            else:
                eff = "READY"
            note("PY-08", "deadline", eff, f"py08_{overall.lower()}", claim_id=v.scope.claim_id, line_id=v.scope.line_id, refs=refs)
            if v.assessment.human_review_required or any(r.human_review_required for r in v.lifecycle.results):
                note("PY-08", "review", "REVIEW", "py08_human_review_required", claim_id=v.scope.claim_id, line_id=v.scope.line_id, refs=refs)

    # 4. PY-11
    if not isinstance(py11, (list, tuple)) or len(py11) > 20:
        note("PY-11", "integrity", "UNKNOWN", "upstream_collection_invalid")
    else:
        for raw in py11:
            try:
                val = clone_upstream(PY11FinancialContext, raw)
            except Exception:
                note("PY-11", "integrity", "UNKNOWN", "upstream_contract_invalid")
                continue
            v = val.assessment
            observed.append({"source": "PY-11", "assessment_id": str(v.assessment_id), "payload_digest": snapshot_digest(val), "source_reference": val.source_reference})
            out_of_scope = any(
                member.claim_id not in scope_claims
                or (scope_claims[member.claim_id].line_ids and member.line_id not in scope_claims[member.claim_id].line_ids)
                or member.line_id not in line_summaries
                for member in v.scope.lines
            )
            if v.dispute_id != scope.dispute_id or v.scope.dispute_id != scope.dispute_id or out_of_scope:
                note("PY-11", "integrity", "CONFLICT", "py11_scope_mismatch")
                continue
            checked = check_pin_and_evidence(
                "PY-11", val, PY11FinancialContext, str(v.assessment_id), v.created_at, None,
                v.assessment.ruleset_version,
            )
            if checked is None:
                continue
            _, refs = checked
            py11_outputs.append(val)
            retained.append(val)
            b_status = str(v.assessment.overall_status)
            eff = "CONFLICT" if b_status == "CONFLICT" else "UNKNOWN" if b_status == "UNKNOWN" else "READY"
            note("PY-11", "batching", eff, f"py11_{b_status.lower()}", refs=refs)
            if v.assessment.human_review_required:
                note("PY-11", "review", "REVIEW", "py11_human_review_required", refs=refs)

    # Check if any declared pins had no matching supplied assessment
    for (source, aid), pin_list in pins_by_key.items():
        if (source, aid) not in matched_pins and pin_list:
            p = pin_list[0]
            note(source, "integrity", "UNKNOWN", "upstream_or_current_pin_missing", claim_id=p.claim_id, line_id=p.line_id)

    # Build QPA Comparison Summary (PY-05 + Canonical QPA)
    line_list = list(line_summaries.values())
    canonical_qpa_total = (
        _complete_sum([line.qpa_amount for line in line_list])
        if line_list and all(line.qpa_status == "AVAILABLE" for line in line_list)
        else None
    )
    paid_total = _complete_sum([line.paid_amount for line in line_list]) if line_list else None
    py05_validated_vals = [p.output.validated_qpa for p in py05_outputs if p.output.status == "pass" and p.output.validated_qpa is not None]
    py05_sum = sum(py05_validated_vals, ZERO) if py05_validated_vals else None

    qpa_warnings: list[str] = []
    qpa_status: str = "UNAVAILABLE"
    if any(line.qpa_status == "CONFLICT" for line in line_list):
        qpa_status = "CONFLICT"
        qpa_warnings.append("Canonical QPA records contain conflicting values.")
    elif py05_sum is not None and canonical_qpa_total is not None and py05_sum != canonical_qpa_total:
        qpa_status = "CONFLICT"
        note("PY-05", "qpa", "CONFLICT", "py05_canonical_qpa_conflict")
        qpa_warnings.append("PY-05 validated QPA disagrees with canonical QPA calculation total.")
    elif canonical_qpa_total is not None or py05_sum is not None:
        qpa_status = "AVAILABLE"
    elif any(line.qpa_status == "SUPPRESSED" for line in line_list):
        qpa_warnings.append("One or more canonical QPA records are suppressed and cannot be treated as zero.")

    effective_qpa = canonical_qpa_total if canonical_qpa_total is not None else py05_sum
    qpa_var = (paid_total - effective_qpa) if (paid_total is not None and effective_qpa is not None) else None
    qpa_pct = (
        (paid_total / effective_qpa * Decimal("100")).quantize(Decimal("0.01"))
        if (paid_total is not None and effective_qpa is not None and effective_qpa > ZERO)
        else None
    )
    qpa_comparison = QPAComparisonSummary(
        status=qpa_status,
        currency=request.financials.currency,
        py05_status=py05_outputs[-1].output.status if py05_outputs else None,
        py05_validated_qpa=py05_sum,
        canonical_qpa_total=canonical_qpa_total,
        paid_total=paid_total,
        variance_paid_minus_qpa=qpa_var,
        paid_as_pct_of_qpa=qpa_pct,
        benchmark_qpa_references=tuple(
            dict.fromkeys(line.qpa_source_reference for line in line_list if line.qpa_source_reference)
        ),
        warnings=tuple(qpa_warnings),
    )

    # Build proposed batch exposure summaries from PY-11 proposed_groups (proposal-only, never approved)
    batch_exposures: list[BatchExposureSummary] = []
    for p11 in py11_outputs:
        for group in p11.assessment.assessment.proposed_groups:
            group_lines: list[LineFinancialSummary] = []
            missing_metrics: list[str] = []
            for lid_str in group.included_line_item_ids:
                try:
                    lid = UUID(lid_str)
                except ValueError:
                    missing_metrics.append(f"invalid_line_id:{lid_str}")
                    continue
                ls = line_summaries.get(lid)
                if ls is None:
                    missing_metrics.append(f"line_unavailable:{lid_str}")
                else:
                    group_lines.append(ls)

            def group_sum(field_name: str) -> Decimal | None:
                if not group_lines or len(group_lines) != len(group.included_line_item_ids):
                    missing_metrics.append(field_name)
                    return None
                vals = [getattr(item, field_name) for item in group_lines]
                total = _complete_sum(vals)
                if total is None:
                    missing_metrics.append(field_name)
                return total

            billed_t = group_sum("billed_amount")
            allowed_t = group_sum("allowed_amount")
            paid_t = group_sum("paid_amount")
            disputed_t = group_sum("disputed_amount")
            qpa_t = group_sum("qpa_amount")
            cs_t = group_sum("cost_sharing_amount")

            batch_exposures.append(
                BatchExposureSummary(
                    group_id=group.group_id,
                    proposal_only=True,
                    human_review_required=True,
                    line_item_ids=tuple(group.included_line_item_ids),
                    currency=request.financials.currency,
                    billed_total=billed_t,
                    allowed_total=allowed_t,
                    paid_total=paid_t,
                    disputed_total=disputed_t,
                    qpa_total=qpa_t,
                    cost_sharing_total=cs_t,
                    missing_line_metrics=tuple(dict.fromkeys(missing_metrics)),
                    source_references=tuple(
                        dict.fromkeys(ref for gl in group_lines for ref in gl.source_references)
                    ),
                )
            )

    advisory = UpstreamAdvisorySummary(
        py05_status=py05_outputs[-1].output.status if py05_outputs else None,
        py07_status=str(py07_outputs[-1].assessment.eligibility.assessment_status) if py07_outputs else None,
        py07_potential_eligibility=(
            py07_outputs[-1].assessment.eligibility.potential_federal_idr_eligibility if py07_outputs else None
        ),
        py08_overall_status=str(py08_outputs[-1].assessment.assessment.overall_assessment_status) if py08_outputs else None,
        py08_risk_flags=(
            tuple(dict.fromkeys(flag for p8 in py08_outputs for flag in p8.assessment.assessment.compliance_risk_flags))
        ),
        py11_overall_status=str(py11_outputs[-1].assessment.assessment.overall_status) if py11_outputs else None,
        py11_proposed_group_count=sum(len(p11.assessment.assessment.proposed_groups) for p11 in py11_outputs),
        py11_human_review_required=(
            any(p11.assessment.assessment.human_review_required for p11 in py11_outputs) if py11_outputs else None
        ),
    )

    findings.sort(key=lambda f: (f.source, str(f.claim_id), str(f.line_id), f.component, f.code, f.references))
    evaluation = UpstreamEvaluation(
        request_digest=snapshot_digest(request),
        config_digest=snapshot_digest(config),
        findings=tuple(findings),
        snapshot=snapshot_json({"context": context, "retained": retained, "observed": observed}),
    )
    return evaluation, advisory, qpa_comparison, tuple(batch_exposures), tuple(findings)
