from decimal import Decimal
from pathlib import Path
import re
from typing import Any, Optional, TypedDict

from langgraph.graph import StateGraph, START, END

from backend.app.core.llm import (
    LLMConfigurationError,
    get_llm_config,
    get_shared_llm_service,
)
from backend.app.modules.payer_preidr.schemas.document_ocr import OCRResult
from backend.app.modules.payer_preidr.services.document_classification_service import (
    classify_document,
)
from backend.app.modules.payer_preidr.services.document_field_extraction_service import (
    DIAGNOSIS_CODE_PATTERN,
    DOCUMENT_REQUIRED_FIELDS,
    DEFAULT_REQUIRED_FIELDS,
    PROCEDURE_CODE_PATTERN,
    extract_document_fields,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    parse_financial_amount,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    MAX_FILE_SIZE,
    SUPPORTED_IMAGE_EXTENSIONS,
    DocumentExtractionError,
    extract_document_text,
)
from backend.app.modules.payer_preidr.services.mock_ocr_adapter import (
    MockOCRFixtureNotFound,
    mock_ocr_adapter,
)
from backend.app.modules.payer_preidr.services.real_ocr_adapter import (
    ModularOCRAdapter,
    RealOCREngineUnavailableError,
)

ocr_adapter = ModularOCRAdapter(mock_fallback_adapter=mock_ocr_adapter)


class DocumentIntelligenceState(TypedDict, total=False):
    filename: str
    content: bytes
    document_id: str

    extracted_text: str
    file_type: str
    page_count: Optional[int]
    page_texts: list[str] | None
    character_count: int
    ocr_result: dict[str, Any] | None
    extraction_provider: str
    extraction_mode: str
    extraction_status: str
    source_references: list[dict[str, Any]]

    document_type: str
    classification_confidence: float
    matched_keywords: list[str]
    classification_method: str
    class_probabilities: dict[str, float]
    classification_review_required: bool

    extracted_fields: dict[str, Any]
    field_confidences: dict[str, float]
    overall_quality: float
    field_evidence: dict[str, str]
    field_candidates: dict[str, list[dict[str, Any]]]
    field_conflicts: list[dict[str, Any]]
    normalized_values: dict[str, Any]
    validation_errors: list[str]
    review_reasons: list[str]
    recommended_actions: list[str]
    conflicts: list[str]
    extraction_method: str
    field_extraction_review_required: bool
    ai_classification: dict[str, Any] | None
    ai_extraction: dict[str, Any] | None
    ai_execution: dict[str, Any] | None
    ai_enrichment: dict[str, Any] | None

    status: str
    review_required: bool
    error: str


def _mock_ocr_extraction_state(
    filename: str,
    extension: str,
    document_id: str,
    ocr_result: OCRResult,
) -> dict[str, Any]:
    return {
        "filename": filename,
        "document_id": document_id,
        "file_type": extension.lstrip("."),
        "extracted_text": ocr_result.extracted_text,
        "page_count": ocr_result.page_count,
        "page_texts": ocr_result.page_texts,
        "character_count": len(ocr_result.extracted_text),
        "ocr_result": ocr_result.model_dump(mode="json"),
        "extraction_provider": ocr_result.extraction_provider,
        "extraction_mode": ocr_result.extraction_mode,
        "extraction_status": ocr_result.extraction_status,
        "status": "TEXT_EXTRACTED",
    }


def extract_document_node(state: DocumentIntelligenceState):
    """Extract readable text and metadata from the uploaded document."""

    filename = state["filename"]
    content = state["content"]
    extension = Path(filename).suffix.lower()
    document_id = state.get("document_id", filename)
    if len(content) > MAX_FILE_SIZE:
        raise DocumentExtractionError("Document exceeds the 10 MB size limit.")

    if extension in SUPPORTED_IMAGE_EXTENSIONS:
        try:
            ocr_result = ocr_adapter.extract(
                filename,
                content,
                document_id=document_id,
            )
        except (MockOCRFixtureNotFound, RealOCREngineUnavailableError) as exc:
            raise DocumentExtractionError(str(exc)) from None
        return _mock_ocr_extraction_state(
            filename,
            extension,
            document_id,
            ocr_result,
        )

    try:
        result = extract_document_text(filename=filename, content=content)
    except DocumentExtractionError as exc:
        if not exc.scanned_document:
            raise
        try:
            ocr_result = ocr_adapter.extract(
                filename,
                content,
                document_id=document_id,
            )
        except (MockOCRFixtureNotFound, RealOCREngineUnavailableError):
            raise exc
        return _mock_ocr_extraction_state(
            filename,
            extension,
            document_id,
            ocr_result,
        )

    return {
        "filename": result.filename,
        "document_id": document_id,
        "extracted_text": result.extracted_text,
        "file_type": result.file_type,
        "page_count": result.page_count,
        "page_texts": list(result.page_texts) if result.page_texts is not None else None,
        "character_count": result.character_count,
        "ocr_result": None,
        "extraction_provider": "PY02_NATIVE",
        "extraction_mode": "DIGITAL_TEXT",
        "extraction_status": "EXTRACTED",
        "status": "TEXT_EXTRACTED",
    }


