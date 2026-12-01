"""Read-only SELECT-only canonical financial snapshot adapter; no writes or inferred amounts."""
from __future__ import annotations

from collections import defaultdict
from datetime import date as Date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, Date as SADate, DateTime, Integer, Numeric, SmallInteger, String, Text, Uuid, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ..py07_eligibility_pathway.governance_schemas import snapshot_json
from .integration_schemas import (
    CanonicalClaimAdjustmentRecord,
    CanonicalClaimRecord,
    CanonicalDisputeRecord,
    CanonicalDocumentRecord,
    CanonicalFinancialComponentRecord,
    CanonicalFinancialRecords,
    CanonicalFinancialScope,
    CanonicalIDROutcomeRecord,
    CanonicalIDRSubmissionRecord,
    CanonicalLineRecord,
    CanonicalOfferRecord,
    CanonicalOpenNegotiationRecord,
    CanonicalQPABenchmarkMatchRecord,
    CanonicalQPACalculationRecord,
    ClaimFinancialSummary,
    IntegrationFinding,
    LineFinancialSummary,
    NegotiationAndIDRSummary,
)
from .schemas import ClaimFinancials, FinancialAssessmentRequest, POSITIVE_ADJUSTMENT_KINDS, revalidate

ZERO = Decimal("0")
COST_SHARING_COMPONENT_TYPES = frozenset({"COST_SHARING", "COST_SHARING_AMOUNT", "DEDUCTIBLE", "COINSURANCE", "COPAY"})


class PY12CanonicalReadBase(DeclarativeBase):
    """Strictly read-only ORM mappings for canonical public tables; never used for DDL or writes."""


class _DisputeCase(PY12CanonicalReadBase):
    __tablename__ = "dispute_case"
    __table_args__ = {"schema": "public"}
    dispute_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    opposing_organization_id: Mapped[UUID | None] = mapped_column(Uuid)
    dispute_reference: Mapped[str | None] = mapped_column(String(80))
    dispute_type: Mapped[str | None] = mapped_column(String(30))
    workflow_side: Mapped[str] = mapped_column(String(10))
    status: Mapped[str | None] = mapped_column(String(40))
    currency: Mapped[str | None] = mapped_column(String(3))
    source_system: Mapped[str | None] = mapped_column(String(80))
    organization_type: Mapped[str] = mapped_column(String(30))
    opposing_organization_type: Mapped[str | None] = mapped_column(String(30))


class _DisputeClaim(PY12CanonicalReadBase):
    __tablename__ = "dispute_claim"
    __table_args__ = {"schema": "public"}
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    claim_number: Mapped[str] = mapped_column(String(100))
    claim_type: Mapped[str | None] = mapped_column(String(30))
    claim_status: Mapped[str | None] = mapped_column(String(30))
    billed_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    allowed_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    source_system: Mapped[str | None] = mapped_column(String(80))


class _DisputeLineItem(PY12CanonicalReadBase):
    __tablename__ = "dispute_line_item"
    __table_args__ = {"schema": "public"}
    line_item_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    line_number: Mapped[int] = mapped_column(Integer)
    service_code: Mapped[str | None] = mapped_column(String(80))
    service_code_system: Mapped[str | None] = mapped_column(String(255))
    service_date: Mapped[Date | None] = mapped_column(SADate)
    units: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    billed_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    allowed_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    paid_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    disputed_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    source_system: Mapped[str | None] = mapped_column(String(80))


class _ClaimAdjustment(PY12CanonicalReadBase):
    __tablename__ = "claim_adjustment"
    __table_args__ = {"schema": "public"}
    adjustment_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    group_code: Mapped[str] = mapped_column(String(10))
    reason_code: Mapped[str] = mapped_column(String(10))
    adjustment_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    source_system: Mapped[str | None] = mapped_column(String(50))
    source_reference: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _FinancialComponent(PY12CanonicalReadBase):
    __tablename__ = "financial_component"
    __table_args__ = {"schema": "public"}
    financial_component_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    line_item_id: Mapped[UUID | None] = mapped_column(Uuid)
    component_type: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    amount_status: Mapped[str | None] = mapped_column(String(30))
    original_value_token: Mapped[str | None] = mapped_column(String(40))
    source_reference: Mapped[str | None] = mapped_column(String(160))
    effective_date: Mapped[Date | None] = mapped_column(SADate)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _QPACalculation(PY12CanonicalReadBase):
    __tablename__ = "qpa_calculation"
    __table_args__ = {"schema": "public"}
    qpa_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    line_item_id: Mapped[UUID] = mapped_column(Uuid)
    qpa_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    qpa_year: Mapped[int | None] = mapped_column(SmallInteger)
    geographic_region: Mapped[str | None] = mapped_column(String(120))
    specialty: Mapped[str | None] = mapped_column(String(120))
    service_code: Mapped[str | None] = mapped_column(String(80))
    methodology: Mapped[str | None] = mapped_column(String(80))
    source_type: Mapped[str | None] = mapped_column(String(30))
    source_reference: Mapped[str | None] = mapped_column(String(160))
    suppression_token: Mapped[str | None] = mapped_column(String(30))
    calculated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _QPABenchmarkMatch(PY12CanonicalReadBase):
    __tablename__ = "qpa_benchmark_match"
    __table_args__ = {"schema": "public"}
    match_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    line_item_id: Mapped[UUID] = mapped_column(Uuid)
    benchmark_record_id: Mapped[int] = mapped_column(BigInteger)
    match_status: Mapped[str] = mapped_column(String(30))
    benchmark_qpa: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    benchmark_qpa_raw: Mapped[str | None] = mapped_column(String(100))
    suppression_status: Mapped[str | None] = mapped_column(String(30))
    is_selected: Mapped[bool] = mapped_column(Boolean)
    match_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))


