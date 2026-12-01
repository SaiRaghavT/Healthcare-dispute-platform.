"""Focused Stage 4 regression tests for PY-12 financial-rule governance and scenario reliability."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID

import pytest

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    GovernanceState,
    snapshot_digest,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import SourceReference
from app.modules.payer_preidr.agents.py12_financial_exposure import (
    FinancialAssessmentRequest,
    FinancialRuleBundle,
    FinancialRuleRegistry,
    PRODUCTION_FINANCIAL_REGISTRY,
    TrustedFinancialGovernanceContext,
    run_governed_py12,
    run_py12,
    run_scoped_py12,
    verify_financial_evaluation_replay,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.governance_schemas import (
    FinancialApplicabilityFact,
    FinancialBundleVersion,
    FinancialEvaluationSnapshot,
    FinancialScope,
    FinancialScopeConstraint,
    IDREFeeAllocation,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.governance_service import (
    create_release_record,
    freeze_financial_rule,
    register_financial_bundle,
    transition_financial_bundle,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import (
    CanonicalClaimRecord,
    CanonicalDisputeRecord,
    CanonicalDocumentRecord,
    CanonicalFinancialRecords,
    CanonicalFinancialScope,
    CanonicalIDROutcomeRecord,
    CanonicalIDRSubmissionRecord,
    CanonicalLineRecord,
    CanonicalQPACalculationRecord,
    PY05FinancialContext,
    TrustedFinancialContext,
    UpstreamFinancialPin,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import AssessmentStatus, FinancialRule, ScenarioType
from app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.qpa_schemas import QPAValidationOutput

DISPUTE_ID = UUID("11111111-1111-1111-1111-111111111111")
CLAIM_ID = UUID("22222222-2222-2222-2222-222222222222")
LINE_1 = UUID("33333333-3333-3333-3333-333333333331")
PAYER_ORG = UUID("44444444-4444-4444-4444-444444444444")
SUB_ID = UUID("55555555-5555-5555-5555-555555555555")
OUT_ID = UUID("66666666-6666-6666-6666-666666666666")
DOC_QPA = UUID("77777777-7777-7777-7777-777777777771")
QPA_ID = UUID("88888888-8888-8888-8888-888888888881")
ASSESSMENT_ID = UUID("99999999-9999-9999-9999-999999999999")

CLAIM_NUM = "CLM-GOV-001"
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
PUB_DATE = date(2026, 1, 10)
SERVICE_DATE = date(2026, 6, 15)
APPROVED_AT = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
REVIEW_DUE = datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc)

HASH_ADMIN = sha256(b"admin-schedule-source-v1").hexdigest()
HASH_IDRE = sha256(b"idre-schedule-source-v1").hexdigest()
HASH_INT = sha256(b"interest-schedule-source-v1").hexdigest()
HASH_OTHER = sha256(b"other-fee-source-v1").hexdigest()

OWNER = "policy-author@payer.example"
APPROVER = "fin-governance@payer.example"
RELEASER = "release-officer@payer.example"
REVIEWER = "source-reviewer@payer.example"


def _src(slug: str, digest: str) -> SourceReference:
    return SourceReference(
        source_url=f"https://rules.payer.example.gov/{slug}",
        source_sha256=digest,
        pinpoint=f"Section {slug}",
        publication_date=PUB_DATE,
    )


def _evidence(slug: str, digest: str, *, available: bool = True, reviewer: str = REVIEWER) -> ArchivedSourceEvidence:
    return ArchivedSourceEvidence(
        source_url=f"https://rules.payer.example.gov/{slug}",
        content_sha256=digest,
        retrieved_at=datetime(2026, 1, 12, 9, 0, tzinfo=timezone.utc),
        reviewed_by_reference=reviewer,
        reviewed_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc),
        available=available,
    )


def _scope() -> CanonicalFinancialScope:
    return CanonicalFinancialScope(
        dispute_id=DISPUTE_ID,
        caller_organization_id=PAYER_ORG,
        claims=({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1,)},),
    )


def _records(*, service_dates=(SERVICE_DATE,), idr_selected_party: str | None = None, doc_visibility="SHARED") -> CanonicalFinancialRecords:
    lines = tuple(
        CanonicalLineRecord(
            line_item_id=UUID(f"33333333-3333-3333-3333-33333333333{idx + 1}"),
            dispute_claim_id=CLAIM_ID,
            dispute_id=DISPUTE_ID,
            line_number=idx + 1,
            service_code="99284",
            service_date=sd,
            billed_amount=Decimal("500.00"),
            allowed_amount=Decimal("300.00"),
            paid_amount=Decimal("200.00"),
            disputed_amount=Decimal("300.00"),
            currency="USD",
        )
        for idx, sd in enumerate(service_dates)
    )
    subs = (
        (CanonicalIDRSubmissionRecord(idr_submission_id=SUB_ID, dispute_id=DISPUTE_ID, submitting_org_id=PAYER_ORG),)
        if idr_selected_party is not None
        else ()
    )
    outcomes = (
        (
            CanonicalIDROutcomeRecord(
                idr_outcome_id=OUT_ID,
                idr_submission_id=SUB_ID,
                selected_party=idr_selected_party,
                determination_amount=Decimal("260.00"),
                currency="USD",
                payment_status="PENDING",
            ),
        )
        if idr_selected_party is not None
        else ()
    )
    return CanonicalFinancialRecords(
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
                claim_number=CLAIM_NUM,
                billed_amount=Decimal("500.00") * len(lines),
                allowed_amount=Decimal("300.00") * len(lines),
                paid_amount=Decimal("200.00") * len(lines),
                currency="USD",
            ),
        ),
        lines=lines,
        qpa_calculations=(
            CanonicalQPACalculationRecord(
                qpa_id=QPA_ID,
                line_item_id=LINE_1,
                qpa_amount=Decimal("240.00"),
                source_reference="EV-QPA-1",
            ),
        ),
        idr_submissions=subs,
        idr_outcomes=outcomes,
        documents=(
            CanonicalDocumentRecord(
                document_id=DOC_QPA,
                dispute_id=DISPUTE_ID,
                organization_id=PAYER_ORG,
                visibility=doc_visibility,
            ),
        ),
    )


def _request(*, include_interest: bool = True, caller_rate_approved: bool = False, caller_admin_fee: str | None = None, annual_rate: str = "0.06", rate_days: int = 30) -> dict:
    idr_scenario: dict = {
        "scenario_id": "idr-1",
        "scenario_type": "idr",
        "potential_award_amount": "250.00",
        "operating_cost": "40.00",
        "legal_cost": "60.00",
        "timing_cost": "0.00",
        "currency": "USD",
    }
    if caller_admin_fee is not None:
        idr_scenario["administrative_fee"] = caller_admin_fee
    if include_interest:
        idr_scenario["interest_or_penalty"] = {
            "annual_rate": annual_rate,
            "days": rate_days,
            "principal": "250.00",
            "rule_id": "INT-TX-1",
            "rule_version": "1.0.0",
            "source_reference": "https://rules.payer.example.gov/int-tx",
            "approved": caller_rate_approved,
            "enabled": caller_rate_approved,
            "currency": "USD",
        }
    return {
        "dispute_id": str(DISPUTE_ID),
        "assessment_id": str(ASSESSMENT_ID),
        "correlation_id": "corr-stage4-001",
        "assessment_timestamp": NOW.isoformat(),
        "payer_entity_reference": str(PAYER_ORG),
        "financials": {
            "currency": "USD",
            "billed_amount": "500.00",
            "allowed_amount": "300.00",
            "disputed_amount": "300.00",
            "initial_payment": {
                "entry_id": "PAY-1",
                "amount": "200.00",
                "currency": "USD",
                "kind": "payment",
                "source_reference": "EV-PAY-1",
            },
        },
        "scenarios": [
            {"scenario_id": "base", "scenario_type": "baseline", "currency": "USD", "not_applicable_costs": ["administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost"]},
            idr_scenario,
        ],
    }


def _scope_facts(*, state_value: str = "TX", plan_value: str = "PPO") -> tuple[FinancialApplicabilityFact, ...]:
    obs = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    exp = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    return (
        FinancialApplicabilityFact(
            field="jurisdiction_context.state",
            availability="available",
            value=state_value,
            source_reference="canonical.jurisdiction",
            evidence_references=("EV-SCOPE-1",),
            observed_at=obs,
            valid_until=exp,
        ),
        FinancialApplicabilityFact(
            field="plan_context.plan_type",
            availability="available",
            value=plan_value,
            source_reference="canonical.plan",
            evidence_references=("EV-SCOPE-1",),
            observed_at=obs,
            valid_until=exp,
        ),
        FinancialApplicabilityFact(
            field="payer_context.payer_id",
            availability="available",
            value=str(PAYER_ORG),
            source_reference="canonical.payer",
            evidence_references=("EV-SCOPE-1",),
            observed_at=obs,
            valid_until=exp,
        ),
    )


def _rule(rule_id: str, *, kind: str, version: str = "1.0.0", amount: str | None = None, rate: str | None = None, slug: str = "admin-tx", name: str = "Rule", state: str = "approved", enabled: bool = True, fixture_only: bool = False, conditions: dict | None = None, eff_from: date = date(2026, 1, 15), eff_to: date | None = date(2026, 12, 31), currency: str = "USD") -> FinancialRule:
    approved = state == "approved"
    return FinancialRule(
        rule_id=rule_id,
        rule_version=version,
        name=name,
        rule_kind=kind,
        amount=Decimal(amount) if amount is not None else None,
        annual_rate=Decimal(rate) if rate is not None else None,
        currency=currency,
        effective_from=eff_from,
        effective_to=eff_to,
        applicability_conditions=conditions or {},
        approval_status=state,
        enabled=enabled,
        source_reference=f"https://rules.payer.example.gov/{slug}",
        source_pinpoint=f"Section {slug}",
        owner=OWNER,
        approver=APPROVER if approved else None,
        approval_reference="APR-2026-01" if approved else None,
        approved_at=APPROVED_AT if approved else None,
        fixture_only=fixture_only,
    )


def _build_bundle(*, bundle_id: str = "TX-FIN", version: str = "1.0.0", state: GovernanceState = GovernanceState.APPROVED, rules=None, supersedes: tuple[str, ...] = (), retired_at: datetime | None = None, jurisdiction: str = "TX", currency: str = "USD", payer_references: tuple[str, ...] = (str(PAYER_ORG),), date_basis: str = "service_date", scope_constraints=None) -> FinancialRuleBundle:
    rule_state = "approved" if state == GovernanceState.APPROVED else "draft" if state == GovernanceState.DRAFT else "pending_approval" if state == GovernanceState.PENDING_APPROVAL else "revoked"
    rule_enabled = state == GovernanceState.APPROVED
    if rules is None:
        rules = (
            freeze_financial_rule(
                _rule("ADMIN-TX-1", kind="fee_schedule", amount="50.00", slug="admin-tx", name="Admin Fee", state=rule_state, enabled=rule_enabled, currency=currency),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
            freeze_financial_rule(
                _rule("IDRE-TX-1", kind="fee_schedule", amount="350.00", slug="idre-tx", name="IDRE Fee", state=rule_state, enabled=rule_enabled, currency=currency),
                _src("idre-tx", HASH_IDRE),
                policy_category="idre_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
                idre_allocation=IDREFeeAllocation(allocation_mode="fixed_payer_share", payer_share_ratio=Decimal("0.50")),
            ),
            freeze_financial_rule(
                _rule("INT-TX-1", kind="interest_penalty", rate="0.06", slug="int-tx", name="Statutory Interest", state=rule_state, enabled=rule_enabled, currency=currency),
                _src("int-tx", HASH_INT),
                policy_category="interest_and_penalty",
                applicable_scenario_types=(ScenarioType.IDR,),
                day_count_basis=365,
            ),
            freeze_financial_rule(
                _rule("OTH-TX-1", kind="other", amount="12.50", slug="oth-tx", name="Filing Postage", state=rule_state, enabled=rule_enabled, currency=currency),
                _src("oth-tx", HASH_OTHER),
                policy_category="other_authorized",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
        )
    constraints = scope_constraints if scope_constraints is not None else (
        FinancialScopeConstraint(field="plan_context.plan_type", accepted_values=("PPO", "EPO")),
    )
    return FinancialRuleBundle(
        bundle_id=bundle_id,
        version=version,
        state=state,
        owner_reference=OWNER,
        approver_reference=APPROVER if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        approval_reference="APR-2026-01" if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        approved_at=APPROVED_AT if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        review_due_at=REVIEW_DUE if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        retired_at=retired_at,
        jurisdiction=jurisdiction,
        currency=currency,
        payer_references=payer_references,
        scope=FinancialScope(description="TX commercial PPO/EPO financial schedule", constraints=constraints),
        effective_from=date(2026, 1, 15),
        effective_to=date(2026, 12, 31),
        applicability_date_basis=date_basis,
        governing_timezone="America/Chicago",
        rules=tuple(rules),
        supersedes=supersedes,
    )


def _approved_registry_and_context(bundle: FinancialRuleBundle | None = None, *, extra_ev=(), requested_bundle=None, caller_scope_hints=None, evaluation_at=NOW, allow_fixtures=False, scope_facts=None):
    draft = _build_bundle(state=GovernanceState.DRAFT) if bundle is None else bundle.model_copy(
        update={
            "state": GovernanceState.DRAFT,
            "approver_reference": None,
            "approval_reference": None,
            "approved_at": None,
            "review_due_at": None,
            "retired_at": None,
            "rules": tuple(
                freeze_financial_rule(
                    item.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None, "approval_reference": None, "approved_at": None}),
                    item.source,
                    policy_category=item.policy_category,
                    applicable_scenario_types=item.applicable_scenario_types,
                    idre_allocation=item.idre_allocation,
                    day_count_basis=item.day_count_basis,
                )
                for item in bundle.rules
            ),
        }
    )
    reg = register_financial_bundle(
        PRODUCTION_FINANCIAL_REGISTRY,
        draft,
        registry_version="reg-v1",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc),
    )
    pending = draft.model_copy(
        update={
            "state": GovernanceState.PENDING_APPROVAL,
            "rules": tuple(
                freeze_financial_rule(
                    item.rule.model_copy(update={"approval_status": "pending_approval"}),
                    item.source,
                    policy_category=item.policy_category,
                    applicable_scenario_types=item.applicable_scenario_types,
                    idre_allocation=item.idre_allocation,
                    day_count_basis=item.day_count_basis,
                )
                for item in draft.rules
            ),
        }
    )
    reg = transition_financial_bundle(
        reg,
        pending,
        registry_version="reg-v2",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 1, 25, 12, 0, tzinfo=timezone.utc),
    )
    approved = _build_bundle(state=GovernanceState.APPROVED) if bundle is None else bundle
    reg = transition_financial_bundle(
        reg,
        approved,
        registry_version="reg-v3",
        authenticated_subject=APPROVER,
        recorded_at=APPROVED_AT,
        authorized_approver_references=frozenset({APPROVER}),
    )
    release = create_release_record(
        approved,
        released_by_reference=RELEASER,
        release_reference="REL-2026-01",
        released_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc),
        authorized_release_references=frozenset({RELEASER}),
    )
    evidences = (
        _evidence("admin-tx", HASH_ADMIN),
        _evidence("idre-tx", HASH_IDRE),
        _evidence("int-tx", HASH_INT),
        _evidence("oth-tx", HASH_OTHER),
        *extra_ev,
    )
    policy = TrustedFinancialGovernanceContext(
        evaluation_at=evaluation_at,
        governing_timezone="America/Chicago",
        expected_registry_digest=reg.digest,
        canonical_scope_digest=snapshot_digest(_scope()),
        released_bundle_digests=frozenset({approved.digest}),
        release_records=(release,),
        authorized_approver_references=frozenset({APPROVER}),
        authorized_release_references=frozenset({RELEASER}),
        authorized_source_reviewer_references=frozenset({REVIEWER}),
        source_evidence=evidences,
        allow_test_fixtures=allow_fixtures,
        requested_bundle=requested_bundle,
        scope_facts=scope_facts if scope_facts is not None else _scope_facts(),
        verified_scope_evidence_references=frozenset({"EV-SCOPE-1"}),
        caller_scope_hints=caller_scope_hints or {},
    )
    return reg, approved, policy


def test_production_registry_empty_and_fails_closed():
    assert PRODUCTION_FINANCIAL_REGISTRY.bundles == ()
    policy = TrustedFinancialGovernanceContext(
        evaluation_at=NOW,
        governing_timezone="America/Chicago",
        expected_registry_digest=PRODUCTION_FINANCIAL_REGISTRY.digest,
        canonical_scope_digest=snapshot_digest(_scope()),
    )
    res = run_governed_py12(
        _request(),
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        records=_records(),
    )
    assert res.audit.selection_status == "UNKNOWN"
    assert res.status == "UNKNOWN"
    assert res.assessment.status == AssessmentStatus.UNKNOWN
    assert res.assessment.scenarios == []
    assert res.assessment.applied_rule_references == []
    assert res.is_legal_determination is False
    assert res.is_settlement_authorization is False
    assert res.is_payment_authorization is False
    assert res.is_filing_authorization is False


def test_full_governed_lifecycle_exact_decimal_classification_and_downstream_compat():
    reg, approved, policy = _approved_registry_and_context()
    # Exact expected IDRE = 350.00 * 0.50 = 175.00; Admin = 50.00; Other = 12.50
    # Operating = 40.00; Legal = 60.00; Timing = 0.00
    # Interest = 250.00 * 0.06 * 30 / 365 = 1.2328767123...
    # Exact costs = 50 + 175 + 40 + 60 + 0 + 12.50 + 1.2328767123... = 338.7328767... -> 338.73
    # Incremental exposure = 250 + 338.7328767... = 588.73; Lifetime exposure = 200 + 588.7328767... = 788.73
    res = run_governed_py12(
        _request(caller_rate_approved=False),
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg,
        records=_records(),
    )
    assert res.audit.selection_status == "SELECTED"
    assert res.status == "NEEDS_REVIEW"
    assert res.assessment.status == AssessmentStatus.NEEDS_REVIEW
    assert res.assessment.current_payment_total == Decimal("200.00")
    idr_sc = next(s for s in res.assessment.scenarios if s.scenario_id == "idr-1")
    assert idr_sc.costs == Decimal("338.73")
    assert idr_sc.incremental_exposure == Decimal("588.73")
    assert idr_sc.lifetime_exposure == Decimal("788.73")
    assert "INT-TX-1@1.0.0" in res.assessment.applied_rule_references

    # Evidence classification distinguishes verified facts, governed rules, and illustrative assumptions
    classes = {(c.item_key, c.classification) for c in res.classified_assumptions}
    assert ("canonical_paid_total", "VERIFIED_HISTORICAL_FACT") in classes
    assert ("administrative_fee", "GOVERNED_FINANCIAL_RULE") in classes
    assert ("idre_fee", "GOVERNED_FINANCIAL_RULE") in classes
    assert ("interest_or_penalty", "GOVERNED_FINANCIAL_RULE") in classes
    assert ("other_authorized:Filing Postage", "GOVERNED_FINANCIAL_RULE") in classes
    assert ("operating_cost", "ILLUSTRATIVE_SCENARIO_ASSUMPTION") in classes
    assert ("potential_award_amount", "ILLUSTRATIVE_SCENARIO_ASSUMPTION") in classes

    # Preserves run_py12, run_scoped_py12, and downstream PY-13/PY-15/PY-16
    triage = run_py13({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py12_financial_context": res.assessment})
    neg = run_py15({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py12_financial_context": res.assessment})
    ready = run_py16({"dispute_id": str(DISPUTE_ID), "py12_financial_result": res.assessment})
    assert triage.dispute_id == neg.dispute_id == ready.dispute_id == str(DISPUTE_ID)
    legacy = run_py12(_request(include_interest=False, caller_admin_fee="50.00"))
    assert legacy.current_payment_total == Decimal("200.00")


def test_approval_bypass_attempts_never_authorize_rules_or_rates():
    # 1. Caller inline RateAssumption.approved=True without governed rule in bundle (empty interest rules)
    admin_only = _build_bundle(
        rules=(
            freeze_financial_rule(
                _rule("ADMIN-TX-1", kind="fee_schedule", amount="50.00", slug="admin-tx", name="Admin Fee"),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
            freeze_financial_rule(
                _rule("IDRE-TX-1", kind="fee_schedule", amount="350.00", slug="idre-tx", name="IDRE Fee"),
                _src("idre-tx", HASH_IDRE),
                policy_category="idre_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
                idre_allocation=IDREFeeAllocation(allocation_mode="payer_full"),
            ),
        )
    )
    reg, _, policy = _approved_registry_and_context(admin_only)
    res_inline = run_governed_py12(
        _request(caller_rate_approved=True),
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg,
        records=_records(),
    )
    assert res_inline.status == "UNKNOWN"
    assert res_inline.assessment.applied_rule_references == []
    idr_sc = next(s for s in res_inline.assessment.scenarios if s.scenario_id == "idr-1")
    # Interest is omitted (costs = 50 + 350 + 40 + 60 + 0 = 500.00)
    assert idr_sc.costs == Decimal("500.00")
    assert any(f.code == "interest_rule_not_authorized" for f in res_inline.audit.findings)

    # 2. Bundle marked APPROVED directly by caller without authorized approver/release
    rogue_bundle = _build_bundle(state=GovernanceState.APPROVED)
    reg_rogue = FinancialRuleRegistry(bundles=(rogue_bundle,))
    rogue_policy = TrustedFinancialGovernanceContext(
        evaluation_at=NOW,
        governing_timezone="America/Chicago",
        expected_registry_digest=reg_rogue.digest,
        canonical_scope_digest=snapshot_digest(_scope()),
        released_bundle_digests=frozenset(),  # Not released
        authorized_approver_references=frozenset({"trusted-other-approver"}),
        authorized_release_references=frozenset({RELEASER}),
        authorized_source_reviewer_references=frozenset({REVIEWER}),
        source_evidence=(_evidence("admin-tx", HASH_ADMIN), _evidence("idre-tx", HASH_IDRE), _evidence("int-tx", HASH_INT), _evidence("oth-tx", HASH_OTHER)),
        scope_facts=_scope_facts(),
        verified_scope_evidence_references=frozenset({"EV-SCOPE-1"}),
    )
    res_rogue = run_governed_py12(
        _request(caller_rate_approved=True),
        governance=rogue_policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_rogue,
        records=_records(),
    )
    assert res_rogue.audit.selection_status == "UNKNOWN"
    assert res_rogue.assessment.scenarios == []

    # 3. Fixture-only bundle denied unless policy.allow_test_fixtures=True
    fix_bundle = _build_bundle(
        rules=(
            freeze_financial_rule(
                _rule("ADMIN-FIX", kind="fee_schedule", amount="50.00", slug="admin-tx", fixture_only=True),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
        )
    )
    reg_fix, _, policy_fix = _approved_registry_and_context(fix_bundle, allow_fixtures=False)
    res_fix = run_governed_py12(
        _request(include_interest=False),
        governance=policy_fix,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_fix,
        records=_records(),
    )
    assert res_fix.audit.selection_status == "UNKNOWN"
    assert any(f.code == "fixture_execution_denied" for f in res_fix.audit.findings)

    # 4. Unverified caller scope hint cannot override trusted scope fact
    reg_std, _, policy_hint = _approved_registry_and_context(caller_scope_hints={"jurisdiction_context.state": "NY"})
    res_hint = run_governed_py12(
        _request(),
        governance=policy_hint,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_std,
        records=_records(),
    )
    assert res_hint.audit.selection_status == "CONFLICT"
    assert res_hint.status == "CONFLICT"


def test_altered_source_hashes_and_snapshot_tampering_fail_closed():
    reg, approved, policy = _approved_registry_and_context()
    tampered_evidence = tuple(
        _evidence("admin-tx", sha256(b"altered-admin-source").hexdigest())
        if "admin-tx" in str(ev.source_url)
        else ev
        for ev in policy.source_evidence
    )
    tampered_policy = policy.model_copy(update={"source_evidence": tampered_evidence})
    res_bad_hash = run_governed_py12(
        _request(),
        governance=tampered_policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg,
        records=_records(),
    )
    assert res_bad_hash.audit.selection_status == "CONFLICT"
    assert res_bad_hash.status == "CONFLICT"
    assert any(f.code == "source_hash_mismatch" for f in res_bad_hash.audit.findings)

    # Valid run -> immutable snapshot tampering detected
    valid_res = run_governed_py12(
        _request(),
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg,
        records=_records(),
    )
    audit_dict = valid_res.audit.model_dump(mode="python")
    mutated_result = json.loads(json.dumps(valid_res.assessment.model_dump(mode="json")))
    mutated_result["currency"] = "EUR"
    audit_dict["result_snapshot"] = json.dumps(["map", [["tampered", ["scalar", 1]]]])
    with pytest.raises(ValueError, match="integrity verification failed"):
        FinancialEvaluationSnapshot.model_validate(audit_dict)


def test_expired_overlapping_and_mixed_effective_rules_fail_closed():
    # 1. Expired review deadline -> UNKNOWN
    reg, _, policy = _approved_registry_and_context(evaluation_at=REVIEW_DUE + timedelta(days=1))
    res_exp = run_governed_py12(
        _request(assessment_ts=None) if False else {**_request(), "assessment_timestamp": (REVIEW_DUE + timedelta(days=1)).isoformat()},
        governance=TrustedFinancialGovernanceContext(
            **{
                **policy.model_dump(mode="python"),
                "scope_facts": (
                    FinancialApplicabilityFact(
                        field="jurisdiction_context.state",
                        availability="available",
                        value="TX",
                        source_reference="canonical.jurisdiction",
                        evidence_references=("EV-SCOPE-1",),
                        observed_at=NOW,
                        valid_until=REVIEW_DUE + timedelta(days=10),
                    ),
                    FinancialApplicabilityFact(
                        field="plan_context.plan_type",
                        availability="available",
                        value="PPO",
                        source_reference="canonical.plan",
                        evidence_references=("EV-SCOPE-1",),
                        observed_at=NOW,
                        valid_until=REVIEW_DUE + timedelta(days=10),
                    ),
                    FinancialApplicabilityFact(
                        field="payer_context.payer_id",
                        availability="available",
                        value=str(PAYER_ORG),
                        source_reference="canonical.payer",
                        evidence_references=("EV-SCOPE-1",),
                        observed_at=NOW,
                        valid_until=REVIEW_DUE + timedelta(days=10),
                    ),
                ),
            }
        ),
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=REVIEW_DUE + timedelta(days=1)),
        registry=reg,
        records=_records(),
    )
    assert res_exp.audit.selection_status == "UNKNOWN"
    assert any(f.code == "approval_review_expired" for f in res_exp.audit.findings)

    # 2. Overlapping intra-bundle rules matching both jurisdiction and plan -> CONFLICT
    overlap_bundle = _build_bundle(
        rules=(
            freeze_financial_rule(
                _rule("ADMIN-JUR", kind="fee_schedule", amount="50.00", slug="admin-tx", conditions={"jurisdiction.state": "TX"}),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
            freeze_financial_rule(
                _rule("ADMIN-PLAN", kind="fee_schedule", amount="75.00", slug="admin-tx", conditions={"plan.plan_type": "PPO"}),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
        )
    )
    reg_ov, _, policy_ov = _approved_registry_and_context(overlap_bundle)
    res_ov = run_governed_py12(
        _request(include_interest=False),
        governance=policy_ov,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_ov,
        records=_records(),
    )
    assert res_ov.audit.selection_status == "CONFLICT"
    assert any(f.code == "overlapping_financial_rules" for f in res_ov.audit.findings)

    # 3. Mixed service dates across effective window -> CONFLICT
    reg_std, _, policy_std = _approved_registry_and_context()
    two_line_scope = CanonicalFinancialScope(
        dispute_id=DISPUTE_ID,
        caller_organization_id=PAYER_ORG,
        claims=({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1, UUID("33333333-3333-3333-3333-333333333332"))},),
    )
    req_two = _request()
    req_two["financials"]["billed_amount"] = "1000.00"
    req_two["financials"]["allowed_amount"] = "600.00"
    req_two["financials"]["disputed_amount"] = "600.00"
    req_two["financials"]["initial_payment"]["amount"] = "400.00"
    policy_two = policy_std.model_copy(update={"canonical_scope_digest": snapshot_digest(two_line_scope)})
    res_mix = run_governed_py12(
        req_two,
        governance=policy_two,
        context=TrustedFinancialContext(scope=two_line_scope, evaluation_at=NOW),
        registry=reg_std,
        records=_records(service_dates=(date(2026, 6, 15), date(2025, 12, 31))),
    )
    assert res_mix.audit.selection_status == "CONFLICT"
    assert any(f.code == "mixed_line_effective_applicability" for f in res_mix.audit.findings)


def test_superseded_and_retired_rule_versions_rejected():
    v1 = _build_bundle(version="1.0.0")
    v2_approved_at = datetime(2026, 2, 4, 12, 0, tzinfo=timezone.utc)
    v2 = _build_bundle(
        version="2.0.0",
        supersedes=("1.0.0",),
        rules=(
            freeze_financial_rule(
                _rule("ADMIN-TX-2", kind="fee_schedule", amount="60.00", slug="admin-tx", version="2.0.0"),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
        ),
    ).model_copy(update={"approved_at": v2_approved_at})
    # Register v1 -> approve; register v2 -> approve; release v2 (which supersedes v1)
    reg = register_financial_bundle(
        PRODUCTION_FINANCIAL_REGISTRY,
        v1.model_copy(
            update={
                "state": GovernanceState.DRAFT, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None,
                "rules": tuple(freeze_financial_rule(i.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None, "approval_reference": None, "approved_at": None}), i.source, policy_category=i.policy_category, applicable_scenario_types=i.applicable_scenario_types, idre_allocation=i.idre_allocation, day_count_basis=i.day_count_basis) for i in v1.rules),
            }
        ),
        registry_version="r1",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc),
    )
    reg = transition_financial_bundle(
        reg,
        v1.model_copy(
            update={
                "state": GovernanceState.PENDING_APPROVAL, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None,
                "rules": tuple(freeze_financial_rule(i.rule.model_copy(update={"approval_status": "pending_approval", "enabled": False, "approver": None, "approval_reference": None, "approved_at": None}), i.source, policy_category=i.policy_category, applicable_scenario_types=i.applicable_scenario_types, idre_allocation=i.idre_allocation, day_count_basis=i.day_count_basis) for i in v1.rules),
            }
        ),
        registry_version="r2",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 1, 21, 12, 0, tzinfo=timezone.utc),
    )
    reg = transition_financial_bundle(reg, v1, registry_version="r3", authenticated_subject=APPROVER, recorded_at=APPROVED_AT, authorized_approver_references=frozenset({APPROVER}))
    reg = register_financial_bundle(
        reg,
        v2.model_copy(
            update={
                "state": GovernanceState.DRAFT, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None,
                "rules": tuple(freeze_financial_rule(i.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None, "approval_reference": None, "approved_at": None}), i.source, policy_category=i.policy_category, applicable_scenario_types=i.applicable_scenario_types, idre_allocation=i.idre_allocation, day_count_basis=i.day_count_basis) for i in v2.rules),
            }
        ),
        registry_version="r4",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc),
    )
    reg = transition_financial_bundle(
        reg,
        v2.model_copy(
            update={
                "state": GovernanceState.PENDING_APPROVAL, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None,
                "rules": tuple(freeze_financial_rule(i.rule.model_copy(update={"approval_status": "pending_approval", "enabled": False, "approver": None, "approval_reference": None, "approved_at": None}), i.source, policy_category=i.policy_category, applicable_scenario_types=i.applicable_scenario_types, idre_allocation=i.idre_allocation, day_count_basis=i.day_count_basis) for i in v2.rules),
            }
        ),
        registry_version="r5",
        authenticated_subject=OWNER,
        recorded_at=datetime(2026, 2, 3, 12, 0, tzinfo=timezone.utc),
    )
    reg = transition_financial_bundle(reg, v2, registry_version="r6", authenticated_subject=APPROVER, recorded_at=v2_approved_at, authorized_approver_references=frozenset({APPROVER}))
    rel2 = create_release_record(v2, released_by_reference=RELEASER, release_reference="REL-2", released_at=datetime(2026, 2, 5, 12, 0, tzinfo=timezone.utc), authorized_release_references=frozenset({RELEASER}))

    policy_sup = TrustedFinancialGovernanceContext(
        evaluation_at=NOW,
        governing_timezone="America/Chicago",
        expected_registry_digest=reg.digest,
        canonical_scope_digest=snapshot_digest(_scope()),
        released_bundle_digests=frozenset({v1.digest, v2.digest}),
        release_records=(rel2,),
        authorized_approver_references=frozenset({APPROVER}),
        authorized_release_references=frozenset({RELEASER}),
        authorized_source_reviewer_references=frozenset({REVIEWER}),
        source_evidence=(_evidence("admin-tx", HASH_ADMIN), _evidence("idre-tx", HASH_IDRE), _evidence("int-tx", HASH_INT), _evidence("oth-tx", HASH_OTHER)),
        requested_bundle=FinancialBundleVersion(bundle_id="TX-FIN", version="1.0.0"),
        scope_facts=_scope_facts(),
        verified_scope_evidence_references=frozenset({"EV-SCOPE-1"}),
    )
    res_sup = run_governed_py12(_request(include_interest=False), governance=policy_sup, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg, records=_records())
    assert res_sup.audit.selection_status == "UNKNOWN"
    assert any(f.code == "requested_bundle_superseded" for f in res_sup.audit.findings)

    # Retire v2 explicitly -> bundle_retired
    ret_at = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    v2_ret = v2.model_copy(update={"state": GovernanceState.RETIRED, "retired_at": ret_at})
    reg_ret = transition_financial_bundle(reg, v2_ret, registry_version="r7", authenticated_subject=APPROVER, recorded_at=ret_at, authorized_approver_references=frozenset({APPROVER}))
    policy_ret = policy_sup.model_copy(update={"expected_registry_digest": reg_ret.digest, "requested_bundle": FinancialBundleVersion(bundle_id="TX-FIN", version="2.0.0")})
    res_ret = run_governed_py12(_request(include_interest=False), governance=policy_ret, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg_ret, records=_records())
    assert res_ret.audit.selection_status == "UNKNOWN"
    assert any(f.code == "bundle_retired" for f in res_ret.audit.findings)


def test_currency_and_scope_mismatches_fail_closed():
    eur_bundle = _build_bundle(bundle_id="EUR-FIN", currency="EUR")
    reg, _, policy = _approved_registry_and_context(eur_bundle, requested_bundle=FinancialBundleVersion(bundle_id="EUR-FIN", version="1.0.0"))
    res_curr = run_governed_py12(
        _request(include_interest=False),
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg,
        records=_records(),
    )
    assert res_curr.audit.selection_status == "CONFLICT"
    assert any(f.code == "requested_bundle_currency_mismatch" for f in res_curr.audit.findings)

    # Jurisdiction/plan scope mismatch -> no applicable bundle (UNKNOWN)
    reg_tx, _, policy_tx = _approved_registry_and_context(scope_facts=_scope_facts(state_value="CA", plan_value="HMO"))
    res_scope = run_governed_py12(
        _request(include_interest=False),
        governance=policy_tx,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_tx,
        records=_records(),
    )
    assert res_scope.audit.selection_status == "UNKNOWN"
    assert any(f.code == "no_applicable_approved_released_bundle" for f in res_scope.audit.findings)


def test_incomplete_fee_and_loser_pays_idre_allocation_behavior():
    # 1. Incomplete fixed_payer_share rule -> fail closed UNKNOWN
    incomplete_bundle = _build_bundle(
        rules=(
            freeze_financial_rule(
                _rule("IDRE-INC", kind="fee_schedule", amount="350.00", slug="idre-tx"),
                _src("idre-tx", HASH_IDRE),
                policy_category="idre_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
                idre_allocation=IDREFeeAllocation(allocation_mode="fixed_payer_share", payer_share_ratio=None),
            ),
        )
    )
    reg_inc, _, policy_inc = _approved_registry_and_context(incomplete_bundle)
    res_inc = run_governed_py12(_request(include_interest=False), governance=policy_inc, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg_inc, records=_records())
    assert res_inc.audit.selection_status == "UNKNOWN"
    assert any(f.code == "incomplete_idre_fee_rule" for f in res_inc.audit.findings)

    # 2. Loser-pays IDRE without canonical outcome -> UNKNOWN (never defaults to 0 or full fee)
    loser_bundle = _build_bundle(
        rules=(
            freeze_financial_rule(
                _rule("ADMIN-TX-1", kind="fee_schedule", amount="50.00", slug="admin-tx"),
                _src("admin-tx", HASH_ADMIN),
                policy_category="administrative_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
            ),
            freeze_financial_rule(
                _rule("IDRE-LP", kind="fee_schedule", amount="350.00", slug="idre-tx"),
                _src("idre-tx", HASH_IDRE),
                policy_category="idre_fee_schedule",
                applicable_scenario_types=(ScenarioType.IDR,),
                idre_allocation=IDREFeeAllocation(allocation_mode="loser_pays_reconciled"),
            ),
        )
    )
    reg_lp, _, policy_lp = _approved_registry_and_context(loser_bundle)
    res_no_out = run_governed_py12(
        _request(include_interest=False),
        governance=policy_lp,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_lp,
        records=_records(idr_selected_party=None),
    )
    assert res_no_out.status == "UNKNOWN"
    idr_no_out = next(s for s in res_no_out.assessment.scenarios if s.scenario_id == "idr-1")
    assert idr_no_out.total_exposure is None
    assert "idre_fee" in idr_no_out.missing_information

    # 3. With canonical PAYER prevail outcome -> payer IDRE fee is explicitly 0.00 (50 + 0 + 40 + 60 + 0 = 150.00)
    res_payer_win = run_governed_py12(
        _request(include_interest=False),
        governance=policy_lp,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW),
        registry=reg_lp,
        records=_records(idr_selected_party="PAYER"),
    )
    idr_win = next(s for s in res_payer_win.assessment.scenarios if s.scenario_id == "idr-1")
    assert idr_win.costs == Decimal("150.00")


def test_interest_precision_rate_conflict_replay_and_unknown_conflict_propagation():
    # Exact interest precision check: 250 * 0.07125 * 45 / 365 = 2.1960616438...
    # Fixed IDRE share: 350.00 * 0.3333 = 116.6550 (exact!)
    # Admin = 50.00; Other = 12.50; Operating = 40.00; Legal = 60.00; Timing = 0.00
    # Unrounded sum = 50 + 116.655 + 12.50 + 40 + 60 + 0 + 2.1960616438... = 281.3510616438... -> 281.35
    prec_bundle = _build_bundle(
        rules=(
            freeze_financial_rule(_rule("ADMIN-TX-1", kind="fee_schedule", amount="50.00", slug="admin-tx"), _src("admin-tx", HASH_ADMIN), policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,)),
            freeze_financial_rule(_rule("IDRE-TX-1", kind="fee_schedule", amount="350.00", slug="idre-tx"), _src("idre-tx", HASH_IDRE), policy_category="idre_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,), idre_allocation=IDREFeeAllocation(allocation_mode="fixed_payer_share", payer_share_ratio=Decimal("0.3333"))),
            freeze_financial_rule(_rule("INT-TX-1", kind="interest_penalty", rate="0.07125", slug="int-tx"), _src("int-tx", HASH_INT), policy_category="interest_and_penalty", applicable_scenario_types=(ScenarioType.IDR,), day_count_basis=365),
            freeze_financial_rule(_rule("OTH-TX-1", kind="other", amount="12.50", slug="oth-tx", name="Filing Postage"), _src("oth-tx", HASH_OTHER), policy_category="other_authorized", applicable_scenario_types=(ScenarioType.IDR,)),
        )
    )
    reg, _, policy = _approved_registry_and_context(prec_bundle)
    req = _request(annual_rate="0.07125", rate_days=45)

    res1 = run_governed_py12(req, governance=policy, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg, records=_records())
    res2 = run_governed_py12(req, governance=policy, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg, records=_records())
    assert res1.audit.digest == res2.audit.digest
    assert res1.audit.result_digest == res2.audit.result_digest
    verify_financial_evaluation_replay(res1.audit)
    idr_sc = next(s for s in res1.assessment.scenarios if s.scenario_id == "idr-1")
    assert idr_sc.costs == Decimal("281.35")

    # Caller conflicting annual_rate -> CONFLICT
    bad_rate = run_governed_py12(_request(annual_rate="0.09", rate_days=45), governance=policy, context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), registry=reg, records=_records())
    assert bad_rate.status == "CONFLICT"
    assert any(f.code == "governed_interest_rate_conflict" for f in bad_rate.audit.findings)

    # PY-05 canonical QPA conflict propagates as CONFLICT cleanly through Stage 4
    py05_ctx = PY05FinancialContext(
        contract_version="py05-qpa-v1",
        source_reference="py05://claim-1",
        assessment_id="py05-assess-1",
        dispute_id=DISPUTE_ID,
        claim_id=CLAIM_ID,
        currency="USD",
        observed_at=NOW,
        valid_until=NOW + timedelta(hours=1),
        output=QPAValidationOutput(
            status="pass",
            claim_number=CLAIM_NUM,
            validated_qpa=Decimal("299.00"),
            evidence_refs=["EV-QPA-1"],
            human_review_required=False,
            rule_version="py05-qpa-v1",
        ),
    )
    py05_pin = UpstreamFinancialPin(
        source="PY-05",
        contract_version="py05-qpa-v1",
        claim_id=CLAIM_ID,
        assessment_id="py05-assess-1",
        payload_digest=snapshot_digest(py05_ctx),
        ruleset_version="py05-qpa-v1",
        valid_until=NOW + timedelta(hours=1),
        verified_evidence_references=frozenset({"EV-QPA-1"}),
    )
    res_qpa_conflict = run_governed_py12(
        req,
        governance=policy,
        context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW, pins=(py05_pin,)),
        registry=reg,
        records=_records(),
        py05=(py05_ctx,),
    )
    assert res_qpa_conflict.status == "CONFLICT"
    assert res_qpa_conflict.assessment.status == AssessmentStatus.CONFLICT

    # Unrelated run_scoped_py12 contract stays intact
    scoped = run_scoped_py12(_request(include_interest=False), context=TrustedFinancialContext(scope=_scope(), evaluation_at=NOW), records=_records())
    assert scoped.status == "READY"
