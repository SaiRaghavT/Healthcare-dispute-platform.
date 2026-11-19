"""
Unit tests for Agent A03 Underpayment Persistence service:
backend/app/modules/provider_preidr/agents/a03_underpayment_detection/underpayment_persistence.py

Covers:
- Candidate/persisted fingerprint symmetry with duplicate primary sort keys
- Reordered findings and reference signals
- Set and frozenset canonicalization
- Decimal values with more than two fractional digits rejected
- Decimal values exceeding Numeric(18,2) precision rejected
- Currency validation error wording
- Finding provenance mismatches (analysis_id, version, snapshot_hash, line_number)
- Finding UUID collision handling across versions and within incoming batch
- Finding domain identity preservation in evidence_references
- Currency handling: single currency aggregation vs mixed currencies (NULL total/currency)
- Monetary findings without currency rejected
- Reference signal non-authoritative enforcement
- Idempotency on identical fingerprints
- Version transitions (is_latest=False) on material evidence changes
- Transaction savepoint isolation on failure
- Tenant isolation and tenant-scoped retrieval
"""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4
import pytest

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_persistence import (
    UnderpaymentAnalysisNotFoundError,
    UnderpaymentPersistenceError,
    UnderpaymentProvenanceError,
    TenantMismatchError,
    TenantResolutionError,
    compute_underpayment_assessment_fingerprint,
    _compute_fingerprint_from_persisted_row,
    _normalize_for_canonical_json,
    _serialize_canonical_json,
    _validate_finding_currencies,
    _validate_monetary_decimal,
    persist_underpayment_assessment,
    get_underpayment_assessment_by_id,
    get_latest_assessment_for_analysis,
    list_assessment_history_for_analysis,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    UnderpaymentAssessment,
    UnderpaymentFindingRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkReferenceSignal,
    BenchmarkReferenceType,
    EvidenceConfidence,
    UnderpaymentAssessmentResponse,
    UnderpaymentAssessmentStatus,
    UnderpaymentFinding,
    UnderpaymentFindingType,
)


class FakeDbSession:
    """
    Lightweight, deterministic in-memory session mock that faithfully tracks
    persistence operations, query evaluations, savepoints, and isolation.
    """

    def __init__(self, analysis_row, provider_org_id):
        self.analysis_row = analysis_row
        self.provider_org_id = provider_org_id
        self.added = []
        self.assessments: list[UnderpaymentAssessment] = []
        self.findings: list[UnderpaymentFindingRecord] = []
        self.flushed = False
        self.savepoint_entered = False
        self.savepoint_exited = False
        self.savepoint_rolled_back = False
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    def begin_nested(self):
        class SavepointContext:
            def __init__(ctx_self, outer):
                ctx_self.outer = outer

            def __enter__(ctx_self):
                ctx_self.outer.savepoint_entered = True
                return ctx_self

            def __exit__(ctx_self, exc_type, exc_val, exc_tb):
                ctx_self.outer.savepoint_exited = True
                if exc_type is not None:
                    ctx_self.outer.savepoint_rolled_back = True
                return False

        return SavepointContext(self)

    def execute(self, statement, *args, **kwargs):
        stmt_str = str(statement).upper()
        mock_result = MagicMock()

        if "CLAIM_ANALYSIS" in stmt_str:
            mock_result.scalar_one_or_none.return_value = self.analysis_row
            return mock_result

        if "UNDERPAYMENT_ASSESSMENT" in stmt_str and "IS_LATEST" in stmt_str:
            latest = next((a for a in self.assessments if a.is_latest), None)
            mock_result.scalar_one_or_none.return_value = latest
            return mock_result

        if "MAX" in stmt_str and "ASSESSMENT_VERSION" in stmt_str:
            versions = [a.assessment_version for a in self.assessments]
            mock_result.scalar_one.return_value = max(versions) if versions else 0
            return mock_result

        if "PG_ADVISORY_XACT_LOCK" in stmt_str:
            return mock_result

        return mock_result

    def scalars(self, statement, *args, **kwargs):
        stmt_str = str(statement).upper()
        mock_result = MagicMock()

        if "ASSESSMENT_ID \nFROM" in stmt_str or "ASSESSMENT_ID FROM" in stmt_str:
            existing_ids = [a.assessment_id for a in self.assessments]
            mock_result.first.return_value = existing_ids[0] if existing_ids else None
            mock_result.all.return_value = existing_ids
            mock_result.one_or_none.return_value = existing_ids[0] if existing_ids else None
            return mock_result

        if "FINDING_ID \nFROM" in stmt_str or "FINDING_ID FROM" in stmt_str:
            existing_f_ids = [f.finding_id for f in self.findings]
            mock_result.all.return_value = existing_f_ids
            mock_result.first.return_value = existing_f_ids[0] if existing_f_ids else None
            return mock_result

        if "UNDERPAYMENT_ASSESSMENT" in stmt_str:
            filtered = list(self.assessments)
            if "IS_LATEST" in stmt_str:
                filtered = [a for a in filtered if a.is_latest]
            mock_result.one_or_none.return_value = filtered[0] if filtered else None
            mock_result.all.return_value = filtered
            mock_result.first.return_value = filtered[0] if filtered else None
            return mock_result

        return mock_result

    def add(self, entity):
        self.added.append(entity)
        if isinstance(entity, UnderpaymentAssessment):
            self.assessments.append(entity)
        elif isinstance(entity, UnderpaymentFindingRecord):
            self.findings.append(entity)

    def flush(self):
        self.flushed = True


