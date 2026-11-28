"""Graph nodes implementing agent behaviors for Provider Pre-IDR workflow."""

from __future__ import annotations

import logging
from typing import Any, Dict, List
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a08_document_intake.agent import (
    DocumentIntakeAgent,
)
from backend.app.modules.provider_preidr.agents.a09_document_intelligence.agent import (
    DocumentIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.agent import (
    EvidenceReadinessAgent,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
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
    and freezes a versioned financial analysis snapshot in PostgreSQL.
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

    if not state.get("run_claim_analysis", False):
        return {
            "current_step": "a02_claim_analysis",
            "halt_reason": "A02_EXPLICIT_OPT_IN_REQUIRED",
        }

    # Connect to real A02 service orchestrator
    from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service
    from backend.app.modules.provider_preidr.models import CanonicalClaim
    from backend.app.core.database import get_session_factory
    from sqlalchemy import select

    db = state.get("db_session")
    managed_session = False
    if db is None:
        try:
            factory = get_session_factory()
            db = factory()
            managed_session = True
        except Exception:
            db = None

    if db is not None and claim_id and org_id:
        try:
            claim_row = db.scalar(
                select(CanonicalClaim).where(
                    CanonicalClaim.canonical_claim_id == claim_id,
                    CanonicalClaim.provider_organization_id == org_id,
                )
            )
            if claim_row is not None:
                analysis_row = canonical_analysis_service.analyze_registered_claim(
                    db,
                    canonical_claim_id=claim_id,
                    provider_id=org_id,
                    user_id=None,
                )
                res_dict = analysis_row.result or {}
                fin_dict = res_dict.get("financial", {})
                financial_summary = {
                    "total_billed": str(fin_dict.get("total_billed_header") or fin_dict.get("billed_amount_effective") or "0.00"),
                    "total_allowed": str(fin_dict.get("total_allowed_header") or fin_dict.get("allowed_amount_effective") or "0.00"),
                    "total_paid": str(fin_dict.get("total_paid_header") or fin_dict.get("paid_amount_effective") or "0.00"),
                    "lines": fin_dict.get("lines", []),
                }
                return {
                    "current_step": "a02_claim_analysis",
                    "analysis_id": analysis_row.analysis_id,
                    "analysis_version": analysis_row.analysis_version,
                    "snapshot_hash": analysis_row.source_snapshot_hash,
                    "financial_analysis": financial_summary,
                }
        except canonical_analysis_service.RemittanceRequired as exc:
            return {
                "current_step": "a02_claim_analysis",
                "halt_reason": "REMITTANCE_REQUIRED_FOR_A02",
                "errors": state.get("errors", []) + [str(exc)],
            }
        except Exception as exc:
            logger.warning(f"A02 orchestrator failed: {exc}")
            return {
                "current_step": "a02_claim_analysis",
                "halt_reason": "A02_ANALYSIS_FAILED",
                "errors": state.get("errors", []) + [f"A02 Analysis error: {exc}"],
            }
        finally:
            if managed_session and db is not None:
                db.close()

    # Fallback if DB is not available (e.g. standalone synthetic testing)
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
    Persists UnderpaymentAssessment atomically when database is available.
    """
    if state.get("run_underpayment_detection") is False:
        return {
            "current_step": "a03_underpayment_detection",
            "underpayment_status": "SKIPPED",
        }

    snapshot_hash = state.get("snapshot_hash")
    analysis_id = state.get("analysis_id")
    benchmark = state.get("contractual_benchmark")
    org_id = state.get("organization_id")

    if not analysis_id or not snapshot_hash:
        return {
            "current_step": "a03_underpayment_detection",
            "halt_reason": "A02_SNAPSHOT_REQUIRED_FOR_A03",
            "errors": state.get("errors", []) + ["A03 requires an exact persisted A02 analysis snapshot."],
        }

    # Attempt live service and persistence if database session is provided
    db = state.get("db_session")
    managed_session = False
    if db is None:
        try:
            from backend.app.core.database import get_session_factory
            factory = get_session_factory()
            db = factory()
            managed_session = True
        except Exception:
            db = None

    if db is not None:
        try:
            from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
                DatabaseContractualBenchmarkRepository,
            )
            from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
                UnderpaymentService,
            )
            from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_persistence import (
                persist_underpayment_assessment,
            )
            from backend.app.modules.provider_preidr.schemas.underpayment import (
                UnderpaymentFindingType,
                UnderpaymentAssessmentStatus,
            )
            from decimal import Decimal

            benchmark_repo = DatabaseContractualBenchmarkRepository(db)
            service = UnderpaymentService(benchmark_repository=benchmark_repo)
            
            assessment_response = None
            analysis_kind = "CANONICAL_CLAIM"
            try:
                assessment_response = service.assess_by_analysis_id(
                    db,
                    analysis_id=analysis_id,
                    analysis_kind="CANONICAL_CLAIM",
                )
            except Exception:
                try:
                    assessment_response = service.assess_by_analysis_id(
                        db,
                        analysis_id=analysis_id,
                        analysis_kind="LEGACY",
                    )
                    analysis_kind = "LEGACY"
                except Exception:
                    assessment_response = None

            if assessment_response is not None:
                persisted, _ = persist_underpayment_assessment(
                    db,
                    assessment_response=assessment_response,
                    provider_organization_id=org_id,
                    analysis_kind=analysis_kind,
                )
                has_underpayment = any(
                    getattr(f, "finding_type", None) == UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT
                    for f in assessment_response.findings
                )
                total_underpaid = sum(
                    (Decimal(str(f.potential_underpayment_amount or 0)) for f in assessment_response.findings),
                    Decimal("0.00"),
                )
                return {
                    "current_step": "a03_underpayment_detection",
                    "underpayment_assessment_id": persisted.assessment_id,
                    "underpayment_status": "POTENTIAL_UNDERPAYMENT_DETECTED" if has_underpayment else (
                        "NO_UNDERPAYMENT" if assessment_response.status == UnderpaymentAssessmentStatus.COMPLETED else str(assessment_response.status.value)
                    ),
                    "potential_underpayment_amount": str(total_underpaid),
                    "underpayment_findings": [
                        {
                            "finding_type": str(f.finding_type.value if hasattr(f.finding_type, "value") else f.finding_type),
                            "potential_underpayment_amount": str(f.potential_underpayment_amount or "0.00"),
                            "provenance_snapshot_hash": f.source_snapshot_hash or snapshot_hash,
                            "line_number": f.line_number,
                            "benchmark_id": str(f.benchmark_id) if f.benchmark_id else None,
                            "explanation": f.explanation,
                        }
                        for f in assessment_response.findings
                    ],
                    "underpayment_assessment_response": assessment_response.model_dump(mode="json"),
                }
        except Exception as exc:
            logger.info(f"A03 database assessment fell back to state calculation: {exc}")
        finally:
            if managed_session and db is not None:
                db.close()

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
            "carc_rarc_assessment_id": str(output.assessment_id),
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
        ServiceType,
        StatutoryRegime,
    )

    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not claim_id:
        return {
            "current_step": "a05_federal_idr_eligibility",
            "errors": state.get("errors", []) + ["Missing claim_id for A05 IDR eligibility evaluation."],
        }

    # Extract coverage type, network status, and place of service (NO silent fact defaulting!)
    cov = state.get("idr_coverage_type") or state.get("coverage_type")
    net = state.get("network_status")
    pos = state.get("place_of_service")

    missing_facts = []
    if not cov or str(cov).upper() in ("UNKNOWN", "NONE"):
        missing_facts.append("coverage_type")
    if not net or str(net).upper() in ("UNKNOWN", "NONE"):
        missing_facts.append("network_status")
    if not pos or str(pos).upper() in ("UNKNOWN", "NONE"):
        missing_facts.append("place_of_service")

    if missing_facts:
        err_msg = (
            f"A05 halted: Missing mandatory eligibility facts ({', '.join(missing_facts)}). "
            f"Cannot evaluate statutory IDR eligibility without verified facts."
        )
        logger.warning(err_msg)
        return {
            "current_step": "a05_federal_idr_eligibility",
            "is_idr_eligible": False,
            "idr_statutory_regime": StatutoryRegime.INELIGIBLE_EXCLUDED.value,
            "idr_service_type": ServiceType.OTHER.value,
            "idr_coverage_type": (cov if isinstance(cov, str) else cov.value) if cov else CoverageType.OTHER.value,
            "idr_federal_admin_fee": "0.00",
            "errors": state.get("errors", []) + [err_msg],
            "missing_evidence_required": state.get("missing_evidence_required", []) + missing_facts,
            "halt_reason": "MISSING_MANDATORY_ELIGIBILITY_FACTS",
            "idr_eligibility_analysis": {
                "claim_id": str(claim_id),
                "is_eligible": False,
                "statutory_regime": StatutoryRegime.INELIGIBLE_EXCLUDED.value,
                "service_type": ServiceType.OTHER.value,
                "coverage_type": CoverageType.OTHER.value,
                "federal_admin_fee": "0.00",
                "exclusion_reasons": [err_msg],
                "missing_evidence_required": missing_facts,
                "execution_status": "FAILED",
            },
        }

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
    # Dispute and service dates
    dispute_dt = state.get("dispute_filing_date") or state.get("dispute_date")
    dos = state.get("date_of_service")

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
        date_of_service=str(dos) if dos else None,
        dispute_filing_date=dispute_dt,
    )

    agent = FederalIdrEligibilityAgent()
    try:
        output = agent.evaluate(req)
        return {
            "current_step": "a05_federal_idr_eligibility",
            "is_idr_eligible": output.is_eligible,
            "idr_determination_id": str(output.determination_id),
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


def node_a06_deadline_intelligence(state: ProviderPreIdrState) -> Dict[str, Any]:
    """
    Agent A06: Deadline Intelligence Node.
    
    Calculates statutory dispute resolution deadlines under 45 CFR § 149
    (Open Negotiation 30 business days, IDR Initiation 4 business days, etc.)
    with local Ollama procedural narrative generation.
    """
    from datetime import date
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.agent import (
        DeadlineIntelligenceAgent,
    )
    from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.schemas import (
        A06DeadlineRequest,
        ReviewedDeadlineFact,
        PriorDisputeReference,
    )

    claim_id = state.get("claim_id")
    org_id = state.get("organization_id")

    if not claim_id:
        return {
            "current_step": "a06_deadline_intelligence",
            "errors": state.get("errors", []) + ["Missing claim_id for A06 Deadline Intelligence."],
        }

    receipt = state.get("verified_payment_receipt_date")
    receipt_evidence = state.get("payment_receipt_evidence_ref")
    regime = state.get("idr_statutory_regime")
    try:
        receipt_date = date.fromisoformat(str(receipt))
    except ValueError:
        receipt_date = None

    if not receipt_date or not receipt_evidence or not regime or not org_id or state.get("deadline_prior_dispute_incomplete"):
        reason = "A06 requires verified payment or denial receipt evidence and a resolved jurisdiction."
        return {
            "current_step": "a06_deadline_intelligence",
            "next_deadline_date": None,
            "deadline_analysis": {"execution_status": "BLOCKED", "unresolved_reason": reason},
            "errors": state.get("errors", []) + [reason],
        }

    req = A06DeadlineRequest(
        claim_id=claim_id,
        organization_id=org_id,
        remittance_date=receipt_date,
        receipt_evidence_ref=receipt_evidence,
        statutory_regime=regime,
        state_of_service=state.get("state_of_service"),
        include_llm_narrative=False,
        additional_prior_disputes=[
            PriorDisputeReference.model_validate(prior) for prior in state.get("deadline_prior_disputes", [])
        ],

        approved_deadline_override=state.get("deadline_approved_relief"),
        **state.get("verified_deadline_events", {}),
    )

    agent = DeadlineIntelligenceAgent()
    try:
        output = agent.evaluate(req, evidence={
            field: ReviewedDeadlineFact.model_validate(fact)
            for field, fact in state.get("deadline_reviewed_facts", {}).items()
        })
        return {
            "current_step": "a06_deadline_intelligence",
            "next_deadline_name": output.next_deadline_name,
            "next_deadline_date": output.next_deadline_date.isoformat() if output.next_deadline_date else None,
            "business_days_to_next_deadline": output.business_days_to_next_deadline,
            "overall_deadline_urgency": output.overall_urgency.value if output.overall_urgency else None,
            "is_deadline_expired": output.is_expired,
            "deadline_milestones": [m.model_dump(mode="json") for m in output.milestones],
            "deadline_procedural_narrative": output.procedural_narrative,
            "deadline_recommended_actions": output.recommended_actions,
            "deadline_analysis": {**output.model_dump(mode="json"), "event_ids": state.get("deadline_event_ids", {})},
        }
    except Exception as exc:
        logger.warning(f"A06 failed to evaluate dispute deadlines: {exc}")
        return {
            "current_step": "a06_deadline_intelligence",
            "errors": state.get("errors", []) + [f"A06 Error: {exc}"],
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

    # Extract A05 Federal IDR Eligibility (ISSUE-07: 3 Distinct States: ELIGIBLE, INELIGIBLE, UNASSESSED)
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

    # Extract A06 Deadline & Timing Assessment (ISSUE-10)
    deadline_analysis = state.get("deadline_analysis") or {}
    a06_assessment_id = deadline_analysis.get("agent_id") or str(claim_id)

    # Resolve open negotiation milestone dates from A06 milestones
    on_start = None
    on_end = None
    milestones = state.get("deadline_milestones") or deadline_analysis.get("milestones") or []
    for m in milestones:
        m_name = (m.get("milestone_name") or "").upper()
        m_stage = (m.get("stage") or "").upper()
        if "OPEN_NEGOTIATION" in m_name or m_stage == "OPEN_NEGOTIATION":
            try:
                if m.get("trigger_date"):
                    on_start = date.fromisoformat(str(m["trigger_date"]))
                if m.get("due_date"):
                    on_end = date.fromisoformat(str(m["due_date"]))
            except (ValueError, TypeError):
                pass
            break

    # If open negotiation is explicitly in state, respect it
    if not on_start and state.get("open_negotiation_start_date"):
        try:
            on_start = date.fromisoformat(str(state.get("open_negotiation_start_date")))
        except (ValueError, TypeError):
            pass
    if not on_end and state.get("open_negotiation_end_date"):
        try:
            on_end = date.fromisoformat(str(state.get("open_negotiation_end_date")))
        except (ValueError, TypeError):
            pass

    # Extract cooling-off assessment from A06
    cooling_off = deadline_analysis.get("cooling_off_assessment") or {}
    is_cooling_off_active = cooling_off.get("is_prohibited")
    cooling_start = None
    cooling_end = None
    cooling_basis = cooling_off.get("prohibition_basis")
    cooling_rule = cooling_off.get("statutory_citation")
    if cooling_off.get("determination_date"):
        try:
            cooling_start = date.fromisoformat(str(cooling_off["determination_date"]))
        except (ValueError, TypeError):
            pass
    if cooling_off.get("prohibition_end_date"):
        try:
            cooling_end = date.fromisoformat(str(cooling_off["prohibition_end_date"]))
        except (ValueError, TypeError):
            pass

    claim = BatchCandidateClaim(
        claim_id=str(claim_id or "claim-001"),
        provider_npi=str(canonical.get("billing_npi", "1992837465")),
        payer_id=str(canonical.get("payer_id", "PAYER-001")),
        plan_id=canonical.get("plan_id"),
        patient_id=str(canonical.get("patient_id", "patient-001")),
        encounter_id=str(canonical.get("encounter_id", "enc-001")),
        open_negotiation_start_date=on_start,
        open_negotiation_end_date=on_end,
        a06_assessment_id=a06_assessment_id,
        is_idr_eligible=is_idr_eligible,
        eligibility_status=eligibility_status,
        statutory_regime=statutory_regime,
        ineligibility_reason=ineligibility_reason,
        is_cooling_off_active=is_cooling_off_active,
        cooling_off_start_date=cooling_start,
        cooling_off_end_date=cooling_end,
        cooling_off_statutory_basis=cooling_basis,
        cooling_off_rule_id=cooling_rule,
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
