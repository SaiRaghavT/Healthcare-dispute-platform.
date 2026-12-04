"""Defense-in-depth PHI redaction, allowlisting, and tokenization for external LLM prompts.

Design principles:
1. Structured allowlisting first: only explicitly permitted analytical fields are
   serialized for external LLM calls. All direct patient/member/user identifiers
   are dropped by default rather than relying solely on a denylist.
2. Deterministic per-call ephemeral tokenization: linkage identifiers (claim IDs,
   providers, dispute/document IDs, exact calendar dates) are replaced with opaque
   session tokens ([CLAIM_REF_1], [PROVIDER_REF_1], [DATE_REF_1]) so cross-field
   comparisons remain meaningful without transmitting raw values.
3. Free-text scrubbing: regex patterns + known-value scrubbing remove SSNs, emails,
   phone/fax numbers, street addresses, ZIP codes, dates, MRNs/member/subscriber IDs,
   NPIs, and labeled personal names from narratives, drafts, and snippets.
4. Safe audit reporting: RedactionReport records only counts and category names,
   never raw or redacted PHI values.

NOTE: Technical redaction reduces exposure risk but does NOT substitute for a verified
HIPAA Business Associate Agreement (BAA). Do not transmit real patient information
until an approved healthcare data-processing arrangement and BAA have been verified.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import re
from typing import Any
from uuid import UUID


# --- Structured field allowlists per domain payload ---

_DISPUTE_ALLOWED_SCALARS = frozenset(
    {
        "amount",
        "billedAmount",
        "billed_amount",
        "allowedAmount",
        "allowed_amount",
        "paidAmount",
        "paid_amount",
        "adjustments",
        "adjustmentAmount",
        "adjustment_amount",
        "memberResponsibility",
        "member_responsibility",
        "claimType",
        "claim_type",
        "pos",
        "placeOfService",
        "place_of_service",
        "priority",
        "currentStage",
        "current_stage",
        "status",
        "historical_status",
        "claimReviewComplete",
    }
)

_DISPUTE_ALLOWED_TEXT = frozenset({"reason"})

_DISPUTE_ALLOWED_CODES = frozenset(
    {
        "diagnosisCodes",
        "diagnosis_codes",
        "procedureCodes",
        "procedure_codes",
        "carcCodes",
        "carc_codes",
        "rarcCodes",
        "rarc_codes",
    }
)

_TOKENIZED_ID_FIELDS: dict[str, str] = {
    "id": "DISPUTE_REF",
    "dispute_id": "DISPUTE_REF",
    "claimId": "CLAIM_REF",
    "claim_id": "CLAIM_REF",
    "provider": "PROVIDER_REF",
    "provider_id": "PROVIDER_REF",
    "provider_name": "PROVIDER_REF",
    "document_id": "DOC_REF",
}

_TOKENIZED_DATE_FIELDS = frozenset(
    {
        "serviceDate",
        "service_date",
        "receivedDate",
        "received_date",
        "deadline",
        "date",
        "date_of_service",
    }
)

_DIRECT_PHI_FIELDS = frozenset(
    {
        "member",
        "member_id",
        "memberid",
        "member_name",
        "patient",
        "patient_id",
        "patient_name",
        "subscriber",
        "subscriber_id",
        "subscriber_name",
        "beneficiary",
        "beneficiary_id",
        "dob",
        "date_of_birth",
        "birth_date",
        "ssn",
        "social_security_number",
        "email",
        "phone",
        "telephone",
        "fax",
        "address",
        "street",
        "city",
        "zip",
        "zip_code",
        "postal_code",
        "mrn",
        "medical_record_number",
        "account_number",
        "policy_number",
        "group_number",
        "assignedUser",
        "assigned_user",
        "auditHistory",
        "audit_history",
        "user",
        "user_name",
        "actor",
        "upload_sha256",
        "content_base64",
    }
)

_EXTRACTED_FIELDS_ALLOWED = (
    _DISPUTE_ALLOWED_SCALARS
    | _DISPUTE_ALLOWED_CODES
    | frozenset({"document_type"})
)

_DISCREPANCY_ALLOWED_SCALARS = frozenset(
    {
        "field",
        "field_name",
        "status",
        "reconciliation_status",
        "severity",
        "rule_id",
        "category",
    }
)

_DISCREPANCY_ALLOWED_VALUES = frozenset(
    {
        "dispute_value",
        "claim_value",
        "document_value",
        "document_candidates",
        "candidate_values",
    }
)

_EVIDENCE_ITEM_ALLOWED_SCALARS = frozenset(
    {
        "document_index",
        "document_type",
        "classification_status",
        "usability_status",
        "classification_confidence",
        "classification_method",
        "file_type",
        "page_count",
        "extraction_method",
    }
)

_FINDING_ALLOWED_SCALARS = frozenset(
    {
        "code",
        "source_agent",
        "status",
        "severity",
        "field",
        "field_name",
        "rule_id",
        "document_type",
        "finding_type",
        "kind",
        "concept",
        "category",
    }
)

_SIMILAR_MATCH_ALLOWED_SCALARS = frozenset(
    {
        "historical_status",
        "current_stage",
        "similarity_score",
        "source",
    }
)

_EVIDENCE_REF_ALLOWED_SCALARS = frozenset(
    {
        "source_agent",
        "document_type",
        "field_name",
        "page_number",
        "source_type",
    }
)

# --- Free-text regex patterns (applied after known-value scrubbing) ---

_SSN_PATTERN = re.compile(
    r"(?:\bSSN\s*[:#-]?\s*\d{3}[-\s]?\d{2}[-\s]?\d{4}\b|\b\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)
_EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_PHONE_PATTERN = re.compile(
    r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"
)
_URL_PATTERN = re.compile(r"\bhttps?://[^\s<>\"']+", re.IGNORECASE)
_IPV4_PATTERN = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
)
_LABELED_NAME_PATTERN = re.compile(
    r"(\b(?:patient|member|subscriber|insured|beneficiary|enrollee|claimant|dependent)"
    r"(?:\s+full)?\s*(?:name)?\s*[:#-]\s*)([^\r\n,;|]+)",
    re.IGNORECASE,
)
_SALUTATION_NAME_PATTERN = re.compile(
    r"(\b(?:Dear|Attn|Attention|Hello)\s+(?:Mr\.|Mrs\.|Ms\.|Miss|Mx\.|Dr\.)?\s*)"
    r"([A-Z][a-zA-Z'-]+(?:\s+[A-Z][a-zA-Z'-]+){0,3})(?=[,:\r\n])"
)
_LABELED_PHI_ID_PATTERN = re.compile(
    r"(\b(?:member|patient|subscriber|beneficiary|insured|policy|account|group|mrn|medical\s+record|health\s+plan|tax|tin|ein)"
    r"\s*(?:id|number|no\.?|#)?\s*[:#-]\s*)([A-Za-z0-9][A-Za-z0-9-]{2,32})\b",
    re.IGNORECASE,
)
_LABELED_CLAIM_ID_PATTERN = re.compile(
    r"(\b(?:claim|encounter|control|tracking)\s+(?:(?:id|number|no\.?|#)\s*[:#-]?\s*|[:#-]\s*)?)"
    r"([A-Za-z0-9][A-Za-z0-9-]*\d[A-Za-z0-9-]*)\b",
    re.IGNORECASE,
)
_LABELED_NPI_PATTERN = re.compile(
    r"(\b(?:(?:billing|rendering)\s+)?(?:provider\s+)?(?:NPI|National\s+Provider\s+Identifier)\s*[:#-]?\s*)(\d{10})\b",
    re.IGNORECASE,
)
_LABELED_DOB_PATTERN = re.compile(
    r"(\b(?:DOB|Date\s+of\s+Birth|Birth\s+Date)\s*[:#-]?\s*)"
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)
_ISO_DATE_PATTERN = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_US_DATE_PATTERN = re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/(?:\d{4}|\d{2})\b")
_NAMED_MONTH_DATE_PATTERN = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},?\s+\d{4}\b",
    re.IGNORECASE,
)
_STREET_ADDRESS_PATTERN = re.compile(
    r"\b\d{1,6}\s+[A-Za-z0-9.'-]+(?:\s+[A-Za-z0-9.'-]+){0,4}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|"
    r"Way|Parkway|Pkwy|Circle|Cir|Terrace|Ter|Place|Pl|Highway|Hwy)\.?"
    r"(?:\s+(?:Apt|Suite|Ste|Unit|#)\s*[A-Za-z0-9-]+)?\b",
    re.IGNORECASE,
)
_STATE_ZIP_PATTERN = re.compile(
    r"\b(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|"
    r"MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)"
    r"\s+\d{5}(?:-\d{4})?\b"
)
_LABELED_ZIP_PATTERN = re.compile(
    r"(\b(?:ZIP|Postal)\s*(?:Code)?\s*[:#-]?\s*)\d{5}(?:-\d{4})?\b",
    re.IGNORECASE,
)

_SAFE_EXTENSIONS = frozenset({".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg"})


@dataclass(frozen=True)
class RedactionReport:
    """Non-sensitive audit metadata summarizing PHI redaction actions."""

    redaction_count: int
    categories: tuple[str, ...]
    fields_dropped: tuple[str, ...]
    fields_tokenized: tuple[str, ...]


class PHIRedactionSession:
    """Per-call redaction & ephemeral tokenization context.

    Tokens are scoped strictly to one LLM request and never persisted or reused
    across requests.
    """

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}
        self._known_direct_phi: set[str] = set()
        self._known_tokenized_values: list[tuple[str, str]] = []
        self._redaction_count: int = 0
        self._categories: set[str] = set()
        self._fields_dropped: set[str] = set()
        self._fields_tokenized: set[str] = set()

    def _record(self, category: str, count: int = 1) -> None:
        if count > 0:
            self._redaction_count += count
            self._categories.add(category)

    def _tokenize(self, prefix: str, raw_value: Any, field_name: str | None = None) -> str:
        text = str(raw_value or "").strip()
        if not text:
            return ""
        normalized = text.casefold()
        key = (prefix, normalized)
        token = self._tokens.get(key)
        if token is None:
            next_num = self._counters.get(prefix, 0) + 1
            self._counters[prefix] = next_num
            token = f"[{prefix}_{next_num}]"
            self._tokens[key] = token
            if len(text) >= 3:
                self._known_tokenized_values.append((text, token))
        if field_name:
            self._fields_tokenized.add(field_name)
        self._record(prefix)
        return token

    def _register_direct_phi(self, value: Any, field_name: str) -> None:
        self._fields_dropped.add(field_name)
        self._record("DIRECT_PHI_FIELD")
        if isinstance(value, str):
            cleaned = value.strip()
            if len(cleaned) >= 3:
                self._known_direct_phi.add(cleaned)
        elif isinstance(value, Mapping):
            for nested_key, nested_val in value.items():
                self._register_direct_phi(nested_val, f"{field_name}.{nested_key}")
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                if isinstance(item, (str, Mapping)):
                    self._register_direct_phi(item, field_name)

    def register_context_identifiers(self, payload: Mapping[str, Any] | None) -> None:
        """Pre-register sensitive values from structured context so free-text scrubbing removes them too."""
        if not isinstance(payload, Mapping):
            return
        for key, value in payload.items():
            key_str = str(key)
            key_lower = key_str.casefold()
            if key_lower in _DIRECT_PHI_FIELDS:
                self._register_direct_phi(value, key_str)
            elif key_str in _TOKENIZED_ID_FIELDS and value not in (None, ""):
                self._tokenize(_TOKENIZED_ID_FIELDS[key_str], value, key_str)
            elif key_str in _TOKENIZED_DATE_FIELDS and value not in (None, ""):
                self._tokenize("DATE_REF", value, key_str)
            elif key_lower == "claim" and isinstance(value, Mapping):
                self.register_context_identifiers(value)

    def sanitize_filename(self, filename: str | None) -> str:
        """Replace potentially PHI-bearing filenames with an opaque document label."""
        if not isinstance(filename, str) or not filename.strip():
            return "document_unknown"
        ext = Path(filename).suffix.lower()
        safe_ext = ext if ext in _SAFE_EXTENSIONS else ".doc"
        token = self._tokenize("FILENAME_REF", filename.strip(), "filename")
        num = token.split("_")[-1].rstrip("]")
        return f"document_{num}{safe_ext}"

    def _safe_scalar(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (date, datetime)):
            return self._tokenize("DATE_REF", value.isoformat())
        if isinstance(value, UUID):
            return self._tokenize("ID_REF", str(value))
        if isinstance(value, str):
            return self.redact_free_text(value)
        return self.redact_free_text(str(value))

    def _safe_code_list(self, value: Any) -> list[str]:
        if isinstance(value, str):
            items = [item.strip().upper() for item in value.split(",") if item.strip()]
        elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
            items = [str(item).strip().upper() for item in value if str(item).strip()]
        else:
            return []
        # Keep only compact alphanumeric/dot healthcare code tokens (ICD-10, CPT, HCPCS, CARC, RARC)
        return [code for code in items if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,11}", code)]

    def redact_free_text(self, text: str | None) -> str:
        """Scrub direct PHI and known session identifiers from free-text strings."""
        if not isinstance(text, str) or not text:
            return ""
        redacted = text

        # 1. Scrub exact known direct PHI values registered from structured context
        for raw_phi in sorted(self._known_direct_phi, key=len, reverse=True):
            pattern = re.compile(re.escape(raw_phi), re.IGNORECASE)
            redacted, count = pattern.subn("[REDACTED_PHI]", redacted)
            self._record("KNOWN_DIRECT_PHI", count)

        # 2. Replace exact known tokenized values (claim ID, provider) with consistent tokens
        for raw_val, token in sorted(self._known_tokenized_values, key=lambda item: len(item[0]), reverse=True):
            if raw_val.startswith("[") and raw_val.endswith("]"):
                continue
            pattern = re.compile(re.escape(raw_val), re.IGNORECASE)
            redacted, count = pattern.subn(token, redacted)
            self._record("KNOWN_TOKENIZED_ID", count)

        # 3. Pattern-based redaction for HIPAA Safe Harbor identifier classes
        def _sub_simple(pattern: re.Pattern[str], replacement: str, category: str, value: str) -> str:
            new_val, count = pattern.subn(replacement, value)
            self._record(category, count)
            return new_val

        redacted = _sub_simple(_SSN_PATTERN, "[REDACTED_SSN]", "SSN", redacted)
        redacted = _sub_simple(_EMAIL_PATTERN, "[REDACTED_EMAIL]", "EMAIL", redacted)
        redacted = _sub_simple(_PHONE_PATTERN, "[REDACTED_PHONE]", "PHONE", redacted)
        redacted = _sub_simple(_URL_PATTERN, "[REDACTED_URL]", "URL", redacted)
        redacted = _sub_simple(_IPV4_PATTERN, "[REDACTED_IP]", "IP_ADDRESS", redacted)

        def _replace_labeled_name(match: re.Match[str]) -> str:
            self._record("PERSONAL_NAME")
            return f"{match.group(1)}[REDACTED_NAME]"

        redacted = _LABELED_NAME_PATTERN.sub(_replace_labeled_name, redacted)
        redacted = _SALUTATION_NAME_PATTERN.sub(_replace_labeled_name, redacted)

        def _replace_labeled_dob(match: re.Match[str]) -> str:
            self._record("DOB")
            return f"{match.group(1)}[REDACTED_DOB]"

        redacted = _LABELED_DOB_PATTERN.sub(_replace_labeled_dob, redacted)

        def _replace_labeled_claim_id(match: re.Match[str]) -> str:
            token = self._tokenize("CLAIM_REF", match.group(2))
            return f"{match.group(1)}{token}"

        redacted = _LABELED_CLAIM_ID_PATTERN.sub(_replace_labeled_claim_id, redacted)

        def _replace_labeled_phi_id(match: re.Match[str]) -> str:
            self._record("IDENTIFIER")
            return f"{match.group(1)}[REDACTED_ID]"

        redacted = _LABELED_PHI_ID_PATTERN.sub(_replace_labeled_phi_id, redacted)

        def _replace_labeled_npi(match: re.Match[str]) -> str:
            token = self._tokenize("PROVIDER_REF", match.group(2))
            return f"{match.group(1)}{token}"

        redacted = _LABELED_NPI_PATTERN.sub(_replace_labeled_npi, redacted)

        def _replace_date(match: re.Match[str]) -> str:
            return self._tokenize("DATE_REF", match.group(0))

        redacted = _ISO_DATE_PATTERN.sub(_replace_date, redacted)
        redacted = _US_DATE_PATTERN.sub(_replace_date, redacted)
        redacted = _NAMED_MONTH_DATE_PATTERN.sub(_replace_date, redacted)

        redacted = _sub_simple(_STREET_ADDRESS_PATTERN, "[REDACTED_ADDRESS]", "ADDRESS", redacted)

        def _replace_state_zip(match: re.Match[str]) -> str:
            self._record("ZIP_CODE")
            return f"{match.group(1)} [REDACTED_ZIP]"

        redacted = _STATE_ZIP_PATTERN.sub(_replace_state_zip, redacted)

        def _replace_labeled_zip(match: re.Match[str]) -> str:
            self._record("ZIP_CODE")
            return f"{match.group(1)}[REDACTED_ZIP]"

        redacted = _LABELED_ZIP_PATTERN.sub(_replace_labeled_zip, redacted)
        return redacted

    def redact_dispute(self, dispute: Mapping[str, Any] | None) -> dict[str, Any]:
        """Allowlist + tokenize a dispute dictionary before external LLM transmission."""
        if not isinstance(dispute, Mapping):
            return {}
        self.register_context_identifiers(dispute)
        result: dict[str, Any] = {}
        for key, value in dispute.items():
            key_str = str(key)
            key_lower = key_str.casefold()
            if key_lower in _DIRECT_PHI_FIELDS:
                self._fields_dropped.add(key_str)
                continue
            if key_str in _TOKENIZED_ID_FIELDS and value not in (None, ""):
                result[key_str] = self._tokenize(_TOKENIZED_ID_FIELDS[key_str], value, key_str)
            elif key_str in _TOKENIZED_DATE_FIELDS and value not in (None, ""):
                result[key_str] = self._tokenize("DATE_REF", value, key_str)
            elif key_str in _DISPUTE_ALLOWED_SCALARS and value not in (None, ""):
                result[key_str] = self._safe_scalar(value)
            elif key_str in _DISPUTE_ALLOWED_TEXT and isinstance(value, str) and value.strip():
                result[key_str] = self.redact_free_text(value)
            elif key_str in _DISPUTE_ALLOWED_CODES:
                codes = self._safe_code_list(value)
                if codes:
                    result[key_str] = codes
            elif key_str == "claim" and isinstance(value, Mapping):
                nested = self.redact_dispute(value)
                if nested:
                    result["claim"] = nested
            else:
                self._fields_dropped.add(key_str)
        return result

    def redact_extracted_fields(self, extracted_fields: Mapping[str, Any] | None) -> dict[str, Any]:
        """Allowlist + tokenize PY-02 extracted_fields dictionary."""
        if not isinstance(extracted_fields, Mapping):
            return {}
        self.register_context_identifiers(extracted_fields)
        result: dict[str, Any] = {}
        for key, value in extracted_fields.items():
            key_str = str(key)
            key_lower = key_str.casefold()
            if key_lower in _DIRECT_PHI_FIELDS:
                self._fields_dropped.add(key_str)
                continue
            if key_str in _TOKENIZED_ID_FIELDS and value not in (None, ""):
                result[key_str] = self._tokenize(_TOKENIZED_ID_FIELDS[key_str], value, key_str)
            elif key_str in _TOKENIZED_DATE_FIELDS and value not in (None, ""):
                result[key_str] = self._tokenize("DATE_REF", value, key_str)
            elif key_str in _DISPUTE_ALLOWED_CODES:
                codes = self._safe_code_list(value)
                if codes:
                    result[key_str] = codes
            elif key_str in _EXTRACTED_FIELDS_ALLOWED and value not in (None, ""):
                result[key_str] = self._safe_scalar(value)
            else:
                self._fields_dropped.add(key_str)
        return result

    def _redact_field_value(self, field_name: str | None, value: Any) -> Any:
        if value is None or value == "":
            return value
        canonical = str(field_name or "").strip().casefold()
        if canonical in _DIRECT_PHI_FIELDS:
            self._record("DIRECT_PHI_FIELD")
            return "[REDACTED_PHI]"
        if canonical in {"claim_id", "claimid"}:
            return self._tokenize("CLAIM_REF", value, field_name)
        if canonical in {"provider", "provider_id", "provider_name"}:
            return self._tokenize("PROVIDER_REF", value, field_name)
        if canonical in {"service_date", "servicedate", "received_date", "receiveddate", "deadline"}:
            return self._tokenize("DATE_REF", value, field_name)
        if isinstance(value, (list, tuple, set)):
            return [self._redact_field_value(field_name, item) for item in value]
        return self._safe_scalar(value)

    def redact_discrepancies(self, discrepancies: Sequence[Any] | None) -> list[dict[str, Any]]:
        """Allowlist + tokenize reconciliation discrepancies."""
        if not isinstance(discrepancies, Sequence) or isinstance(discrepancies, (str, bytes)):
            return []
        sanitized: list[dict[str, Any]] = []
        for item in discrepancies:
            if not isinstance(item, Mapping):
                continue
            field_name = item.get("field") or item.get("field_name")
            entry: dict[str, Any] = {}
            for key, value in item.items():
                key_str = str(key)
                if key_str in _DISCREPANCY_ALLOWED_SCALARS and value is not None:
                    entry[key_str] = self._safe_scalar(value)
                elif key_str in _DISCREPANCY_ALLOWED_VALUES and value is not None:
                    entry[key_str] = self._redact_field_value(str(field_name or ""), value)
                elif key_str == "explanation" and isinstance(value, str):
                    entry[key_str] = self.redact_free_text(value)
                elif key_str == "source_document" and isinstance(value, str):
                    entry[key_str] = self.sanitize_filename(value)
                else:
                    self._fields_dropped.add(key_str)
            if entry:
                sanitized.append(entry)
        return sanitized

    def redact_available_evidence(self, evidence_items: Sequence[Any] | None) -> list[Any]:
        """Allowlist + tokenize PY-09 available evidence summaries."""
        if not isinstance(evidence_items, Sequence) or isinstance(evidence_items, (str, bytes)):
            return []
        sanitized: list[Any] = []
        for item in evidence_items:
            if isinstance(item, str):
                sanitized.append(self.redact_free_text(item))
                continue
            if not isinstance(item, Mapping):
                continue
            entry: dict[str, Any] = {}
            for key, value in item.items():
                key_str = str(key)
                if key_str in _EVIDENCE_ITEM_ALLOWED_SCALARS and value is not None:
                    entry[key_str] = self._safe_scalar(value)
                elif key_str == "document_id" and value not in (None, ""):
                    entry["document_id"] = self._tokenize("DOC_REF", value, "document_id")
                elif key_str == "filename" and isinstance(value, str):
                    entry["filename"] = self.sanitize_filename(value)
                elif key_str == "extracted_fields" and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                    entry["extracted_fields"] = [
                        str(f) for f in value if str(f).casefold() not in _DIRECT_PHI_FIELDS
                    ]
                elif key_str == "extracted_values" and isinstance(value, Mapping):
                    entry["extracted_values"] = self.redact_extracted_fields(value)
                elif key_str in ("usability_reasons", "review_reasons", "validation_errors") and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                    entry[key_str] = [self.redact_free_text(str(msg)) for msg in value]
                else:
                    self._fields_dropped.add(key_str)
            if entry:
                sanitized.append(entry)
        return sanitized

    def redact_findings(self, findings: Sequence[Any] | None) -> list[dict[str, Any]]:
        """Allowlist + redact upstream findings, tone findings, or grammar findings."""
        if not isinstance(findings, Sequence) or isinstance(findings, (str, bytes)):
            return []
        sanitized: list[dict[str, Any]] = []
        for item in findings:
            if not isinstance(item, Mapping):
                continue
            entry: dict[str, Any] = {}
            field_name = item.get("field") or item.get("field_name")
            for key, value in item.items():
                key_str = str(key)
                if key_str in _FINDING_ALLOWED_SCALARS and value is not None:
                    entry[key_str] = self._safe_scalar(value)
                elif key_str in ("message", "explanation", "description", "phrase", "word", "suggestion") and isinstance(value, str):
                    entry[key_str] = self.redact_free_text(value)
                elif key_str in ("dispute_value", "claim_value", "document_value") and value is not None:
                    entry[key_str] = self._redact_field_value(str(field_name or ""), value)
                elif key_str == "filename" and isinstance(value, str):
                    entry[key_str] = self.sanitize_filename(value)
                elif key_str == "document_id" and value not in (None, ""):
                    entry[key_str] = self._tokenize("DOC_REF", value, "document_id")
                else:
                    self._fields_dropped.add(key_str)
            if entry:
                sanitized.append(entry)
        return sanitized

    def redact_evidence_references(self, references: Sequence[Any] | None) -> list[dict[str, Any]]:
        """Allowlist + redact PY-10 evidence source references."""
        if not isinstance(references, Sequence) or isinstance(references, (str, bytes)):
            return []
        sanitized: list[dict[str, Any]] = []
        for item in references:
            if not isinstance(item, Mapping):
                continue
            field_name = item.get("field_name")
            entry: dict[str, Any] = {}
            for key, value in item.items():
                key_str = str(key)
                if key_str in _EVIDENCE_REF_ALLOWED_SCALARS and value is not None:
                    entry[key_str] = self._safe_scalar(value)
                elif key_str == "filename" and isinstance(value, str):
                    entry["filename"] = self.sanitize_filename(value)
                elif key_str == "document_id" and value not in (None, ""):
                    entry["document_id"] = self._tokenize("DOC_REF", value, "document_id")
                elif key_str in ("evidence", "source_snippet", "snippet") and isinstance(value, str):
                    entry[key_str] = self.redact_free_text(value)
                elif key_str == "value" and value is not None:
                    entry["value"] = self._redact_field_value(str(field_name or ""), value)
                else:
                    self._fields_dropped.add(key_str)
            if entry:
                sanitized.append(entry)
        return sanitized

    def redact_similar_matches(self, matches: Sequence[Any] | None) -> list[dict[str, Any]]:
        """Allowlist + tokenize PY-14 similar historical disputes."""
        if not isinstance(matches, Sequence) or isinstance(matches, (str, bytes)):
            return []
        sanitized: list[dict[str, Any]] = []
        for item in matches:
            if not isinstance(item, Mapping):
                continue
            entry: dict[str, Any] = {}
            for key, value in item.items():
                key_str = str(key)
                if key_str in ("dispute_id", "id") and value not in (None, ""):
                    entry["dispute_id"] = self._tokenize("DISPUTE_REF", value, key_str)
                elif key_str in _SIMILAR_MATCH_ALLOWED_SCALARS and value is not None:
                    entry[key_str] = self._safe_scalar(value)
                elif key_str == "explanation" and isinstance(value, str):
                    entry["explanation"] = self.redact_free_text(value)
                elif key_str == "matching_attributes" and isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                    entry["matching_attributes"] = [
                        {
                            "attribute": self._safe_scalar(attr.get("attribute")),
                            "similarity": attr.get("similarity"),
                        }
                        for attr in value
                        if isinstance(attr, Mapping)
                    ]
                else:
                    self._fields_dropped.add(key_str)
            if entry:
                sanitized.append(entry)
        return sanitized

    def redact_matching_attributes(self, attributes: Sequence[Any] | None) -> list[dict[str, Any]]:
        """Allowlist + tokenize PY-14 matching attributes list."""
        if not isinstance(attributes, Sequence) or isinstance(attributes, (str, bytes)):
            return []
        sanitized: list[dict[str, Any]] = []
        for item in attributes:
            if not isinstance(item, Mapping):
                continue
            entry: dict[str, Any] = {}
            if item.get("dispute_id") not in (None, ""):
                entry["dispute_id"] = self._tokenize("DISPUTE_REF", item["dispute_id"], "dispute_id")
            attrs = item.get("attributes")
            if isinstance(attrs, Sequence) and not isinstance(attrs, (str, bytes)):
                entry["attributes"] = [
                    {
                        "attribute": self._safe_scalar(attr.get("attribute")),
                        "similarity": attr.get("similarity"),
                    }
                    for attr in attrs
                    if isinstance(attr, Mapping)
                ]
            if entry:
                sanitized.append(entry)
        return sanitized

    def detokenize_text(self, text: str | None) -> str:
        """Restore ephemeral per-call tokens in server-side structured AI outputs."""
        if not isinstance(text, str) or not text:
            return ""
        restored = text
        for raw_val, token in sorted(
            self._known_tokenized_values,
            key=lambda item: len(item[1]),
            reverse=True,
        ):
            if token in restored:
                restored = restored.replace(token, raw_val)
        return restored

    def detokenize_list(self, items: Sequence[str] | None) -> list[str]:
        """Restore ephemeral session tokens across a sequence of strings."""
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            return []
        return [self.detokenize_text(str(item)) for item in items]

    def serialize(self, data: Any) -> str:
        """Deterministically serialize already-redacted structured data as compact JSON."""
        return json.dumps(data, sort_keys=True, ensure_ascii=True, default=str)

    def report(self) -> RedactionReport:
        """Return non-sensitive summary of redaction actions taken in this session."""
        return RedactionReport(
            redaction_count=self._redaction_count,
            categories=tuple(sorted(self._categories)),
            fields_dropped=tuple(sorted(self._fields_dropped)),
            fields_tokenized=tuple(sorted(self._fields_tokenized)),
        )