def _ai_failure_status_from_code(error_code: str | None, llm_status: str | None = None) -> str:
    if llm_status == "DISABLED" or error_code in ("LLM_DISABLED", "LLM_CONFIGURATION_ERROR"):
        return "CREDENTIALS_MISSING"
    if error_code in ("LLM_SCHEMA_ERROR", "LLM_REFUSAL"):
        return "INVALID_RESPONSE"
    return "FAILED"


def _resolve_py02_llm_service():
    try:
        return get_shared_llm_service(), None
    except LLMConfigurationError:
        return None, "LLM_CONFIGURATION_ERROR"


def _normalize_date_text(value: str | None) -> str | None:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        return cleaned
    slash = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", cleaned)
    if slash:
        mm, dd, yyyy = slash.groups()
        return f"{yyyy}-{int(mm):02d}-{int(dd):02d}"
    return cleaned


def _value_in_source(value_text: str, source_text: str) -> bool:
    """Verify an extracted scalar or quote actually exists in the OCR/extracted source text."""
    if not value_text:
        return True
    v_norm = re.sub(r"\s+", " ", value_text).strip().casefold()
    s_norm = re.sub(r"\s+", " ", source_text).strip().casefold()
    if v_norm in s_norm:
        return True
    digits_only = re.sub(r"[,$\s]", "", v_norm)
    source_compact = re.sub(r"[,$\s]", "", s_norm)
    return bool(digits_only and digits_only in source_compact)


def classify_document_node(state: DocumentIntelligenceState):
    """Classify document using mandatory AI service after OCR/text extraction."""

    ocr_result_raw = state.get("ocr_result")
    text = state.get("extracted_text", "")
    filename = state.get("filename", "document.txt")

    if isinstance(ocr_result_raw, dict):
        ocr_obj = OCRResult.model_validate(ocr_result_raw)
        if ocr_obj.extraction_status == "UNREADABLE" or not text.strip():
            return {
                "document_type": "UNKNOWN",
                "classification_confidence": 0.0,
                "matched_keywords": [],
                "classification_method": "OCR_UNREADABLE",
                "class_probabilities": {},
                "classification_review_required": True,
                "ai_classification": {
                    "executed": False,
                    "status": "SKIPPED_UNREADABLE",
                    "reason": "Document text could not be extracted via OCR.",
                },
                "review_reasons": ["OCR fixture is unreadable; manual review is required."],
                "status": "NEEDS_REVIEW",
            }

    llm_service, config_err = _resolve_py02_llm_service()
    if config_err is not None or llm_service is None or not llm_service.is_enabled:
        err_code = config_err or "LLM_DISABLED"
        fallback_cfg = getattr(llm_service, "config", None) or get_llm_config()
        return {
            "document_type": "UNKNOWN",
            "classification_confidence": 0.0,
            "matched_keywords": [],
            "classification_method": "AI_UNAVAILABLE",
            "class_probabilities": {},
            "classification_review_required": True,
            "ai_classification": {
                "mandatory": True,
                "executed": False,
                "status": "CREDENTIALS_MISSING",
                "error_code": err_code,
                "provider": fallback_cfg.provider,
                "model": fallback_cfg.model or None,
                "message": "AI document classification credentials are missing or AI mode is disabled.",
            },
            "review_reasons": [
                "AI document classification did not execute (missing credentials or disabled configuration); manual review is required."
            ],
            "status": "NEEDS_REVIEW",
        }

    cls_res = llm_service.classify_document_ai_sync(filename=filename, document_text=text)
    if cls_res.llm_status in ("SUCCEEDED", "MOCK") and cls_res.ai_enrichment_available:
        doc_type = cls_res.document_type
        confidence = float(cls_res.confidence)
        if isinstance(ocr_result_raw, dict) and cls_res.llm_status == "MOCK":
            ocr_obj = OCRResult.model_validate(ocr_result_raw)
            if ocr_obj.document_type and ocr_obj.document_type != "UNKNOWN":
                doc_type = ocr_obj.document_type
                confidence = max(confidence, 0.95)
        review_req = doc_type == "UNKNOWN" or confidence < 0.55
        reasons = (
            [f"AI document classification confidence ({confidence:.2f}) or category ({doc_type}) requires review."]
            if review_req
            else []
        )
        return {
            "document_type": doc_type,
            "classification_confidence": confidence,
            "matched_keywords": list(cls_res.key_indicators),
            "classification_method": "AI_MOCK" if cls_res.llm_status == "MOCK" else "AI_LLM",
            "class_probabilities": {doc_type: confidence} if doc_type != "UNKNOWN" else {},
            "classification_review_required": review_req,
            "ai_classification": {
                "mandatory": True,
                "executed": True,
                "status": cls_res.llm_status,
                "provider": cls_res.provider,
                "model": cls_res.model,
                "latency_ms": cls_res.latency_ms,
                "document_type": doc_type,
                "confidence": confidence,
                "rationale": cls_res.rationale,
                "key_indicators": list(cls_res.key_indicators),
                "redaction_applied": cls_res.redaction_applied,
            },
            "review_reasons": reasons,
            "status": "NEEDS_REVIEW" if review_req else "CLASSIFIED",
        }

    fail_status = _ai_failure_status_from_code(cls_res.error_code, cls_res.llm_status)
    return {
        "document_type": "UNKNOWN",
        "classification_confidence": 0.0,
        "matched_keywords": [],
        "classification_method": "AI_FAILED",
        "class_probabilities": {},
        "classification_review_required": True,
        "ai_classification": {
            "mandatory": True,
            "executed": False,
            "status": fail_status,
            "provider": cls_res.provider,
            "model": cls_res.model,
            "latency_ms": cls_res.latency_ms,
            "error_code": cls_res.error_code or "LLM_ERROR",
            "message": cls_res.error_message or "AI document classification failed.",
            "redaction_applied": cls_res.redaction_applied,
        },
        "review_reasons": [
            f"AI document classification failed ({fail_status}); manual review is required."
        ],
        "status": "NEEDS_REVIEW",
    }


