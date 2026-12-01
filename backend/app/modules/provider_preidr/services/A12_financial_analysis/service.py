from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import column, func, select, table, tuple_, union_all
from sqlalchemy.orm import Session, aliased

from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.a02_snapshot_repository import (
    A02AnalysisSnapshotRetrievalError,
    get_a02_analysis_snapshot,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_persistence import (
    get_underpayment_assessment_by_id,
)
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim, CanonicalClaimAnalysis
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.models.underpayment import ContractualBenchmarkRecord, UnderpaymentAssessment
from backend.app.modules.provider_preidr.repositories.claim_owner_repository import find_analysis_source
from backend.app.modules.provider_preidr.schemas.snapshot_integrity import canonicalize_snapshot
from backend.app.modules.provider_preidr.schemas.underpayment import A02AnalysisSnapshot, BenchmarkVerificationStatus
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import (
    resolve_analysis_owner,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import (
    get_independent_snapshot,
    resolve_independent_owner,
)

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import (
    ClaimFinancialReference,
    ClaimFinancials,
    FinancialConsolidationFreshness,
    FinancialConsolidationRequest,
    FinancialConsolidationResult,
    FinancialFreshnessIssue,
    RecoveryScenario,
    SavedFinancialConsolidation,
    UnderpaymentLine,
)
from .repository import append_consolidation


class FinancialConsolidationBlocked(ValueError):
    """The requested financial results cannot be safely consolidated."""


def run_financial_consolidation(
    db: Session, *, request: FinancialConsolidationRequest, organization_id: UUID,
    created_by: UUID, consolidation_id: UUID, version: int,
) -> SavedFinancialConsolidation:
    """Build and persist an A12 result in the caller's transaction."""
    result = consolidate_financials(db, request=request, authorized_organization_id=organization_id)
    saved = append_consolidation(
        db, organization_id=organization_id, consolidation_id=consolidation_id,
        version=version, created_by=created_by, result=result,
    )
    if saved is None:
        raise FinancialConsolidationBlocked("A newer consolidation version already exists.")
    return saved


def _load_snapshot(
    db: Session, reference: ClaimFinancialReference, assessment: UnderpaymentAssessment, organization_id: UUID
) -> A02AnalysisSnapshot | None:
    if assessment.analysis_kind == "LEGACY":
        if assessment.legacy_analysis_id != reference.analysis_id:
            raise FinancialConsolidationBlocked("A03 is bound to a different legacy A02 analysis.")
        if resolve_analysis_owner(db, analysis_id=reference.analysis_id) != organization_id:
            raise FinancialConsolidationBlocked("A02 analysis is unavailable for this organization.")
        source = find_analysis_source(db, analysis_id=reference.analysis_id)
        if source is None or reference.claim_id != (source.dispute_claim_id or source.intake_id):
            raise FinancialConsolidationBlocked("A02 analysis does not belong to the requested claim.")
        snapshot = get_a02_analysis_snapshot(db, analysis_id=reference.analysis_id)
        if snapshot is not None and not snapshot.is_latest:
            raise FinancialConsolidationBlocked("A newer A02 analysis is available.")
        return snapshot

    if assessment.analysis_kind != "CANONICAL_CLAIM" or assessment.canonical_analysis_id != reference.analysis_id:
        raise FinancialConsolidationBlocked("A03 is bound to a different canonical A02 analysis.")
    if resolve_independent_owner(db, reference.analysis_id) != organization_id:
        raise FinancialConsolidationBlocked("A02 analysis is unavailable for this organization.")
    canonical = db.get(CanonicalClaimAnalysis, reference.analysis_id)
    if canonical is None or canonical.canonical_claim_id != reference.claim_id:
        raise FinancialConsolidationBlocked("A02 analysis does not belong to the requested claim.")
    newer_analysis = select(CanonicalClaimAnalysis.analysis_id).where(
        CanonicalClaimAnalysis.canonical_claim_id == reference.claim_id,
        CanonicalClaimAnalysis.analysis_version > canonical.analysis_version,
    )
    successor_claim = select(CanonicalClaim.canonical_claim_id).where(
        CanonicalClaim.supersedes_canonical_claim_id == reference.claim_id,
    )
    if any(db.execute(select(newer_analysis.exists(), successor_claim.exists())).one()):
        raise FinancialConsolidationBlocked("A newer canonical claim or A02 analysis is available.")
    return get_independent_snapshot(db, reference.analysis_id)


def _read_claim(
    db: Session, reference: ClaimFinancialReference, organization_id: UUID, currency: str
) -> ClaimFinancials:
    assessment = get_underpayment_assessment_by_id(
        db, assessment_id=reference.assessment_id, authorized_organization_id=organization_id
    )
    if assessment is None:
        raise FinancialConsolidationBlocked("A03 assessment is unavailable for this organization.")
    if (
        assessment.analysis_id != reference.analysis_id
        or assessment.analysis_version != reference.analysis_version
        or assessment.assessment_version != reference.assessment_version
        or assessment.source_snapshot_hash != reference.source_snapshot_hash
    ):
        raise FinancialConsolidationBlocked("The A03 assessment does not match the requested input versions.")
    if not assessment.is_latest or assessment.assessment_status != "COMPLETED":
        raise FinancialConsolidationBlocked("A current, completed A03 assessment is required.")

    try:
        snapshot = _load_snapshot(db, reference, assessment, organization_id)
        if snapshot is None:
            raise FinancialConsolidationBlocked("A02 analysis is unavailable for this organization.")
        normalized, canonical, digest = canonicalize_snapshot(snapshot.source_snapshot)
    except FinancialConsolidationBlocked:
        raise
    except (LookupError, ValueError, A02AnalysisSnapshotRetrievalError) as exc:
        raise FinancialConsolidationBlocked("The persisted A02 analysis could not be validated.") from exc
    if (
        snapshot.analysis_status != "COMPLETED"
        or snapshot.analysis_version != reference.analysis_version
        or snapshot.source_snapshot_hash != reference.source_snapshot_hash
        or normalized != snapshot.source_snapshot
        or canonical != snapshot.source_snapshot_canonical
        or digest != reference.source_snapshot_hash
    ):
        raise FinancialConsolidationBlocked("The A02 snapshot does not match the requested completed result.")
    if not snapshot.currency_consistent or snapshot.currency != currency or assessment.currency != currency:
        raise FinancialConsolidationBlocked("All A02 and A03 financial amounts must share the requested currency.")

    billed = snapshot.effective_billed_amount
    allowed = snapshot.effective_allowed_amount
    paid = snapshot.effective_paid_amount
    underpayment = assessment.total_potential_underpayment
    if billed is None or allowed is None or paid is None or underpayment is None:
        raise FinancialConsolidationBlocked("A02 or A03 did not report a required financial amount.")

    snapshot_lines = {line.line_number for line in snapshot.lines}
    findings = {}
    for finding in assessment.findings:
        if finding.potential_underpayment_amount is None:
            continue
        if finding.line_number in findings or finding.line_number not in snapshot_lines:
            raise FinancialConsolidationBlocked("A03 underpayment findings have duplicate or unmatched line references.")
        if (
            finding.finding_type != "POTENTIAL_UNDERPAYMENT"
            or finding.analysis_id != reference.analysis_id
            or finding.analysis_version != reference.analysis_version
            or finding.source_snapshot_hash != reference.source_snapshot_hash
            or finding.currency != currency
            or finding.benchmark_id is None
            or finding.benchmark_version is None
        ):
            raise FinancialConsolidationBlocked("An A03 finding does not match the requested financial inputs.")
        findings[finding.line_number] = UnderpaymentLine(
            line_number=finding.line_number,
            finding_id=finding.finding_id,
            benchmark_id=finding.benchmark_id,
            benchmark_version=finding.benchmark_version,
            potential_underpayment=finding.potential_underpayment_amount,
        )
    lines = tuple(findings[number] for number in sorted(findings))
    if sum((line.potential_underpayment for line in lines), Decimal(0)) != underpayment:
        raise FinancialConsolidationBlocked("The stored A03 total does not reconcile with the persisted findings.")
    return ClaimFinancials(
        reference=reference, billed=billed, allowed=allowed, paid=paid,
        potential_underpayment=underpayment, underpayment_lines=lines,
    )


def consolidate_financials(
    db: Session, *, request: FinancialConsolidationRequest, authorized_organization_id: UUID,
) -> FinancialConsolidationResult:
    """Consolidate exact persisted results for a caller-authorized organization."""
    for field in ("claim_id", "analysis_id", "assessment_id"):
        if len({getattr(ref, field) for ref in request.claims}) != len(request.claims):
            raise FinancialConsolidationBlocked("Duplicate claim or result references would double-count exposure.")

    claims = tuple(
        _read_claim(db, ref, authorized_organization_id, request.currency) for ref in request.claims
    )
    if _duplicate_source_claims(
        db, organization_id=authorized_organization_id,
        claim_ids={claim.reference.claim_id for claim in claims},
    ):
        raise FinancialConsolidationBlocked(
            "Multiple claim references resolve to the same source claim and would double-count exposure."
        )
    exposure = sum((claim.potential_underpayment for claim in claims), Decimal(0))
    costs = request.administrative_fees + request.arbitration_costs
    scenarios = {}
    for name, fraction in request.recovery_fractions.items():
        gross = exposure * fraction
        scenarios[name] = RecoveryScenario(
            recovery_fraction=fraction,
            gross_projected_recovery=gross,
            net_projected_recovery=gross - costs,
        )
    return FinancialConsolidationResult(
        organization_id=authorized_organization_id,
        currency=request.currency,
        claims=claims,
        total_billed_exposure=sum((claim.billed for claim in claims), Decimal(0)),
        total_allowed=sum((claim.allowed for claim in claims), Decimal(0)),
        total_paid=sum((claim.paid for claim in claims), Decimal(0)),
        total_underpayment_exposure=exposure,
        administrative_fees=request.administrative_fees,
        arbitration_costs=request.arbitration_costs,
        net_projected_recovery=exposure - costs,
        scenario_projections=scenarios,
    )


def _duplicate_source_claims(
    db: Session, *, organization_id: UUID, claim_ids: set[UUID],
) -> set[UUID]:
    if len(claim_ids) < 2:
        return set()
    intake = ClaimIntake
    canonical = CanonicalClaim
    statements = [
        select(identifier, record.source_system, record.source_claim_id).where(
            record.provider_organization_id == organization_id, identifier.in_(claim_ids),
        )
        for record, identifier in (
            (intake, intake.intake_id),
            (intake, intake.linked_dispute_claim_id),
            (canonical, canonical.canonical_claim_id),
        )
    ]
    claims_by_source: dict[tuple[str, str], UUID] = {}
    duplicates: set[UUID] = set()
    for claim_id, source_system, source_claim_id in db.execute(union_all(*statements)):
        source = (source_system, source_claim_id)
        first_claim = claims_by_source.setdefault(source, claim_id)
        if first_claim != claim_id:
            duplicates.update((first_claim, claim_id))
    return duplicates


def _current_benchmarks(
    db: Session, *, organization_id: UUID, currency: str, references: set[tuple[UUID, int]],
) -> set[tuple[UUID, int]]:
    if not references:
        return set()
    benchmark = ContractualBenchmarkRecord
    newer = aliased(ContractualBenchmarkRecord)
    document = table(
        "document", column("document_id"), column("organization_id"),
        column("content_sha256"), schema="public",
    )
    newer_version = select(newer.benchmark_id).where(
        newer.benchmark_id == benchmark.benchmark_id,
        newer.benchmark_version > benchmark.benchmark_version,
    ).exists()
    statement = (
        select(benchmark.benchmark_id, benchmark.benchmark_version)
        .select_from(benchmark)
        .join(document, document.c.document_id == benchmark.source_document_id)
        .where(
            tuple_(benchmark.benchmark_id, benchmark.benchmark_version).in_(references),
            benchmark.organization_id == organization_id,
            benchmark.currency == currency,
            benchmark.verification_status == BenchmarkVerificationStatus.VERIFIED.value,
            benchmark.verified_by.is_not(None),
            benchmark.verified_at.is_not(None),
            document.c.organization_id == organization_id,
            func.lower(document.c.content_sha256) == func.lower(benchmark.source_document_hash),
            ~newer_version,
        )
    )
    return {(row.benchmark_id, row.benchmark_version) for row in db.execute(statement)}


def check_consolidation_freshness(
    db: Session, *, saved: SavedFinancialConsolidation, authorized_organization_id: UUID,
) -> FinancialConsolidationFreshness:
    """Check live dependencies for one immutable A12 result version."""
    if saved.result.organization_id != authorized_organization_id:
        raise FinancialConsolidationBlocked("A12 consolidation is unavailable for this organization.")

    currency = saved.result.currency
    references_by_claim = {
        claim.reference.claim_id: {
            (line.benchmark_id, line.benchmark_version) for line in claim.underpayment_lines
        }
        for claim in saved.result.claims
    }
    current_benchmarks = _current_benchmarks(
        db, organization_id=authorized_organization_id, currency=currency,
        references=set().union(*references_by_claim.values()),
    )
    duplicates = _duplicate_source_claims(
        db, organization_id=authorized_organization_id, claim_ids=set(references_by_claim),
    )
    issues = [
        FinancialFreshnessIssue(
            claim_id=claim_id, code="UPSTREAM_RESULT_CHANGED",
            detail="This claim resolves to the same source claim as another result input.",
        )
        for claim_id in sorted(duplicates)
    ]
    for claim in saved.result.claims:
        claim_id = claim.reference.claim_id
        try:
            current = _read_claim(db, claim.reference, authorized_organization_id, currency)
            if current != claim:
                raise FinancialConsolidationBlocked("Stored claim financials differ from the persisted upstream results.")
        except FinancialConsolidationBlocked as exc:
            issues.append(FinancialFreshnessIssue(
                claim_id=claim_id, code="UPSTREAM_RESULT_CHANGED", detail=str(exc),
            ))
        for benchmark_id, version in sorted(references_by_claim[claim_id] - current_benchmarks):
            issues.append(FinancialFreshnessIssue(
                claim_id=claim_id,
                code="BENCHMARK_UNAVAILABLE",
                detail="The exact benchmark version is unavailable, superseded, unverified, or has an invalid source.",
                benchmark_id=benchmark_id,
                benchmark_version=version,
            ))
    return FinancialConsolidationFreshness(
        consolidation_id=saved.consolidation_id, version=saved.version,
        checked_at=datetime.now(timezone.utc), status="STALE" if issues else "CURRENT",
        issues=tuple(issues),
    )
