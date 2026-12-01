"""Stage 4 regression tests for PY-13 triage governance and FR-026 three-tier handling."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4

import pytest

from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence,
    GovernanceState,
    snapshot_digest,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from app.modules.payer_preidr.agents.py08_deadline_compliance import (
    evaluate_deadline_lifecycle,
    prepare_deadline_events,
    run_governed_py08,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import (
    CalendarRegistry,
    DeadlineRuleRegistry,
    SourceReference,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.lifecycle_schemas import (
    DeadlineEventScope,
    DeadlineMilestone,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineStatus as Py08Status
from app.modules.payer_preidr.agents.py11_batching import run_py11
from app.modules.payer_preidr.agents.py11_batching.integration_schemas import CanonicalBatchScope
from app.modules.payer_preidr.agents.py12_financial_exposure import (
    TrustedFinancialGovernanceContext,
    run_governed_py12,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import (
    CanonicalClaimRecord,
    CanonicalDisputeRecord,
    CanonicalDocumentRecord,
    CanonicalFinancialRecords,
    CanonicalFinancialScope,
    CanonicalLineRecord,
    TrustedFinancialContext,
)
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialAssessmentResponse, MoneyEntry
from app.modules.payer_preidr.agents.py13_dispute_triage import (
    GovernedTriageResult,
    HandlingTier,
    PRODUCTION_TRIAGE_REGISTRY,
    TriageEvaluationSnapshot,
    TriageHandlingInputs,
    TriageRuleBundle,
    TriageRuleRegistry,
    TrustedTriageGovernanceContext,
    run_governed_py13,
    run_py13,
    run_scoped_py13,
    verify_triage_evaluation_replay,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.governance_schemas import (
    HandlingTierPolicy,
    HandlingTierRule,
    TriageApplicabilityFact,
    TriageBundleVersion,
    TriageScope,
    TriageScopeConstraint,
    VerifiedTierSignal,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.governance_service import (
    create_triage_release_record,
    freeze_handling_tier_policy,
    freeze_triage_rule,
    register_triage_bundle,
    transition_triage_bundle,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.integration_schemas import (
    CanonicalTriageRecords,
    CanonicalTriageScope,
    PY12TriageContext,
    TrustedTriageContext,
    UpstreamTriagePin,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.schemas import Dimension, PY13Config, PriorityLevel, TriageRule
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import describe, evidence_references
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.py07_api_schemas import AssessmentResponse as Py07AssessmentResponse
from app.modules.payer_preidr.py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalLine
from app.modules.payer_preidr.py08_api_schemas import DeadlineAssessmentView
from app.modules.payer_preidr.py11_api_schemas import BatchAssessmentView
from app.modules.payer_preidr.py11_security import scope_key as batch_scope_key
from app.modules.payer_preidr.py12_api_schemas import FinancialAssessmentView
from app.modules.payer_preidr.py12_security import scope_key as financial_scope_key
from app.modules.payer_preidr.qpa_schemas import QPAValidationOutput

from test_py12_scoped_integration import make_py05, make_py07, make_py08 as _make_base_py08
from test_py12_rule_governance import _approved_registry_and_context as _fin_reg_and_policy
import test_py08_rule_governance as py08_env

DISPUTE_ID = UUID("11111111-1111-1111-1111-111111111111")
CLAIM_ID = UUID("22222222-2222-2222-2222-222222222222")
LINE_1 = UUID("33333333-3333-3333-3333-333333333331")
PAYER_ORG = UUID("44444444-4444-4444-4444-444444444444")
DOC_SHARED = UUID("77777777-7777-7777-7777-777777777771")
ASSESS_ID = UUID("99999999-9999-9999-9999-999999999999")
CLAIM_NUM = "CLM-1"
CYCLE_ID = "cycle-py13-gov"

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
PUB_DATE = date(2026, 1, 10)
SERVICE_DATE = date(2026, 6, 15)
APPROVED_AT = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
REVIEW_DUE = datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc)

HASH_SCORING = sha256(b"py13-scoring-policy-v1").hexdigest()
HASH_TIER = sha256(b"py13-handling-tier-policy-v1").hexdigest()
OWNER = "triage-author@payer.example"
APPROVER = "triage-approver@payer.example"
RELEASER = "triage-releaser@payer.example"
REVIEWER = "triage-src-reviewer@payer.example"
SUBJECT = "triage-analyst@payer.example"


def _src(slug: str, digest: str) -> SourceReference:
    return SourceReference(
        source_url=f"https://triage.payer.example.gov/{slug}",
        source_sha256=digest,
        pinpoint=f"Section {slug}",
        publication_date=PUB_DATE,
    )


def _archive(slug: str, digest: str) -> ArchivedSourceEvidence:
    return ArchivedSourceEvidence(
        source_url=f"https://triage.payer.example.gov/{slug}",
        content_sha256=digest,
        retrieved_at=datetime(2026, 1, 12, 9, 0, tzinfo=timezone.utc),
        reviewed_by_reference=REVIEWER,
        reviewed_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc),
        available=True,
    )


def _scope() -> CanonicalTriageScope:
    return CanonicalTriageScope(
        dispute_id=DISPUTE_ID,
        caller_organization_id=PAYER_ORG,
        negotiation_cycle_id=CYCLE_ID,
        claims=({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1,)},),
    )


def _canonical_records(*, service_dates=(SERVICE_DATE,)) -> CanonicalTriageRecords:
    lines = tuple(
        CanonicalLineRecord(
            line_item_id=UUID(f"33333333-3333-3333-3333-33333333333{idx + 1}"),
            dispute_claim_id=CLAIM_ID,
            dispute_id=DISPUTE_ID,
            line_number=idx + 1,
            service_code="99284",
            service_code_system="CPT",
            service_date=sd,
        )
        for idx, sd in enumerate(service_dates)
    )
    return CanonicalTriageRecords(
        disputes=(
            {
                "dispute_id": DISPUTE_ID,
                "organization_id": PAYER_ORG,
                "organization_type": "PAYER",
                "owner_organization_type": "PAYER",
                "owner_is_active": True,
                "workflow_side": "PAYER",
                "source_system": "test",
            },
        ),
        claims=({"dispute_claim_id": CLAIM_ID, "dispute_id": DISPUTE_ID, "claim_number": CLAIM_NUM, "source_system": "test"},),
        lines=lines,
        documents=({"document_id": DOC_SHARED, "dispute_id": DISPUTE_ID, "organization_id": PAYER_ORG, "visibility": "SHARED"},),
    )


def _upstream_stack(*, overdue_py08: bool = False):
    fin_scope = CanonicalFinancialScope(
        dispute_id=DISPUTE_ID,
        caller_organization_id=PAYER_ORG,
        negotiation_cycle_id=CYCLE_ID,
        claims=({"claim_id": CLAIM_ID, "claim_number": CLAIM_NUM, "line_ids": (LINE_1,)},),
    )
    py05 = make_py05(amount="240.00", status="pass")
    py05 = py05.model_copy(
        update={
            "dispute_id": DISPUTE_ID,
            "claim_id": CLAIM_ID,
            "observed_at": NOW - timedelta(minutes=30),
            "valid_until": NOW + timedelta(hours=2),
            "output": py05.output.model_copy(update={"claim_number": CLAIM_NUM, "evidence_refs": [str(DOC_SHARED)]}),
        }
    )
    py07_base = make_py07()
    py07_scope = {"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "line_item_id": str(LINE_1)}
    py07_elig = py07_base.assessment.eligibility.model_copy(
        update={
            "dispute_id": str(DISPUTE_ID),
            "assessment_timestamp": NOW - timedelta(minutes=30),
            "evidence_references": [str(DOC_SHARED)],
        }
    )
    py07_pathways = py07_base.assessment.candidate_pathways.model_copy(
        update={
            "scope": py07_scope,
            "candidates": [
                c.model_copy(update={"scope": py07_scope, "evidence_references": [str(DOC_SHARED)]})
                for c in py07_base.assessment.candidate_pathways.candidates
            ],
        }
    )
    py07 = py07_base.model_copy(
        update={
            "assessment": py07_base.assessment.model_copy(
                update={
                    "dispute_id": DISPUTE_ID,
                    "dispute_claim_id": CLAIM_ID,
                    "line_item_id": LINE_1,
                    "created_at": NOW - timedelta(minutes=30),
                    "valid_until": NOW + timedelta(hours=2),
                    "eligibility": py07_elig,
                    "candidate_pathways": py07_pathways,
                }
            )
        }
    )
    py08_scope = DeadlineEventScope(dispute_id=DISPUTE_ID, claim_id=CLAIM_ID, claim_number=CLAIM_NUM, line_id=LINE_1, negotiation_cycle_id=CYCLE_ID)
    dispute_orm = CanonicalDispute(dispute_id=DISPUTE_ID, organization_id=PAYER_ORG, organization_type="PAYER", workflow_side="PAYER")
    claim_orm = CanonicalClaim(dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, claim_number=CLAIM_NUM)
    line_orm = CanonicalLine(line_item_id=LINE_1, dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, line_number=1, service_date=date(2026, 11, 9))
    prep = prepare_deadline_events(
        py08_scope, dispute=dispute_orm, claim=claim_orm, line=line_orm,
        negotiation_events=[{"record_id": "n1", "scope": py08_scope, "event_type": "open_negotiation_start_date", "event_date": date(2026, 11, 15), "source_system": "syn", "source_reference": "neg://1", "evidence_references": ["dl-ev-1"]}],
        source_coverage=[{"source": s, "status": "available", "complete": True, "covered_through": NOW, "source_reference": "cov://1", "evidence_references": ["dl-ev-1"]} for s in ("negotiation", "payment")],
        assessment_timestamp=NOW, correlation_id="corr-08",
    )
    cyc = prep.cycles[0]
    cyc.request.plan_context = {"market": "synthetic-plan"}
    cyc.request.jurisdiction_context = {"state": "CA"}
    _, b08, cal08, ctx08 = py08_env.environment(mode="business_days")
    gov08 = run_governed_py08(cyc.request, context=ctx08.copy(update={"evaluation_at": NOW}) if hasattr(ctx08, "copy") else ctx08.__class__(**{**ctx08.__dict__, "evaluation_at": NOW}), registry=DeadlineRuleRegistry(bundles=(b08,)), calendars=CalendarRegistry(calendars=(cal08,)))
    life08 = evaluate_deadline_lifecycle(cyc, gov08, [DeadlineMilestone(milestone_id="m-1", rule_id="TEST-DEADLINE", completion_event_type="idr_submission_date")])
    if overdue_py08:
        dl_res = gov08.assessment.deadline_results[0].model_copy(update={"status": Py08Status.OVERDUE})
        gov08_resp = gov08.assessment.model_copy(update={"deadline_results": [dl_res]})
        gov08_audit = gov08.audit.model_copy(update={"result_snapshot": __import__("app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas", fromlist=["snapshot_json"]).snapshot_json(gov08_resp), "result_digest": snapshot_digest(gov08_resp)})
    else:
        gov08_resp = gov08.assessment
        gov08_audit = gov08.audit
    from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse
    dl_view_payload = {
        "assessment_id": gov08_resp.assessment_id, "dispute_id": DISPUTE_ID, "scope": py08_scope, "revision": 1,
        "created_at": NOW - timedelta(minutes=30), "governing_timezone": gov08.audit.governing_timezone,
        "assessment": gov08_resp, "preparation_status": prep.status, "lifecycle": life08,
        "governance_digest": snapshot_digest(gov08_audit), "preparation_digest": snapshot_digest(prep),
    }
    from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import PY08FinancialContext, PY11FinancialContext
    py08 = PY08FinancialContext(contract_version="py08-assessment-v1", source_reference="py08://line-1", assessment=DeadlineAssessmentView(**dl_view_payload, digest=snapshot_digest(dl_view_payload)))

    b_res = run_py11({"dispute_id": str(DISPUTE_ID), "assessment_timestamp": (NOW - timedelta(minutes=30)).isoformat(), "line_items": [{"line_item_id": str(LINE_1), "claim_reference": {"availability": "available", "value": CLAIM_NUM}, "service_date": {"availability": "available", "value": "2026-11-09"}}]}, {"allow_test_fixtures": True, "rules": [{"rule_id": "B-1", "name": "B1", "rule_version": "v1", "approval_status": "approved", "enabled": True, "fixture_only": True, "source_reference": "batch://r1", "grouping_criteria": [{"field": "claim_reference", "mode": "must_match"}]}]})
    b_scope = CanonicalBatchScope(dispute_id=DISPUTE_ID, lines=({"claim_id": CLAIM_ID, "line_id": LINE_1, "negotiation_cycle_id": CYCLE_ID},))
    b_payload = {"assessment_id": b_res.assessment_id, "dispute_id": DISPUTE_ID, "scope": b_scope, "scope_key": batch_scope_key(b_scope), "revision": 1, "created_at": NOW - timedelta(minutes=30), "assessment": b_res, "governance_digest": "a" * 64, "runtime_digest": "b" * 64}
    py11 = PY11FinancialContext(contract_version="py11-assessment-v1", source_reference="py11://line-1", assessment=BatchAssessmentView(**b_payload, digest=snapshot_digest(b_payload)))

    fin_records = CanonicalFinancialRecords(
        disputes=(CanonicalDisputeRecord(dispute_id=DISPUTE_ID, organization_id=PAYER_ORG, workflow_side="PAYER", organization_type="PAYER", currency="USD"),),
        claims=(CanonicalClaimRecord(dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, claim_number=CLAIM_NUM, billed_amount=Decimal("500.00"), allowed_amount=Decimal("300.00"), paid_amount=Decimal("200.00"), currency="USD"),),
        lines=(CanonicalLineRecord(line_item_id=LINE_1, dispute_claim_id=CLAIM_ID, dispute_id=DISPUTE_ID, line_number=1, service_code="99284", service_date=SERVICE_DATE, billed_amount=Decimal("500.00"), allowed_amount=Decimal("300.00"), paid_amount=Decimal("200.00"), disputed_amount=Decimal("300.00"), currency="USD"),),
        qpa_calculations=({"qpa_id": UUID("00000000-0000-0000-0000-000000001213"), "line_item_id": LINE_1, "qpa_amount": Decimal("240.00"), "source_reference": str(DOC_SHARED)},),
        documents=(CanonicalDocumentRecord(document_id=DOC_SHARED, dispute_id=DISPUTE_ID, organization_id=PAYER_ORG, visibility="SHARED"),),
    )
    fin_req = {
        "dispute_id": str(DISPUTE_ID), "assessment_id": str(uuid4()), "correlation_id": "corr-12", "assessment_timestamp": NOW.isoformat(),
        "payer_entity_reference": str(PAYER_ORG),
        "financials": {"currency": "USD", "billed_amount": "500.00", "allowed_amount": "300.00", "disputed_amount": "300.00", "initial_payment": {"entry_id": "P-1", "amount": "200.00", "currency": "USD", "kind": "payment", "source_reference": str(DOC_SHARED)}},
        "scenarios": [{"scenario_id": "idr-1", "scenario_type": "idr", "potential_award_amount": "250.00", "administrative_fee": "50.00", "idre_fee": "175.00", "operating_cost": "40.00", "legal_cost": "60.00", "timing_cost": "0.00", "currency": "USD"}],
    }
    # Use Stage 4 governed financial execution with approved TX bundle adapted to NOW scope
    from app.modules.payer_preidr.agents.py12_financial_exposure.governance_service import PRODUCTION_FINANCIAL_REGISTRY, freeze_financial_rule, register_financial_bundle, transition_financial_bundle, create_release_record
    from app.modules.payer_preidr.agents.py12_financial_exposure.governance_schemas import FinancialRuleBundle, FinancialScope, FinancialApplicabilityFact, IDREFeeAllocation
    from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialRule, ScenarioType
    h_adm = sha256(b"fin-a").hexdigest()
    f_src = SourceReference(source_url="https://rules.payer.example.gov/admin-tx", source_sha256=h_adm, pinpoint="S1", publication_date=PUB_DATE)
    f_r_draft = freeze_financial_rule(FinancialRule(rule_id="ADM-1", rule_version="1.0.0", name="Admin", rule_kind="fee_schedule", amount=Decimal("50.00"), currency="USD", effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31), source_reference=str(f_src.source_url), source_pinpoint=f_src.pinpoint, owner=OWNER), f_src, policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,))
    fb_draft = FinancialRuleBundle(bundle_id="FIN-T", version="1.0.0", state=GovernanceState.DRAFT, owner_reference=OWNER, jurisdiction="*", currency="USD", scope=FinancialScope(description="univ", universal=True), effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31), applicability_date_basis="assessment_date", governing_timezone="UTC", rules=(f_r_draft,))
    f_reg = register_financial_bundle(PRODUCTION_FINANCIAL_REGISTRY, fb_draft, registry_version="r1", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc))
    fb_pend = fb_draft.model_copy(update={"state": GovernanceState.PENDING_APPROVAL, "rules": (freeze_financial_rule(f_r_draft.rule.model_copy(update={"approval_status": "pending_approval"}), f_src, policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,)),)})
    f_reg = transition_financial_bundle(f_reg, fb_pend, registry_version="r2", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 21, 12, 0, tzinfo=timezone.utc))
    f_r_app = freeze_financial_rule(f_r_draft.rule.model_copy(update={"approval_status": "approved", "enabled": True, "approver": APPROVER, "approval_reference": "APR-F", "approved_at": APPROVED_AT}), f_src, policy_category="administrative_fee_schedule", applicable_scenario_types=(ScenarioType.IDR,))
    fb_app = fb_pend.model_copy(update={"state": GovernanceState.APPROVED, "approver_reference": APPROVER, "approval_reference": "APR-F", "approved_at": APPROVED_AT, "review_due_at": REVIEW_DUE, "rules": (f_r_app,)})
    f_reg = transition_financial_bundle(f_reg, fb_app, registry_version="r3", authenticated_subject=APPROVER, recorded_at=APPROVED_AT, authorized_approver_references=frozenset({APPROVER}))
    f_rel = create_release_record(fb_app, released_by_reference=RELEASER, release_reference="REL-F", released_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc), authorized_release_references=frozenset({RELEASER}))
    f_gov = TrustedFinancialGovernanceContext(evaluation_at=NOW, governing_timezone="UTC", expected_registry_digest=f_reg.digest, canonical_scope_digest=snapshot_digest(fin_scope), released_bundle_digests=frozenset({fb_app.digest}), release_records=(f_rel,), authorized_approver_references=frozenset({APPROVER}), authorized_release_references=frozenset({RELEASER}), authorized_source_reviewer_references=frozenset({REVIEWER}), source_evidence=(ArchivedSourceEvidence(source_url="https://rules.payer.example.gov/admin-tx", content_sha256=h_adm, retrieved_at=datetime(2026, 1, 12, 9, 0, tzinfo=timezone.utc), reviewed_by_reference=REVIEWER, reviewed_at=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc), available=True),))
    gov12 = run_governed_py12(fin_req, governance=f_gov, context=TrustedFinancialContext(scope=fin_scope, evaluation_at=NOW), registry=f_reg, records=fin_records)
    assert gov12.status == "NEEDS_REVIEW" and gov12.summary is not None
    fin_view_payload = {
        "assessment_id": gov12.assessment.assessment_id, "dispute_id": DISPUTE_ID, "payer_organization_id": PAYER_ORG,
        "scope": fin_scope, "scope_key": financial_scope_key(fin_scope), "revision": 1, "actor_reference": SUBJECT,
        "created_at": NOW - timedelta(minutes=30), "selection_status": gov12.audit.selection_status,
        "evaluation_status": gov12.audit.evaluation_status, "assessment": gov12.assessment, "summary": gov12.summary,
        "governance_digest": gov12.audit.digest, "canonical_digest": gov12.audit.canonical_digest,
        "upstream_digest": gov12.audit.upstream_digest, "runtime_digest": "c" * 64,
        "bundle_id": fb_app.bundle_id, "bundle_version": fb_app.version, "bundle_digest": fb_app.digest, "release_digest": snapshot_digest(f_rel),
    }
    fin_view = FinancialAssessmentView(**fin_view_payload, digest="0" * 64)
    fin_view = fin_view.model_copy(update={"digest": snapshot_digest(fin_view.model_dump(mode="python", exclude={"digest"}))})
    py12 = PY12TriageContext(contract_version="py12-assessment-v1", source_reference="py12://synthetic", assessment=fin_view, evaluation_snapshot=gov12.audit)

    scope = _scope()
    values = {"PY-05": py05, "PY-07": py07, "PY-08": py08, "PY-11": py11, "PY-12": py12}
    pins = []
    auths = {}
    for src, val in values.items():
        info = describe(src, val)
        p = UpstreamTriagePin(
            source=src, provider_reference=f"prov-{src}", contract_version=val.contract_version,
            assessment_id=info["assessment_id"], scope_digest=snapshot_digest(scope),
            payload_digest=snapshot_digest(val), snapshot_digest=info["retained_digest"],
            versions=info["versions"], valid_until=NOW + timedelta(hours=2),
            verified_evidence_references=evidence_references(val),
        )
        pins.append(p)
        auths[src] = (p.provider_reference, p.assessment_id, p.payload_digest, p.snapshot_digest)
    records = _canonical_records()
    cdig = snapshot_digest(records)
    auths["canonical"] = ("prov-canonical", str(DISPUTE_ID), cdig, cdig)
    ctx = TrustedTriageContext(scope=scope, subject_reference=SUBJECT, canonical_provider_reference="prov-canonical", evaluation_at=NOW, pins=tuple(pins))
    return scope, records, values, ctx, auths


def _triage_rule(*, low_score: int = 10, state: str = "approved", enabled: bool = True, fixture_only: bool = False) -> TriageRule:
    scores = {d.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70} for d in Dimension}
    scores.update({
        Dimension.DEADLINE_URGENCY.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70, "overdue": 90, "due": 80, "approaching": 60, "on_track": low_score, "risk_flag": 70},
        Dimension.FINANCIAL_EXPOSURE.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 90, "medium": 60, "low": low_score},
        Dimension.ELIGIBILITY_PATHWAY.value: {"unknown": 35, "known_unclassified": 20, "conflict": 70, "pass": low_score, "fail": 65},
        Dimension.QPA_VALIDATION.value: {"unknown": 30, "known_unclassified": 20, "conflict": 75, "pass": low_score, "fail": 65},
        Dimension.EVIDENCE_COMPLETENESS.value: {"unknown": 30, "known_unclassified": 20, "conflict": 75, "incomplete": 80, "complete": low_score},
        Dimension.BATCHING_ISSUES.value: {"unknown": 25, "known_unclassified": 20, "conflict": 75, "duplicate": 80, "review": 45, "clear": low_score},
        Dimension.OPERATIONAL_RISK.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70, "escalation_indicated": 80, "manual_review": 50, "pending_tasks": 40, "workflow_active": low_score},
        Dimension.DISPUTE_AGE.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 80, "medium": 55, "low": low_score},
        Dimension.DATA_UNCERTAINTY.value: {"unknown": 20, "known_unclassified": 20, "conflict": 80, "clear": low_score},
    })
    return TriageRule(
        rule_id="TRIAGE-TX-1", rule_version="1.0.0", name="TX Triage Rule",
        approval_status=state, enabled=enabled, fixture_only=fixture_only,
        source_reference="https://triage.payer.example.gov/scoring", source_pinpoint="Section scoring",
        effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31),
        owner=OWNER, approver=APPROVER if state == "approved" else None,
        weights={d: Decimal("1") for d in Dimension}, category_scores=scores,
        priority_thresholds={PriorityLevel.CRITICAL: 95, PriorityLevel.HIGH: 70, PriorityLevel.MEDIUM: 40, PriorityLevel.LOW: 0},
        financial_currency="USD", financial_amount_basis="remaining_disputed_amount",
        financial_medium_threshold=Decimal("5000"), financial_high_threshold=Decimal("10000"),
        age_medium_days=30, age_high_days=60,
    )


def _tier_policy(*, tier_rules=None, state: str = "approved", enabled: bool = True, fixture_only: bool = False) -> HandlingTierPolicy:
    rules = tier_rules or (
        HandlingTierRule(
            tier_rule_id="T1-SPECIALIST-CASE",
            target_tier=HandlingTier.TIER_1,
            rationale="Specialized high-effort provider/precedent handling assigned to Tier 1 regardless of LOW priority.",
            min_amount=Decimal("50.00"), max_amount=Decimal("1000.00"),
            min_fees=Decimal("100.00"), max_fees=Decimal("500.00"),
            eligibility_statuses=("pass",),
            deadline_categories=("on_track",),
            outcome_values=("favorable_history",),
            provider_values=("high_volume_specialist",),
            service_values=("99284",),
            precedent_values=("established_favorable",),
            effort_values=("high",),
            evidence_categories=("complete",),
            human_review_required=True,
            escalation_required=False,
        ),
        HandlingTierRule(
            tier_rule_id="T3-ROUTINE",
            target_tier=HandlingTier.TIER_3,
            rationale="Standard low-effort routing.",
            min_amount=Decimal("0.00"), max_amount=Decimal("1000.00"),
            effort_values=("low",),
        ),
    )
    return HandlingTierPolicy(
        policy_id="TIER-TX-1", policy_version="1.0.0", name="TX 3-Tier Policy",
        approval_status=state, enabled=enabled, fixture_only=fixture_only,
        source_reference="https://triage.payer.example.gov/tiering", source_pinpoint="Section tiering",
        effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31),
        owner=OWNER, approver=APPROVER if state == "approved" else None,
        currency="USD", amount_basis="remaining_disputed_amount", fee_basis="first_scenario_costs",
        tier_rules=rules,
    )


def _build_bundle(*, bundle_id: str = "TX-TRIAGE", version: str = "1.0.0", state: GovernanceState = GovernanceState.APPROVED, tier_rules=None, low_score: int = 10, fixture_only: bool = False, supersedes: tuple[str, ...] = (), retired_at: datetime | None = None, date_basis: str = "service_date") -> TriageRuleBundle:
    r_state = "approved" if state == GovernanceState.APPROVED else "draft" if state == GovernanceState.DRAFT else "pending_approval" if state == GovernanceState.PENDING_APPROVAL else "revoked"
    r_en = state == GovernanceState.APPROVED
    return TriageRuleBundle(
        bundle_id=bundle_id, version=version, state=state,
        owner_reference=OWNER,
        approver_reference=APPROVER if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        approval_reference="APR-T-1" if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        approved_at=APPROVED_AT if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        review_due_at=REVIEW_DUE if state in {GovernanceState.APPROVED, GovernanceState.RETIRED} else None,
        retired_at=retired_at, jurisdiction="TX", payer_references=(str(PAYER_ORG),),
        scope=TriageScope(description="TX commercial", constraints=(TriageScopeConstraint(field="plan_context.plan_type", accepted_values=("PPO",)),)),
        effective_from=date(2026, 1, 15), effective_to=date(2026, 12, 31),
        applicability_date_basis=date_basis, governing_timezone="America/Chicago",
        triage_rule=freeze_triage_rule(_triage_rule(low_score=low_score, state=r_state, enabled=r_en, fixture_only=fixture_only), _src("scoring", HASH_SCORING)),
        handling_tier_policy=freeze_handling_tier_policy(_tier_policy(tier_rules=tier_rules, state=r_state, enabled=r_en, fixture_only=fixture_only), _src("tiering", HASH_TIER)),
        supersedes=supersedes,
    )


def _approved_registry_and_policy(scope: CanonicalTriageScope, bundle: TriageRuleBundle | None = None, *, evaluation_at: datetime = NOW, allow_fixtures: bool = False, extra_hints: dict | None = None):
    approved = bundle or _build_bundle(state=GovernanceState.APPROVED)
    draft = approved.model_copy(update={
        "state": GovernanceState.DRAFT, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None, "retired_at": None,
        "triage_rule": freeze_triage_rule(approved.triage_rule.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), approved.triage_rule.source),
        "handling_tier_policy": freeze_handling_tier_policy(approved.handling_tier_policy.policy.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), approved.handling_tier_policy.source),
    })
    reg = register_triage_bundle(PRODUCTION_TRIAGE_REGISTRY, draft, registry_version="t1", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc))
    pending = draft.model_copy(update={
        "state": GovernanceState.PENDING_APPROVAL,
        "triage_rule": freeze_triage_rule(draft.triage_rule.rule.model_copy(update={"approval_status": "pending_approval"}), draft.triage_rule.source),
        "handling_tier_policy": freeze_handling_tier_policy(draft.handling_tier_policy.policy.model_copy(update={"approval_status": "pending_approval"}), draft.handling_tier_policy.source),
    })
    reg = transition_triage_bundle(reg, pending, registry_version="t2", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 25, 12, 0, tzinfo=timezone.utc))
    reg = transition_triage_bundle(reg, approved, registry_version="t3", authenticated_subject=APPROVER, recorded_at=APPROVED_AT, authorized_approver_references=frozenset({APPROVER}))
    rel = create_triage_release_record(approved, released_by_reference=RELEASER, release_reference="REL-T-1", released_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc), authorized_release_references=frozenset({RELEASER}))
    obs, exp = NOW - timedelta(days=2), evaluation_at + timedelta(days=5)
    facts = (
        TriageApplicabilityFact(field="jurisdiction_context.state", availability="available", value="TX", source_reference="can.jur", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
        TriageApplicabilityFact(field="plan_context.plan_type", availability="available", value="PPO", source_reference="can.plan", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
        TriageApplicabilityFact(field="payer_context.payer_id", availability="available", value=str(PAYER_ORG), source_reference="can.payer", evidence_references=("EV-SCOPE",), observed_at=obs, valid_until=exp),
    )
    gov = TrustedTriageGovernanceContext(
        evaluation_at=evaluation_at, governing_timezone="America/Chicago", expected_registry_digest=reg.digest,
        canonical_scope_digest=snapshot_digest(scope), released_bundle_digests=frozenset({approved.digest}),
        release_records=(rel,), authorized_approver_references=frozenset({APPROVER}),
        authorized_release_references=frozenset({RELEASER}), authorized_source_reviewer_references=frozenset({REVIEWER}),
        source_evidence=(_archive("scoring", HASH_SCORING), _archive("tiering", HASH_TIER)),
        allow_test_fixtures=allow_fixtures, scope_facts=facts, verified_scope_evidence_references=frozenset({"EV-SCOPE"}),
        caller_scope_hints=extra_hints or {},
    )
    return reg, approved, gov


def _handling_inputs(*, drop_factor: str | None = None, effort: str = "high") -> TriageHandlingInputs:
    obs, exp = NOW - timedelta(hours=1), NOW + timedelta(days=2)
    items = [
        ("outcome", "favorable_history", "sig-out"),
        ("provider", "high_volume_specialist", "sig-prov"),
        ("service", "99284", "sig-svc"),
        ("precedent", "established_favorable", "sig-prec"),
        ("effort", effort, "sig-eff"),
    ]
    sigs = tuple(
        VerifiedTierSignal(
            factor=f, availability="available", value=val,
            source_reference=f"op://{f}", evidence_references=(ref,), observed_at=obs, valid_until=exp,
        )
        for f, val, ref in items if f != drop_factor
    )
    return TriageHandlingInputs(
        signals=sigs,
        verified_evidence_references=frozenset(ref for _, _, ref in items),
    )


def _request_payload() -> dict:
    return {
        "dispute_id": str(DISPUTE_ID), "assessment_id": str(ASSESS_ID), "correlation_id": "corr-13-4",
        "assessment_timestamp": NOW.isoformat(), "claim_id": str(CLAIM_ID), "claim_number": CLAIM_NUM,
        "payer_entity_reference": str(PAYER_ORG),
        "dispute_created_at": (NOW - timedelta(days=5)).isoformat(),
        "evidence": {"required_count": 1, "available_count": 1, "verification_status": "verified"},
        "operational": {"workflow_status": "active"},
    }


def _verifiers(auths, *, revoked_refs=None):
    revoked = revoked_refs if revoked_refs is not None else set()

    def pv(subj, src, prov, actual_scope, aid, pdig, rdig, now):
        return subj == SUBJECT and auths.get(src) == (prov, aid, pdig, rdig)

    def ev(subj, actual_scope, refs, now):
        return not (revoked & set(refs))

    return pv, ev


def test_production_registry_empty_and_preserves_overdue_escalation_without_score_or_tier():
    assert PRODUCTION_TRIAGE_REGISTRY.bundles == ()
    scope, records, values, ctx, auths = _upstream_stack(overdue_py08=True)
    pv, ev = _verifiers(auths)
    policy = TrustedTriageGovernanceContext(
        evaluation_at=NOW, governing_timezone="America/Chicago",
        expected_registry_digest=PRODUCTION_TRIAGE_REGISTRY.digest, canonical_scope_digest=snapshot_digest(scope),
    )
    res = run_governed_py13(
        _request_payload(), governance=policy, context=ctx, records=records,
        py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res.selection_status == "UNKNOWN"
    assert res.tier_status == "UNCONFIGURED"
    assert res.handling_tier is None
    assert res.assessment.priority is None and res.assessment.overall_score is None
    assert res.assessment.escalation_required is True
    assert any("overdue" in r.lower() for r in res.assessment.escalation_reasons)
    assert not res.is_financial_decision and not res.is_settlement_authorization and not res.is_payment_authorization


def test_governed_lifecycle_priority_tier_separation_fr026_factors_and_replay():
    scope, records, values, ctx, auths = _upstream_stack(overdue_py08=False)
    pv, ev = _verifiers(auths)
    # 1. LOW priority with TIER_1 handling proves tiers != priority labels
    b1 = _build_bundle(low_score=10)
    reg, _, gov = _approved_registry_and_policy(scope, b1)
    r1 = run_governed_py13(
        _request_payload(), governance=gov, context=ctx, registry=reg, handling_inputs=_handling_inputs(effort="high"),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    r2 = run_governed_py13(
        _request_payload(), governance=gov, context=ctx, registry=reg, handling_inputs=_handling_inputs(effort="high"),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert r1.selection_status == "SELECTED"
    assert r1.assessment.priority == PriorityLevel.LOW
    assert r1.tier_status == "ASSIGNED" and r1.handling_tier == HandlingTier.TIER_1
    assert r1.audit.digest == r2.audit.digest
    verify_triage_evaluation_replay(r1.audit)
    assert r1.explanation.handling_tier_explanation.matched_tier_rule_id == "T1-SPECIALIST-CASE"
    assert r1.explanation.governance_lineage.release_reference == "REL-T-1"
    assert len(r1.explanation.governance_lineage.source_sha256_hashes) == 2

    # 2. HIGH/MEDIUM priority with TIER_3 handling (low effort) proves symmetric independence
    b2 = _build_bundle(low_score=75)
    reg2, _, gov2 = _approved_registry_and_policy(scope, b2)
    r3 = run_governed_py13(
        _request_payload(), governance=gov2, context=ctx, registry=reg2, handling_inputs=_handling_inputs(effort="low"),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert r3.assessment.priority == PriorityLevel.HIGH
    assert r3.handling_tier == HandlingTier.TIER_3

    # Preserves run_py13, run_scoped_py13, and downstream PY-15/PY-16
    assert run_py15({"dispute_id": str(DISPUTE_ID), "claim_number": CLAIM_NUM, "py13_triage_context": r1.assessment}).dispute_id == str(DISPUTE_ID)
    assert run_py16({"dispute_id": str(DISPUTE_ID), "py13_triage_result": r1.assessment}).dispute_id == str(DISPUTE_ID)
    assert run_py13({"dispute_id": str(DISPUTE_ID), "assessment_timestamp": NOW.isoformat()}).priority is None
    assert run_scoped_py13(_request_payload(), context=ctx, records=records, provider_verifier=pv, evidence_verifier=ev, config=PY13Config(ruleset_version="scoped-test", rules=[b1.triage_rule.rule]), **{k.lower().replace("-", ""): v for k, v in values.items()}).status == "READY"


def test_unauthorized_activation_and_source_tampering_fail_closed():
    scope, records, values, ctx, auths = _upstream_stack()
    pv, ev = _verifiers(auths)

    # 1. Self-approved unreleased bundle
    rogue = _build_bundle(state=GovernanceState.APPROVED)
    reg_rogue = TriageRuleRegistry(bundles=(rogue,))
    gov_rogue = TrustedTriageGovernanceContext(
        evaluation_at=NOW, governing_timezone="America/Chicago", expected_registry_digest=reg_rogue.digest,
        canonical_scope_digest=snapshot_digest(scope), released_bundle_digests=frozenset(),
        authorized_approver_references=frozenset({"other-approver"}),
    )
    res_rogue = run_governed_py13(
        _request_payload(), governance=gov_rogue, context=ctx, registry=reg_rogue, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res_rogue.selection_status == "UNKNOWN" and res_rogue.handling_tier is None and res_rogue.assessment.priority is None

    # 2. Fixture-only bundle denied without allow_test_fixtures
    fix = _build_bundle(fixture_only=True)
    reg_f, _, gov_f = _approved_registry_and_policy(scope, fix, allow_fixtures=False)
    res_f = run_governed_py13(
        _request_payload(), governance=gov_f, context=ctx, registry=reg_f, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res_f.selection_status == "UNKNOWN" and res_f.handling_tier is None

    # 3. Altered source SHA-256 hash -> CONFLICT & no score/tier
    reg_ok, _, gov_ok = _approved_registry_and_policy(scope)
    tampered_gov = gov_ok.model_copy(update={"source_evidence": (_archive("scoring", sha256(b"tampered").hexdigest()), _archive("tiering", HASH_TIER))})
    res_hash = run_governed_py13(
        _request_payload(), governance=tampered_gov, context=ctx, registry=reg_ok, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res_hash.selection_status == "CONFLICT" and res_hash.handling_tier is None and res_hash.assessment.priority is None
    assert any(f.code == "source_hash_mismatch" for f in res_hash.audit.findings)

    # 4. Snapshot tampering raises ValueError
    valid = run_governed_py13(
        _request_payload(), governance=gov_ok, context=ctx, registry=reg_ok, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    raw_audit = valid.audit.model_dump(mode="python")
    raw_audit["selected_handling_tier"] = HandlingTier.TIER_3
    with pytest.raises(ValueError):
        TriageEvaluationSnapshot.model_validate(raw_audit)


def test_overlapping_expired_superseded_and_retired_bundles_rejected():
    scope, records, values, ctx, auths = _upstream_stack()
    pv, ev = _verifiers(auths)

    # 1. Overlapping handling tier rules within one policy -> CONFLICT & no tier
    ov_rules = (
        HandlingTierRule(tier_rule_id="R-A", target_tier=HandlingTier.TIER_1, rationale="Provider match", provider_values=("high_volume_specialist",)),
        HandlingTierRule(tier_rule_id="R-B", target_tier=HandlingTier.TIER_2, rationale="Effort match", effort_values=("high",)),
    )
    reg_ov, _, gov_ov = _approved_registry_and_policy(scope, _build_bundle(tier_rules=ov_rules))
    res_ov = run_governed_py13(
        _request_payload(), governance=gov_ov, context=ctx, registry=reg_ov, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res_ov.tier_status == "CONFLICT" and res_ov.handling_tier is None
    assert any(f.code == "overlapping_handling_tier_rules" for f in res_ov.audit.findings)

    # 2. Superseded and retired bundle versions rejected
    v1 = _build_bundle(version="1.0.0")
    v2_app_at = datetime(2026, 2, 4, 12, 0, tzinfo=timezone.utc)
    v2 = _build_bundle(version="2.0.0", supersedes=("1.0.0",)).model_copy(update={"approved_at": v2_app_at})
    d1 = v1.model_copy(update={"state": GovernanceState.DRAFT, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None, "triage_rule": freeze_triage_rule(v1.triage_rule.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), v1.triage_rule.source), "handling_tier_policy": freeze_handling_tier_policy(v1.handling_tier_policy.policy.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), v1.handling_tier_policy.source)})
    p1 = d1.model_copy(update={"state": GovernanceState.PENDING_APPROVAL, "triage_rule": freeze_triage_rule(d1.triage_rule.rule.model_copy(update={"approval_status": "pending_approval"}), d1.triage_rule.source), "handling_tier_policy": freeze_handling_tier_policy(d1.handling_tier_policy.policy.model_copy(update={"approval_status": "pending_approval"}), d1.handling_tier_policy.source)})
    reg = register_triage_bundle(PRODUCTION_TRIAGE_REGISTRY, d1, registry_version="r1", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc))
    reg = transition_triage_bundle(reg, p1, registry_version="r2", authenticated_subject=OWNER, recorded_at=datetime(2026, 1, 21, 12, 0, tzinfo=timezone.utc))
    reg = transition_triage_bundle(reg, v1, registry_version="r3", authenticated_subject=APPROVER, recorded_at=APPROVED_AT, authorized_approver_references=frozenset({APPROVER}))
    d2 = v2.model_copy(update={"state": GovernanceState.DRAFT, "approver_reference": None, "approval_reference": None, "approved_at": None, "review_due_at": None, "triage_rule": freeze_triage_rule(v2.triage_rule.rule.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), v2.triage_rule.source), "handling_tier_policy": freeze_handling_tier_policy(v2.handling_tier_policy.policy.model_copy(update={"approval_status": "draft", "enabled": False, "approver": None}), v2.handling_tier_policy.source)})
    p2 = d2.model_copy(update={"state": GovernanceState.PENDING_APPROVAL, "triage_rule": freeze_triage_rule(d2.triage_rule.rule.model_copy(update={"approval_status": "pending_approval"}), d2.triage_rule.source), "handling_tier_policy": freeze_handling_tier_policy(d2.handling_tier_policy.policy.model_copy(update={"approval_status": "pending_approval"}), d2.handling_tier_policy.source)})
    reg = register_triage_bundle(reg, d2, registry_version="r4", authenticated_subject=OWNER, recorded_at=datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc))
    reg = transition_triage_bundle(reg, p2, registry_version="r5", authenticated_subject=OWNER, recorded_at=datetime(2026, 2, 3, 12, 0, tzinfo=timezone.utc))
    reg = transition_triage_bundle(reg, v2, registry_version="r6", authenticated_subject=APPROVER, recorded_at=v2_app_at, authorized_approver_references=frozenset({APPROVER}))
    rel2 = create_triage_release_record(v2, released_by_reference=RELEASER, release_reference="REL-2", released_at=datetime(2026, 2, 5, 12, 0, tzinfo=timezone.utc), authorized_release_references=frozenset({RELEASER}))
    _, _, gov_base = _approved_registry_and_policy(scope)
    gov_sup = gov_base.model_copy(update={"expected_registry_digest": reg.digest, "released_bundle_digests": frozenset({v1.digest, v2.digest}), "release_records": (rel2,), "requested_bundle": TriageBundleVersion(bundle_id="TX-TRIAGE", version="1.0.0")})
    res_sup = run_governed_py13(_request_payload(), governance=gov_sup, context=ctx, registry=reg, handling_inputs=_handling_inputs(), records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"], provider_verifier=pv, evidence_verifier=ev)
    assert res_sup.selection_status == "UNKNOWN" and any(f.code == "requested_bundle_superseded" for f in res_sup.audit.findings)

    # Retire v2 -> bundle_retired
    ret_at = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    v2_ret = v2.model_copy(update={"state": GovernanceState.RETIRED, "retired_at": ret_at})
    reg_ret = transition_triage_bundle(reg, v2_ret, registry_version="r7", authenticated_subject=APPROVER, recorded_at=ret_at, authorized_approver_references=frozenset({APPROVER}))
    gov_ret = gov_sup.model_copy(update={"expected_registry_digest": reg_ret.digest, "requested_bundle": TriageBundleVersion(bundle_id="TX-TRIAGE", version="2.0.0")})
    res_ret = run_governed_py13(_request_payload(), governance=gov_ret, context=ctx, registry=reg_ret, handling_inputs=_handling_inputs(), records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"], provider_verifier=pv, evidence_verifier=ev)
    assert res_ret.selection_status == "UNKNOWN" and any(f.code == "bundle_retired" for f in res_ret.audit.findings)

    # 3. Expired bundle review deadline -> UNKNOWN & no score/tier
    reg_ex, _, gov_ex = _approved_registry_and_policy(scope, evaluation_at=REVIEW_DUE + timedelta(days=1))
    expired_now = REVIEW_DUE + timedelta(days=1)
    # Keep upstream/payload aligned at expired_now just to isolate review_due_at expiration check cleanly
    req_ex = {**_request_payload(), "assessment_timestamp": expired_now.isoformat()}
    ctx_ex = ctx.model_copy(update={"evaluation_at": expired_now})
    res_ex = run_governed_py13(req_ex, governance=gov_ex, context=ctx_ex, registry=reg_ex, handling_inputs=_handling_inputs(), records=records, provider_verifier=lambda s, src, p, sc, aid, pd, rd, n: s == SUBJECT and src == "canonical", evidence_verifier=ev)
    assert res_ex.selection_status == "UNKNOWN" and res_ex.handling_tier is None and res_ex.assessment.priority is None


@pytest.mark.parametrize("mode", ["missing_provider", "missing_precedent", "missing_outcome", "missing_effort", "revoked_signal", "caller_hint_conflict", "provider_denied"])
def test_missing_revoked_or_conflicting_inputs_cannot_produce_handling_tier(mode):
    scope, records, values, ctx, auths = _upstream_stack()
    reg, _, gov = _approved_registry_and_policy(scope)
    revoked = set()
    handling = _handling_inputs()
    if mode == "missing_provider":
        handling = _handling_inputs(drop_factor="provider")
    elif mode == "missing_precedent":
        handling = _handling_inputs(drop_factor="precedent")
    elif mode == "missing_outcome":
        handling = _handling_inputs(drop_factor="outcome")
    elif mode == "missing_effort":
        handling = _handling_inputs(drop_factor="effort")
    elif mode == "revoked_signal":
        revoked.add("sig-prec")
    elif mode == "caller_hint_conflict":
        gov = gov.model_copy(update={"caller_scope_hints": {"jurisdiction_context.state": "NY"}})
    pv, ev = _verifiers(auths, revoked_refs=revoked)
    if mode == "provider_denied":
        pv = lambda *args: False
    res = run_governed_py13(
        _request_payload(), governance=gov, context=ctx, registry=reg, handling_inputs=handling,
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res.handling_tier is None
    assert res.tier_status in {"UNKNOWN", "CONFLICT"}


def test_confirmed_overdue_escalation_preserved_when_tier_or_bundle_blocked():
    scope, records, values, ctx, auths = _upstream_stack(overdue_py08=True)
    pv, ev = _verifiers(auths)
    # Bundle has source hash conflict, yet authenticated PY-08 OVERDUE still escalates without assigning priority/tier
    reg, _, gov = _approved_registry_and_policy(scope)
    bad_gov = gov.model_copy(update={"source_evidence": (_archive("scoring", "0" * 64), _archive("tiering", HASH_TIER))})
    res = run_governed_py13(
        _request_payload(), governance=bad_gov, context=ctx, registry=reg, handling_inputs=_handling_inputs(),
        records=records, py05=values["PY-05"], py07=values["PY-07"], py08=values["PY-08"], py11=values["PY-11"], py12=values["PY-12"],
        provider_verifier=pv, evidence_verifier=ev,
    )
    assert res.selection_status == "CONFLICT"
    assert res.handling_tier is None
    assert res.assessment.priority is None and res.assessment.overall_score is None
    assert res.assessment.escalation_required is True
    assert any("overdue" in r.lower() for r in res.assessment.escalation_reasons)