def _make_persisted_a02_row(
    analysis_id=None,
    version=1,
    hash_val="a" * 64,
    status="COMPLETED",
    line_numbers=(1, 2),
):
    analysis_id = analysis_id or uuid4()
    lines = [SimpleNamespace(line_number=ln) for ln in line_numbers]
    return SimpleNamespace(
        analysis_id=analysis_id,
        analysis_version=version,
        source_snapshot_hash=hash_val,
        analysis_status=status,
        lines=lines,
    )


def _make_response(
    analysis_id,
    *,
    analysis_version=1,
    source_snapshot_hash="a" * 64,
    assessment_id=None,
    findings=None,
    signals=None,
    limitations=None,
):
    assessment_id = assessment_id or uuid4()
    if findings is None:
        findings = (
            UnderpaymentFinding(
                finding_id=uuid4(),
                finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
                evidence_confidence=EvidenceConfidence.HIGH,
                analysis_id=analysis_id,
                analysis_version=analysis_version,
                source_snapshot_hash=source_snapshot_hash,
                line_number=1,
                benchmark_id=uuid4(),
                benchmark_version=1,
                currency="USD",
                expected_allowed_amount=Decimal("180.00"),
                actual_allowed_amount=Decimal("150.00"),
                actual_paid_amount=Decimal("100.00"),
                potential_underpayment_amount=Decimal("30.00"),
                explanation="Underpaid line 1",
                evidence_references=("BENCHMARK:V1",),
                requires_human_review=True,
            ),
        )
    return UnderpaymentAssessmentResponse(
        assessment_id=assessment_id,
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_id,
        analysis_version=analysis_version,
        source_snapshot_hash=source_snapshot_hash,
        findings=findings,
        reference_signals=signals or (),
        summary="A03 Assessment",
        limitations=limitations or (),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )


# ===========================================================================
# 1. Candidate/Persisted Fingerprint Symmetry with Duplicate Primary Sort Keys
# ===========================================================================
def test_candidate_persisted_fingerprint_symmetry_with_duplicate_primary_sort_keys(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1,))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    shared_benchmark_id = uuid4()

    # Two findings with identical primary sort fields:
    # (line_number=1, finding_type=POTENTIAL_UNDERPAYMENT, benchmark_id=shared_benchmark_id, explanation="Shared explanation")
    # But different secondary amounts to test canonical tie-breaker sorting.
    f1 = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=shared_benchmark_id,
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("50.00"),
        explanation="Shared explanation",
    )
    f2 = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=shared_benchmark_id,
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("180.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("30.00"),
        explanation="Shared explanation",
    )

    resp = _make_response(analysis_row.analysis_id, findings=(f1, f2))
    candidate_fp = compute_underpayment_assessment_fingerprint(resp)

    res, is_dup = persist_underpayment_assessment(db, assessment_response=resp)
    assert is_dup is False

    reconstructed_fp = _compute_fingerprint_from_persisted_row(res)
    assert candidate_fp == reconstructed_fp, (
        "Reconstructed row fingerprint must match candidate fingerprint exactly, "
        "even when findings have identical primary sort keys requiring canonical tie-breakers."
    )


