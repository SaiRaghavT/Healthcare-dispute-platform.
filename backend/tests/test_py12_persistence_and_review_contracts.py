"""Stage 5A unit tests for PY-12 persistence models, API contracts, and human-review lifecycle (no live DB)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from pydantic import ValidationError
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from app.modules.payer_preidr.agents.py12_financial_exposure import (
    PRODUCTION_FINANCIAL_REGISTRY,
    TrustedFinancialGovernanceContext,
    run_governed_py12,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import (
    CanonicalClaimRecord,
    CanonicalDisputeRecord,
    CanonicalFinancialRecords,
    CanonicalFinancialScope,
    CanonicalLineRecord,
    NegotiationAndIDRSummary,
    QPAComparisonSummary,
    ScopedFinancialSummary,
    TrustedFinancialContext,
    UpstreamAdvisorySummary,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.review_schemas import (
    PY12ReviewAction,
    PY12ReviewDisposition,
    PY12ReviewPackage,
    PY12ReviewState,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.review_service import (
    PY12ReviewWorkflowError,
    apply_py12_review_transition,
    create_py12_review_package,
)
from app.modules.payer_preidr.py12_api_schemas import (
    AssessFinancialBody,
    CreateFinancialReviewBody,
    FinancialAssessmentView,
    FinancialAuditEventView,
    FinancialReviewTransitionBody,
    FinancialReviewView,
)
from app.modules.payer_preidr.py12_persistence_models import PY12Base

DISPUTE_ID = UUID("11111111-1111-1111-1111-111111111111")
CLAIM_ID = UUID("22222222-2222-2222-2222-222222222222")
LINE_1 = UUID("33333333-3333-3333-3333-333333333331")
PAYER_ORG = UUID("44444444-4444-4444-4444-444444444444")
ASSESS_ID = UUID("99999999-9999-9999-9999-999999999999")
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
HEX_A = "a" * 64
HEX_B = "b" * 64


def _governed_result():
    scope = CanonicalFinancialScope(
        dispute_id=DISPUTE_ID,
        caller_organization_id=PAYER_ORG,
        claims=({"claim_id": CLAIM_ID, "claim_number": "CLM-5A-1", "line_ids": (LINE_1,)},),
    )
    records = CanonicalFinancialRecords(
        disputes=(
            CanonicalDisputeRecord(
                dispute_id=DISPUTE_ID,
                organization_id=PAYER_ORG,
                workflow_side="PAYER",
                organization_type="PAYER",
                currency="USD",
            ),
        ),
        claims=(
            CanonicalClaimRecord(
                dispute_claim_id=CLAIM_ID,
                dispute_id=DISPUTE_ID,
                claim_number="CLM-5A-1",
                billed_amount=Decimal("500.00"),
                allowed_amount=Decimal("300.00"),
                paid_amount=Decimal("200.00"),
                currency="USD",
            ),
        ),
        lines=(
            CanonicalLineRecord(
                line_item_id=LINE_1,
                dispute_claim_id=CLAIM_ID,
                dispute_id=DISPUTE_ID,
                line_number=1,
                billed_amount=Decimal("500.00"),
                allowed_amount=Decimal("300.00"),
                paid_amount=Decimal("200.00"),
                disputed_amount=Decimal("300.00"),
                currency="USD",
            ),
        ),
    )
    payload = {
        "dispute_id": str(DISPUTE_ID),
        "assessment_id": str(ASSESS_ID),
        "correlation_id": "corr-5a-001",
        "assessment_timestamp": NOW.isoformat(),
        "financials": {
            "currency": "USD",
            "billed_amount": "500.00",
            "allowed_amount": "300.00",
            "disputed_amount": "300.00",
            "initial_payment": {
                "entry_id": "P-1",
                "amount": "200.00",
                "currency": "USD",
                "kind": "payment",
                "source_reference": "EV-P-1",
            },
        },
        "scenarios": [
            {
                "scenario_id": "base",
                "scenario_type": "baseline",
                "currency": "USD",
                "not_applicable_costs": ["administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost"],
            }
        ],
    }
    policy = TrustedFinancialGovernanceContext(
        evaluation_at=NOW,
        governing_timezone="America/Chicago",
        expected_registry_digest=PRODUCTION_FINANCIAL_REGISTRY.digest,
        canonical_scope_digest=snapshot_digest(scope),
    )
    return run_governed_py12(
        payload,
        governance=policy,
        context=TrustedFinancialContext(scope=scope, evaluation_at=NOW),
        records=records,
    ), scope


def test_persistence_models_cover_all_py12_entities_and_compile_postgres_ddl():
    assert PRODUCTION_FINANCIAL_REGISTRY.bundles == ()
    expected_tables = {
        "pre_idr_payer.py12_access_grants",
        "pre_idr_payer.py12_rule_bundles",
        "pre_idr_payer.py12_release_records",
        "pre_idr_payer.py12_assessments",
        "pre_idr_payer.py12_scope_members",
        "pre_idr_payer.py12_assessment_pins",
        "pre_idr_payer.py12_evaluation_snapshots",
        "pre_idr_payer.py12_assessment_heads",
        "pre_idr_payer.py12_reviews",
        "pre_idr_payer.py12_review_revisions",
        "pre_idr_payer.py12_audit_events",
        "pre_idr_payer.py12_idempotency",
    }
    assert set(PY12Base.metadata.tables.keys()) == expected_tables

    dialect = postgresql.dialect()
    compiled = "\n".join(
        str(CreateTable(table).compile(dialect=dialect)) for table in PY12Base.metadata.tables.values()
    )
    assert "CREATE TABLE pre_idr_payer.py12_assessments" in compiled
    assert "REFERENCES public.dispute_case (dispute_id)" in compiled
    assert "REFERENCES public.organization (organization_id)" in compiled
    assert "REFERENCES public.dispute_claim (dispute_claim_id, dispute_id)" in compiled
    assert "REFERENCES public.dispute_line_item (line_item_id, dispute_id)" in compiled
    assert "NOT_REQUIRED" in compiled and "REJECTED" in compiled and "IN_REVIEW" in compiled
    assert "CREATE TABLE public." not in compiled


def test_protected_api_contracts_reject_client_authority_and_enforce_cas_bounds():
    body = AssessFinancialBody(
        claims=({"claim_id": CLAIM_ID, "claim_number": "CLM-1", "line_ids": (LINE_1,)},),
        scenarios=({"scenario_id": "s1", "scenario_type": "settlement", "proposed_settlement_amount": "150.00", "currency": "USD"},),
        correlation_id="corr-1",
    )
    assert body.expected_head_revision == 0 and body.expected_head_digest is None

    # Extra caller-supplied governance/trust fields are forbidden
    with pytest.raises(ValidationError):
        AssessFinancialBody.model_validate(
            {
                "claims": [{"claim_id": str(CLAIM_ID), "claim_number": "CLM-1", "line_ids": [str(LINE_1)]}],
                "correlation_id": "corr-1",
                "approved": True,
            }
        )

    # CAS revision and digest must be paired
    with pytest.raises(ValidationError):
        AssessFinancialBody(
            claims=({"claim_id": CLAIM_ID, "claim_number": "CLM-1", "line_ids": (LINE_1,)},),
            correlation_id="corr-1",
            expected_head_revision=1,
            expected_head_digest=None,
        )

    # Transition validation rules
    with pytest.raises(ValidationError):
        FinancialReviewTransitionBody(
            expected_revision=1,
            expected_package_digest=HEX_A,
            assessment_digest=HEX_B,
            action=PY12ReviewAction.COMPLETE,
            disposition=PY12ReviewDisposition.REJECTED,
            rationale="invalid complete with reject disposition",
            evidence_references=("EV-1",),
        )

    CreateFinancialReviewBody(expected_assessment_digest=HEX_A, correlation_id="corr-rev-1")
    gov_res, scope = _governed_result()
    view = FinancialAssessmentView(
        assessment_id=ASSESS_ID,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        scope=scope,
        scope_key=snapshot_digest(scope),
        revision=1,
        actor_reference="assessor-1@payer.example",
        created_at=NOW,
        selection_status=gov_res.audit.selection_status,
        evaluation_status=gov_res.audit.evaluation_status,
        assessment=gov_res.assessment,
        summary=ScopedFinancialSummary(
            reconciliation_status="UNKNOWN",
            currency="USD",
            qpa_comparison=QPAComparisonSummary(status="UNAVAILABLE", currency="USD"),
            negotiation_and_idr=NegotiationAndIDRSummary(currency="USD"),
            upstream_advisory=UpstreamAdvisorySummary(),
        ),
        governance_digest=gov_res.audit.digest,
        canonical_digest=gov_res.audit.canonical_digest,
        upstream_digest=gov_res.audit.upstream_digest,
        runtime_digest=gov_res.audit.policy_digest,
        digest=HEX_A,
    )
    assert view.is_settlement_authorization is False
    assert view.is_payment_authorization is False

    audit_view = FinancialAuditEventView(
        event_id=uuid4(),
        dispute_id=DISPUTE_ID,
        assessment_id=ASSESS_ID,
        revision=1,
        actor_reference="assessor-1@payer.example",
        operation="assessment.execute",
        occurred_at=NOW,
        payload_digest=HEX_A,
    )
    assert audit_view.operation == "assessment.execute"


def test_review_lifecycle_all_five_states_maker_checker_and_non_overwrite():
    gov_res, _ = _governed_result()
    orig_audit_digest = gov_res.audit.digest
    orig_result_digest = gov_res.audit.result_digest

    pkg = create_py12_review_package(
        gov_res,
        dispute_id=DISPUTE_ID,
        payer_organization_id=PAYER_ORG,
        assessment_digest=orig_result_digest,
        assessment_actor_reference="assessor-1@payer.example",
    )
    assert pkg.state == PY12ReviewState.PENDING
    assert pkg.revision == 0
    assert pkg.is_payment_authorization is False

    # Maker-checker: assessment creator cannot start/complete/reject their own review
    with pytest.raises(PY12ReviewWorkflowError, match="Assessment creator cannot"):
        apply_py12_review_transition(
            pkg,
            actor_reference="assessor-1@payer.example",
            occurred_at=NOW + timedelta(minutes=1),
            expected_revision=0,
            expected_package_digest=pkg.package_digest,
            assessment_digest=orig_result_digest,
            action=PY12ReviewAction.START,
            rationale="self-start attempt",
            evidence_references=("EV-1",),
        )

    # Independent reviewer moves PENDING -> IN_REVIEW -> OBSERVE -> REQUEST_INFORMATION (back to PENDING) -> IN_REVIEW -> COMPLETED
    pkg1 = apply_py12_review_transition(
        pkg,
        actor_reference="reviewer-2@payer.example",
        occurred_at=NOW + timedelta(minutes=2),
        expected_revision=0,
        expected_package_digest=pkg.package_digest,
        assessment_digest=orig_result_digest,
        action=PY12ReviewAction.START,
        rationale="Initial financial review started",
        evidence_references=("EV-1",),
    )
    assert pkg1.state == PY12ReviewState.IN_REVIEW and pkg1.revision == 1

    # Optimistic CAS mismatch rejected
    with pytest.raises(PY12ReviewWorkflowError, match="Review revision"):
        apply_py12_review_transition(
            pkg1,
            actor_reference="reviewer-2@payer.example",
            occurred_at=NOW + timedelta(minutes=3),
            expected_revision=0,
            expected_package_digest=pkg.package_digest,
            assessment_digest=orig_result_digest,
            action=PY12ReviewAction.OBSERVE,
            rationale="stale revision",
            evidence_references=("EV-1",),
        )

    pkg2 = apply_py12_review_transition(
        pkg1,
        actor_reference="reviewer-2@payer.example",
        occurred_at=NOW + timedelta(minutes=3),
        expected_revision=1,
        expected_package_digest=pkg1.package_digest,
        assessment_digest=orig_result_digest,
        action=PY12ReviewAction.REQUEST_INFORMATION,
        rationale="Awaiting approved fee schedule publication",
        evidence_references=("EV-1",),
    )
    assert pkg2.state == PY12ReviewState.PENDING and pkg2.revision == 2

    pkg3 = apply_py12_review_transition(
        pkg2,
        actor_reference="reviewer-2@payer.example",
        occurred_at=NOW + timedelta(minutes=4),
        expected_revision=2,
        expected_package_digest=pkg2.package_digest,
        assessment_digest=orig_result_digest,
        action=PY12ReviewAction.START,
        rationale="Resumed after document review",
        evidence_references=("EV-2",),
        reviewed_scenario_ids=("base",),
        valid_scenario_ids=frozenset({"base"}),
    )
    pkg4 = apply_py12_review_transition(
        pkg3,
        actor_reference="reviewer-2@payer.example",
        occurred_at=NOW + timedelta(minutes=5),
        expected_revision=3,
        expected_package_digest=pkg3.package_digest,
        assessment_digest=orig_result_digest,
        action=PY12ReviewAction.COMPLETE,
        disposition=PY12ReviewDisposition.REASSESSMENT_REQUIRED,
        rationale="Assessment blocked pending rule bundle release; reassessment required.",
        evidence_references=("EV-2",),
    )
    assert pkg4.state == PY12ReviewState.COMPLETED and pkg4.revision == 4

    # Terminal state cannot transition further
    with pytest.raises(PY12ReviewWorkflowError, match="not permitted"):
        apply_py12_review_transition(
            pkg4,
            actor_reference="supervisor-3@payer.example",
            occurred_at=NOW + timedelta(minutes=6),
            expected_revision=4,
            expected_package_digest=pkg4.package_digest,
            assessment_digest=orig_result_digest,
            action=PY12ReviewAction.REJECT,
            rationale="cannot reject after complete",
            evidence_references=("EV-2",),
        )

    # Separate REJECT branch from PENDING
    pkg_rej = apply_py12_review_transition(
        pkg,
        actor_reference="supervisor-3@payer.example",
        occurred_at=NOW + timedelta(minutes=2),
        expected_revision=0,
        expected_package_digest=pkg.package_digest,
        assessment_digest=orig_result_digest,
        action=PY12ReviewAction.REJECT,
        rationale="Scope missing line items required by policy.",
        evidence_references=("EV-1",),
    )
    assert pkg_rej.state == PY12ReviewState.REJECTED
    assert pkg_rej.history[-1].disposition == PY12ReviewDisposition.REJECTED

    # Validated NOT_REQUIRED invariant check
    not_req_data = {
        "review_id": uuid4(),
        "dispute_id": DISPUTE_ID,
        "payer_organization_id": PAYER_ORG,
        "assessment_id": ASSESS_ID,
        "assessment_digest": orig_result_digest,
        "assessment_actor_reference": "assessor-1@payer.example",
        "revision": 0,
        "state": PY12ReviewState.NOT_REQUIRED,
        "classified_assumptions_digest": gov_res.audit.applied_assumptions_digest,
        "review_reasons": (),
        "conflict_codes": (),
        "missing_information": (),
        "history": (),
        "is_legal_determination": False,
        "is_settlement_authorization": False,
        "is_payment_authorization": False,
        "is_filing_authorization": False,
    }
    not_req_pkg = PY12ReviewPackage(**not_req_data, package_digest=snapshot_digest(not_req_data))
    assert not_req_pkg.state == PY12ReviewState.NOT_REQUIRED

    # API envelope compatibility & non-overwrite of historical calculation snapshots
    api_review = FinancialReviewView.model_validate(pkg4.model_dump(mode="python"))
    assert api_review.state == PY12ReviewState.COMPLETED
    assert gov_res.audit.digest == orig_audit_digest
    assert gov_res.audit.result_digest == orig_result_digest