def extract_fields_node(state: DocumentIntelligenceState):
    """Extract claim-related fields using mandatory AI extraction plus schema & source validation."""

    ocr_result_data = state.get("ocr_result")
    text = state.get("extracted_text", "")
    filename = state.get("filename", "document.txt")
    doc_type = state.get("document_type", "UNKNOWN")
    doc_id = state.get("document_id", filename)
    baseline = (
        _extract_mock_ocr_fields(OCRResult.model_validate(ocr_result_data))
        if isinstance(ocr_result_data, dict)
        else None
    )
    det_result = (
        extract_document_fields(text, document_type=doc_type, source_pages=state.get("page_texts"))
        if text.strip()
        else None
    )

    combined_reasons = list(state.get("review_reasons", []))
    cls_ai = state.get("ai_classification") if isinstance(state.get("ai_classification"), dict) else None

    llm_service, config_err = _resolve_py02_llm_service()
    if config_err is not None or llm_service is None or not llm_service.is_enabled:
        err_code = config_err or "LLM_DISABLED"
        fallback_cfg = getattr(llm_service, "config", None) or get_llm_config()
        provider_name = fallback_cfg.provider
        model_name = fallback_cfg.model or None
        ai_exec = {
            "mandatory": True,
            "executed": False,
            "status": "CREDENTIALS_MISSING",
            "provider": provider_name,
            "model": model_name,
            "latency_ms": None,
            "error_code": err_code,
            "message": "AI document extraction credentials are missing or AI mode is disabled.",
            "redaction_applied": False,
        }
        ai_enrich = {
            "available": False,
            "status": "UNAVAILABLE",
            "source": "DETERMINISTIC_FALLBACK",
            "error_code": "LLM_ERROR",
            "provider_error_code": err_code,
            "message": "AI credentials missing or disabled; human review required.",
            "material_review_required": True,
            "redaction_applied": False,
        }
        msg = "AI document extraction did not execute (missing credentials or disabled configuration); manual review is required."
        if msg not in combined_reasons:
            combined_reasons.append(msg)
        base_fields = (
            dict(baseline["extracted_fields"])
            if baseline
            else {
                "claim_id": det_result.claim_id if det_result else None,
                "member_id": det_result.member_id if det_result else None,
                "provider_id": det_result.provider_id if det_result else None,
                "service_date": det_result.service_date if det_result else None,
                "billed_amount": det_result.billed_amount if det_result else None,
                "allowed_amount": det_result.allowed_amount if det_result else None,
                "paid_amount": det_result.paid_amount if det_result else None,
                "diagnosis_codes": list(det_result.diagnosis_codes) if det_result else [],
                "procedure_codes": list(det_result.procedure_codes) if det_result else [],
            }
        )
        return {
            "extracted_fields": base_fields,
            "field_confidences": {},
            "overall_quality": 0.0,
            "field_evidence": (baseline["field_evidence"] if baseline else (det_result.field_evidence if det_result else {})),
            "field_candidates": (baseline["field_candidates"] if baseline else (det_result.field_candidates if det_result else {})),
            "field_conflicts": [],
            "normalized_values": {},
            "validation_errors": ["AI extraction credentials missing or disabled."],
            "review_reasons": combined_reasons,
            "recommended_actions": ["Configure valid AI provider credentials or complete manual document review."],
            "conflicts": [],
            "extraction_method": "AI_UNAVAILABLE",
            "field_extraction_review_required": True,
            "source_references": (baseline["source_references"] if baseline else []),
            "ai_extraction": ai_exec,
            "ai_execution": ai_exec,
            "ai_enrichment": ai_enrich,
            "status": "NEEDS_MANUAL_REVIEW",
        }

    ext_res = llm_service.extract_document_fields_ai_sync(
        filename=filename,
        document_type=doc_type,
        document_text=text,
    )
    if ext_res.llm_status not in ("SUCCEEDED", "MOCK") or not ext_res.ai_enrichment_available:
        fail_status = _ai_failure_status_from_code(ext_res.error_code, ext_res.llm_status)
        ai_exec = {
            "mandatory": True,
            "executed": False,
            "status": fail_status,
            "provider": ext_res.provider,
            "model": ext_res.model,
            "latency_ms": ext_res.latency_ms,
            "error_code": ext_res.error_code or "LLM_ERROR",
            "message": ext_res.error_message or "AI document field extraction failed.",
            "redaction_applied": ext_res.redaction_applied,
        }
        ai_enrich = {
            "available": False,
            "status": "UNAVAILABLE",
            "source": "DETERMINISTIC_FALLBACK",
            "error_code": "LLM_ERROR",
            "provider_error_code": ext_res.error_code or "LLM_ERROR",
            "message": ext_res.error_message or "AI extraction unavailable; human review required.",
            "material_review_required": True,
            "redaction_applied": ext_res.redaction_applied,
        }
        msg = f"AI document extraction failed ({fail_status}); manual review is required."
        if msg not in combined_reasons:
            combined_reasons.append(msg)
        return {
            "extracted_fields": {},
            "field_confidences": {},
            "overall_quality": 0.0,
            "field_evidence": {},
            "field_candidates": {},
            "field_conflicts": [],
            "normalized_values": {},
            "validation_errors": [ext_res.error_message or "AI document extraction failed."],
            "review_reasons": combined_reasons,
            "recommended_actions": ["Verify document manually; AI extraction failed or returned invalid output."],
            "conflicts": [],
            "extraction_method": "AI_FAILED",
            "field_extraction_review_required": True,
            "source_references": [],
            "ai_extraction": ai_exec,
            "ai_execution": ai_exec,
            "ai_enrichment": ai_enrich,
            "status": "NEEDS_MANUAL_REVIEW",
        }

    # --- Real AI Extraction + Strict Schema & Source Validation ---
    if ext_res.llm_status == "MOCK" and not ext_res.extracted_fields:
        # Mock test mode without explicit synthetic AI items falls back to baseline OCR/structural extractor in tests only.
        if baseline is not None:
            cls_ok = bool(cls_ai and cls_ai.get("executed"))
            ai_exec = {
                "mandatory": True,
                "executed": cls_ok,
                "status": "MOCK" if cls_ok else str((cls_ai or {}).get("status", "FAILED")),
                "provider": ext_res.provider,
                "model": ext_res.model,
                "latency_ms": ext_res.latency_ms,
                "redaction_applied": ext_res.redaction_applied,
            }
            baseline["review_reasons"] = list(dict.fromkeys(combined_reasons + list(baseline.get("review_reasons", []))))
            baseline["ai_extraction"] = {"mandatory": True, "executed": True, "status": "MOCK", "provider": ext_res.provider, "model": ext_res.model}
            baseline["ai_execution"] = ai_exec
            baseline["ai_enrichment"] = {"available": cls_ok, "status": "MOCK" if cls_ok else "UNAVAILABLE", "source": "LLM_MOCK", "redaction_applied": True}
            return baseline
        assert det_result is not None
        for r in det_result.review_reasons:
            if r not in combined_reasons:
                combined_reasons.append(r)
        cls_ok = bool(cls_ai and cls_ai.get("executed"))
        ai_exec = {
            "mandatory": True,
            "executed": cls_ok,
            "status": "MOCK" if cls_ok else str((cls_ai or {}).get("status", "FAILED")),
            "provider": ext_res.provider,
            "model": ext_res.model,
            "latency_ms": ext_res.latency_ms,
            "redaction_applied": ext_res.redaction_applied,
        }
        return {
            "extracted_fields": {
                "claim_id": det_result.claim_id,
                "member_id": det_result.member_id,
                "provider_id": det_result.provider_id,
                "service_date": det_result.service_date,
                "billed_amount": det_result.billed_amount,
                "allowed_amount": det_result.allowed_amount,
                "paid_amount": det_result.paid_amount,
                "diagnosis_codes": list(det_result.diagnosis_codes),
                "procedure_codes": list(det_result.procedure_codes),
            },
            "field_confidences": det_result.field_confidences,
            "overall_quality": det_result.overall_quality,
            "field_evidence": det_result.field_evidence,
            "field_candidates": det_result.field_candidates,
            "field_conflicts": list(det_result.field_conflicts),
            "normalized_values": det_result.normalized_values,
            "validation_errors": list(det_result.validation_errors),
            "review_reasons": combined_reasons,
            "recommended_actions": list(det_result.recommended_actions),
            "conflicts": list(det_result.conflicts),
            "extraction_method": "AI_MOCK",
            "field_extraction_review_required": det_result.review_required or not cls_ok,
            "source_references": [
                {
                    "document_id": doc_id,
                    "field_name": field_name,
                    "page_number": candidate.get("location", {}).get("page", 1),
                    "source_snippet": candidate.get("source_snippet", ""),
                    "value": candidate.get("raw_value"),
                    "source_type": "DIGITAL_TEXT",
                }
                for field_name, candidates in det_result.field_candidates.items()
                for candidate in candidates
                if isinstance(candidate, dict)
            ],
            "ai_extraction": {"mandatory": True, "executed": True, "status": "MOCK", "provider": ext_res.provider, "model": ext_res.model},
            "ai_execution": ai_exec,
            "ai_enrichment": {"available": cls_ok, "status": "MOCK" if cls_ok else "UNAVAILABLE", "source": "LLM_MOCK", "redaction_applied": True},
            "status": det_result.status,
        }

    # --- Live AI Extraction Validation & Source Grounding ---
    extracted: dict[str, Any] = {
        "claim_id": None,
        "member_id": None,
        "provider_id": None,
        "service_date": None,
        "billed_amount": None,
        "allowed_amount": None,
        "paid_amount": None,
        "diagnosis_codes": [],
        "procedure_codes": [],
    }
    field_confidences: dict[str, float] = {}
    field_evidence: dict[str, str] = {}
    source_references: list[dict[str, Any]] = []
    validation_errors: list[str] = []
    conflicts: list[str] = []
    recommended_actions: list[str] = []

    money_fields = {"billed_amount", "allowed_amount", "paid_amount"}
    for item in ext_res.extracted_fields:
        fname = item.field_name
        conf = float(item.confidence)
        quote = item.source_quote.strip()

        if quote and not _value_in_source(quote, text):
            validation_errors.append(f"AI source quote for {fname} could not be verified in document text.")

        if fname in ("diagnosis_codes", "procedure_codes"):
            codes = [str(c).strip().upper() for c in (item.values or ([item.value] if item.value else [])) if str(c).strip()]
            pattern = DIAGNOSIS_CODE_PATTERN if fname == "diagnosis_codes" else PROCEDURE_CODE_PATTERN
            verified_codes: list[str] = []
            for code in codes:
                if not re.fullmatch(pattern, code):
                    validation_errors.append(f"AI-extracted {fname} entry '{code}' has invalid code format.")
                elif text.strip() and not _value_in_source(code, text):
                    validation_errors.append(f"AI-extracted {fname} entry '{code}' does not appear in source text.")
                else:
                    verified_codes.append(code)
            extracted[fname] = verified_codes
            if verified_codes:
                field_confidences[fname] = conf
                field_evidence[fname] = quote or ", ".join(verified_codes)
                source_references.append({
                    "document_id": doc_id,
                    "field_name": fname,
                    "page_number": 1,
                    "source_snippet": field_evidence[fname],
                    "value": verified_codes,
                    "source_type": "AI_VERIFIED",
                })
            continue

        raw_val = item.value.strip() if isinstance(item.value, str) else None
        if not raw_val:
            continue

        if fname in money_fields:
            try:
                parsed_amt = parse_financial_amount(raw_val, allow_negative=False)
                if parsed_amt is None:
                    raise FinancialAmountError("INVALID_AMOUNT", f"{fname} missing.")
                extracted[fname] = parsed_amt
            except FinancialAmountError as exc:
                validation_errors.append(f"AI-extracted {fname} is invalid: {exc}")
                continue
        elif fname == "service_date":
            norm_date = _normalize_date_text(raw_val)
            extracted[fname] = norm_date
        else:
            extracted[fname] = raw_val

        # Cross-verify extracted value (or local redacted labeled ID) against source OCR text
        if raw_val.startswith("[REDACTED"):
            # Recover redacted identifier locally from det_result if AI flagged the token safely
            fallback_val = getattr(det_result, fname, None) if det_result else None
            if fallback_val is not None:
                extracted[fname] = fallback_val
            else:
                extracted[fname] = None
                validation_errors.append(f"{fname} was redacted before AI transmission and not locally matched.")
                continue
        elif text.strip() and (
            (not _value_in_source(str(extracted[fname]), text) and not _value_in_source(raw_val, text))
            or (quote and not _value_in_source(quote, text))
        ):
            extracted[fname] = None
            hallucination_msg = (
                f"AI-extracted {fname} rejected because value/source quote was not found in source text (hallucination guard)."
            )
            validation_errors.append(hallucination_msg)
            combined_reasons.append(hallucination_msg)
            continue

        field_confidences[fname] = conf
        field_evidence[fname] = quote or str(extracted[fname])
        source_references.append({
            "document_id": doc_id,
            "field_name": fname,
            "page_number": 1,
            "source_snippet": field_evidence[fname],
            "value": str(extracted[fname]),
            "source_type": "AI_VERIFIED",
        })
        if conf < 0.70:
            combined_reasons.append(f"Low AI extraction confidence ({conf:.2f}) for {fname.replace('_', ' ')}.")

    if ext_res.uncertainties:
        combined_reasons.extend(f"AI flagged uncertainty: {u}" for u in ext_res.uncertainties)

    # Financial sanity & mandatory fields checks
    billed = extracted.get("billed_amount")
    allowed = extracted.get("allowed_amount")
    paid = extracted.get("paid_amount")
    if isinstance(billed, Decimal) and isinstance(allowed, Decimal) and allowed > billed:
        conflicts.append("Allowed amount exceeds billed amount.")
    if isinstance(allowed, Decimal) and isinstance(paid, Decimal) and paid > allowed:
        conflicts.append("Paid amount exceeds allowed amount.")

    required = DOCUMENT_REQUIRED_FIELDS.get(doc_type, DEFAULT_REQUIRED_FIELDS)
    for req_field in required:
        val = extracted.get(req_field)
        if val is None or val == "" or val == []:
            combined_reasons.append(f"Required field {req_field.replace('_', ' ')} was not extracted.")

    cls_ok = bool(cls_ai and cls_ai.get("executed"))
    overall_quality = (
        round(sum(field_confidences.values()) / len(field_confidences), 4)
        if field_confidences
        else float(ext_res.overall_confidence or 0.0)
    )
    review_required = bool(
        validation_errors
        or conflicts
        or combined_reasons
        or not cls_ok
        or overall_quality < 0.70
    )
    if review_required:
        recommended_actions.append("Human reviewer should verify flagged, uncertain, or missing AI-extracted fields.")

    ai_exec = {
        "mandatory": True,
        "executed": cls_ok,
        "status": ext_res.llm_status if cls_ok else str((cls_ai or {}).get("status", "FAILED")),
        "provider": ext_res.provider,
        "model": ext_res.model,
        "latency_ms": ext_res.latency_ms,
        "redaction_applied": ext_res.redaction_applied,
        "classification_status": (cls_ai or {}).get("status"),
        "extraction_status": ext_res.llm_status,
    }
    ai_enrich = {
        "available": cls_ok,
        "status": ext_res.llm_status if cls_ok else "UNAVAILABLE",
        "source": ext_res.source,
        "provider": ext_res.provider,
        "model": ext_res.model,
        "latency_ms": ext_res.latency_ms,
        "redaction_applied": ext_res.redaction_applied,
    }
    return {
        "extracted_fields": extracted,
        "field_confidences": field_confidences,
        "overall_quality": overall_quality,
        "field_evidence": field_evidence,
        "field_candidates": det_result.field_candidates if det_result else {},
        "field_conflicts": list(det_result.field_conflicts) if det_result else [],
        "normalized_values": {k: v for k, v in extracted.items() if v is not None and v != []},
        "validation_errors": validation_errors,
        "review_reasons": list(dict.fromkeys(combined_reasons)),
        "recommended_actions": recommended_actions,
        "conflicts": conflicts,
        "extraction_method": "AI_LLM",
        "extraction_provider": f"AI_{str(ext_res.provider or 'LLM').upper()}",
        "field_extraction_review_required": review_required,
        "source_references": source_references,
        "ai_extraction": {
            "mandatory": True,
            "executed": True,
            "status": ext_res.llm_status,
            "provider": ext_res.provider,
            "model": ext_res.model,
            "latency_ms": ext_res.latency_ms,
            "overall_confidence": overall_quality,
            "uncertainties": list(ext_res.uncertainties),
            "redaction_applied": ext_res.redaction_applied,
        },
        "ai_execution": ai_exec,
        "ai_enrichment": ai_enrich,
        "status": "NEEDS_MANUAL_REVIEW" if review_required else "FIELDS_EXTRACTED",
    }