# ===========================================================================
# 2. Reordered Findings and Reference Signals Determinism
# ===========================================================================
def test_reordered_findings_and_reference_signals(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1, 2))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    f1 = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=uuid4(),
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("50.00"),
        explanation="Line 1 finding",
    )
    f2 = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.LOW,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=2,
        currency="USD",
        actual_allowed_amount=Decimal("120.00"),
        explanation="Line 2 finding",
    )

    s1 = BenchmarkReferenceSignal(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.CMS_PUF,
        service_code="99213",
        currency="USD",
        reference_amount=Decimal("120.00"),
        source_description="PUF A",
        is_authoritative_contractual_evidence=False,
    )
    s2 = BenchmarkReferenceSignal(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.PEER_AVERAGE,
        service_code="99214",
        currency="USD",
        reference_amount=Decimal("160.00"),
        source_description="Peer B",
        is_authoritative_contractual_evidence=False,
    )

    # Order 1: (f1, f2), (s1, s2)
    resp1 = _make_response(
        analysis_row.analysis_id,
        findings=(f1, f2),
        signals=(s1, s2),
    )
    # Order 2: (f2, f1), (s2, s1) - reverse input ordering
    resp2 = _make_response(
        analysis_row.analysis_id,
        findings=(f2, f1),
        signals=(s2, s1),
    )

    fp1 = compute_underpayment_assessment_fingerprint(resp1)
    fp2 = compute_underpayment_assessment_fingerprint(resp2)
    assert fp1 == fp2, "Input ordering of findings and reference signals must not alter the fingerprint."

    # Persist the reordered response and verify persisted row produces the identical fingerprint
    res, _ = persist_underpayment_assessment(db, assessment_response=resp2)
    reconstructed_fp = _compute_fingerprint_from_persisted_row(res)
    assert reconstructed_fp == fp1


# ===========================================================================
# 3. Set and Frozenset Canonicalization
# ===========================================================================
def test_set_and_frozenset_canonicalization():
    # Elements in different set iteration orders must produce identical canonical JSON lists
    s1 = {"zebra", "apple", "mango"}
    s2 = {"apple", "mango", "zebra"}

    norm1 = _normalize_for_canonical_json(s1)
    norm2 = _normalize_for_canonical_json(s2)

    assert isinstance(norm1, list)
    assert norm1 == ["apple", "mango", "zebra"]
    assert norm1 == norm2

    ser1 = _serialize_canonical_json(norm1)
    ser2 = _serialize_canonical_json(norm2)
    assert ser1 == '["apple","mango","zebra"]'
    assert ser1 == ser2

    # Frozenset with structured tuple elements
    fz1 = frozenset([("b", 2), ("a", 1)])
    fz2 = frozenset([("a", 1), ("b", 2)])
    norm_fz1 = _normalize_for_canonical_json(fz1)
    norm_fz2 = _normalize_for_canonical_json(fz2)
    assert norm_fz1 == norm_fz2
    assert _serialize_canonical_json(norm_fz1) == '[["a",1],["b",2]]'


# ===========================================================================
# 4. Decimal Values with More Than Two Fractional Digits Rejected
# ===========================================================================
def test_decimal_values_with_more_than_two_fractional_digits_rejected():
    with pytest.raises(UnderpaymentProvenanceError, match="has more than 2 fractional digits"):
        _validate_monetary_decimal(Decimal("180.005"), field_name="expected_allowed_amount")

    with pytest.raises(UnderpaymentProvenanceError, match="has more than 2 fractional digits"):
        _validate_monetary_decimal(Decimal("50.123"), field_name="actual_allowed_amount")

    with pytest.raises(UnderpaymentProvenanceError, match="has more than 2 fractional digits"):
        _validate_monetary_decimal(Decimal("0.001"), field_name="potential_underpayment_amount")

    # Valid scale (0, 1, or 2 fractional digits) must succeed
    _validate_monetary_decimal(Decimal("180.00"), field_name="expected_allowed_amount")
    _validate_monetary_decimal(Decimal("180.5"), field_name="expected_allowed_amount")
    _validate_monetary_decimal(Decimal("180"), field_name="expected_allowed_amount")
    _validate_monetary_decimal(None, field_name="optional_amount")


