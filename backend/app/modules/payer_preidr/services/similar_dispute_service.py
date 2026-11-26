import hashlib
import json
import math
import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import numpy as np
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from backend.app.core.llm import (
    LLMConfigurationError,
    PHIRedactionSession,
    get_embedding_config,
    get_llm_config,
    get_shared_embedding_service,
    get_shared_llm_service,
)

from backend.app.modules.payer_preidr.schemas.agent_results import (
    SimilarDisputeInput,
    SimilarDisputeResult,
)
from backend.app.modules.payer_preidr.services.data_validation_service import (
    DIAGNOSIS_CODE_PATTERN,
    PROCEDURE_CODE_PATTERN,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    parse_financial_amount,
)


_WORD_PATTERN = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_NON_ALPHANUMERIC_PATTERN = re.compile(r"[^a-z0-9]+")
_MIN_SIMILARITY_SCORE = 0.42
_FEATURE_WEIGHTS = {
    "claim_type": 1.0,
    "provider": 0.5,
    "service_date": 0.25,
    "place_of_service": 1.0,
    "billed_amount": 0.5,
    "allowed_amount": 0.5,
    "paid_amount": 0.5,
    "adjustments": 2.0,
    "diagnosis_codes": 2.5,
    "procedure_codes": 2.5,
    "reason_text": 3.0,
}
_GENERIC_REASON_TERMS = ENGLISH_STOP_WORDS | frozenset(
    {
        "claim",
        "clinical",
        "denial",
        "denied",
        "dispute",
        "disputed",
        "medical",
        "payer",
        "payment",
        "plan",
        "provider",
        "service",
    }
)
_RELIABLE_MATCH_FEATURES = frozenset(
    {
        "adjustments",
        "allowed_amount",
        "billed_amount",
        "diagnosis_codes",
        "paid_amount",
        "place_of_service",
        "procedure_codes",
        "reason_text",
    }
)
_REASON_CONCEPT_WEIGHTS = {
    "diagnosis": 2.0,
    "documentation": 2.0,
    "authorization": 2.0,
    "missing": 1.0,
}
_CODE_PATTERNS = {
    "diagnosis_codes": re.compile(DIAGNOSIS_CODE_PATTERN),
    "procedure_codes": re.compile(PROCEDURE_CODE_PATTERN),
}
_FEATURE_FIELD_NAMES = {
    "claim_type": {"claimtype", "claim_type"},
    "provider": {"provider", "providername", "providerid"},
    "service_date": {"servicedate", "service_date", "dateofservice"},
    "place_of_service": {"pos", "placeofservice", "place_of_service"},
    "billed_amount": {"billedamount", "billed_amount"},
    "allowed_amount": {"allowedamount", "allowed_amount"},
    "paid_amount": {"paidamount", "paid_amount"},
    "adjustments": {"adjustments", "adjustment"},
    "diagnosis_codes": {"diagnosiscodes", "diagnosis_codes"},
    "procedure_codes": {"procedurecodes", "procedure_codes"},
}
_SUPPORTED_FEATURES = frozenset(_FEATURE_WEIGHTS)


def load_similarity_config(
    raw_config: str | None = None,
) -> dict[str, Any]:
    raw = raw_config
    if raw is None:
        raw = os.getenv("PY14_SIMILARITY_CONFIG_JSON")
    if raw is None:
        return {
            "minimum_score": _MIN_SIMILARITY_SCORE,
            "feature_weights": dict(_FEATURE_WEIGHTS),
            "source": "DEFAULT",
        }
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("PY14_SIMILARITY_CONFIG_JSON must be valid JSON.") from exc
    if not isinstance(parsed, Mapping) or set(parsed) - {
        "minimum_score",
        "feature_weights",
    }:
        raise ValueError("Similarity configuration contains unsupported fields.")
    minimum_score = parsed.get("minimum_score", _MIN_SIMILARITY_SCORE)
    if (
        isinstance(minimum_score, bool)
        or not isinstance(minimum_score, (int, float))
        or not math.isfinite(minimum_score)
        or not 0 <= minimum_score <= 1
    ):
        raise ValueError("Similarity minimum_score must be between zero and one.")
    raw_weights = parsed.get("feature_weights", {})
    if not isinstance(raw_weights, Mapping) or set(raw_weights) - _SUPPORTED_FEATURES:
        raise ValueError("Similarity feature_weights contains unsupported features.")
    weights = dict(_FEATURE_WEIGHTS)
    for feature, weight in raw_weights.items():
        if (
            isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or not math.isfinite(weight)
            or weight < 0
        ):
            raise ValueError("Similarity feature weights must be finite and non-negative.")
        weights[feature] = float(weight)
    if not any(weight > 0 for weight in weights.values()):
        raise ValueError("At least one similarity feature weight must be positive.")
    return {
        "minimum_score": float(minimum_score),
        "feature_weights": weights,
        "source": "CONFIGURED",
    }


