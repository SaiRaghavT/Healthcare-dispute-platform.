"""Synthetic in-memory Stage 3 canonical and typed upstream tests for PY-12; no DB writes."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from app.modules.payer_preidr.agents.py08_deadline_compliance import (
    evaluate_deadline_lifecycle,
    prepare_deadline_events,
    run_governed_py08,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import (
    CalendarRegistry,
    DeadlineRuleRegistry,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.lifecycle_schemas import (
    DeadlineEventScope,
    DeadlineMilestone,
)
from app.modules.payer_preidr.agents.py11_batching import run_py11
from app.modules.payer_preidr.agents.py11_batching.integration_schemas import CanonicalBatchScope
from app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentResponse
from app.modules.payer_preidr.agents.py12_financial_exposure import run_scoped_py12
from app.modules.payer_preidr.agents.py12_financial_exposure.canonical_adapter import (
    PY12CanonicalReadBase,
    prepare_canonical_financials,
    read_canonical_financial_records,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import (
    CanonicalFinancialRecords,
    CanonicalFinancialScope,
    PY05FinancialContext,
    PY07FinancialContext,
    PY08FinancialContext,
    PY11FinancialContext,
    TrustedFinancialContext,
    UpstreamFinancialPin,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import AssessmentStatus
from app.modules.payer_preidr.agents.py12_financial_exposure.upstream_adapter import upstream_evidence
from app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.py07_api_schemas import AssessmentResponse
from app.modules.payer_preidr.py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalLine
from app.modules.payer_preidr.py08_api_schemas import DeadlineAssessmentView
from app.modules.payer_preidr.py11_api_schemas import BatchAssessmentView
from app.modules.payer_preidr.qpa_schemas import QPAValidationOutput
from test_py08_rule_governance import NOW, environment

DISPUTE_ID = UUID("00000000-0000-0000-0000-000000001201")
PAYER_ORG = UUID("00000000-0000-0000-0000-000000001202")
PROVIDER_ORG = UUID("00000000-0000-0000-0000-000000001203")
CLAIM_ID = UUID("00000000-0000-0000-0000-000000001204")
LINE_1 = UUID("00000000-0000-0000-0000-000000001205")
LINE_2 = UUID("00000000-0000-0000-0000-000000001206")
DOC_SHARED = UUID("00000000-0000-0000-0000-000000001207")
DOC_PRIVATE = UUID("00000000-0000-0000-0000-000000001208")
IDR_SUB_ID = UUID("00000000-0000-0000-0000-000000001209")
CLAIM_NUM = "CLM-PY12-001"
CYCLE_ID = "cycle-py12-1"


def build_scope(**overrides):
    data = {
        "dispute_id": DISPUTE_ID,
        "claims": ({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1, LINE_2)},),
        "negotiation_cycle_id": CYCLE_ID,
        "caller_organization_id": PAYER_ORG,
    }
    data.update(overrides)
    return CanonicalFinancialScope.model_validate(data)


def build_records(**overrides):
    data = {
        "disputes": (
            {
                "dispute_id": DISPUTE_ID,
                "organization_id": PAYER_ORG,
                "opposing_organization_id": PROVIDER_ORG,
                "dispute_reference": "PIDR-1201",
                "dispute_type": "OON_EMERGENCY",
                "workflow_side": "PAYER",
                "status": "OPEN_NEGOTIATION",
                "currency": "USD",
                "source_system": "canonical-test",
                "organization_type": "PAYER",
                "opposing_organization_type": "PROVIDER",
            },
        ),
        "claims": (
            {
                "dispute_claim_id": CLAIM_ID,
                "dispute_id": DISPUTE_ID,
                "claim_number": CLAIM_NUM,
                "billed_amount": Decimal("500.00"),
                "allowed_amount": Decimal("250.00"),
                "paid_amount": Decimal("200.00"),
                "currency": "USD",
                "source_system": "canonical-test",
            },
        ),
        "lines": (
            {
                "line_item_id": LINE_1,
                "dispute_claim_id": CLAIM_ID,
                "dispute_id": DISPUTE_ID,
                "line_number": 1,
                "service_code": "99284",
                "service_code_system": "CPT",
                "service_date": date(2026, 11, 9),
                "billed_amount": Decimal("300.00"),
                "allowed_amount": Decimal("150.00"),
                "paid_amount": Decimal("120.00"),
                "disputed_amount": Decimal("180.00"),
                "currency": "USD",
                "source_system": "canonical-test",
            },
            {
                "line_item_id": LINE_2,
                "dispute_claim_id": CLAIM_ID,
                "dispute_id": DISPUTE_ID,
                "line_number": 2,
                "service_code": "99285",
                "service_code_system": "CPT",
                "service_date": date(2026, 11, 9),
                "billed_amount": Decimal("200.00"),
                "allowed_amount": Decimal("100.00"),
                "paid_amount": Decimal("80.00"),
                "disputed_amount": Decimal("120.00"),
                "currency": "USD",
                "source_system": "canonical-test",
            },
        ),
        "adjustments": (
            {
                "adjustment_id": UUID("00000000-0000-0000-0000-000000001210"),
                "dispute_claim_id": CLAIM_ID,
                "dispute_id": DISPUTE_ID,
                "group_code": "CO",
                "reason_code": "45",
                "adjustment_amount": Decimal("250.00"),
                "source_reference": "era://adj-1",
            },
        ),
        "financial_components": (
            {
                "financial_component_id": UUID("00000000-0000-0000-0000-000000001211"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_1,
                "component_type": "COST_SHARING",
                "amount": Decimal("30.00"),
                "currency": "USD",
                "amount_status": "REPORTED",
                "source_reference": "remit://cs-1",
            },
            {
                "financial_component_id": UUID("00000000-0000-0000-0000-000000001212"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_2,
                "component_type": "COST_SHARING",
                "amount": Decimal("20.00"),
                "currency": "USD",
                "amount_status": "REPORTED",
                "source_reference": "remit://cs-2",
            },
        ),
        "qpa_calculations": (
            {
                "qpa_id": UUID("00000000-0000-0000-0000-000000001213"),
                "line_item_id": LINE_1,
                "qpa_amount": Decimal("150.00"),
                "source_reference": "qpa://calc-1",
            },
            {
                "qpa_id": UUID("00000000-0000-0000-0000-000000001214"),
                "line_item_id": LINE_2,
                "qpa_amount": Decimal("100.00"),
                "source_reference": "qpa://calc-2",
            },
        ),
        "qpa_benchmark_matches": (),
        "offers": (
            {
                "offer_id": UUID("00000000-0000-0000-0000-000000001215"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_1,
                "offered_by_org_id": PAYER_ORG,
                "offer_round": 1,
                "offer_amount": Decimal("210.00"),
                "currency": "USD",
                "offer_type": "PAYER_OFFER",
                "visibility": "ORGANIZATION_PRIVATE",
            },
            {
                "offer_id": UUID("00000000-0000-0000-0000-000000001216"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_1,
                "offered_by_org_id": PROVIDER_ORG,
                "offer_round": 1,
                "offer_amount": Decimal("420.00"),
                "currency": "USD",
                "offer_type": "PROVIDER_COUNTEROFFER",
                "visibility": "ORGANIZATION_PRIVATE",
            },
            {
                "offer_id": UUID("00000000-0000-0000-0000-000000001217"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_1,
                "offered_by_org_id": PROVIDER_ORG,
                "offer_round": 2,
                "offer_amount": Decimal("350.00"),
                "currency": "USD",
                "offer_type": "PROVIDER_COUNTEROFFER",
                "visibility": "SHARED",
            },
        ),
        "open_negotiations": (
            {
                "negotiation_id": UUID("00000000-0000-0000-0000-000000001218"),
                "dispute_id": DISPUTE_ID,
                "initiated_by_org_id": PROVIDER_ORG,
                "notice_date": date(2026, 11, 10),
                "negotiation_start_date": date(2026, 11, 10),
                "negotiation_status": "OPEN",
                "evidence_document_id": DOC_SHARED,
                "visibility": "SHARED",
            },
        ),
        "idr_submissions": (
            {
                "idr_submission_id": IDR_SUB_ID,
                "dispute_id": DISPUTE_ID,
                "submitting_org_id": PAYER_ORG,
                "submission_status": "DRAFT",
            },
        ),
        "idr_outcomes": (
            {
                "idr_outcome_id": UUID("00000000-0000-0000-0000-000000001219"),
                "idr_submission_id": IDR_SUB_ID,
                "selected_party": "PENDING",
                "currency": "USD",
                "payment_status": "PENDING",
            },
        ),
        "documents": (
            {"document_id": DOC_SHARED, "dispute_id": DISPUTE_ID, "organization_id": PROVIDER_ORG, "visibility": "SHARED"},
            {"document_id": DOC_PRIVATE, "dispute_id": DISPUTE_ID, "organization_id": PROVIDER_ORG, "visibility": "ORGANIZATION_PRIVATE"},
        ),
    }
    data.update(overrides)
    return CanonicalFinancialRecords.model_validate(data)


def make_py05(amount="250.00", status="pass", currency="USD"):
    aid = "py05-assess-1"
    return PY05FinancialContext(
        contract_version="py05-qpa-v1",
        source_reference="py05://claim-1",
        assessment_id=aid,
        dispute_id=DISPUTE_ID,
        claim_id=CLAIM_ID,
        currency=currency,
        observed_at=NOW,
        valid_until=NOW + timedelta(hours=1),
        output=QPAValidationOutput(
            status=status,
            claim_number=CLAIM_NUM,
            validated_qpa=Decimal(amount) if status == "pass" else None,
            evidence_refs=["qpa-proof-1"],
            human_review_required=(status != "pass"),
            rule_version="py05-qpa-v1",
        ),
    )


def make_py07():
    aid = uuid4()
    scope = {"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "line_item_id": str(LINE_1)}
    return PY07FinancialContext(
        contract_version="py07-assessment-v1",
        source_reference="py07://line-1",
        assessment=AssessmentResponse(
            assessment_id=aid,
            dispute_id=DISPUTE_ID,
            dispute_claim_id=CLAIM_ID,
            line_item_id=LINE_1,
            assessment_digest="a" * 64,
            created_at=NOW,
            valid_until=NOW + timedelta(hours=1),
            ruleset_version="py07-test-v1",
            eligibility={
                "dispute_id": str(DISPUTE_ID),
                "assessment_id": aid,
                "correlation_id": "corr-py07",
                "assessment_status": "PASS",
                "potential_federal_idr_eligibility": True,
                "human_review_required": False,
                "evidence_references": ["elig-proof-1"],
                "ruleset_version": "py07-test-v1",
                "assessment_timestamp": NOW,
            },
            candidate_pathways={
                "scope": scope,
                "config_version": "py07-pathways-v1",
                "status": "UNKNOWN",
                "explanation_codes": ["synthetic-only"],
                "candidates": [
                    {
                        "pathway": "UNDETERMINED",
                        "status": "UNKNOWN",
                        "scope": scope,
                        "explanation_codes": ["synthetic-only"],
                        "explanation": "Synthetic test candidate.",
                        "evidence_references": ["elig-proof-1"],
                    }
                ],
            },
            preparation={
                "facts": [],
                "completeness": {"profile_id": "test", "profile_version": "v1", "status": "complete"},
                "ready_for_assessment": True,
                "human_review_required": False,
            },
        ),
    )


def make_py08():
    scope = DeadlineEventScope(
        dispute_id=DISPUTE_ID, claim_id=CLAIM_ID, claim_number=CLAIM_NUM, line_id=LINE_1, negotiation_cycle_id=CYCLE_ID
    )
    dispute = CanonicalDispute(dispute_id=DISPUTE_ID, organization_id=PAYER_ORG, organization_type="PAYER", workflow_side="PAYER")
    claim = CanonicalClaim(dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, claim_number=CLAIM_NUM)
    line = CanonicalLine(line_item_id=LINE_1, dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, line_number=1, service_date=date(2026, 11, 9))
    prepared = prepare_deadline_events(
        scope,
        dispute=dispute,
        claim=claim,
        line=line,
        negotiation_events=[
            {
                "record_id": "neg-start",
                "scope": scope,
                "event_type": "open_negotiation_start_date",
                "event_date": date(2026, 11, 10),
                "source_system": "synthetic",
                "source_reference": "neg://start",
                "evidence_references": ["deadline-proof-1"],
            }
        ],
        source_coverage=[
            {
                "source": src,
                "status": "available",
                "complete": True,
                "covered_through": NOW,
                "source_reference": "cov://test",
                "evidence_references": ["deadline-proof-1"],
            }
            for src in ("negotiation", "payment")
        ],
        assessment_timestamp=NOW,
        correlation_id="corr-py08",
    )
    cycle = prepared.cycles[0]
    cycle.request.plan_context = {"market": "synthetic-plan"}
    cycle.request.jurisdiction_context = {"state": "CA"}
    _, bundle, calendar, ctx = environment(mode="business_days")
    governed = run_governed_py08(
        cycle.request,
        context=ctx,
        registry=DeadlineRuleRegistry(bundles=(bundle,)),
        calendars=CalendarRegistry(calendars=(calendar,)),
    )
    life = evaluate_deadline_lifecycle(
        cycle,
        governed,
        [DeadlineMilestone(milestone_id="m-1", rule_id="TEST-DEADLINE", completion_event_type="idr_submission_date")],
    )
    payload = {
        "assessment_id": governed.assessment.assessment_id,
        "dispute_id": DISPUTE_ID,
        "scope": scope,
        "revision": 1,
        "created_at": NOW,
        "governing_timezone": governed.audit.governing_timezone,
        "assessment": governed.assessment,
        "preparation_status": prepared.status,
        "lifecycle": life,
        "governance_digest": snapshot_digest(governed.audit),
        "preparation_digest": snapshot_digest(prepared),
    }
    return PY08FinancialContext(
        contract_version="py08-assessment-v1",
        source_reference="py08://line-1",
        assessment=DeadlineAssessmentView(**payload, digest=snapshot_digest(payload)),
    )


def make_py11():
    b_res = run_py11(
        {
            "dispute_id": str(DISPUTE_ID),
            "assessment_timestamp": NOW.isoformat(),
            "line_items": [
                {
                    "line_item_id": str(LINE_1),
                    "claim_reference": {"availability": "available", "value": CLAIM_NUM},
                    "service_date": {"availability": "available", "value": "2026-11-09"},
                },
                {
                    "line_item_id": str(LINE_2),
                    "claim_reference": {"availability": "available", "value": CLAIM_NUM},
                    "service_date": {"availability": "available", "value": "2026-11-09"},
                },
            ],
        },
        {
            "allow_test_fixtures": True,
            "rules": [
                {
                    "rule_id": "BATCH-1",
                    "name": "Test Batch",
                    "rule_version": "v1",
                    "approval_status": "approved",
                    "enabled": True,
                    "fixture_only": True,
                    "source_reference": "batch://rule-1",
                    "grouping_criteria": [{"field": "claim_reference", "mode": "must_match"}],
                }
            ],
        },
    )
    b_scope = CanonicalBatchScope(
        dispute_id=DISPUTE_ID,
        lines=(
            {"claim_id": CLAIM_ID, "line_id": LINE_1, "negotiation_cycle_id": CYCLE_ID},
            {"claim_id": CLAIM_ID, "line_id": LINE_2, "negotiation_cycle_id": CYCLE_ID},
        ),
    )
    view = BatchAssessmentView(
        assessment_id=b_res.assessment_id,
        dispute_id=DISPUTE_ID,
        scope=b_scope,
        scope_key="b" * 64,
        revision=1,
        created_at=NOW,
        assessment=b_res,
        governance_digest="c" * 64,
        runtime_digest="d" * 64,
        digest="e" * 64,
    )
    return PY11FinancialContext(
        contract_version="py11-assessment-v1",
        source_reference="py11://batch-1",
        assessment=view,
    )


def make_pin(source: str, ctx_obj):
    if source == "PY-05":
        return UpstreamFinancialPin(
            source="PY-05",
            contract_version=ctx_obj.contract_version,
            claim_id=ctx_obj.claim_id,
            line_id=ctx_obj.line_id,
            assessment_id=ctx_obj.assessment_id,
            payload_digest=snapshot_digest(ctx_obj),
            ruleset_version=ctx_obj.output.rule_version,
            valid_until=NOW + timedelta(hours=1),
            verified_evidence_references=upstream_evidence(ctx_obj),
        )
    if source == "PY-07":
        a = ctx_obj.assessment
        return UpstreamFinancialPin(
            source="PY-07",
            contract_version=ctx_obj.contract_version,
            claim_id=a.dispute_claim_id,
            line_id=a.line_item_id,
            assessment_id=str(a.assessment_id),
            payload_digest=snapshot_digest(ctx_obj),
            ruleset_version=a.ruleset_version,
            pathway_version=a.candidate_pathways.config_version,
            valid_until=NOW + timedelta(hours=1),
            verified_evidence_references=upstream_evidence(ctx_obj),
        )
    if source == "PY-08":
        v = ctx_obj.assessment
        return UpstreamFinancialPin(
            source="PY-08",
            contract_version=ctx_obj.contract_version,
            claim_id=v.scope.claim_id,
            line_id=v.scope.line_id,
            negotiation_cycle_id=v.scope.negotiation_cycle_id,
            assessment_id=str(v.assessment_id),
            payload_digest=snapshot_digest(ctx_obj),
            ruleset_version=v.assessment.ruleset_version,
            valid_until=NOW + timedelta(hours=1),
            verified_evidence_references=upstream_evidence(ctx_obj),
        )
    v = ctx_obj.assessment
    return UpstreamFinancialPin(
        source="PY-11",
        contract_version=ctx_obj.contract_version,
        assessment_id=str(v.assessment_id),
        payload_digest=snapshot_digest(ctx_obj),
        ruleset_version=v.assessment.ruleset_version,
        valid_until=NOW + timedelta(hours=1),
        verified_evidence_references=upstream_evidence(ctx_obj),
    )


def base_request(**overrides):
    data = {
        "dispute_id": str(DISPUTE_ID),
        "correlation_id": "corr-py12-stage3",
        "assessment_timestamp": NOW.isoformat(),
        "financials": {"currency": "USD"},
        "scenarios": [
            {
                "scenario_id": "settle-1",
                "scenario_type": "settlement",
                "proposed_settlement_amount": "50.00",
                "currency": "USD",
                "administrative_fee": "0",
                "idre_fee": "0",
                "operating_cost": "0",
                "legal_cost": "0",
                "timing_cost": "0",
            }
        ],
    }
    data.update(overrides)
    return data


def test_aggregate_canonical_paid_amount_is_not_inferred_as_initial_payment():
    prepared, summaries, findings, _records = prepare_canonical_financials(
        base_request(),
        build_scope(),
        build_records(),
    )

    assert findings == ()
    assert prepared.financials.initial_payment is None
    assert prepared.financials.additional_payments == []
    assert summaries[0][0].paid_amount == Decimal("200.00")


def test_valid_canonical_and_all_four_upstream_aggregation_with_downstream():
    p05, p07, p08, p11 = make_py05(), make_py07(), make_py08(), make_py11()
    ctx = TrustedFinancialContext(
        scope=build_scope(),
        evaluation_at=NOW,
        pins=(make_pin("PY-05", p05), make_pin("PY-07", p07), make_pin("PY-08", p08), make_pin("PY-11", p11)),
    )
    res = run_scoped_py12(
        base_request(),
        context=ctx,
        records=build_records(),
        py05=(p05,),
        py07=(p07,),
        py08=(p08,),
        py11=(p11,),
    )
    assert res.status == "READY"
    assessment = res.assessment
    summary = res.summary
    assert assessment.current_payment_total is None
    assert assessment.remaining_disputed_amount is None
    assert assessment.scenarios[0].lifetime_exposure is None
    assert summary.qpa_comparison.status == "AVAILABLE"
    assert summary.qpa_comparison.canonical_qpa_total == Decimal("250.00")
    assert summary.qpa_comparison.variance_paid_minus_qpa == Decimal("-50.00")
    assert summary.qpa_comparison.paid_as_pct_of_qpa == Decimal("80.00")
    assert summary.claims[0].cost_sharing_amount == Decimal("50.00")
    assert summary.claims[0].adjustment_total == Decimal("250.00")
    # Private opposing offer (420.00) must be redacted; payer private (210.00) + shared provider (350.00) visible
    assert summary.negotiation_and_idr.private_records_redacted == 1
    assert summary.negotiation_and_idr.visible_offer_count == 2
    assert summary.negotiation_and_idr.latest_provider_offer == Decimal("350.00")
    assert summary.negotiation_and_idr.latest_payer_offer == Decimal("210.00")
    # Proposed batch exposure is strictly proposal-only
    assert len(summary.batch_exposures) == 1
    assert summary.batch_exposures[0].proposal_only is True
    assert summary.batch_exposures[0].paid_total == Decimal("200.00")
    assert summary.batch_exposures[0].qpa_total == Decimal("250.00")
    assert summary.batch_exposures[0].cost_sharing_total == Decimal("50.00")

    # Downstream PY-13, PY-15, PY-16 accept result.assessment unchanged
    triage = run_py13({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py12_financial_context": assessment})
    neg = run_py15({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py12_financial_context": assessment})
    ready = run_py16({"dispute_id": str(DISPUTE_ID), "py12_financial_result": assessment})
    assert triage.dispute_id == neg.dispute_id == ready.dispute_id == str(DISPUTE_ID)


def test_select_only_sqlite_session_read_and_pending_writes_rejected():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.connect().execution_options(schema_translate_map={"public": None}) as conn:
        PY12CanonicalReadBase.metadata.create_all(conn)
        conn.commit()

    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def record_sql(_conn, _cursor, statement, *_args):
        statements.append(statement.strip().upper())

    with Session(engine, autoflush=False) as session:
        session.add(
            PY12CanonicalReadBase.registry._class_registry["_DisputeCase"](
                dispute_id=DISPUTE_ID,
                organization_id=PAYER_ORG,
                workflow_side="PAYER",
                organization_type="PAYER",
                currency="USD",
            )
        )
        # Verify pending writes raise before any query runs
        with pytest.raises(ValueError, match="canonical_reader_has_pending_writes"):
            read_canonical_financial_records(session, build_scope())
        session.rollback()

    dispute_tbl = PY12CanonicalReadBase.metadata.tables["public.dispute_case"]
    claim_tbl = PY12CanonicalReadBase.metadata.tables["public.dispute_claim"]
    line_tbl = PY12CanonicalReadBase.metadata.tables["public.dispute_line_item"]
    with engine.execution_options(schema_translate_map={"public": None}).begin() as conn:
        conn.execute(
            dispute_tbl.insert().values(
                dispute_id=DISPUTE_ID,
                organization_id=PAYER_ORG,
                workflow_side="PAYER",
                organization_type="PAYER",
                currency="USD",
            )
        )
        conn.execute(
            claim_tbl.insert().values(
                dispute_claim_id=CLAIM_ID,
                dispute_id=DISPUTE_ID,
                claim_number=CLAIM_NUM,
                billed_amount=Decimal("500.00"),
                paid_amount=Decimal("200.00"),
                currency="USD",
            )
        )
        conn.execute(
            line_tbl.insert().values(
                line_item_id=LINE_1,
                dispute_claim_id=CLAIM_ID,
                dispute_id=DISPUTE_ID,
                line_number=1,
                billed_amount=Decimal("500.00"),
                paid_amount=Decimal("200.00"),
                disputed_amount=Decimal("300.00"),
                currency="USD",
            )
        )
    statements.clear()
    with Session(engine, autoflush=False) as session:
        res = run_scoped_py12(
            base_request(),
            context=TrustedFinancialContext(
                scope=build_scope(claims=({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1,)},)),
                evaluation_at=NOW,
            ),
            session=session,
        )
    assert res.status == "READY"
    assert res.assessment.current_payment_total is None
    assert statements and all(stmt.startswith("SELECT") for stmt in statements)


def test_scope_mismatch_and_unauthorized_org_and_non_payer_fail_closed():
    # Wrong caller organization
    ctx = TrustedFinancialContext(scope=build_scope(caller_organization_id=PROVIDER_ORG), evaluation_at=NOW)
    res = run_scoped_py12(base_request(), context=ctx, records=build_records())
    assert res.status == "CONFLICT"
    assert res.assessment.status == AssessmentStatus.CONFLICT
    assert any(f.code == "canonical_organization_unauthorized" for f in res.findings)

    # Non-PAYER workflow_side
    records = build_records()
    bad_dispute = records.disputes[0].model_copy(update={"workflow_side": "PROVIDER", "organization_type": "PROVIDER"})
    res2 = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW),
        records=build_records(disputes=(bad_dispute,)),
    )
    assert res2.status == "CONFLICT"
    assert any(f.code == "canonical_not_payer_scope" for f in res2.findings)


def test_conflicting_amounts_and_py05_canonical_qpa_conflict():
    # Claim vs line paid_amount mismatch
    records = build_records()
    bad_claim = records.claims[0].model_copy(update={"paid_amount": Decimal("999.00")})
    res = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW),
        records=build_records(claims=(bad_claim,)),
    )
    assert res.status == "CONFLICT"
    assert any(f.code == "canonical_claim_line_paid_amount_mismatch" for f in res.findings)

    # PY-05 validated QPA disagrees with canonical QPA total
    p05 = make_py05(amount="999.00")
    res2 = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW, pins=(make_pin("PY-05", p05),)),
        records=build_records(),
        py05=(p05,),
    )
    assert res2.status == "CONFLICT"
    assert any(f.code == "py05_canonical_qpa_conflict" for f in res2.findings)


def test_stale_and_unverified_upstream_produce_unknown_not_invented_values():
    p05 = make_py05()
    stale_pin = make_pin("PY-05", p05).model_copy(update={"valid_until": NOW - timedelta(seconds=1)})
    res = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW, pins=(stale_pin,)),
        records=build_records(),
        py05=(p05,),
    )
    assert res.status == "UNKNOWN"
    assert res.assessment.status == AssessmentStatus.UNKNOWN
    assert any(f.code == "upstream_stale_or_future" for f in res.findings)
    assert res.summary.qpa_comparison.py05_validated_qpa is None

    # Unverified evidence reference
    unverified_pin = make_pin("PY-05", p05).model_copy(update={"verified_evidence_references": frozenset()})
    res2 = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW, pins=(unverified_pin,)),
        records=build_records(),
        py05=(p05,),
    )
    assert res2.status == "UNKNOWN"
    assert any(f.code == "upstream_evidence_unverified" for f in res2.findings)


def test_currency_mismatch_and_duplicate_records_rejected():
    records = build_records()
    eur_line = records.lines[1].model_copy(update={"currency": "EUR"})
    res = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW),
        records=build_records(lines=(records.lines[0], eur_line)),
    )
    assert res.status == "CONFLICT"
    assert any(f.code == "canonical_currency_mismatch" for f in res.findings)

    # Duplicate line record
    res2 = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW),
        records=build_records(lines=(records.lines[0], records.lines[0], records.lines[1])),
    )
    assert res2.status == "CONFLICT"
    assert any(f.code == "duplicate_canonical_record" for f in res2.findings)


def test_suppressed_qpa_and_cost_sharing_are_never_treated_as_zero():
    records = build_records(
        qpa_calculations=(
            {"qpa_id": UUID("00000000-0000-0000-0000-000000001213"), "line_item_id": LINE_1, "qpa_amount": None, "suppression_token": "^"},
            {"qpa_id": UUID("00000000-0000-0000-0000-000000001214"), "line_item_id": LINE_2, "qpa_amount": Decimal("100.00")},
        ),
        financial_components=(
            {
                "financial_component_id": UUID("00000000-0000-0000-0000-000000001211"),
                "dispute_id": DISPUTE_ID,
                "line_item_id": LINE_1,
                "component_type": "COST_SHARING",
                "amount": None,
                "currency": "USD",
                "amount_status": "SUPPRESSED",
                "original_value_token": "*",
            },
        ),
    )
    p11 = make_py11()
    res = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW, pins=(make_pin("PY-11", p11),)),
        records=records,
        py11=(p11,),
    )
    assert res.status == "READY"
    summary = res.summary
    assert summary.qpa_comparison.status == "UNAVAILABLE"
    assert summary.qpa_comparison.canonical_qpa_total is None
    assert summary.claims[0].lines[0].qpa_status == "SUPPRESSED"
    assert summary.claims[0].lines[0].cost_sharing_status == "SUPPRESSED"
    assert summary.claims[0].cost_sharing_amount is None
    assert summary.batch_exposures[0].qpa_total is None
    assert summary.batch_exposures[0].cost_sharing_total is None
    assert "qpa_amount" in summary.batch_exposures[0].missing_line_metrics
    assert "cost_sharing_amount" in summary.batch_exposures[0].missing_line_metrics


def test_private_evidence_document_blocks_canonical_and_upstream():
    records = build_records()
    bad_neg = records.open_negotiations[0].model_copy(update={"evidence_document_id": DOC_PRIVATE})
    res = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW),
        records=build_records(open_negotiations=(bad_neg,)),
    )
    assert res.status == "UNKNOWN"
    assert any(f.code == "canonical_evidence_access_denied" for f in res.findings)

    # Evidence verifier callback denial blocks upstream
    p05 = make_py05()
    res2 = run_scoped_py12(
        base_request(),
        context=TrustedFinancialContext(scope=build_scope(), evaluation_at=NOW, pins=(make_pin("PY-05", p05),)),
        records=build_records(),
        py05=(p05,),
        evidence_verifier=lambda _refs: False,
    )
    assert res2.status == "UNKNOWN"
    assert any(f.code == "upstream_evidence_access_denied" for f in res2.findings)