# ===========================================================================
# 5. Decimal Values Exceeding Numeric(18,2) Precision Rejected
# ===========================================================================
def test_decimal_values_exceeding_numeric_18_2_precision_rejected():
    # Maximum supported magnitude is < 10^16 (i.e. <= 9999999999999999.99)
    # Exactly 10^16 has 17 integer digits, exceeding Numeric(18,2)
    with pytest.raises(UnderpaymentProvenanceError, match="exceeds Numeric\\(18,2\\) precision"):
        _validate_monetary_decimal(Decimal("10000000000000000.00"), field_name="total_potential_underpayment")

    # Exceeding negative magnitude
    with pytest.raises(UnderpaymentProvenanceError, match="exceeds Numeric\\(18,2\\) precision"):
        _validate_monetary_decimal(Decimal("-10000000000000000.00"), field_name="total_potential_underpayment")

    # Maximum valid 16-integer-digit value must succeed
    _validate_monetary_decimal(Decimal("9999999999999999.99"), field_name="total_potential_underpayment")
    _validate_monetary_decimal(Decimal("-9999999999999999.99"), field_name="total_potential_underpayment")


# ===========================================================================
# 6. Currency Validation Error Wording
# ===========================================================================
def test_currency_validation_error_wording():
    # Create invalid findings using model_construct to bypass schema validators
    # and directly test persistence-layer defense-in-depth currency validation
    bad_curr_finding = UnderpaymentFinding.model_construct(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.LOW,
        analysis_id=uuid4(),
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        currency="usd",  # Lowercase malformed
        actual_allowed_amount=Decimal("50.00"),
        explanation="Bad currency",
        evidence_references=(),
        requires_human_review=True,
    )

    with pytest.raises(UnderpaymentProvenanceError) as exc_info:
        _validate_finding_currencies([bad_curr_finding])

    error_msg = str(exc_info.value)
    # Must describe 3 uppercase ASCII letters syntax validation
    assert "Currencies must be 3 uppercase ASCII letters (e.g., 'USD')" in error_msg
    # Must NOT claim ISO 4217 membership
    assert "ISO" not in error_msg
    assert "ISO 4217" not in error_msg


# ===========================================================================
# 7. Finding Provenance Mismatches
# ===========================================================================
def test_finding_analysis_id_mismatch_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    mismatched_finding = UnderpaymentFinding.model_construct(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=uuid4(),  # Mismatched analysis_id
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        currency="USD",
        actual_allowed_amount=Decimal("150.00"),
        explanation="Test variance",
        evidence_references=(),
        requires_human_review=True,
    )
    resp = UnderpaymentAssessmentResponse.model_construct(
        assessment_id=uuid4(),
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        findings=(mismatched_finding,),
        reference_signals=(),
        summary="Test",
        limitations=(),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )
    with pytest.raises(UnderpaymentProvenanceError, match="analysis_id .* does not match"):
        persist_underpayment_assessment(db, assessment_response=resp)
    assert db.savepoint_rolled_back is True


def test_finding_version_mismatch_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    mismatched_finding = UnderpaymentFinding.model_construct(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=analysis_row.analysis_id,
        analysis_version=99,  # Mismatched version
        source_snapshot_hash="a" * 64,
        line_number=1,
        currency="USD",
        actual_allowed_amount=Decimal("150.00"),
        explanation="Test variance",
        evidence_references=(),
        requires_human_review=True,
    )
    resp = UnderpaymentAssessmentResponse.model_construct(
        assessment_id=uuid4(),
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        findings=(mismatched_finding,),
        reference_signals=(),
        summary="Test",
        limitations=(),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )
    with pytest.raises(UnderpaymentProvenanceError, match="analysis_version .* does not match"):
        persist_underpayment_assessment(db, assessment_response=resp)


def test_finding_snapshot_hash_mismatch_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    mismatched_finding = UnderpaymentFinding.model_construct(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="b" * 64,  # Mismatched hash
        line_number=1,
        currency="USD",
        actual_allowed_amount=Decimal("150.00"),
        explanation="Test variance",
        evidence_references=(),
        requires_human_review=True,
    )
    resp = UnderpaymentAssessmentResponse.model_construct(
        assessment_id=uuid4(),
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        findings=(mismatched_finding,),
        reference_signals=(),
        summary="Test",
        limitations=(),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )
    with pytest.raises(UnderpaymentProvenanceError, match="source_snapshot_hash .* does not match"):
        persist_underpayment_assessment(db, assessment_response=resp)


def test_finding_line_number_not_in_a02_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1,))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    bad_line_finding = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=999,  # Line 999 does not exist in A02
        currency="USD",
        actual_allowed_amount=Decimal("150.00"),
        explanation="Test variance",
    )
    resp = _make_response(analysis_row.analysis_id, findings=(bad_line_finding,))
    with pytest.raises(UnderpaymentProvenanceError, match="which does not exist in A02 ClaimAnalysis"):
        persist_underpayment_assessment(db, assessment_response=resp)