class _Offer(PY12CanonicalReadBase):
    __tablename__ = "offer"
    __table_args__ = {"schema": "public"}
    offer_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    line_item_id: Mapped[UUID | None] = mapped_column(Uuid)
    offered_by_org_id: Mapped[UUID] = mapped_column(Uuid)
    offer_round: Mapped[int | None] = mapped_column(Integer)
    offer_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    offer_type: Mapped[str] = mapped_column(String(20))
    offer_status: Mapped[str | None] = mapped_column(String(20))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    visibility: Mapped[str] = mapped_column(String(30))


class _OpenNegotiation(PY12CanonicalReadBase):
    __tablename__ = "open_negotiation"
    __table_args__ = {"schema": "public"}
    negotiation_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    initiated_by_org_id: Mapped[UUID] = mapped_column(Uuid)
    notice_date: Mapped[Date] = mapped_column(SADate)
    negotiation_start_date: Mapped[Date] = mapped_column(SADate)
    negotiation_end_date: Mapped[Date | None] = mapped_column(SADate)
    negotiation_status: Mapped[str | None] = mapped_column(String(25))
    agreement_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    agreement_date: Mapped[Date | None] = mapped_column(SADate)
    evidence_document_id: Mapped[UUID | None] = mapped_column(Uuid)
    visibility: Mapped[str] = mapped_column(String(30))


class _IDRSubmission(PY12CanonicalReadBase):
    __tablename__ = "idr_submission"
    __table_args__ = {"schema": "public"}
    idr_submission_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    submitting_org_id: Mapped[UUID] = mapped_column(Uuid)
    certified_idr_entity: Mapped[str | None] = mapped_column(String(255))
    federal_idr_id: Mapped[str | None] = mapped_column(String(120))
    submission_type: Mapped[str | None] = mapped_column(String(30))
    submission_date: Mapped[Date | None] = mapped_column(SADate)
    selection_date: Mapped[Date | None] = mapped_column(SADate)
    fee_status: Mapped[str | None] = mapped_column(String(25))
    submission_status: Mapped[str | None] = mapped_column(String(30))
    portal_reference: Mapped[str | None] = mapped_column(String(160))


class _IDROutcome(PY12CanonicalReadBase):
    __tablename__ = "idr_outcome"
    __table_args__ = {"schema": "public"}
    idr_outcome_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    idr_submission_id: Mapped[UUID] = mapped_column(Uuid)
    selected_party: Mapped[str | None] = mapped_column(String(20))
    determination_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    determination_date: Mapped[Date | None] = mapped_column(SADate)
    payment_due_date: Mapped[Date | None] = mapped_column(SADate)
    payment_status: Mapped[str | None] = mapped_column(String(25))
    source_reference: Mapped[str | None] = mapped_column(String(160))


class _Document(PY12CanonicalReadBase):
    __tablename__ = "document"
    __table_args__ = {"schema": "public"}
    document_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID | None] = mapped_column(Uuid)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    visibility: Mapped[str] = mapped_column(String(30))


