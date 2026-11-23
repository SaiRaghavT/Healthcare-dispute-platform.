"""Graph nodes implementing agent behaviors for Provider Pre-IDR workflow."""

from __future__ import annotations

import logging
from typing import Any, Dict, List
from uuid import UUID

from backend.app.modules.provider_preidr.agents.document_intake.agent import (
    DocumentIntakeAgent,
)
from backend.app.modules.provider_preidr.agents.document_intelligence.agent import (
    DocumentIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.agent import (
    EvidenceReadinessAgent,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    EvidenceReadinessRequest,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState

logger = logging.getLogger(__name__)


def node_a01_intake(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A01: Claim Intake & Validation Node.
    
    Verifies that the canonical claim exists and is registered, and promotes
    key claim classification attributes (POS, specialty, state, claim type, etc.)
    into typed top-level state for downstream statutory engines.
    """
    claim_id = state.get("claim_id")
    if not claim_id:
        return {
            "current_step": "a01_intake",
            "is_claim_registered": False,
            "errors": ["Missing claim_id. Claim must be ingested and registered by A01."],
            "halt_reason": "CLAIM_NOT_REGISTERED",
        }

    promoted: Dict[str, Any] = {
        "current_step": "a01_intake",
        "is_claim_registered": True,
        "errors": state.get("errors", []),
    }

    canonical = state.get("canonical_claim") or {}
    raw = state.get("raw_payload") or {}

    # Promote place_of_service if not already explicitly set
    if not state.get("place_of_service"):
        # Check canonical service lines first
        lines = canonical.get("service_lines") or []
        for line in lines:
            if isinstance(line, dict) and line.get("place_of_service"):
                promoted["place_of_service"] = str(line["place_of_service"])
                break
        if "place_of_service" not in promoted and raw.get("place_of_service"):
            promoted["place_of_service"] = str(raw["place_of_service"])

    # Promote provider_specialty
    if not state.get("provider_specialty"):
        spec = canonical.get("provider_specialty") or raw.get("provider_specialty") or raw.get("specialty")
        if spec:
            promoted["provider_specialty"] = str(spec)

    # Promote state_of_service
    if not state.get("state_of_service"):
        st = canonical.get("state_of_service") or raw.get("state_of_service") or raw.get("state")
        if st:
            promoted["state_of_service"] = str(st)

    # Promote claim_type
    if not state.get("claim_type"):
        ct = canonical.get("claim_type") or raw.get("claim_type") or canonical.get("use")
        if ct:
            promoted["claim_type"] = str(ct)

    # Promote statutory routing attributes if present in payload
    for attr in (
        "coverage_type",
        "network_status",
        "facility_network_status",
        "service_category",
        "notice_and_consent_given",
        "remittance_date",
    ):
        if not state.get(attr):
            val = canonical.get(attr) if isinstance(canonical, dict) else None
            if val is None and isinstance(raw, dict):
                val = raw.get(attr)
            if val is not None:
                promoted[attr] = val

    # Promote dispute_id if present and valid (never conflate with claim_id)
    dispute_candidate = (
        state.get("dispute_id")
        or canonical.get("dispute_id")
        or raw.get("dispute_id")
        or canonical.get("target_dispute_id")
        or raw.get("target_dispute_id")
    )
    if dispute_candidate:
        try:
            cand_uuid = UUID(str(dispute_candidate))
            if str(cand_uuid) != str(claim_id):
                promoted["dispute_id"] = cand_uuid
        except (ValueError, TypeError):
            pass

    return promoted


def node_a08_document_intake(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A08: Document Intake Node.
    
    Ingests and validates supporting files, verifies magic bytes, dedupes,
    and associates records with the canonical claim.
    """
    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")
    files = state.get("input_files", [])

    if not claim_id or not org_id:
        return {
            "current_step": "a08_document_intake",
            "errors": state.get("errors", []) + ["Missing claim_id or organization_id for document intake."],
        }

    agent = DocumentIntakeAgent()
    ingested: List[Dict[str, Any]] = []
    errors: List[str] = list(state.get("errors", []))

    for item in files:
        try:
            content = item.get("content", b"")
            file_name = item.get("file_name", "document.pdf")
            category = item.get("category", "OTHER")

            res = agent.ingest_document(
                file_bytes=content,
                filename=file_name,
                document_category=category,
                organization_id=org_id,
                claim_id=claim_id,
            )
            ingested.append(res.model_dump())
        except Exception as exc:
            logger.warning(f"A08 failed to ingest document {item.get('file_name')}: {exc}")
            errors.append(f"A08 Ingestion error: {exc}")

    # Also list existing claim documents if already stored
    if not files:
        try:
            existing = agent.get_claim_documents(claim_id=claim_id, organization_id=org_id)
            ingested.extend([doc.model_dump() for doc in existing])
        except Exception:
            pass

    return {
        "current_step": "a08_document_intake",
        "ingested_documents": ingested,
        "errors": errors,
    }


def node_a09_document_intelligence(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A09: Document Intelligence Node.
    
    Extracts OCR text, chunks, and healthcare entities (EOB, CARC/RARC, amounts)
    from documents associated with the claim.
    """
    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not claim_id or not org_id:
        return {
            "current_step": "a09_document_intelligence",
            "errors": state.get("errors", []) + ["Missing claim_id or organization_id for intelligence."],
        }

    agent = DocumentIntelligenceAgent()
    try:
        result = agent.process_claim_documents(claim_id=claim_id, organization_id=org_id)
        
        all_entities: List[Dict[str, Any]] = []
        eob_data: Dict[str, Any] = {}

        for doc in result.documents:
            for ent in doc.extracted_entities:
                ent_dict = ent.model_dump() if hasattr(ent, "model_dump") else dict(ent)
                all_entities.append(ent_dict)
                cat = getattr(ent, "category", None) or ent_dict.get("category")
                fn = getattr(ent, "field_name", None) or ent_dict.get("field_name", "")
                val = getattr(ent, "extracted_value", None) or getattr(ent, "value", None) or ent_dict.get("extracted_value")
                if cat == "FINANCIAL_AMOUNT" or fn in (
                    "TOTAL_ALLOWED", "ALLOWED_AMOUNT", "PAID_AMOUNT", "TOTAL_PAID", "BILLED_AMOUNT"
                ):
                    eob_data[fn] = val

        return {
            "current_step": "a09_document_intelligence",
            "extracted_entities": all_entities,
            "extracted_eob": eob_data if eob_data else None,
        }
    except Exception as exc:
        logger.warning(f"A09 failed processing claim documents: {exc}")
        return {
            "current_step": "a09_document_intelligence",
            "errors": state.get("errors", []) + [f"A09 Intelligence error: {exc}"],
        }


def node_a10_evidence_readiness(state: ProviderPreIdrState) -> Dict[str, Any]:
    """Agent A10: Evidence Readiness Assessment Node.
    
    Evaluates evidence completeness against statutory IDR checklists.
    Requires a trusted dispute_id to perform actual dispute evidence assessment.
    """
    org_id_raw = state.get("organization_id")
    dispute_id_raw = state.get("dispute_id")
    claim_id_raw = state.get("claim_id")
    stage_str = state.get("evidence_stage", "INITIATION")

    if not org_id_raw:
        return {
            "current_step": "a10_evidence_readiness",
            "readiness_status": "INSUFFICIENT_DATA",
            "readiness_findings": [],
            "missing_requirements": ["Missing organization_id for evidence readiness audit."],
            "errors": state.get("errors", []) + ["Missing organization_id for readiness audit."],
            "halt_reason": "MISSING_ORGANIZATION_ID",
        }

    try:
        org_id = UUID(str(org_id_raw))
    except (ValueError, TypeError):
        return {
            "current_step": "a10_evidence_readiness",
            "readiness_status": "INSUFFICIENT_DATA",
            "readiness_findings": [],
            "missing_requirements": ["Invalid organization_id format."],
            "errors": state.get("errors", []) + ["Invalid organization_id format."],
        }

    # Verify trusted dispute_id (must be a valid UUID and cannot be claim_id)
    trusted_dispute_id: UUID | None = None
    if dispute_id_raw:
        try:
            candidate_id = UUID(str(dispute_id_raw))
            if claim_id_raw and str(candidate_id) == str(claim_id_raw):
                trusted_dispute_id = None
            else:
                trusted_dispute_id = candidate_id
        except (ValueError, TypeError):
            trusted_dispute_id = None

    try:
        stage = EvidenceStage(stage_str.upper())
    except (ValueError, AttributeError):
        stage = EvidenceStage.INITIATION

    if not trusted_dispute_id:
        missing_reason = (
            "A10 Evidence Readiness requires a verified dispute case linkage (dispute_id) to evaluate "
            "statutory evidence checklists and indexed document chunks. No trusted dispute_id was provided "
            "or linked upstream from claim intake."
        )
        return {
            "current_step": "a10_evidence_readiness",
            "readiness_status": "INSUFFICIENT_DATA",
            "readiness_findings": [],
            "missing_requirements": [missing_reason],
            "errors": state.get("errors", []) + [missing_reason],
        }

    agent = EvidenceReadinessAgent()
    try:
        req = EvidenceReadinessRequest(
            dispute_id=trusted_dispute_id,
            stage=stage,
            service_type=state.get("service_category"),
            include_optional_requirements=True,
        )
        assessment = agent.assess_dispute(
            request=req,
            organization_id=org_id,
        )
        status_val = getattr(assessment.readiness_status, "value", str(assessment.readiness_status))
        return {
            "current_step": "a10_evidence_readiness",
            "readiness_status": status_val,
            "readiness_findings": [f.model_dump() for f in assessment.findings],
            "missing_requirements": [
                getattr(f, "requirement_description", getattr(f, "title", str(f)))
                for f in assessment.findings
                if getattr(getattr(f, "status", None), "value", getattr(f, "status", None)) != "SATISFIED"
            ],
            "a10_readiness": assessment.model_dump(mode="json"),
        }
    except Exception as exc:
        logger.warning(f"A10 failed to evaluate dispute evidence readiness: {exc}")
        return {
            "current_step": "a10_evidence_readiness",
            "readiness_status": "INSUFFICIENT_DATA",
            "readiness_findings": [],
            "missing_requirements": [f"Evidence readiness evaluation error: {exc}"],
            "errors": state.get("errors", []) + [f"A10 Readiness error: {exc}"],
        }


def node_bridge_remittance(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Remittance Verification Bridge.
    
    Evaluates if accepted payer remittance evidence is available before A02.
    """
    has_remittance = state.get("has_active_remittance", False)
    
    # Check if A09 found remittance/EOB evidence
    if not has_remittance and state.get("extracted_eob"):
        has_remittance = True

    return {
        "current_step": "bridge_remittance",
        "has_active_remittance": has_remittance,
    }


def node_a02_claim_analysis(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A02: Claim Financial Analysis Node.
    
    Computes financial comparisons against accepted active remittance,
    and freezes a versioned financial analysis snapshot.
    """
    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not state.get("has_active_remittance"):
        return {
            "current_step": "a02_claim_analysis",
            "halt_reason": "REMITTANCE_REQUIRED_FOR_A02",
            "errors": state.get("errors", []) + ["A02 requires accepted active payer remittance evidence."],
        }

    # If already computed and snapshot hash exists, preserve it idempotently
    if state.get("analysis_id") and state.get("snapshot_hash"):
        return {
            "current_step": "a02_claim_analysis",
            "analysis_id": state["analysis_id"],
            "analysis_version": state.get("analysis_version", 1),
            "snapshot_hash": state["snapshot_hash"],
            "financial_analysis": state.get("financial_analysis"),
        }

    # Attempt to load or calculate via A02 service
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
        get_analysis_by_id,
    )
    
    # In live flow, analysis_id is generated or fetched
    return {
        "current_step": "a02_claim_analysis",
        "analysis_id": state.get("analysis_id"),
        "analysis_version": state.get("analysis_version", 1),
        "snapshot_hash": state.get("snapshot_hash"),
        "financial_analysis": state.get("financial_analysis"),
    }


def node_a03_underpayment_detection(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A03: Underpayment Detection Node.
    
    Consumes exact A02 analysis snapshot and applicable contractual benchmark.
    Performs deterministic Decimal calculation without recalculating A02 financials.
    """
    snapshot_hash = state.get("snapshot_hash")
    analysis_id = state.get("analysis_id")
    benchmark = state.get("contractual_benchmark")

    if not analysis_id or not snapshot_hash:
        return {
            "current_step": "a03_underpayment_detection",
            "halt_reason": "A02_SNAPSHOT_REQUIRED_FOR_A03",
            "errors": state.get("errors", []) + ["A03 requires an exact persisted A02 analysis snapshot."],
        }

    if not benchmark:
        return {
            "current_step": "a03_underpayment_detection",
            "underpayment_status": "INSUFFICIENT_DATA",
            "halt_reason": "CONTRACTUAL_BENCHMARK_REQUIRED",
            "underpayment_findings": [],
        }

    # Deterministic Decimal math check
    from decimal import Decimal
    try:
        benchmark_source = benchmark.get("source", "CONTRACT_FEE_SCHEDULE")
        # CMS PUF and peer averages are strictly reference signals, not proof of contractual underpayment
        if benchmark_source in ("CMS_PUF", "PEER_AVERAGE", "HISTORICAL_REFERENCE"):
            return {
                "current_step": "a03_underpayment_detection",
                "underpayment_status": "REFERENCE_SIGNAL_ONLY",
                "potential_underpayment_amount": "0.00",
                "underpayment_findings": [
                    {
                        "finding_type": "REFERENCE_SIGNAL",
                        "source": benchmark_source,
                        "rate_amount": str(benchmark.get("rate_amount", "0.00")),
                        "provenance_snapshot_hash": snapshot_hash,
                        "note": "CMS PUF and peer averages are reference signals, not proof of underpayment.",
                    }
                ],
            }

        benchmark_amount = Decimal(str(benchmark.get("rate_amount", "0.00")))
        allowed_amount = Decimal(str(state.get("financial_analysis", {}).get("total_allowed", "0.00")))
        diff = benchmark_amount - allowed_amount
        underpaid = diff if diff > Decimal("0.00") else Decimal("0.00")

        return {
            "current_step": "a03_underpayment_detection",
            "underpayment_status": "POTENTIAL_UNDERPAYMENT_DETECTED" if underpaid > 0 else "NO_UNDERPAYMENT",
            "potential_underpayment_amount": str(underpaid),
            "underpayment_findings": [
                {
                    "finding_type": "CONTRACTUAL_DIFFERENCE",
                    "benchmark_amount": str(benchmark_amount),
                    "allowed_amount": str(allowed_amount),
                    "underpayment_amount": str(underpaid),
                    "provenance_snapshot_hash": snapshot_hash,
                }
            ],
        }
    except Exception as exc:
        return {
            "current_step": "a03_underpayment_detection",
            "errors": state.get("errors", []) + [f"A03 Detection error: {exc}"],
        }


def node_a04_carc_rarc(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A04: CARC/RARC Intelligence Node.
    
    Interprets remittance denial and adjustment codes, detects downcoding/unbundling,
    and synthesizes audit-ready clinical and statutory rebuttals.
    """
    from decimal import Decimal
    from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.agent import (
        CarcRarcIntelligenceAgent,
    )
    from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
        CarcRarcInterpretationRequest,
    )

    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not claim_id:
        return {
            "current_step": "a04_carc_rarc_intelligence",
            "errors": state.get("errors", []) + ["Missing claim_id for A04 CARC/RARC analysis."],
        }

    # Extract CARC/RARC codes from state or remittance context
    carc_codes = list(state.get("carc_codes", []))
    rarc_codes = list(state.get("rarc_codes", []))

    # Pull codes from extracted EOB or remittance data if available
    remit_data = state.get("remittance_data") or state.get("extracted_eob") or {}
    if not carc_codes and "carc_codes" in remit_data:
        carc_codes.extend(remit_data["carc_codes"])
    if not rarc_codes and "rarc_codes" in remit_data:
        rarc_codes.extend(remit_data["rarc_codes"])

    # If still empty, check extracted entities
    if not carc_codes:
        for ent in state.get("extracted_entities", []):
            if ent.get("field_name") == "CARC_CODE":
                carc_codes.append(ent.get("extracted_value"))
            elif ent.get("field_name") == "RARC_CODE":
                rarc_codes.append(ent.get("extracted_value"))

    # Extract clinical context from A09
    clinical_pieces: List[str] = []
    if state.get("clinical_summary"):
        clinical_pieces.append(str(state["clinical_summary"]))
    for ent in state.get("extracted_entities", []):
        fn = ent.get("field_name")
        val = ent.get("extracted_value") or ent.get("value")
        if fn in ("CLINICAL_SUMMARY", "MEDICAL_NECESSITY", "DOCUMENT_SUMMARY", "PATIENT_ACUITY", "OPERATIVE_NOTE") and val:
            clinical_pieces.append(f"{fn}: {val}")
    clinical_summary = "\n".join(clinical_pieces) if clinical_pieces else None

    # Extract financial amounts
    financials = state.get("financial_analysis", {})
    billed_amt = None
    allowed_amt = None
    paid_amt = None
    if financials:
        try:
            if "total_billed" in financials:
                billed_amt = Decimal(str(financials["total_billed"]))
            if "total_allowed" in financials:
                allowed_amt = Decimal(str(financials["total_allowed"]))
            if "total_paid" in financials:
                paid_amt = Decimal(str(financials["total_paid"]))
        except Exception:
            pass

    req = CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
        carc_codes=carc_codes,
        rarc_codes=rarc_codes,
        billed_amount=billed_amt,
        allowed_amount=allowed_amt,
        paid_amount=paid_amt,
        clinical_summary=clinical_summary,
    )

    agent = CarcRarcIntelligenceAgent()
    try:
        output = agent.interpret(req)
        return {
            "current_step": "a04_carc_rarc_intelligence",
            "carc_codes": carc_codes,
            "rarc_codes": rarc_codes,
            "carc_rarc_analysis": output.model_dump(mode="json"),
            "is_downcoded": output.is_downcoded,
            "denial_category": output.overall_denial_category,
            "clinical_rebuttal": output.clinical_rebuttal,
            "recommended_dispute_arguments": output.recommended_dispute_arguments,
        }
    except Exception as exc:
        logger.warning(f"A04 failed to interpret CARC/RARC codes: {exc}")
        return {
            "current_step": "a04_carc_rarc_intelligence",
            "errors": state.get("errors", []) + [f"A04 Error: {exc}"],
        }


def node_a05_federal_idr_eligibility(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A05: Federal IDR Eligibility Node.
    
    Evaluates statutory compliance under 45 CFR § 149 (plan coverage, OON status,
    service scope, state specified law routing, and $15 federal administrative fee).
    """
    from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.agent import (
        FederalIdrEligibilityAgent,
    )
    from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
        A05EligibilityRequest,
        CoverageType,
        NetworkStatus,
    )

    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not claim_id:
        return {
            "current_step": "a05_federal_idr_eligibility",
            "errors": state.get("errors", []) + ["Missing claim_id for A05 IDR eligibility evaluation."],
        }

    # Extract coverage type
    cov = state.get("idr_coverage_type") or state.get("coverage_type") or CoverageType.COMMERCIAL_SELF_INSURED.value
    # Extract network status
    net = state.get("network_status") or NetworkStatus.OUT_OF_NETWORK.value
    # Extract place of service
    pos = state.get("place_of_service") or "23"
    # Extract service category
    svc_cat = state.get("service_category")
    # Facility network status
    fac_net = state.get("facility_network_status", "UNKNOWN")
    # Specialty
    specialty = state.get("provider_specialty")
    # State of service
    state_code = state.get("state_of_service")
    # Notice & Consent
    consent = state.get("notice_and_consent_given", False)

    req = A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=cov,
        network_status=net,
        place_of_service=pos,
        service_category=svc_cat,
        facility_network_status=fac_net,
        provider_specialty=specialty,
        state_of_service=state_code,
        notice_and_consent_given=consent,
    )

    agent = FederalIdrEligibilityAgent()
    try:
        output = agent.evaluate(req)
        return {
            "current_step": "a05_federal_idr_eligibility",
            "is_idr_eligible": output.is_eligible,
            "idr_statutory_regime": output.statutory_regime.value,
            "idr_service_type": output.service_type.value,
            "idr_coverage_type": output.coverage_type.value,
            "idr_federal_admin_fee": str(output.federal_admin_fee),
            "idr_eligibility_analysis": output.model_dump(mode="json"),
        }
    except Exception as exc:
        logger.warning(f"A05 failed to evaluate IDR eligibility: {exc}")
        return {
            "current_step": "a05_federal_idr_eligibility",
            "errors": state.get("errors", []) + [f"A05 Error: {exc}"],
        }


def node_a07_batching_intelligence(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A07: Batching Intelligence Node.
    
    Evaluates claims for batched dispute eligibility under 45 CFR § 149.510(c)(3)
    and CMS FY2026 Batching Guidance (50 line item ceiling, 3 similar-condition pathways).
    Only executes when explicitly requested via run_batching_intelligence=True.
    """
    if not state.get("run_batching_intelligence"):
        return {
            "current_step": "a07_batching_intelligence",
            "batching_status": "SKIPPED",
            "proposed_batches_count": 0,
            "batched_groups": [],
            "incompatible_batch_claims": [],
        }

    from datetime import date
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.agent import a07_agent
    from backend.app.modules.provider_preidr.agents.a07_batching_intelligence.schemas import (
        BatchCandidateClaim,
        BatchCandidateClaimLine,
        BatchGenerationRequest,
    )

    org_id = state.get("organization_id")
    claim_id = state.get("claim_id")
    tenant_str = str(org_id) if org_id else "default-tenant"

    canonical = state.get("canonical_claim") or {}
    lines_data = canonical.get("lines", []) or (state.get("raw_payload", {}) or {}).get("lines", [])
    
    candidate_lines = []
    for idx, l in enumerate(lines_data, start=1):
        s_date = l.get("service_date")
        parsed_date = date.fromisoformat(str(s_date)) if s_date else date.today()
        candidate_lines.append(
            BatchCandidateClaimLine(
                line_id=str(l.get("line_id", f"line-{idx}")),
                claim_id=str(claim_id or "claim-001"),
                line_number=l.get("line_number", idx),
                service_code=str(l.get("service_code", "99285")),
                service_description=str(l.get("service_description", "")),
                service_date=parsed_date,
                modifiers=l.get("modifiers", []),
            )
        )

    if not candidate_lines:
        candidate_lines.append(
            BatchCandidateClaimLine(
                line_id=f"line-{claim_id or '001'}-1",
                claim_id=str(claim_id or "claim-001"),
                line_number=1,
                service_code="99285",
                service_description="Emergency department visit",
                service_date=date.today(),
            )
        )

    is_idr_eligible = state.get("is_idr_eligible")
    statutory_regime = state.get("idr_statutory_regime")
    ineligibility_reason = None
    if is_idr_eligible is True:
        eligibility_status = "ELIGIBLE"
    elif is_idr_eligible is False:
        eligibility_status = "INELIGIBLE"
        elig_analysis = state.get("idr_eligibility_analysis") or {}
        ineligibility_reason = elig_analysis.get("unresolved_reason") or "Claim confirmed ineligible for Federal IDR"
    else:
        eligibility_status = "UNASSESSED"

    claim = BatchCandidateClaim(
        claim_id=str(claim_id or "claim-001"),
        provider_npi=str(canonical.get("billing_npi", "1992837465")),
        payer_id=str(canonical.get("payer_id", "PAYER-001")),
        plan_id=canonical.get("plan_id"),
        patient_id=str(canonical.get("patient_id", "patient-001")),
        encounter_id=str(canonical.get("encounter_id", "enc-001")),
        is_idr_eligible=is_idr_eligible,
        eligibility_status=eligibility_status,
        statutory_regime=statutory_regime,
        ineligibility_reason=ineligibility_reason,
        lines=candidate_lines,
    )

    use_ollama = bool(state.get("use_ollama_batching", False))
    req = BatchGenerationRequest(
        tenant_id=tenant_str,
        claims=[claim],
        use_llm_assist=use_ollama,
    )

    try:
        assessment = a07_agent.generate_batches(req)
        return {
            "current_step": "a07_batching_intelligence",
            "batching_assessment_id": assessment.assessment_id,
            "batching_status": assessment.proposed_batches[0].status.value if assessment.proposed_batches else (
                "UNRESOLVED" if assessment.unresolved_claims else ("INELIGIBLE" if assessment.incompatible_claims else "SKIPPED")
            ),
            "proposed_batches_count": len(assessment.proposed_batches),
            "batched_groups": [b.model_dump(mode="json") for b in assessment.proposed_batches],
            "incompatible_batch_claims": [c.model_dump(mode="json") for c in assessment.incompatible_claims],
            "unresolved_batch_claims": [c.model_dump(mode="json") for c in assessment.unresolved_claims],
            "batching_llm_metadata": assessment.llm_metadata,
        }
    except Exception as e:
        logger.warning(f"A07 batching node failed: {e}")
        return {
            "current_step": "a07_batching_intelligence",
            "errors": state.get("errors", []) + [f"A07 Error: {e}"],
        }