# ===========================================================================
# 8. Finding UUID Collisions Across Versions and Within Incoming Batch
# ===========================================================================
def test_finding_uuid_collision_across_versions_prevented(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1,))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    shared_finding_id = uuid4()
    f1 = UnderpaymentFinding(
        finding_id=shared_finding_id,
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=uuid4(),
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("180.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("30.00"),
        explanation="V1 finding",
    )
    resp1 = _make_response(analysis_row.analysis_id, findings=(f1,))
    res1, is_dup1 = persist_underpayment_assessment(db, assessment_response=resp1)
    assert is_dup1 is False
    assert res1.assessment_version == 1

    # Second response has updated benchmark evidence but reuses shared_finding_id
    f2 = UnderpaymentFinding(
        finding_id=shared_finding_id,
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=f1.benchmark_id,
        benchmark_version=2,  # Updated benchmark
        currency="USD",
        expected_allowed_amount=Decimal("190.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("40.00"),
        explanation="V2 finding with updated benchmark",
    )
    resp2 = _make_response(analysis_row.analysis_id, findings=(f2,))
    res2, is_dup2 = persist_underpayment_assessment(db, assessment_response=resp2)
    assert is_dup2 is False
    assert res2.assessment_version == 2

    # Verify both findings exist and have distinct finding_ids to prevent primary key collision
    assert len(db.findings) == 2
    assert db.findings[0].finding_id != db.findings[1].finding_id
    assert db.findings[0].finding_id == shared_finding_id
    assert any(ref == f"domain_finding_id:{shared_finding_id}" for ref in db.findings[1].evidence_references)


def test_duplicate_finding_ids_within_same_assessment_batch_handled(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1, 2))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    dup_finding_id = uuid4()
    f1 = UnderpaymentFinding(
        finding_id=dup_finding_id,
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=uuid4(),
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("50.00"),
        explanation="Finding line 1",
    )
    f2 = UnderpaymentFinding(
        finding_id=dup_finding_id,  # Identical finding_id in same batch!
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.MEDIUM,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=2,
        currency="USD",
        actual_allowed_amount=Decimal("30.00"),
        explanation="Finding line 2",
    )
    resp = _make_response(analysis_row.analysis_id, findings=(f1, f2))
    res, is_dup = persist_underpayment_assessment(db, assessment_response=resp)
    assert is_dup is False
    assert len(res.findings) == 2
    # Verify both findings received distinct primary keys
    assert res.findings[0].finding_id != res.findings[1].finding_id
    assert res.findings[0].finding_id == dup_finding_id
    assert any(ref == f"domain_finding_id:{dup_finding_id}" for ref in res.findings[1].evidence_references)


# ===========================================================================
# 9. Currency Handling and Aggregation
# ===========================================================================
def test_mixed_currencies_sets_parent_total_and_currency_null(monkeypatch):
    analysis_row = _make_persisted_a02_row(line_numbers=(1, 2))
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    f_usd = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=uuid4(),
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("180.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("30.00"),
        explanation="USD finding",
    )
    f_eur = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.LOW,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        currency="EUR",  # Mixed currency!
        actual_allowed_amount=Decimal("50.00"),
        explanation="EUR finding",
    )
    resp = _make_response(analysis_row.analysis_id, findings=(f_usd, f_eur))
    res, _ = persist_underpayment_assessment(db, assessment_response=resp)
    assert res.currency is None
    assert res.total_potential_underpayment is None


def test_monetary_amount_with_missing_currency_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    f_missing = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.PAYMENT_VARIANCE,
        evidence_confidence=EvidenceConfidence.LOW,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        currency=None,  # Missing currency!
        actual_allowed_amount=Decimal("50.00"),
        explanation="Missing currency with amount",
    )
    resp = _make_response(analysis_row.analysis_id, findings=(f_missing,))
    with pytest.raises(UnderpaymentProvenanceError, match="declares monetary amounts but has no currency"):
        persist_underpayment_assessment(db, assessment_response=resp)