def read_canonical_financial_records(session, scope: CanonicalFinancialScope) -> CanonicalFinancialRecords:
    """SELECT-only canonical reader; never flush/commit/rollback/close the caller session."""
    scope = revalidate(CanonicalFinancialScope, scope)
    if session.new or session.dirty or session.deleted:
        raise ValueError("canonical_reader_has_pending_writes")
    claim_ids = scope.claim_ids
    line_ids = scope.line_ids
    opts = {"schema_translate_map": {"public": None}} if session.get_bind().dialect.name == "sqlite" else {}

    def run_select(stmt):
        if opts:
            stmt = stmt.execution_options(**opts)
        return tuple(dict(row) for row in session.execute(stmt).mappings().all())

    with session.no_autoflush:
        disputes = run_select(
            select(
                _DisputeCase.dispute_id, _DisputeCase.organization_id, _DisputeCase.opposing_organization_id,
                _DisputeCase.dispute_reference, _DisputeCase.dispute_type, _DisputeCase.workflow_side,
                _DisputeCase.status, _DisputeCase.currency, _DisputeCase.source_system,
                _DisputeCase.organization_type, _DisputeCase.opposing_organization_type,
            ).where(_DisputeCase.dispute_id == scope.dispute_id)
        )
        claims = run_select(
            select(
                _DisputeClaim.dispute_claim_id, _DisputeClaim.dispute_id, _DisputeClaim.claim_number,
                _DisputeClaim.claim_type, _DisputeClaim.claim_status, _DisputeClaim.billed_amount,
                _DisputeClaim.allowed_amount, _DisputeClaim.paid_amount, _DisputeClaim.currency,
                _DisputeClaim.source_system,
            ).where(_DisputeClaim.dispute_claim_id.in_(claim_ids))
        )
        line_stmt = select(
            _DisputeLineItem.line_item_id, _DisputeLineItem.dispute_claim_id, _DisputeLineItem.dispute_id,
            _DisputeLineItem.line_number, _DisputeLineItem.service_code, _DisputeLineItem.service_code_system,
            _DisputeLineItem.service_date, _DisputeLineItem.units, _DisputeLineItem.billed_amount,
            _DisputeLineItem.allowed_amount, _DisputeLineItem.paid_amount, _DisputeLineItem.disputed_amount,
            _DisputeLineItem.currency, _DisputeLineItem.source_system,
        )
        if line_ids:
            line_stmt = line_stmt.where(_DisputeLineItem.line_item_id.in_(line_ids))
        else:
            line_stmt = line_stmt.where(_DisputeLineItem.dispute_claim_id.in_(claim_ids))
        lines = run_select(line_stmt)
        fetched_line_ids = {row["line_item_id"] for row in lines} | line_ids
        adjustments = run_select(
            select(
                _ClaimAdjustment.adjustment_id, _ClaimAdjustment.dispute_claim_id, _ClaimAdjustment.dispute_id,
                _ClaimAdjustment.group_code, _ClaimAdjustment.reason_code, _ClaimAdjustment.adjustment_amount,
                _ClaimAdjustment.source_system, _ClaimAdjustment.source_reference, _ClaimAdjustment.created_at,
            ).where(_ClaimAdjustment.dispute_claim_id.in_(claim_ids))
        )
        components = run_select(
            select(
                _FinancialComponent.financial_component_id, _FinancialComponent.dispute_id,
                _FinancialComponent.line_item_id, _FinancialComponent.component_type,
                _FinancialComponent.amount, _FinancialComponent.currency, _FinancialComponent.amount_status,
                _FinancialComponent.original_value_token, _FinancialComponent.source_reference,
                _FinancialComponent.effective_date, _FinancialComponent.notes, _FinancialComponent.created_at,
            ).where(_FinancialComponent.dispute_id == scope.dispute_id)
        )
        qpa_calcs = (
            run_select(
                select(
                    _QPACalculation.qpa_id, _QPACalculation.line_item_id, _QPACalculation.qpa_amount,
                    _QPACalculation.qpa_year, _QPACalculation.geographic_region, _QPACalculation.specialty,
                    _QPACalculation.service_code, _QPACalculation.methodology, _QPACalculation.source_type,
                    _QPACalculation.source_reference, _QPACalculation.suppression_token,
                    _QPACalculation.calculated_at,
                ).where(_QPACalculation.line_item_id.in_(fetched_line_ids))
            )
            if fetched_line_ids
            else ()
        )
        qpa_matches = (
            run_select(
                select(
                    _QPABenchmarkMatch.match_id, _QPABenchmarkMatch.line_item_id,
                    _QPABenchmarkMatch.benchmark_record_id, _QPABenchmarkMatch.match_status,
                    _QPABenchmarkMatch.benchmark_qpa, _QPABenchmarkMatch.benchmark_qpa_raw,
                    _QPABenchmarkMatch.suppression_status, _QPABenchmarkMatch.is_selected,
                    _QPABenchmarkMatch.match_score,
                ).where(_QPABenchmarkMatch.line_item_id.in_(fetched_line_ids))
            )
            if fetched_line_ids
            else ()
        )
        offers = run_select(
            select(
                _Offer.offer_id, _Offer.dispute_id, _Offer.line_item_id, _Offer.offered_by_org_id,
                _Offer.offer_round, _Offer.offer_amount, _Offer.currency, _Offer.offer_type,
                _Offer.offer_status, _Offer.submitted_at, _Offer.response_due_at, _Offer.visibility,
            ).where(_Offer.dispute_id == scope.dispute_id)
        )
        open_negs = run_select(
            select(
                _OpenNegotiation.negotiation_id, _OpenNegotiation.dispute_id,
                _OpenNegotiation.initiated_by_org_id, _OpenNegotiation.notice_date,
                _OpenNegotiation.negotiation_start_date, _OpenNegotiation.negotiation_end_date,
                _OpenNegotiation.negotiation_status, _OpenNegotiation.agreement_amount,
                _OpenNegotiation.agreement_date, _OpenNegotiation.evidence_document_id,
                _OpenNegotiation.visibility,
            ).where(_OpenNegotiation.dispute_id == scope.dispute_id)
        )
        idr_subs = run_select(
            select(
                _IDRSubmission.idr_submission_id, _IDRSubmission.dispute_id,
                _IDRSubmission.submitting_org_id, _IDRSubmission.certified_idr_entity,
                _IDRSubmission.federal_idr_id, _IDRSubmission.submission_type,
                _IDRSubmission.submission_date, _IDRSubmission.selection_date,
                _IDRSubmission.fee_status, _IDRSubmission.submission_status,
                _IDRSubmission.portal_reference,
            ).where(_IDRSubmission.dispute_id == scope.dispute_id)
        )
        sub_ids = {row["idr_submission_id"] for row in idr_subs}
        idr_outcomes = (
            run_select(
                select(
                    _IDROutcome.idr_outcome_id, _IDROutcome.idr_submission_id, _IDROutcome.selected_party,
                    _IDROutcome.determination_amount, _IDROutcome.currency, _IDROutcome.determination_date,
                    _IDROutcome.payment_due_date, _IDROutcome.payment_status, _IDROutcome.source_reference,
                ).where(_IDROutcome.idr_submission_id.in_(sub_ids))
            )
            if sub_ids
            else ()
        )
        documents = run_select(
            select(
                _Document.document_id, _Document.dispute_id, _Document.organization_id, _Document.visibility,
            ).where(_Document.dispute_id == scope.dispute_id)
        )

    return CanonicalFinancialRecords(
        disputes=disputes,
        claims=claims,
        lines=lines,
        adjustments=adjustments,
        financial_components=components,
        qpa_calculations=qpa_calcs,
        qpa_benchmark_matches=qpa_matches,
        offers=offers,
        open_negotiations=open_negs,
        idr_submissions=idr_subs,
        idr_outcomes=idr_outcomes,
        documents=documents,
    )


