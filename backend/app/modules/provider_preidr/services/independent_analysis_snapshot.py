"""Read an exact immutable independent A02 result; never rebuild or recalculate."""
from uuid import UUID
from sqlalchemy import select
from backend.app.modules.provider_preidr.models import CanonicalClaim, CanonicalClaimAnalysis
from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
from backend.app.modules.provider_preidr.schemas.underpayment import A02AnalysisSnapshot


def get_independent_snapshot(db, analysis_id):
    row = db.scalar(select(CanonicalClaimAnalysis).where(CanonicalClaimAnalysis.analysis_id == analysis_id))
    if row is None:
        return None
    # The legacy and independent UUID namespaces must not be guessed/fallen back.
    if db.scalar(select(ClaimAnalysis.analysis_id).where(ClaimAnalysis.analysis_id == analysis_id)) is not None:
        raise ValueError("Ambiguous analysis identity across storage kinds")
    claim = db.scalar(select(CanonicalClaim).where(CanonicalClaim.canonical_claim_id == row.canonical_claim_id))
    result = row.result
    if claim is None or result.get("snapshot_contract_version") != "independent-a02-v1":
        raise ValueError("An explicit new A02 execution is required to capture remittance provenance")
    source = result.get("source_snapshot", {})
    context = source.get("claim", {})
    if result.get("source_snapshot_hash") != row.source_snapshot_hash or source.get("source_type") != "CANONICAL_CLAIM" or str(context.get("canonical_claim_id")) != str(row.canonical_claim_id) or str(context.get("provider_organization_id")) != str(claim.provider_organization_id):
        raise ValueError("Independent source binding mismatch")
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import canonicalize_snapshot
    normalized, canonical, digest = canonicalize_snapshot(source)
    if normalized != source or canonical != result.get("source_snapshot_canonical") or digest != row.source_snapshot_hash:
        raise ValueError("Independent snapshot integrity mismatch")
    if context != {**claim.normalized_claim, "canonical_claim_id": str(claim.canonical_claim_id)} or source.get("lines") != context.get("lines"):
        raise ValueError("Independent snapshot claim/line binding mismatch")
    for item in source.get("accepted_remittance", {}).get("adjudications", []):
        target = item.get("matching", {}).get("accepted_target", {})
        if target.get("source_type") != "CANONICAL_CLAIM" or str(target.get("canonical_claim_id")) != str(row.canonical_claim_id):
            raise ValueError("Remittance target does not match the independent claim")
    financial, consistency, remittance = result["financial"], result["consistency"], result["remittance"]
    values = dict(analysis_id=row.analysis_id, analysis_version=row.analysis_version, is_latest=False,
        analysis_status=result["analysis_status"], source_snapshot=source,
        source_snapshot_canonical=result["source_snapshot_canonical"], source_snapshot_hash=row.source_snapshot_hash,
        currency=financial.get("currency"), currency_consistent=consistency["currency_consistent"],
        data_completeness=financial["data_completeness"], consistency_status=consistency["status"],
        is_remittance_reconciled=remittance["is_reconciled"], remittance_status=remittance["status"],
        remittance_total_adjustments=remittance.get("total_adjustments"), remittance_unreconciled_delta=remittance.get("unreconciled_delta"),
        created_at=row.created_at, analysis_details={"financial_evidence": result["financial_evidence"]})
    for name in ("billed", "allowed", "paid"):
        values["header_"+name+"_amount"] = financial.get("total_"+name+"_header")
        values["line_total_"+name+"_amount"] = financial.get("total_"+name+"_lines")
        values["effective_"+name+"_amount"] = financial.get(name+"_amount_effective")
        values["effective_"+name+"_source"] = financial[name+"_amount_source"]
    values["lines"] = [{**line, "line_analysis_id": None, "analysis_id": row.analysis_id,
        "line_details": {"snapshot_line_ref": f"{row.analysis_id}:{line['line_number']}"}}
        for line in financial["lines"]]
    # Financial line result keys already match the read-only snapshot contract.
    allowed = set(A02AnalysisSnapshot.model_fields)
    from backend.app.modules.provider_preidr.schemas.underpayment import A02LineAnalysisSnapshot
    values["lines"] = [{k: v for k, v in line.items() if k in A02LineAnalysisSnapshot.model_fields} for line in values["lines"]]
    return A02AnalysisSnapshot.model_validate({k: v for k, v in values.items() if k in allowed})


def resolve_independent_owner(db, analysis_id):
    from backend.app.modules.provider_preidr.models.referenced_tables import metadata
    organization = metadata.tables["public.organization"]
    row = db.execute(select(CanonicalClaim.provider_organization_id, organization.c.organization_type)
        .join(CanonicalClaimAnalysis, CanonicalClaimAnalysis.canonical_claim_id == CanonicalClaim.canonical_claim_id)
        .join(organization, organization.c.organization_id == CanonicalClaim.provider_organization_id)
        .where(CanonicalClaimAnalysis.analysis_id == analysis_id)).one_or_none()
    if row is None or row[1] != "PROVIDER":
        raise LookupError("Independent provider analysis not found")
    return row[0]