def _extract_mock_ocr_fields(
    result: OCRResult,
) -> dict[str, Any]:
    extracted_fields = {
        "claim_id": result.claim_id,
        "member_id": result.member_id,
        "provider_id": None,
        "provider_name": result.provider_name,
        "service_date": (
            result.service_date.isoformat() if result.service_date else None
        ),
        "billed_amount": result.billed_amount,
        "allowed_amount": result.allowed_amount,
        "paid_amount": result.paid_amount,
        "adjustment_amount": result.adjustment_amount,
        "diagnosis_codes": result.diagnosis_codes,
        "procedure_codes": result.procedure_codes,
        "carc_codes": result.carc_codes,
        "rarc_codes": result.rarc_codes,
        "code_descriptions": [
            item.model_dump(mode="json") for item in result.code_descriptions
        ],
    }
    field_candidates: dict[str, list[dict[str, Any]]] = {}
    field_evidence: dict[str, str] = {}
    source_references = [
        item.model_dump(mode="json") for item in result.source_references
    ]
    for reference in source_references:
        field_name = reference["field_name"]
        candidate = {
            "raw_value": reference.get("value"),
            "source_snippet": reference["source_snippet"],
            "location": {"page": reference["page_number"]},
        }
        field_candidates.setdefault(field_name, []).append(candidate)
        field_evidence.setdefault(field_name, reference["source_snippet"])

    field_conflicts = [
        {
            "field_name": conflict.field_name,
            "candidate_values": [
                candidate.value for candidate in conflict.candidates
            ],
            "candidates": [
                {
                    "raw_value": candidate.value,
                    "source_snippet": candidate.source_snippet,
                    "location": {"page": candidate.page_number},
                }
                for candidate in conflict.candidates
            ],
        }
        for conflict in result.conflicting_fields
    ]
    conflict_names = {
        conflict.field_name for conflict in result.conflicting_fields
    }
    for field_name in conflict_names:
        field_candidates[field_name] = next(
            item["candidates"]
            for item in field_conflicts
            if item["field_name"] == field_name
        )

    reasons = [
        f"Required field {field_name.replace('_', ' ')} was not extracted."
        for field_name in result.missing_fields
    ]
    reasons.extend(
        f"Conflicting values were found for {field_name.replace('_', ' ')}."
        for field_name in conflict_names
    )
    low_confidence_fields = [
        field_name
        for field_name, confidence in result.field_confidence.items()
        if confidence < 0.60 and field_name not in result.missing_fields
    ]
    reasons.extend(
        f"Low-confidence OCR value requires review: {field_name.replace('_', ' ')}."
        for field_name in low_confidence_fields
    )
    if result.extraction_status == "UNREADABLE":
        reasons.append("Mock OCR fixture is unreadable; no fields were extracted.")

    confidence_values = [
        value
        for field_name, value in result.field_confidence.items()
        if field_name not in result.missing_fields
    ]
    overall_quality = (
        sum(confidence_values) / len(confidence_values)
        if confidence_values
        else 0.0
    )
    review_required = bool(reasons) or result.extraction_status != "SUCCESS"
    return {
        "extracted_fields": extracted_fields,
        "field_confidences": result.field_confidence,
        "overall_quality": overall_quality,
        "field_evidence": field_evidence,
        "field_candidates": field_candidates,
        "field_conflicts": field_conflicts,
        "normalized_values": {
            field_name: value
            for field_name, value in extracted_fields.items()
            if value is not None
        },
        "validation_errors": [],
        "review_reasons": reasons,
        "recommended_actions": (
            ["Manually verify the missing, conflicting, or low-confidence fields."]
            if review_required
            else []
        ),
        "conflicts": [
            f"Conflicting values for {field_name}."
            for field_name in sorted(conflict_names)
        ],
        "extraction_method": "MOCK_OCR",
        "field_extraction_review_required": review_required,
        "source_references": source_references,
        "status": "NEEDS_MANUAL_REVIEW" if review_required else "FIELDS_EXTRACTED",
    }