def _index_unique(rows, key_field: str, expected_ids: set | None, note):
    grouped = defaultdict(list)
    for row in rows:
        grouped[getattr(row, key_field)].append(row)
    for identifier, items in grouped.items():
        if expected_ids is not None and identifier not in expected_ids:
            note("unexpected_canonical_record", "CONFLICT")
        if len(items) > 1:
            code = "duplicate_canonical_record" if len({snapshot_json(i) for i in items}) == 1 else "conflicting_canonical_record"
            note(code, "CONFLICT")
    return {k: v[0] for k, v in grouped.items() if len(v) == 1}


def _sum_complete(values: list[Decimal | None]) -> Decimal | None:
    if not values or any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), ZERO)


def prepare_canonical_financials(
    payload: FinancialAssessmentRequest,
    scope: CanonicalFinancialScope,
    records: CanonicalFinancialRecords,
):
    """Validate ownership/visibility/currency and build canonical financial summaries."""
    request = revalidate(FinancialAssessmentRequest, payload)
    scope = revalidate(CanonicalFinancialScope, scope)
    records = revalidate(CanonicalFinancialRecords, records)
    findings: list[IntegrationFinding] = []

    def note(code: str, status: str = "CONFLICT", *, claim_id: UUID | None = None, line_id: UUID | None = None, refs=()):
        findings.append(
            IntegrationFinding(
                source="canonical",
                component="ownership" if "owner" in code or "scope" in code or "payer" in code or "unauthorized" in code else "financials",
                status=status,
                code=code,
                claim_id=claim_id,
                line_id=line_id,
                references=tuple(sorted(set(refs))),
            )
        )

    try:
        req_dispute = UUID(request.dispute_id)
    except ValueError:
        req_dispute = None
    if req_dispute != scope.dispute_id:
        note("canonical_dispute_mismatch", "CONFLICT")

    disputes = _index_unique(records.disputes, "dispute_id", {scope.dispute_id}, note)
    claims = _index_unique(records.claims, "dispute_claim_id", scope.claim_ids, note)
    lines = _index_unique(records.lines, "line_item_id", scope.line_ids or None, note)

    dispute: CanonicalDisputeRecord | None = disputes.get(scope.dispute_id)
    if dispute is None:
        note("canonical_dispute_unavailable", "UNKNOWN")
        return None, None, tuple(findings), records

    if dispute.workflow_side != "PAYER" or dispute.organization_type != "PAYER":
        note("canonical_not_payer_scope", "CONFLICT", refs=(f"public.dispute_case/{dispute.dispute_id}",))
    if scope.caller_organization_id is not None and dispute.organization_id != scope.caller_organization_id:
        note("canonical_organization_unauthorized", "CONFLICT", refs=(f"public.dispute_case/{dispute.dispute_id}",))

    payer_org_id = dispute.organization_id
    doc_map = {doc.document_id: doc for doc in records.documents if doc.dispute_id == scope.dispute_id}

    def is_visible(visibility: str, org_id: UUID) -> bool:
        return visibility == "SHARED" or org_id == payer_org_id

    claim_summaries: list[ClaimFinancialSummary] = []
    all_line_summaries: dict[UUID, LineFinancialSummary] = {}
    observed_currencies: set[str] = {request.financials.currency}
    if dispute.currency:
        observed_currencies.add(dispute.currency)
    all_sources: list[str] = [f"public.dispute_case/{dispute.dispute_id}"]

    lines_by_claim: dict[UUID, list[CanonicalLineRecord]] = defaultdict(list)
    for line in lines.values():
        lines_by_claim[line.dispute_claim_id].append(line)

    adj_by_claim: dict[UUID, list[CanonicalClaimAdjustmentRecord]] = defaultdict(list)
    for adj in records.adjustments:
        if adj.dispute_id != scope.dispute_id or adj.dispute_claim_id not in scope.claim_ids:
            note("canonical_adjustment_ownership_mismatch", "CONFLICT", claim_id=adj.dispute_claim_id)
            continue
        adj_by_claim[adj.dispute_claim_id].append(adj)

    comp_by_line: dict[UUID | None, list[CanonicalFinancialComponentRecord]] = defaultdict(list)
    for comp in records.financial_components:
        if comp.dispute_id != scope.dispute_id:
            note("canonical_component_ownership_mismatch", "CONFLICT", line_id=comp.line_item_id)
            continue
        if comp.amount is not None and comp.currency and (comp.amount_status or "REPORTED") == "REPORTED":
            observed_currencies.add(comp.currency)
        comp_by_line[comp.line_item_id].append(comp)

    qpa_by_line: dict[UUID, list[CanonicalQPACalculationRecord]] = defaultdict(list)
    for qpa in records.qpa_calculations:
        qpa_by_line[qpa.line_item_id].append(qpa)

    match_by_line: dict[UUID, list[CanonicalQPABenchmarkMatchRecord]] = defaultdict(list)
    for match in records.qpa_benchmark_matches:
        match_by_line[match.line_item_id].append(match)

    for selection in scope.claims:
        claim = claims.get(selection.claim_id)
        if claim is None:
            note("canonical_claim_unavailable", "UNKNOWN", claim_id=selection.claim_id)
            continue
        if claim.dispute_id != scope.dispute_id or claim.claim_number != selection.claim_number:
            note(
                "canonical_claim_ownership_mismatch",
                "CONFLICT",
                claim_id=selection.claim_id,
                refs=(f"public.dispute_claim/{claim.dispute_claim_id}",),
            )
            continue
        if claim.currency:
            observed_currencies.add(claim.currency)
        claim_ref = f"public.dispute_claim/{claim.dispute_claim_id}"
        all_sources.append(claim_ref)
        claim_sources = [claim_ref]

        if selection.line_ids:
            selected_lines: list[CanonicalLineRecord] = []
            for lid in selection.line_ids:
                line = lines.get(lid)
                if line is None:
                    note("canonical_line_unavailable", "UNKNOWN", claim_id=claim.dispute_claim_id, line_id=lid)
                    continue
                if line.dispute_id != scope.dispute_id or line.dispute_claim_id != claim.dispute_claim_id:
                    note(
                        "canonical_line_ownership_mismatch",
                        "CONFLICT",
                        claim_id=claim.dispute_claim_id,
                        line_id=lid,
                        refs=(f"public.dispute_line_item/{lid}",),
                    )
                    continue
                selected_lines.append(line)
        else:
            selected_lines = sorted(lines_by_claim.get(claim.dispute_claim_id, []), key=lambda x: (x.line_number, str(x.line_item_id)))
            for line in selected_lines:
                if line.dispute_id != scope.dispute_id:
                    note("canonical_line_ownership_mismatch", "CONFLICT", claim_id=claim.dispute_claim_id, line_id=line.line_item_id)

        line_summaries: list[LineFinancialSummary] = []
        for line in selected_lines:
            if line.currency:
                observed_currencies.add(line.currency)
            line_ref = f"public.dispute_line_item/{line.line_item_id}"
            line_sources = [line_ref]
            all_sources.append(line_ref)

            # Resolve authoritative QPA for this line
            qpa_rows = qpa_by_line.get(line.line_item_id, [])
            qpa_amount: Decimal | None = None
            qpa_status: Literal["AVAILABLE", "SUPPRESSED", "UNAVAILABLE", "CONFLICT"] = "UNAVAILABLE"
            qpa_source_ref: str | None = None
            if qpa_rows:
                suppressed = [r for r in qpa_rows if r.suppression_token]
                numeric = [r for r in qpa_rows if r.qpa_amount is not None and not r.suppression_token]
                distinct_vals = {r.qpa_amount for r in numeric}
                if len(distinct_vals) > 1 or (numeric and suppressed):
                    qpa_status = "CONFLICT"
                    note("canonical_qpa_conflict", "CONFLICT", claim_id=claim.dispute_claim_id, line_id=line.line_item_id, refs=(line_ref,))
                elif numeric:
                    qpa_amount = numeric[0].qpa_amount
                    qpa_status = "AVAILABLE"
                    qpa_source_ref = numeric[0].source_reference or f"public.qpa_calculation/{numeric[0].qpa_id}/qpa_amount"
                    line_sources.append(qpa_source_ref)
                elif suppressed:
                    qpa_status = "SUPPRESSED"
                    qpa_source_ref = suppressed[0].source_reference or f"public.qpa_calculation/{suppressed[0].qpa_id}/suppression_token"
                    line_sources.append(qpa_source_ref)
            else:
                selected_matches = [m for m in match_by_line.get(line.line_item_id, []) if m.is_selected]
                if len(selected_matches) > 1 and len({m.benchmark_qpa for m in selected_matches}) > 1:
                    qpa_status = "CONFLICT"
                    note("canonical_qpa_benchmark_conflict", "CONFLICT", claim_id=claim.dispute_claim_id, line_id=line.line_item_id)
                elif selected_matches:
                    m = selected_matches[0]
                    qpa_source_ref = f"public.qpa_benchmark_match/{m.match_id}"
                    line_sources.append(qpa_source_ref)
                    if m.suppression_status in {"SUPPRESSED", "SPECIAL_MARKER", "NOT_REPORTED"} or m.benchmark_qpa is None:
                        qpa_status = "SUPPRESSED" if m.suppression_status in {"SUPPRESSED", "SPECIAL_MARKER"} else "UNAVAILABLE"
                    else:
                        qpa_amount = m.benchmark_qpa
                        qpa_status = "AVAILABLE"

            qpa_var_paid = (line.paid_amount - qpa_amount) if (line.paid_amount is not None and qpa_amount is not None) else None
            qpa_var_billed = (line.billed_amount - qpa_amount) if (line.billed_amount is not None and qpa_amount is not None) else None
            paid_pct_qpa = (
                (line.paid_amount / qpa_amount * Decimal("100")).quantize(Decimal("0.01"))
                if (line.paid_amount is not None and qpa_amount is not None and qpa_amount > ZERO)
                else None
            )

            # Resolve cost-sharing strictly from authoritative financial_component rows
            line_comps = [c for c in comp_by_line.get(line.line_item_id, []) if c.component_type.upper() in COST_SHARING_COMPONENT_TYPES]
            cs_amount: Decimal | None = None
            cs_status: Literal["AVAILABLE", "SUPPRESSED", "UNAVAILABLE", "CONFLICT"] = "UNAVAILABLE"
            if line_comps:
                reported = [c for c in line_comps if (c.amount_status or "REPORTED") == "REPORTED" and c.amount is not None]
                suppressed_cs = [c for c in line_comps if (c.amount_status or "") in {"SUPPRESSED", "REDACTED"} or c.original_value_token]
                if suppressed_cs and not reported:
                    cs_status = "SUPPRESSED"
                elif reported and len(reported) == len(line_comps):
                    cs_amount = sum((c.amount for c in reported if c.amount is not None), ZERO)
                    cs_status = "AVAILABLE"
                elif reported and suppressed_cs:
                    cs_status = "CONFLICT"
                    note("canonical_cost_sharing_partial_suppression", "CONFLICT", claim_id=claim.dispute_claim_id, line_id=line.line_item_id)
                for c in line_comps:
                    line_sources.append(c.source_reference or f"public.financial_component/{c.financial_component_id}")

            all_sources.extend(line_sources)
            summary = LineFinancialSummary(
                line_item_id=line.line_item_id,
                dispute_claim_id=claim.dispute_claim_id,
                line_number=line.line_number,
                service_code=line.service_code,
                currency=line.currency or claim.currency or dispute.currency,
                billed_amount=line.billed_amount,
                allowed_amount=line.allowed_amount,
                paid_amount=line.paid_amount,
                disputed_amount=line.disputed_amount,
                qpa_amount=qpa_amount,
                qpa_status=qpa_status,
                qpa_source_reference=qpa_source_ref,
                qpa_variance_vs_paid=qpa_var_paid,
                qpa_variance_vs_billed=qpa_var_billed,
                paid_pct_of_qpa=paid_pct_qpa,
                cost_sharing_amount=cs_amount,
                cost_sharing_status=cs_status,
                source_references=tuple(dict.fromkeys(line_sources)),
            )
            line_summaries.append(summary)
            all_line_summaries[line.line_item_id] = summary

        # Reconcile claim header vs line sums where both exist
        line_billed = _sum_complete([ls.billed_amount for ls in line_summaries]) if line_summaries else None
        line_allowed = _sum_complete([ls.allowed_amount for ls in line_summaries]) if line_summaries else None
        line_paid = _sum_complete([ls.paid_amount for ls in line_summaries]) if line_summaries else None
        line_disputed = _sum_complete([ls.disputed_amount for ls in line_summaries]) if line_summaries else None
        line_cs = _sum_complete([ls.cost_sharing_amount for ls in line_summaries]) if line_summaries else None

        for label, header_val, line_val in (
            ("billed_amount", claim.billed_amount, line_billed),
            ("allowed_amount", claim.allowed_amount, line_allowed),
            ("paid_amount", claim.paid_amount, line_paid),
        ):
            if header_val is not None and line_val is not None and header_val != line_val:
                note(
                    f"canonical_claim_line_{label}_mismatch",
                    "CONFLICT",
                    claim_id=claim.dispute_claim_id,
                    refs=(claim_ref,),
                )

        claim_adjs = adj_by_claim.get(claim.dispute_claim_id, [])
        adj_total = sum((a.adjustment_amount for a in claim_adjs), ZERO) if claim_adjs else None
        for a in claim_adjs:
            ref = a.source_reference or f"public.claim_adjustment/{a.adjustment_id}/adjustment_amount"
            claim_sources.append(ref)
            all_sources.append(ref)

        eff_billed = claim.billed_amount if claim.billed_amount is not None else line_billed
        eff_allowed = claim.allowed_amount if claim.allowed_amount is not None else line_allowed
        eff_paid = claim.paid_amount if claim.paid_amount is not None else line_paid

        claim_summaries.append(
            ClaimFinancialSummary(
                dispute_claim_id=claim.dispute_claim_id,
                claim_number=claim.claim_number,
                currency=claim.currency or dispute.currency,
                billed_amount=eff_billed,
                allowed_amount=eff_allowed,
                paid_amount=eff_paid,
                adjustment_total=adj_total,
                adjustment_count=len(claim_adjs),
                disputed_amount=line_disputed,
                cost_sharing_amount=line_cs,
                lines=tuple(line_summaries),
                source_references=tuple(dict.fromkeys(claim_sources)),
            )
        )

    # Filter visible offers, negotiations, and IDR context
    private_redacted = 0
    visible_offers: list[CanonicalOfferRecord] = []
    for offer in records.offers:
        if offer.dispute_id != scope.dispute_id:
            note("canonical_offer_ownership_mismatch", "CONFLICT")
            continue
        if not is_visible(offer.visibility, offer.offered_by_org_id):
            private_redacted += 1
            continue
        if offer.currency:
            observed_currencies.add(offer.currency)
        visible_offers.append(offer)
        all_sources.append(f"public.offer/{offer.offer_id}")

    visible_negs: list[CanonicalOpenNegotiationRecord] = []
    for neg in records.open_negotiations:
        if neg.dispute_id != scope.dispute_id:
            note("canonical_negotiation_ownership_mismatch", "CONFLICT")
            continue
        if not is_visible(neg.visibility, neg.initiated_by_org_id):
            private_redacted += 1
            continue
        if neg.evidence_document_id is not None:
            doc = doc_map.get(neg.evidence_document_id)
            if doc is None or not is_visible(doc.visibility, doc.organization_id):
                note("canonical_evidence_access_denied", "UNKNOWN", refs=(f"public.document/{neg.evidence_document_id}",))
            else:
                all_sources.append(f"public.document/{doc.document_id}")
        visible_negs.append(neg)
        all_sources.append(f"public.open_negotiation/{neg.negotiation_id}")

    sub_ids = {s.idr_submission_id for s in records.idr_submissions if s.dispute_id == scope.dispute_id}
    if any(s.dispute_id != scope.dispute_id for s in records.idr_submissions):
        note("canonical_idr_submission_ownership_mismatch", "CONFLICT")
    for s in records.idr_submissions:
        if s.dispute_id == scope.dispute_id:
            all_sources.append(f"public.idr_submission/{s.idr_submission_id}")

    valid_outcomes: list[CanonicalIDROutcomeRecord] = []
    for out in records.idr_outcomes:
        if out.idr_submission_id not in sub_ids:
            note("canonical_idr_outcome_ownership_mismatch", "CONFLICT")
            continue
        if out.currency:
            observed_currencies.add(out.currency)
        valid_outcomes.append(out)
        all_sources.append(out.source_reference or f"public.idr_outcome/{out.idr_outcome_id}")

    if len(observed_currencies) > 1:
        note("canonical_currency_mismatch", "CONFLICT", refs=tuple(sorted(observed_currencies)))

    # Aggregate dispute-wide canonical amounts and reconcile with caller-supplied request
    canonical_billed = _sum_complete([c.billed_amount for c in claim_summaries]) if claim_summaries else None
    canonical_allowed = _sum_complete([c.allowed_amount for c in claim_summaries]) if claim_summaries else None
    canonical_paid = _sum_complete([c.paid_amount for c in claim_summaries]) if claim_summaries else None
    canonical_disputed = _sum_complete([c.disputed_amount for c in claim_summaries]) if claim_summaries else None

    fin = request.financials
    if fin.billed_amount is not None and canonical_billed is not None and fin.billed_amount != canonical_billed:
        note("caller_canonical_billed_mismatch", "CONFLICT")
    if fin.allowed_amount is not None and canonical_allowed is not None and fin.allowed_amount != canonical_allowed:
        note("caller_canonical_allowed_mismatch", "CONFLICT")
    if fin.disputed_amount is not None and canonical_disputed is not None and fin.disputed_amount != canonical_disputed:
        note("caller_canonical_disputed_mismatch", "CONFLICT")

    caller_entries = ([fin.initial_payment] if fin.initial_payment else []) + list(fin.additional_payments)
    if caller_entries and canonical_paid is not None:
        # Compare the same net payment history used by exposure calculations.
        # Canonical adjustment summaries are never inferred as payment events.
        caller_paid = sum((e.amount for e in caller_entries), ZERO) + sum(
            (e.amount if e.kind in POSITIVE_ADJUSTMENT_KINDS else -e.amount for e in fin.adjustments), ZERO
        )
        if caller_paid != canonical_paid:
            note("caller_canonical_paid_mismatch", "CONFLICT")

    payer_offers = sorted(
        [o for o in visible_offers if o.offered_by_org_id == payer_org_id],
        key=lambda o: (o.offer_round or 0, str(o.offer_id)),
    )
    provider_offers = sorted(
        [o for o in visible_offers if o.offered_by_org_id != payer_org_id],
        key=lambda o: (o.offer_round or 0, str(o.offer_id)),
    )
    latest_neg = visible_negs[-1] if visible_negs else None
    latest_outcome = valid_outcomes[-1] if valid_outcomes else None

    neg_idr_summary = NegotiationAndIDRSummary(
        active_cycle_status=latest_neg.negotiation_status if latest_neg else None,
        agreement_amount=latest_neg.agreement_amount if latest_neg else None,
        visible_offer_count=len(visible_offers),
        latest_payer_offer=payer_offers[-1].offer_amount if payer_offers else None,
        latest_provider_offer=provider_offers[-1].offer_amount if provider_offers else None,
        private_records_redacted=private_redacted,
        idr_submissions_count=len(sub_ids),
        idr_determination_amount=latest_outcome.determination_amount if latest_outcome else None,
        idr_selected_party=latest_outcome.selected_party if latest_outcome else None,
        idr_payment_status=latest_outcome.payment_status if latest_outcome else None,
        currency=fin.currency,
        source_references=tuple(dict.fromkeys(all_sources)),
    )

    if any(f.status in {"CONFLICT", "UNKNOWN"} for f in findings):
        return None, (claim_summaries, all_line_summaries, neg_idr_summary, tuple(dict.fromkeys(all_sources))), tuple(findings), records

    # Aggregate paid amounts are evidence summaries, not payment-event evidence.
    prepared_fin = ClaimFinancials(
        currency=fin.currency,
        billed_amount=fin.billed_amount if fin.billed_amount is not None else canonical_billed,
        allowed_amount=fin.allowed_amount if fin.allowed_amount is not None else canonical_allowed,
        disputed_amount=fin.disputed_amount if fin.disputed_amount is not None else canonical_disputed,
        remaining_disputed_amount=fin.remaining_disputed_amount,
        initial_payment=fin.initial_payment,
        additional_payments=fin.additional_payments,
        adjustments=fin.adjustments,
        source_references=list(dict.fromkeys([*fin.source_references, *all_sources])),
    )
    prepared_request = request.model_copy(update={"financials": prepared_fin})
    return prepared_request, (claim_summaries, all_line_summaries, neg_idr_summary, tuple(dict.fromkeys(all_sources))), tuple(findings), records