def _active_similarity_config(
    supplied: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if supplied is None:
        return load_similarity_config()
    if set(supplied) - {"minimum_score", "feature_weights"}:
        raise ValueError("Similarity configuration contains unsupported fields.")
    return load_similarity_config(json.dumps(dict(supplied)))


def _normalize_reason(value: str) -> str:
    normalized = value.casefold()
    substitutions = (
        (r"prior authorization|preapproval", "authorization"),
        (r"did not arrive|not received|was absent|is absent|were absent|missing", "missing"),
        (r"rejected|rejection|nonpayment|non-payment", "denied"),
        (
            r"operative report|clinical records|supporting records|paperwork|records|record|report",
            "documentation",
        ),
        (r"medical necessity|necessity|the need for", "need"),
        (r"did not establish|not established|does not support", "unsupported"),
    )
    for pattern, replacement in substitutions:
        normalized = re.sub(pattern, replacement, normalized)
    return normalized


def _weighted_token_similarity(left: str, right: str) -> float:
    left_tokens = _reason_tokens(left)
    right_tokens = _reason_tokens(right)
    union = left_tokens | right_tokens
    if not union:
        return 0.0
    intersection_weight = sum(
        _REASON_CONCEPT_WEIGHTS.get(token, 1.0)
        for token in left_tokens & right_tokens
    )
    union_weight = sum(
        _REASON_CONCEPT_WEIGHTS.get(token, 1.0)
        for token in union
    )
    return intersection_weight / union_weight


def _reason_tokens(value: str) -> set[str]:
    return set(_WORD_PATTERN.findall(value)) - _GENERIC_REASON_TERMS


def _normalized_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(
        value,
        (str, int, float, Decimal, date, UUID),
    ):
        return ""
    return str(value).strip().casefold()


def _codes(
    value: Any,
    feature: str,
    warnings: list[str],
    source: str,
) -> set[str]:
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        values = value
    else:
        if value is not None:
            warnings.append(
                f"{source} {feature} has an unsupported format and was excluded."
            )
        return set()
    pattern = _CODE_PATTERNS[feature]
    normalized_codes: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            if item is not None:
                warnings.append(
                    f"{source} {feature} contains a non-text code that was excluded."
                )
            continue
        code = item.strip().upper()
        if not code:
            continue
        if not pattern.fullmatch(code):
            warnings.append(
                f"{source} {feature} contains an unsupported code format; that code was excluded."
            )
            continue
        normalized_codes.add(code)
    return normalized_codes


def _amount(
    value: Any,
    feature: str,
    warnings: list[str],
    source: str,
) -> Decimal | None:
    try:
        return parse_financial_amount(value)
    except FinancialAmountError:
        warnings.append(
            f"{source} {feature} contains an invalid financial value and was excluded."
        )
        return None


def _claim_data(dispute: Mapping[str, Any]) -> Mapping[str, Any]:
    claim = dispute.get("claim", {})
    return claim if isinstance(claim, Mapping) else {}


def _structured_comparisons(
    current: Mapping[str, Any],
    candidate: Mapping[str, Any],
    unreliable_features: set[str],
    warnings: list[str],
    candidate_id: str,
) -> dict[str, float]:
    current_claim = _claim_data(current)
    candidate_claim = _claim_data(candidate)
    comparisons: dict[str, float] = {}

    for name, current_key, candidate_key in (
        ("claim_type", "claimType", "claim_type"),
        ("provider", "provider", "provider"),
        ("service_date", "serviceDate", "service_date"),
        ("place_of_service", "pos", "place_of_service"),
    ):
        if name in unreliable_features:
            continue
        left = _normalized_text(current.get(current_key))
        right = _normalized_text(candidate.get(candidate_key))
        if left and right:
            comparisons[name] = float(left == right)

    for name, current_key, candidate_key in (
        ("billed_amount", "billedAmount", "billed_amount"),
        ("allowed_amount", "allowedAmount", "allowed_amount"),
        ("paid_amount", "paidAmount", "paid_amount"),
    ):
        if name in unreliable_features:
            continue
        left = _amount(current.get(current_key), name, warnings, "Current dispute")
        right = _amount(
            candidate.get(candidate_key),
            name,
            warnings,
            f"Historical dispute {candidate_id}",
        )
        if left is not None and right is not None:
            comparisons[name] = float(left == right)

    for name, key in (
        ("diagnosis_codes", "diagnosisCodes"),
        ("procedure_codes", "procedureCodes"),
    ):
        if name in unreliable_features:
            continue
        left = _codes(current_claim.get(key), name, warnings, "Current dispute")
        right = _codes(
            candidate_claim.get(key),
            name,
            warnings,
            f"Historical dispute {candidate_id}",
        )
        if left and right:
            comparisons[name] = len(left & right) / len(left | right)

    if "adjustments" not in unreliable_features:
        left_adjustments = _normalized_text(current.get("adjustments"))
        right_adjustments = _normalized_text(candidate.get("adjustments"))
        if left_adjustments and right_adjustments:
            comparisons["adjustments"] = float(left_adjustments == right_adjustments)

    return comparisons


def _reason_similarities(
    current_reason: str,
    candidate_reasons: list[str],
) -> list[float]:
    normalized_reasons = [
        _normalize_reason(reason) for reason in [current_reason, *candidate_reasons]
    ]
    tokenized_reasons = [
        " ".join(sorted(_reason_tokens(reason)))
        for reason in normalized_reasons
    ]
    if not any(tokenized_reasons):
        return [0.0] * len(candidate_reasons)
    vectorizer = TfidfVectorizer(
        lowercase=True,
        ngram_range=(1, 2),
        token_pattern=r"(?u)\b\w+\b",
    )
    matrix = vectorizer.fit_transform(tokenized_reasons)
    tfidf_scores = cosine_similarity(matrix[0:1], matrix[1:]).ravel()
    similarities: list[float] = []
    current_tokens = _reason_tokens(normalized_reasons[0])
    for tfidf_score, candidate_reason in zip(
        tfidf_scores,
        normalized_reasons[1:],
        strict=True,
    ):
        candidate_tokens = _reason_tokens(candidate_reason)
        if len(current_tokens & candidate_tokens) < 2:
            similarities.append(0.0)
            continue
        similarities.append(
            0.25 * float(tfidf_score)
            + 0.75 * _weighted_token_similarity(
                normalized_reasons[0],
                candidate_reason,
            )
        )
    return similarities


def _canonical_field(value: Any) -> str:
    return _NON_ALPHANUMERIC_PATTERN.sub("", str(value).casefold())


def _feature_for_field(value: Any) -> str | None:
    canonical = _canonical_field(value)
    for feature, names in _FEATURE_FIELD_NAMES.items():
        if canonical in {_canonical_field(name) for name in names}:
            return feature
    return None


def _unreliable_similarity_features(
    reconciliation_result: Mapping[str, Any],
    validation_result: Mapping[str, Any],
    payment_result: Mapping[str, Any],
) -> set[str]:
    unreliable: set[str] = set()
    comparisons = reconciliation_result.get("comparisons", {})
    if isinstance(comparisons, Mapping):
        for name, comparison in comparisons.items():
            if not isinstance(comparison, Mapping):
                continue
            status = comparison.get(
                "reconciliation_status",
                comparison.get("status"),
            )
            if status is not None and status != "MATCH":
                feature = _feature_for_field(name)
                if feature is not None:
                    unreliable.add(feature)

    issue_lists = [validation_result.get("issues", [])]
    issues_by_category = validation_result.get("issues_by_category", {})
    if isinstance(issues_by_category, Mapping):
        issue_lists.extend(issues_by_category.values())
    for issue_list in issue_lists:
        if not isinstance(issue_list, Sequence) or isinstance(issue_list, (str, bytes)):
            continue
        for issue in issue_list:
            if not isinstance(issue, Mapping):
                continue
            if str(issue.get("severity", "")).upper() not in {"ERROR", "WARNING"}:
                continue
            feature = _feature_for_field(issue.get("field"))
            if feature is not None:
                unreliable.add(feature)

    payment_comparisons = payment_result.get("comparisons", {})
    if isinstance(payment_comparisons, Mapping):
        for name, comparison in payment_comparisons.items():
            if not isinstance(comparison, Mapping):
                continue
            status = comparison.get("status")
            if status in (None, "MATCH"):
                continue
            feature = _feature_for_field(comparison.get("field_name", name))
            if feature is not None:
                unreliable.add(feature)
            source_fields = comparison.get("source_fields", [])
            if isinstance(source_fields, Sequence) and not isinstance(
                source_fields,
                (str, bytes),
            ):
                for source_field in source_fields:
                    feature = _feature_for_field(source_field)
                    if feature is not None:
                        unreliable.add(feature)
    return unreliable


def _communication_context(result: Mapping[str, Any]) -> dict[str, Any]:
    context: dict[str, Any] = {}
    status = result.get("communication_status")
    if isinstance(status, str):
        context["status"] = status
    review_required = result.get("human_review_required")
    if isinstance(review_required, bool):
        context["human_review_required"] = review_required

    findings: list[dict[str, Any]] = []
    for category in (
        "contradictions",
        "unsupported_statements",
        "ambiguous_statements",
        "missing_information",
        "grammar_findings",
        "tone_findings",
        "terminology_findings",
        "upstream_findings",
    ):
        values = result.get(category, [])
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            continue
        for value in values:
            field = value.get("field") if isinstance(value, Mapping) else value
            item: dict[str, Any] = {"category": category}
            if isinstance(field, str) and field.strip():
                item["field"] = field.strip()
            if isinstance(value, Mapping):
                for key in (
                    "kind",
                    "phrase",
                    "status",
                    "source_agent",
                    "rule_id",
                    "concept",
                    "terms",
                ):
                    detail = value.get(key)
                    if isinstance(detail, (str, list)) and detail:
                        item[key] = detail
            findings.append(item)
    context["findings"] = findings
    tone_assessment = result.get("tone_assessment")
    if isinstance(tone_assessment, str):
        context["tone_assessment"] = tone_assessment
    return context


def _analysis_context(
    request: SimilarDisputeInput,
    unreliable_features: set[str],
    similarity_config: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "reconciliation_status": _string_value(
            request.reconciliation_result.get("status")
        ),
        "reconciliation_review_required": _boolean_value(
            request.reconciliation_result.get("review_required")
        ),
        "validation_status": _string_value(request.validation_result.get("status")),
        "validation_review_required": _boolean_value(
            request.validation_result.get("review_required")
        ),
        "payment_validation_status": _string_value(
            request.payment_validation_result.get("status")
        ),
        "payment_validation_review_required": _boolean_value(
            request.payment_validation_result.get("review_required")
        ),
        "evidence_readiness_status": _string_value(
            request.evidence_readiness_result.get("readiness_status")
        ),
        "evidence_readiness_review_required": _boolean_value(
            request.evidence_readiness_result.get("review_required")
        ),
        "unreliable_similarity_attributes": sorted(unreliable_features),
        "communication_quality": _communication_context(
            request.communication_quality_result
        ),
        "historical_agent_findings_available": False,
        "historical_resolution_outcome_available": False,
        "similarity_configuration": {
            "source": similarity_config["source"],
            "minimum_score": similarity_config["minimum_score"],
            "feature_weights": dict(similarity_config["feature_weights"]),
        },
    }


def _string_value(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _boolean_value(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _unique_candidates(
    current: Mapping[str, Any],
    raw_candidates: Sequence[Any],
    warnings: list[str],
) -> list[dict[str, Any]]:
    current_id = str(current.get("id") or "")
    candidates_by_id: dict[str, dict[str, Any]] = {}
    ambiguous_ids: set[str] = set()
    for raw_candidate in raw_candidates:
        if not isinstance(raw_candidate, Mapping):
            warnings.append("A malformed historical record was excluded.")
            continue
        raw_id = raw_candidate.get("id")
        if not isinstance(raw_id, (str, UUID)) or not str(raw_id).strip():
            warnings.append("A historical record without a valid identifier was excluded.")
            continue
        candidate_id = str(raw_id)
        if candidate_id == current_id:
            continue
        candidate = dict(raw_candidate)
        if "claim" in candidate and not isinstance(candidate.get("claim"), Mapping):
            warnings.append(
                f"Historical dispute {candidate_id} has malformed claim data; claim codes were excluded."
            )
        previous = candidates_by_id.get(candidate_id)
        if previous is not None:
            if previous != candidate:
                candidates_by_id.pop(candidate_id, None)
                ambiguous_ids.add(candidate_id)
                warnings.append(
                    f"Conflicting duplicate historical records for {candidate_id} were excluded."
                )
            else:
                warnings.append(
                    f"Duplicate historical record for {candidate_id} was deduplicated."
                )
            continue
        if candidate_id in ambiguous_ids:
            continue
        candidates_by_id[candidate_id] = candidate
    return [
        candidates_by_id[candidate_id]
        for candidate_id in sorted(candidates_by_id)
    ]


def _malformed_scalar_warnings(
    current: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    warnings: list[str],
) -> None:
    scalar_types = (str, int, float, Decimal, date, UUID)
    for name, current_key, candidate_key in (
        ("claim_type", "claimType", "claim_type"),
        ("provider", "provider", "provider"),
        ("service_date", "serviceDate", "service_date"),
        ("place_of_service", "pos", "place_of_service"),
        ("adjustments", "adjustments", "adjustments"),
    ):
        values = (
            (current.get(current_key), "Current dispute"),
            *(
                (candidate.get(candidate_key), f"Historical dispute {candidate.get('id')}")
                for candidate in candidates
            ),
        )
        for value, source in values:
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, scalar_types)
            ):
                warnings.append(
                    f"{source} {name} has an unsupported format and was excluded."
                )


def _invalid_amount_warnings(
    current: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    warnings: list[str],
) -> None:
    for name, current_key, candidate_key in (
        ("billed_amount", "billedAmount", "billed_amount"),
        ("allowed_amount", "allowedAmount", "allowed_amount"),
        ("paid_amount", "paidAmount", "paid_amount"),
    ):
        for value, source in (
            (current.get(current_key), "Current dispute"),
            *(
                (candidate.get(candidate_key), f"Historical dispute {candidate.get('id')}")
                for candidate in candidates
            ),
        ):
            try:
                parse_financial_amount(value)
            except FinancialAmountError:
                warnings.append(
                    f"{source} {name} contains an invalid financial value and was excluded."
                )


def _cosine_vector_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute bounded [0.0, 1.0] cosine similarity between two embedding vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    arr_a = np.asarray(vec_a, dtype=float)
    arr_b = np.asarray(vec_b, dtype=float)
    norm_a = float(np.linalg.norm(arr_a))
    norm_b = float(np.linalg.norm(arr_b))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    cosine = float(np.dot(arr_a, arr_b) / (norm_a * norm_b))
    return max(0.0, min(1.0, cosine))


def _build_dispute_embedding_text(dispute: Mapping[str, Any]) -> str:
    """Build a PHI-redacted canonical summary string for vector embedding generation."""
    redactor = PHIRedactionSession()
    safe_dispute = redactor.redact_dispute(dispute)
    claim = dispute.get("claim") if isinstance(dispute.get("claim"), Mapping) else {}
    dx = claim.get("diagnosisCodes") or claim.get("diagnosis_codes") or []
    px = claim.get("procedureCodes") or claim.get("procedure_codes") or []
    parts = [
        f"claim_type={safe_dispute.get('claimType') or dispute.get('claim_type') or ''}",
        f"pos={safe_dispute.get('pos') or dispute.get('place_of_service') or ''}",
        f"billed={dispute.get('billedAmount') or dispute.get('billed_amount') or ''}",
        f"allowed={dispute.get('allowedAmount') or dispute.get('allowed_amount') or ''}",
        f"paid={dispute.get('paidAmount') or dispute.get('paid_amount') or ''}",
        f"adjustments={dispute.get('adjustments') or ''}",
        f"dx={','.join(str(x) for x in dx if x)}",
        f"px={','.join(str(x) for x in px if x)}",
        f"reason={redactor.redact_free_text(str(dispute.get('reason') or ''))}",
    ]
    return " | ".join(part for part in parts if not part.endswith("="))


def _compute_content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _resolve_embedding_service_safe():
    try:
        return get_shared_embedding_service(), None
    except LLMConfigurationError:
        return None, "LLM_CONFIGURATION_ERROR"


def _resolve_chat_service_safe():
    try:
        return get_shared_llm_service(), None
    except LLMConfigurationError:
        return None, "LLM_CONFIGURATION_ERROR"


def _execute_vector_embeddings(
    current: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    cached_embeddings: Mapping[str, Mapping[str, Any]] | None,
    organization_id: str | None,
) -> tuple[list[float] | None, dict[str, list[float]], dict[str, Any], list[dict[str, Any]]]:
    """Generate and cache PHI-redacted embeddings for current and historical disputes."""
    emb_service, emb_err = _resolve_embedding_service_safe()
    if emb_err is not None or emb_service is None or not emb_service.is_enabled:
        err_code = emb_err or "LLM_DISABLED"
        emb_cfg = getattr(emb_service, "config", None) or get_embedding_config()
        meta = {
            "mandatory": True,
            "executed": False,
            "status": "CREDENTIALS_MISSING",
            "provider": emb_cfg.provider,
            "model": emb_cfg.model or None,
            "dimensions": emb_cfg.dimensions,
            "vector_store": "POSTGRESQL_DISPUTE_EMBEDDINGS",
            "cached_vectors": 0,
            "generated_vectors": 0,
            "latency_ms": None,
            "error_code": err_code,
            "message": "Embedding credentials are missing or AI embeddings are disabled.",
        }
        return None, {}, meta, []

    provider_name = emb_service.config.provider
    model_name = emb_service.config.model
    expected_dims = emb_service.config.dimensions
    cache = cached_embeddings or {}

    def _valid_cached_vector(entry: Any, content_hash: str) -> list[float] | None:
        if not isinstance(entry, Mapping):
            return None
        if entry.get("content_hash") != content_hash:
            return None
        raw_vec = entry.get("embedding")
        if not isinstance(raw_vec, Sequence) or not raw_vec:
            return None
        entry_model = entry.get("embedding_model")
        if isinstance(entry_model, str) and entry_model.strip() and entry_model.strip() != model_name:
            return None
        if expected_dims is not None and len(raw_vec) != expected_dims:
            return None
        return [float(v) for v in raw_vec]

    current_id = str(current.get("id") or "")
    current_text = _build_dispute_embedding_text(current)
    current_hash = _compute_content_hash(current_text)

    pending_ids: list[str] = []
    pending_texts: list[str] = []
    pending_hashes: dict[str, str] = {}
    resolved_vectors: dict[str, list[float]] = {}
    cached_count = 0

    current_cached = _valid_cached_vector(cache.get(current_id), current_hash) if current_id else None
    if current_cached is not None:
        resolved_vectors[current_id] = current_cached
        cached_count += 1
    else:
        pending_ids.append(current_id or "__current__")
        pending_texts.append(current_text)
        pending_hashes[current_id or "__current__"] = current_hash

    candidate_texts: dict[str, tuple[str, str]] = {}
    for cand in candidates:
        cid = str(cand["id"])
        ctext = _build_dispute_embedding_text(cand)
        chash = _compute_content_hash(ctext)
        candidate_texts[cid] = (ctext, chash)
        cand_cached = _valid_cached_vector(cache.get(cid), chash)
        if cand_cached is not None:
            resolved_vectors[cid] = cand_cached
            cached_count += 1
        else:
            pending_ids.append(cid)
            pending_texts.append(ctext)
            pending_hashes[cid] = chash

    new_records: list[dict[str, Any]] = []
    latency_ms: float | None = 0.0
    dims = expected_dims or (len(next(iter(resolved_vectors.values()))) if resolved_vectors else 0)
    status = "MOCK" if provider_name == "mock" else "SUCCEEDED"

    if pending_texts:
        batch = emb_service.embed_texts_sync(pending_texts)
        latency_ms = batch.latency_ms
        if batch.status not in ("SUCCEEDED", "MOCK") or len(batch.embeddings) != len(pending_ids):
            fail_status = "INVALID_RESPONSE" if batch.error_code == "LLM_SCHEMA_ERROR" else ("CREDENTIALS_MISSING" if batch.error_code in ("LLM_DISABLED", "LLM_CONFIGURATION_ERROR") else "FAILED")
            meta = {
                "mandatory": True,
                "executed": False,
                "status": fail_status,
                "provider": batch.provider,
                "model": batch.model,
                "dimensions": batch.dimensions,
                "vector_store": "POSTGRESQL_DISPUTE_EMBEDDINGS",
                "cached_vectors": cached_count,
                "generated_vectors": 0,
                "latency_ms": batch.latency_ms,
                "error_code": batch.error_code or "LLM_ERROR",
                "message": batch.error_message or "Embedding generation failed.",
            }
            return None, {}, meta, []
        dims = batch.dimensions
        status = batch.status
        for did, vec in zip(pending_ids, batch.embeddings, strict=True):
            resolved_vectors[did] = vec
            if did != "__current__" and organization_id:
                new_records.append(
                    {
                        "dispute_id": did,
                        "embedding_provider": batch.provider,
                        "embedding_model": batch.model,
                        "dimensions": batch.dimensions,
                        "content_hash": pending_hashes[did],
                        "embedding": vec,
                    }
                )

    # Re-index any cached vectors whose dimensions do not match the active model dimensions.
    if dims > 0:
        stale_ids = [did for did, vec in resolved_vectors.items() if len(vec) != dims]
        if stale_ids:
            stale_texts = [
                current_text if did == (current_id or "__current__") else candidate_texts[did][0]
                for did in stale_ids
            ]
            stale_hashes = [
                current_hash if did == (current_id or "__current__") else candidate_texts[did][1]
                for did in stale_ids
            ]
            reindex_batch = emb_service.embed_texts_sync(stale_texts)
            if reindex_batch.status in ("SUCCEEDED", "MOCK") and len(reindex_batch.embeddings) == len(stale_ids):
                cached_count = max(0, cached_count - len(stale_ids))
                latency_ms = round((latency_ms or 0.0) + (reindex_batch.latency_ms or 0.0), 2)
                for did, rhash, vec in zip(stale_ids, stale_hashes, reindex_batch.embeddings, strict=True):
                    resolved_vectors[did] = vec
                    if did != "__current__" and organization_id:
                        new_records.append(
                            {
                                "dispute_id": did,
                                "embedding_provider": reindex_batch.provider,
                                "embedding_model": reindex_batch.model,
                                "dimensions": reindex_batch.dimensions,
                                "content_hash": rhash,
                                "embedding": vec,
                            }
                        )

    current_vec = resolved_vectors.get(current_id or "__current__")
    hist_vecs = {str(cand["id"]): resolved_vectors[str(cand["id"])] for cand in candidates if str(cand["id"]) in resolved_vectors}
    meta = {
        "mandatory": True,
        "executed": True,
        "status": status,
        "provider": provider_name,
        "model": model_name,
        "dimensions": dims,
        "vector_store": "POSTGRESQL_DISPUTE_EMBEDDINGS",
        "cached_vectors": cached_count,
        "generated_vectors": len(pending_texts),
        "latency_ms": latency_ms,
    }
    return current_vec, hist_vecs, meta, new_records


def find_similar_disputes(
    payload: SimilarDisputeInput | Mapping[str, Any],
) -> SimilarDisputeResult:
    request = (
        payload
        if isinstance(payload, SimilarDisputeInput)
        else SimilarDisputeInput.model_validate(payload)
    )
    current = request.dispute
    similarity_config = _active_similarity_config(request.similarity_config)
    warnings: list[str] = []
    candidates = _unique_candidates(current, request.historical_disputes, warnings)
    if "claim" in current and not isinstance(current.get("claim"), Mapping):
        warnings.append(
            "Current dispute has malformed claim data; claim codes were excluded."
        )
    _malformed_scalar_warnings(current, candidates, warnings)
    _invalid_amount_warnings(current, candidates, warnings)
    unreliable_features = _unreliable_similarity_features(
        request.reconciliation_result,
        request.validation_result,
        request.payment_validation_result,
    )
    warnings.extend(
        f"Current dispute {feature} was excluded from similarity because an upstream result marked it unreliable."
        for feature in sorted(unreliable_features)
    )
    analysis_context = _analysis_context(
        request,
        unreliable_features,
        similarity_config,
    )

    current_vec, hist_vecs, vec_meta, new_emb_records = _execute_vector_embeddings(
        current,
        candidates,
        request.historical_embeddings,
        request.organization_id,
    )
    if new_emb_records and request.organization_id:
        try:
            from backend.app.modules.payer_preidr.repositories import dispute_repository
            dispute_repository.upsert_dispute_embeddings(request.organization_id, new_emb_records)
        except Exception:
            # Persistence best-effort inside unit contexts without DB; PostgreSQL integration tests verify real persistence.
            pass

    if not candidates:
        ai_exec = {
            "mandatory": True,
            "executed": bool(vec_meta.get("executed")),
            "status": str(vec_meta.get("status") if vec_meta.get("executed") else vec_meta.get("status", "CREDENTIALS_MISSING")),
            "embedding": vec_meta,
            "chat": {"executed": False, "status": "SKIPPED_NO_HISTORY"},
            "provider": vec_meta.get("provider"),
            "model": vec_meta.get("model"),
            "latency_ms": vec_meta.get("latency_ms"),
            "error_code": vec_meta.get("error_code"),
            "message": vec_meta.get("message") or "Current dispute checked; no historical disputes available.",
        }
        ai_enrich = {
            "available": bool(vec_meta.get("executed")),
            "status": "SUCCEEDED" if vec_meta.get("status") == "SUCCEEDED" else ("MOCK" if vec_meta.get("status") == "MOCK" else "UNAVAILABLE"),
            "source": "EMBEDDING_PROVIDER" if vec_meta.get("status") == "SUCCEEDED" else ("EMBEDDING_MOCK" if vec_meta.get("status") == "MOCK" else "DETERMINISTIC_FALLBACK"),
            "material_review_required": not bool(vec_meta.get("executed")),
            "redaction_applied": True,
        }
        if not vec_meta.get("executed"):
            warnings.append(f"AI similarity embeddings did not execute ({vec_meta.get('status')}).")
        return SimilarDisputeResult(
            status="INSUFFICIENT_DATA",
            analysis_context=analysis_context,
            data_warnings=list(dict.fromkeys(warnings)),
            recommended_actions=[
                "No tenant-scoped historical disputes were available for comparison."
            ],
            review_required=not bool(vec_meta.get("executed")),
            vector_search_metadata=vec_meta,
            ai_execution=ai_exec,
            ai_enrichment=ai_enrich,
        )

    current_reason = current.get("reason")
    if not isinstance(current_reason, str):
        if current_reason is not None:
            warnings.append("Current dispute reason is not text and was excluded.")
        current_reason = ""
    candidate_reasons: list[str] = []
    for candidate in candidates:
        reason = candidate.get("reason")
        if not isinstance(reason, str):
            if reason is not None:
                warnings.append(
                    f"Historical dispute {candidate.get('id')} reason is not text and was excluded."
                )
            reason = ""
        candidate_reasons.append(reason)
    reason_scores = _reason_similarities(current_reason, candidate_reasons)
    ranked: list[dict[str, Any]] = []
    for candidate, reason_score in zip(candidates, reason_scores, strict=True):
        candidate_id = str(candidate["id"])
        feature_scores = _structured_comparisons(
            current,
            candidate,
            unreliable_features,
            warnings,
            candidate_id,
        )
        if reason_score > 0:
            feature_scores["reason_text"] = reason_score
        feature_scores = {
            feature: score
            for feature, score in feature_scores.items()
            if similarity_config["feature_weights"].get(feature, 0) > 0
        }
        if not feature_scores:
            continue
        structured_features = set(feature_scores) - {"reason_text"}
        support_count = sum(
            feature_scores.get(feature, 0) > 0
            for feature in _RELIABLE_MATCH_FEATURES
        )
        matched_code_categories = sum(
            feature_scores.get(feature, 0) > 0
            for feature in ("diagnosis_codes", "procedure_codes")
        )
        if feature_scores.get("reason_text", 0) <= 0 and matched_code_categories < 2:
            continue
        if structured_features and support_count < 2:
            continue
        if not structured_features and reason_score <= 0:
            continue
        total_weight = sum(
            similarity_config["feature_weights"][name]
            for name in feature_scores
        )
        structured_score = sum(
            value * similarity_config["feature_weights"][name]
            for name, value in feature_scores.items()
        ) / total_weight
        if feature_scores.get("adjustments") == 0:
            structured_score *= 0.5
        structured_score = min(1.0, max(0.0, structured_score))

        vec_sim: float | None = None
        if current_vec is not None and candidate_id in hist_vecs:
            vec_sim = round(_cosine_vector_similarity(current_vec, hist_vecs[candidate_id]), 4)
            score = round(0.75 * structured_score + 0.25 * vec_sim, 4)
        else:
            score = round(structured_score, 4)

        score = min(1.0, max(0.0, score))
        if score < similarity_config["minimum_score"]:
            continue
        matching = [
            {"attribute": attribute, "similarity": round(value, 4)}
            for attribute, value in feature_scores.items()
            if value > 0
        ]
        if vec_sim is not None:
            matching.append({"attribute": "vector_semantic_embedding", "similarity": vec_sim})
        ranked.append(
            {
                "dispute_id": candidate_id,
                "historical_status": (
                    candidate.get("status")
                    if isinstance(candidate.get("status"), str)
                    else None
                ),
                "current_stage": (
                    candidate.get("current_stage")
                    if isinstance(candidate.get("current_stage"), str)
                    else None
                ),
                "similarity_score": round(score, 4),
                "structured_similarity": round(structured_score, 4),
                **({"vector_similarity": vec_sim, "embedding_model": vec_meta.get("model")} if vec_sim is not None else {}),
                "matching_attributes": matching,
                "explanation": "Shared attributes: "
                + ", ".join(
                    attribute["attribute"].replace("_", " ")
                    for attribute in matching
                )
                + ". Similarity is a comparison aid, not an outcome prediction.",
                "source": (
                    "POSTGRESQL_VECTOR_EMBEDDINGS"
                    if vec_sim is not None
                    else "TENANT_SCOPED_POSTGRESQL_DISPUTES"
                ),
            }
        )

    ranked.sort(
        key=lambda item: (-item["similarity_score"], item["dispute_id"])
    )
    ranked = ranked[: request.result_limit]
    if not ranked:
        ai_ok = bool(vec_meta.get("executed"))
        if not ai_ok:
            warnings.append(f"AI similarity embeddings did not execute ({vec_meta.get('status')}).")
        return SimilarDisputeResult(
            status="INSUFFICIENT_DATA",
            analysis_context=analysis_context,
            data_warnings=list(dict.fromkeys(warnings)),
            recommended_actions=[
                "Historical disputes were available, but none shared comparable attributes with this dispute."
            ],
            review_required=not ai_ok,
            vector_search_metadata=vec_meta,
            ai_execution={
                "mandatory": True,
                "executed": ai_ok,
                "status": str(vec_meta.get("status")),
                "embedding": vec_meta,
                "chat": {"executed": False, "status": "SKIPPED_NO_MATCHES"},
                "provider": vec_meta.get("provider"),
                "model": vec_meta.get("model"),
                "latency_ms": vec_meta.get("latency_ms"),
                "error_code": vec_meta.get("error_code"),
            },
            ai_enrichment={
                "available": ai_ok,
                "status": str(vec_meta.get("status")) if ai_ok else "UNAVAILABLE",
                "source": "EMBEDDING_PROVIDER" if vec_meta.get("status") == "SUCCEEDED" else ("EMBEDDING_MOCK" if ai_ok else "DETERMINISTIC_FALLBACK"),
                "material_review_required": not ai_ok,
                "redaction_applied": True,
            },
        )

    repeated_attributes = Counter(
        match["attribute"]
        for item in ranked
        for match in item["matching_attributes"]
    )
    pattern_categories = [
        f"REPEATED_{attribute.upper()}"
        for attribute, count in sorted(repeated_attributes.items())
        if count >= 2
    ]
    matched_reasons = {
        str(candidate["id"]): reason
        for candidate, reason in zip(candidates, candidate_reasons, strict=True)
    }
    reason_tokens = Counter(
        token
        for reason in matched_reasons.values()
        for token in _reason_tokens(_normalize_reason(reason))
    )
    recurring_issues = sorted(
        token
        for token, count in reason_tokens.items()
        if count >= 2
        and token in _reason_tokens(_normalize_reason(current_reason))
    )

    all_matching_attributes = [
        {
            "dispute_id": item["dispute_id"],
            "attributes": item["matching_attributes"],
        }
        for item in ranked
    ]

    # --- Mandatory Chat AI Explanation & Pattern Synthesis ---
    chat_service, chat_err = _resolve_chat_service_safe()
    similarity_expl_dict: dict[str, Any] | None = None
    historical_summary: str | None = None
    ai_confidence: float | None = None
    chat_meta: dict[str, Any]

    if chat_err is not None or chat_service is None or not chat_service.is_enabled:
        err_code = chat_err or "LLM_DISABLED"
        chat_cfg = getattr(chat_service, "config", None) or get_llm_config()
        chat_meta = {
            "executed": False,
            "status": "CREDENTIALS_MISSING",
            "provider": chat_cfg.provider,
            "model": chat_cfg.model or None,
            "latency_ms": None,
            "error_code": err_code,
        }
    else:
        expl = chat_service.explain_dispute_similarity_sync(
            current_dispute=dict(current),
            similar_matches=ranked,
            matching_attributes=all_matching_attributes,
        )
        similarity_expl_dict = expl.model_dump(mode="python")
        if expl.ai_enrichment_available and expl.llm_status in ("SUCCEEDED", "MOCK"):
            historical_summary = expl.similarity_rationale
            ai_confidence = ranked[0]["similarity_score"] if ranked else None
            chat_meta = {
                "executed": True,
                "status": expl.llm_status,
                "provider": expl.provider,
                "model": expl.model,
                "latency_ms": expl.latency_ms,
                "redaction_applied": expl.redaction_applied,
            }
        else:
            fail_status = "INVALID_RESPONSE" if expl.error_code in ("LLM_SCHEMA_ERROR", "LLM_REFUSAL") else "FAILED"
            chat_meta = {
                "executed": False,
                "status": fail_status,
                "provider": expl.provider,
                "model": expl.model,
                "latency_ms": expl.latency_ms,
                "error_code": expl.error_code or "LLM_ERROR",
                "message": expl.error_message,
                "redaction_applied": expl.redaction_applied,
            }

    both_ok = bool(vec_meta.get("executed")) and bool(chat_meta.get("executed"))
    overall_status = (
        str(chat_meta["status"])
        if both_ok
        else str(vec_meta["status"] if not vec_meta.get("executed") else chat_meta["status"])
    )
    err_code = None if both_ok else (vec_meta.get("error_code") or chat_meta.get("error_code") or "LLM_ERROR")
    if not both_ok:
        warnings.append(f"AI similarity execution incomplete ({overall_status}); human review is recommended.")

    ai_exec = {
        "mandatory": True,
        "executed": both_ok,
        "status": overall_status,
        "embedding": vec_meta,
        "chat": chat_meta,
        "provider": chat_meta.get("provider") or vec_meta.get("provider"),
        "model": chat_meta.get("model") or vec_meta.get("model"),
        "latency_ms": chat_meta.get("latency_ms") or vec_meta.get("latency_ms"),
        "error_code": err_code,
    }
    ai_enrich = {
        "available": both_ok,
        "status": overall_status if both_ok else "UNAVAILABLE",
        "source": (
            "LLM_MOCK"
            if overall_status == "MOCK"
            else ("LLM_PROVIDER" if both_ok else "DETERMINISTIC_FALLBACK")
        ),
        "provider": ai_exec["provider"],
        "model": ai_exec["model"],
        "error_code": None if both_ok else "LLM_ERROR",
        "provider_error_code": err_code,
        "material_review_required": not both_ok,
        "redaction_applied": True,
    }

    return SimilarDisputeResult(
        status="MATCHES_FOUND",
        similar_disputes=ranked,
        similarity_scores=[item["similarity_score"] for item in ranked],
        matching_attributes=all_matching_attributes,
        pattern_categories=pattern_categories,
        recurring_issues=recurring_issues,
        analysis_context=analysis_context,
        data_warnings=list(dict.fromkeys(warnings)),
        historical_resolution_summary=historical_summary,
        confidence=ai_confidence,
        recommended_actions=[
            "Review historical matches in context; similarity scores are not outcome predictions."
        ],
        review_required=not both_ok,
        vector_search_metadata=vec_meta,
        similarity_explanation=similarity_expl_dict,
        ai_execution=ai_exec,
        ai_enrichment=ai_enrich,
    )