def route_after_classification(state: DocumentIntelligenceState):
    """Route unknown or low-confidence documents for manual review."""

    if (
        state.get("document_type") == "UNKNOWN"
        or state.get("classification_confidence", 0) < 0.34
    ):
        return "manual_review"

    return "extract_fields"


def manual_review_node(state: DocumentIntelligenceState):
    """Extract available fields and mark uncertain classifications for review."""

    extracted = extract_fields_node(state)
    reasons = list(extracted.get("review_reasons", []))
    actions = list(extracted.get("recommended_actions", []))

    if state.get("document_type") == "UNKNOWN":
        if not any("UNKNOWN" in r for r in reasons):
            reasons.append("Document classified as UNKNOWN category")
        if not any("category" in a for a in actions):
            actions.append("Manually assign document category")

    if state.get("classification_confidence", 0) < 0.34:
        low_conf_msg = (
            f"Classification confidence ({state.get('classification_confidence', 0):.2f}) "
            "is below manual review threshold (0.34)"
        )
        if not any("threshold" in r for r in reasons):
            reasons.append(low_conf_msg)
        if not any("verify document" in a for a in actions):
            actions.append("Manually verify document classification")

    if not reasons:
        reasons.append("Document classification requires human review.")

    return {
        **extracted,
        "review_required": True,
        "status": "NEEDS_MANUAL_REVIEW",
        "review_reasons": reasons,
        "recommended_actions": actions,
    }


