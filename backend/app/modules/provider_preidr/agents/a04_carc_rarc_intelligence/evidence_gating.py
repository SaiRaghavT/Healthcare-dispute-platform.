"""Dynamic claim-scoped evidence builder and sufficiency gating for Agent A04."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import logging
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import select

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.code_catalog import (
    normalize_code,
)

logger = logging.getLogger(__name__)


@dataclass
class A04EvidenceBundle:
    """Validated, claim-scoped evidence collected for A04 CARC/RARC interpretation."""

    claim_id: UUID
    organization_id: Optional[UUID]
    carc_codes: List[str] = field(default_factory=list)
    rarc_codes: List[str] = field(default_factory=list)
    line_items: List[Dict[str, Any]] = field(default_factory=list)
    procedure_codes: List[str] = field(default_factory=list)
    billed_amount: Optional[Decimal] = None
    allowed_amount: Optional[Decimal] = None
    paid_amount: Optional[Decimal] = None
    qpa_amount: Optional[Decimal] = None
    payer_name: Optional[str] = None
    payer_organization_id: Optional[str] = None
    service_date: Optional[str] = None
    clinical_summary: Optional[str] = None
    evidence_references: List[Dict[str, str]] = field(default_factory=list)
    available_evidence: List[str] = field(default_factory=list)
    missing_evidence: List[str] = field(default_factory=list)
    conflicting_evidence: List[str] = field(default_factory=list)


def _to_decimal(val: Any) -> Optional[Decimal]:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _dedup_preserve(items: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        cleaned = str(item).strip()
        if not cleaned:
            continue
        key = cleaned.upper()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def _format_carc(group_code: Any, reason_code: Any) -> Optional[str]:
    code = normalize_code(str(reason_code or ""))
    if not code:
        return None
    grp = str(group_code or "").strip().upper()
    if grp and not code.startswith(f"{grp}-"):
        return f"{grp}-{code}"
    return code


def build_claim_evidence_bundle(
    claim_id: UUID,
    organization_id: Optional[UUID],
    *,
    request: Any = None,
    db: Any = None,
) -> A04EvidenceBundle:
    """Gather persisted claim, remittance, A02, and A08/A09 evidence strictly scoped
    to (claim_id, organization_id), merged safely with explicit request fields.
    """
    bundle = A04EvidenceBundle(claim_id=claim_id, organization_id=organization_id)

    carcs: List[str] = []
    rarcs: List[str] = []
    proc_codes: List[str] = []
    clinical_parts: List[str] = []
    line_items: List[Dict[str, Any]] = []

    if request is not None:
        carcs.extend(c for c in (getattr(request, "carc_codes", None) or []) if c)
        rarcs.extend(r for r in (getattr(request, "rarc_codes", None) or []) if r)
        if getattr(request, "procedure_code", None):
            proc_codes.append(str(request.procedure_code).strip())
        if getattr(request, "billed_amount", None) is not None:
            bundle.billed_amount = _to_decimal(request.billed_amount)
        if getattr(request, "allowed_amount", None) is not None:
            bundle.allowed_amount = _to_decimal(request.allowed_amount)
        if getattr(request, "paid_amount", None) is not None:
            bundle.paid_amount = _to_decimal(request.paid_amount)
        if getattr(request, "clinical_summary", None):
            text = str(request.clinical_summary).strip()
            if text:
                clinical_parts.append(text)
                bundle.evidence_references.append({
                    "source_type": "REQUEST_CLINICAL_SUMMARY",
                    "source_id": str(claim_id),
                    "detail": "Caller-supplied clinical summary",
                })
        if getattr(request, "line_items", None):
            for item in request.line_items:
                if isinstance(item, dict):
                    line_items.append(item)
                    if item.get("service_code") or item.get("procedure_code"):
                        proc_codes.append(str(item.get("service_code") or item.get("procedure_code")).strip())

    if db is not None and organization_id is not None:
        # 1. CanonicalClaim (strictly scoped by claim_id + provider_organization_id)
        try:
            from backend.app.modules.provider_preidr.models import CanonicalClaim

            claim_row = db.scalar(
                select(CanonicalClaim).where(
                    CanonicalClaim.canonical_claim_id == claim_id,
                    CanonicalClaim.provider_organization_id == organization_id,
                )
            )
            if claim_row is not None:
                norm = claim_row.normalized_claim if isinstance(claim_row.normalized_claim, dict) else {}
                bundle.evidence_references.append({
                    "source_type": "CANONICAL_CLAIM",
                    "source_id": str(claim_row.canonical_claim_id),
                    "detail": f"Claim {claim_row.source_claim_id} (v{claim_row.registration_version})",
                })
                if bundle.billed_amount is None:
                    bundle.billed_amount = _to_decimal(norm.get("billed_amount"))
                bundle.service_date = norm.get("date_of_service")
                bundle.payer_organization_id = (
                    str(norm["payer_organization_id"]) if norm.get("payer_organization_id") else None
                )
                bundle.payer_name = norm.get("payer_name")
                for ln in norm.get("lines") or ():
                    if isinstance(ln, dict):
                        sc = ln.get("service_code")
                        if sc:
                            proc_codes.append(str(sc).strip())
                        line_items.append({
                            "line_number": ln.get("line_number"),
                            "service_code": sc,
                            "modifiers": ln.get("modifiers") or [],
                            "units": ln.get("units"),
                            "billed_amount": ln.get("source_net_amount") or ln.get("billed_amount"),
                        })
        except Exception as exc:
            logger.debug("A04 CanonicalClaim lookup skipped/failed: %s", exc)

        # 2. Accepted Remittance Snapshot (strictly scoped to CANONICAL_CLAIM + claim_id)
        try:
            from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
                accepted_remittance_snapshot,
            )

            snap = accepted_remittance_snapshot(db, source_type="CANONICAL_CLAIM", source_id=claim_id)
            active = snap.get("active_adjudications") or []
            if active:
                latest_adj = active[-1]
                adj_obj = latest_adj.get("adjudication") or {}
                ev = adj_obj.get("evidence") or {}
                adj_id = adj_obj.get("adjudication_id") or ev.get("payer_claim_control_number") or str(claim_id)
                bundle.evidence_references.append({
                    "source_type": "REMITTANCE_ADJUDICATION",
                    "source_id": str(adj_id),
                    "detail": "Accepted active ERA/835 adjudication",
                })
                if bundle.allowed_amount is None:
                    val = ev.get("payer_reported_allowed_amount")
                    bundle.allowed_amount = _to_decimal(val.get("amount") if isinstance(val, dict) else val)
                if bundle.paid_amount is None:
                    val = ev.get("payer_paid_amount")
                    bundle.paid_amount = _to_decimal(val.get("amount") if isinstance(val, dict) else val)

                for adj_entry in ev.get("adjustments") or ():
                    if isinstance(adj_entry, dict):
                        formatted = _format_carc(adj_entry.get("group_code"), adj_entry.get("reason_code") or adj_entry.get("carc"))
                        if formatted:
                            carcs.append(formatted)
                for rarc_entry in ev.get("rarcs") or ():
                    code_val = rarc_entry.get("code") if isinstance(rarc_entry, dict) else rarc_entry
                    if code_val:
                        rarcs.append(normalize_code(str(code_val)))

                for svc_ln in ev.get("service_lines") or ():
                    if not isinstance(svc_ln, dict):
                        continue
                    for adj_entry in svc_ln.get("adjustments") or ():
                        if isinstance(adj_entry, dict):
                            formatted = _format_carc(adj_entry.get("group_code"), adj_entry.get("reason_code") or adj_entry.get("carc"))
                            if formatted:
                                carcs.append(formatted)
                    for rarc_entry in svc_ln.get("rarcs") or ():
                        code_val = rarc_entry.get("code") if isinstance(rarc_entry, dict) else rarc_entry
                        if code_val:
                            rarcs.append(normalize_code(str(code_val)))
        except Exception as exc:
            logger.debug("A04 remittance snapshot lookup skipped/failed: %s", exc)

        # 3. Latest A02 Analysis (strictly scoped to canonical_claim_id == claim_id)
        try:
            from backend.app.modules.provider_preidr.models import CanonicalClaimAnalysis

            a02_row = db.scalar(
                select(CanonicalClaimAnalysis)
                .where(CanonicalClaimAnalysis.canonical_claim_id == claim_id)
                .order_by(CanonicalClaimAnalysis.analysis_version.desc())
                .limit(1)
            )
            if a02_row is not None and isinstance(a02_row.result, dict):
                bundle.evidence_references.append({
                    "source_type": "A02_ANALYSIS",
                    "source_id": str(a02_row.analysis_id),
                    "detail": f"A02 v{a02_row.analysis_version} ({a02_row.source_snapshot_hash[:12]})",
                })
                fin = a02_row.result.get("financial") or {}
                if bundle.billed_amount is None:
                    bundle.billed_amount = _to_decimal(fin.get("billed_amount_effective"))
                if bundle.allowed_amount is None:
                    bundle.allowed_amount = _to_decimal(fin.get("allowed_amount_effective"))
                if bundle.paid_amount is None:
                    bundle.paid_amount = _to_decimal(fin.get("paid_amount_effective"))
                # Preserve missing QPA as None — never invent or infer QPA
                qpa_val = fin.get("qpa_amount")
                if qpa_val is not None:
                    bundle.qpa_amount = _to_decimal(qpa_val)
        except Exception as exc:
            logger.debug("A04 A02 analysis lookup skipped/failed: %s", exc)

        # 4. Claim-linked Documents & A09 Extracted Evidence (strictly scoped to claim_id + organization_id)
        try:
            from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
                DocumentService,
            )

            docs = DocumentService().list_claim_documents(
                organization_id=str(organization_id),
                claim_id=str(claim_id),
            )
            for doc in docs or ():
                doc_id = getattr(doc, "document_id", None) or (doc.get("document_id") if isinstance(doc, dict) else None)
                meta = getattr(doc, "metadata_json", None) or (doc.get("metadata") if isinstance(doc, dict) else None) or {}
                if isinstance(meta, dict):
                    entities: list[Any] = []
                    runs = meta.get("document_intelligence_runs")
                    if isinstance(runs, list):
                        for run in reversed(runs):
                            if isinstance(run, dict) and run.get("extracted_entities"):
                                entities = run.get("extracted_entities") or []
                                break
                    if not entities:
                        a09 = meta.get("a09_intelligence") or meta.get("intelligence")
                        if isinstance(a09, dict):
                            entities = a09.get("extracted_entities") or []
                    snippets: List[str] = []
                    for ent in entities:
                        if isinstance(ent, dict) and ent.get("extracted_value"):
                            snippets.append(f"{ent.get('field_name', 'entity')}: {ent['extracted_value']}")
                    if snippets:
                        clinical_parts.append("; ".join(snippets))
                        bundle.evidence_references.append({
                            "source_type": "A09_DOCUMENT_INTELLIGENCE",
                            "source_id": str(doc_id),
                            "detail": f"A09 extracted {len(snippets)} entity/entities",
                        })
        except Exception as exc:
            logger.debug("A04 document lookup skipped/failed: %s", exc)

    bundle.carc_codes = _dedup_preserve(carcs)
    bundle.rarc_codes = _dedup_preserve(rarcs)
    bundle.procedure_codes = _dedup_preserve(proc_codes)
    bundle.line_items = line_items
    bundle.clinical_summary = "\n".join(clinical_parts).strip() if clinical_parts else None

    # Validate internal financial consistency without declaring underpayment
    if (
        bundle.allowed_amount is not None
        and bundle.paid_amount is not None
        and bundle.paid_amount > bundle.allowed_amount
    ):
        bundle.conflicting_evidence.append(
            f"Paid amount ({bundle.paid_amount}) exceeds allowed amount ({bundle.allowed_amount})."
        )

    # Record available vs missing evidence explicitly
    if bundle.carc_codes:
        bundle.available_evidence.append(f"CARC codes: {', '.join(bundle.carc_codes)}")
    else:
        bundle.missing_evidence.append("CARC adjustment/denial codes")

    if bundle.rarc_codes:
        bundle.available_evidence.append(f"RARC codes: {', '.join(bundle.rarc_codes)}")
    else:
        bundle.missing_evidence.append("RARC remark codes")

    if bundle.procedure_codes:
        bundle.available_evidence.append(f"Procedure codes: {', '.join(bundle.procedure_codes)}")
    else:
        bundle.missing_evidence.append("CPT/HCPCS procedure codes")

    if bundle.clinical_summary:
        bundle.available_evidence.append("Clinical/documentary summary")
    else:
        bundle.missing_evidence.append("Clinical documentation / A09 extracted summary")

    return bundle


def evaluate_evidence_sufficiency(
    bundle: A04EvidenceBundle,
) -> Tuple[str, List[str]]:
    """Determine A04 evidence sufficiency and limitations.

    Returns:
        Tuple[assessment_status, limitations]
        assessment_status is one of:
          - 'INSUFFICIENT_EVIDENCE' (no CARC and no RARC codes)
          - 'NEEDS_REVIEW' (conflicting evidence detected)
          - 'LIMITED_INTERPRETATION' (codes exist, but procedure/clinical context is incomplete)
          - 'EVIDENCE_GROUNDED' (codes + procedure/clinical context available)
    """
    limitations: List[str] = []
    if not bundle.carc_codes and not bundle.rarc_codes:
        limitations.append(
            "No CARC or RARC denial/adjustment codes are available for this claim; "
            "no denial reason or payer-specific rebuttal can be generated."
        )
        return "INSUFFICIENT_EVIDENCE", limitations

    if bundle.conflicting_evidence:
        limitations.extend(bundle.conflicting_evidence)
        return "NEEDS_REVIEW", limitations

    if not bundle.procedure_codes or not bundle.clinical_summary:
        missing_str = ", ".join(bundle.missing_evidence) if bundle.missing_evidence else "supporting clinical/claim context"
        limitations.append(
            f"Supporting evidence is incomplete (missing: {missing_str}); "
            "interpretation is restricted to standard code definitions without unsupported clinical or payer assertions."
        )
        return "LIMITED_INTERPRETATION", limitations

    return "EVIDENCE_GROUNDED", limitations