def test_consistent_currency_aggregates_total_accurately(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    f1 = UnderpaymentFinding(
        finding_id=uuid4(),
        finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
        evidence_confidence=EvidenceConfidence.HIGH,
        analysis_id=analysis_row.analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        line_number=1,
        benchmark_id=uuid4(),
        benchmark_version=1,
        currency="USD",
        expected_allowed_amount=Decimal("180.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("30.00"),
        explanation="Line 1 underpayment",
    )
    resp = _make_response(analysis_row.analysis_id, findings=(f1,))
    res, _ = persist_underpayment_assessment(db, assessment_response=resp)
    assert res.currency == "USD"
    assert res.total_potential_underpayment == Decimal("30.00")


# ===========================================================================
# 10. Reference Signals and Authoritative Flag Rejection
# ===========================================================================
def test_reference_signal_authoritative_flag_rejected():
    analysis_id = uuid4()
    bad_sig = BenchmarkReferenceSignal.model_construct(
        reference_id=uuid4(),
        reference_type=BenchmarkReferenceType.CMS_PUF,
        service_code="99213",
        currency="USD",
        reference_amount=Decimal("120.00"),
        source_description="PUF test",
        is_authoritative_contractual_evidence=True,  # Forbidden!
    )
    resp = UnderpaymentAssessmentResponse.model_construct(
        assessment_id=uuid4(),
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        findings=(),
        reference_signals=(bad_sig,),
        summary="A03 Assessment",
        limitations=(),
        assessed_at=datetime.now(timezone.utc),
        federal_idr_eligibility_assessed=False,
    )
    with pytest.raises(UnderpaymentProvenanceError, match="cannot be marked as authoritative"):
        compute_underpayment_assessment_fingerprint(resp)


# ===========================================================================
# 11. Idempotency and Version Transitions
# ===========================================================================
def test_idempotent_duplicate_invocation(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    resp = _make_response(analysis_row.analysis_id)
    res1, is_dup1 = persist_underpayment_assessment(db, assessment_response=resp)
    assert is_dup1 is False
    assert res1.assessment_version == 1
    assert res1.is_latest is True

    # Second invocation with identical content
    res2, is_dup2 = persist_underpayment_assessment(db, assessment_response=resp)
    assert is_dup2 is True
    assert res2.assessment_id == res1.assessment_id
    assert res2.assessment_version == 1


# ===========================================================================
# 12. Savepoint Rollback on Failure
# ===========================================================================
def test_transaction_failure_rolls_back_savepoint_only(monkeypatch):
    analysis_row = None  # Analysis not found!
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    invalid_resp = _make_response(uuid4())
    with pytest.raises(UnderpaymentAnalysisNotFoundError):
        persist_underpayment_assessment(db, assessment_response=invalid_resp)

    # Savepoint was entered, and then rolled back cleanly
    assert db.savepoint_entered is True
    assert db.savepoint_rolled_back is True


# ===========================================================================
# 13. Tenant Isolation and Scoped Retrieval
# ===========================================================================
def test_tenant_mismatch_rejected(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    authoritative_org_id = uuid4()
    db = FakeDbSession(analysis_row, authoritative_org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: authoritative_org_id)

    resp = _make_response(analysis_row.analysis_id)
    attacker_org_id = uuid4()

    with pytest.raises(TenantMismatchError, match="does not match authoritative A02 claim owner"):
        persist_underpayment_assessment(
            db,
            assessment_response=resp,
            provider_organization_id=attacker_org_id,
        )


def test_tenant_scoped_retrieval(monkeypatch):
    analysis_row = _make_persisted_a02_row()
    org_id = uuid4()
    db = FakeDbSession(analysis_row, org_id)

    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection import underpayment_persistence
    monkeypatch.setattr(underpayment_persistence, "resolve_analysis_owner", lambda *a, **k: org_id)

    resp = _make_response(analysis_row.analysis_id)
    res, _ = persist_underpayment_assessment(db, assessment_response=resp)

    # Retrieve with authorized organization
    found = get_underpayment_assessment_by_id(
        db, assessment_id=res.assessment_id, authorized_organization_id=org_id
    )
    assert found is not None
    assert found.assessment_id == res.assessment_id

    # Retrieve latest
    latest = get_latest_assessment_for_analysis(
        db, analysis_id=analysis_row.analysis_id, authorized_organization_id=org_id
    )
    assert latest is not None
    assert latest.is_latest is True

    # List history
    history = list_assessment_history_for_analysis(
        db, analysis_id=analysis_row.analysis_id, authorized_organization_id=org_id
    )
    assert len(history) == 1