def finalize_node(state: DocumentIntelligenceState):
    """Check extracted fields, validation results, and determine the final processing status."""

    fields = state.get("extracted_fields", {})
    reasons = list(state.get("review_reasons", []))
    actions = list(state.get("recommended_actions", []))
    validation_errors = state.get("validation_errors", [])
    conflicts = state.get("conflicts", [])
    field_review_required = state.get("field_extraction_review_required", False)

    if state.get("document_type") == "UNKNOWN" and not any(
        "UNKNOWN" in reason for reason in reasons
    ):
        reasons.append("Unknown document classification requires human review.")
        actions.append("Manually assign the document category.")
    if field_review_required and not reasons:
        reasons.append("Field extraction requires human review.")

    has_fields = any(
        value is not None and value != [] and value != () and value != ""
        for value in fields.values()
    )

    if not has_fields:
        if not any("No claim fields" in r for r in reasons):
            reasons.append("No claim fields extracted from document")
            actions.append("Ensure uploaded document contains legible healthcare claim data")
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    # If any validation errors or conflicts occurred, route to manual review
    if validation_errors or conflicts:
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    if reasons:
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    # If classification confidence is below acceptable threshold (< 0.50), review required
    if (
        state.get("classification_review_required", False)
        or state.get("classification_confidence", 0) < 0.50
        or field_review_required
        or state.get("document_type") == "UNKNOWN"
    ):
        if not any("Classification confidence" in r for r in reasons):
            reasons.append(
                f"Classification confidence ({state.get('classification_confidence', 0):.2f}) requires human review"
            )
            actions.append("Confirm document classification")
        return {
            "review_required": True,
            "status": "NEEDS_MANUAL_REVIEW",
            "review_reasons": reasons,
            "recommended_actions": actions,
        }

    return {
        "review_required": False,
        "status": "FIELDS_EXTRACTED",
        "review_reasons": reasons,
        "recommended_actions": actions,
    }


def build_document_intelligence_graph():
    """Build and compile the document intelligence workflow."""

    builder = StateGraph(DocumentIntelligenceState)

    builder.add_node("extract_document", extract_document_node)
    builder.add_node("classify_document", classify_document_node)
    builder.add_node("extract_fields", extract_fields_node)
    builder.add_node("manual_review", manual_review_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "extract_document")
    builder.add_edge("extract_document", "classify_document")

    builder.add_conditional_edges(
        "classify_document",
        route_after_classification,
        {
            "extract_fields": "extract_fields",
            "manual_review": "manual_review",
        },
    )

    builder.add_edge("extract_fields", "finalize")
    builder.add_edge("manual_review", END)
    builder.add_edge("finalize", END)

    return builder.compile()


document_intelligence_graph = build_document_intelligence_graph()
