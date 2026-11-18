"""Versioned service-code mapping interface.

No approved taxonomy source is configured yet. Keep the mapping empty until an
authoritative code set and version are approved; never infer category by range.
"""

from dataclasses import dataclass
from typing import Literal

ServiceCategory = Literal[
    "SURGICAL", "DIAGNOSTIC", "EVALUATION_MANAGEMENT", "OTHER", "UNKNOWN"
]
TAXONOMY_VERSION = "unapproved-empty-v1"
TAXONOMY_SOURCE = "No approved CPT/HCPCS code-set source configured"

# Deliberately empty pending approval of a sourced, versioned mapping.
SERVICE_CODE_MAPPING: dict[str, ServiceCategory] = {}


@dataclass(frozen=True)
class ServiceCodeClassification:
    code: str | None
    category: ServiceCategory
    status: Literal["MISSING", "UNMAPPED", "UNSUPPORTED", "MAPPED"]
    taxonomy_version: str
    provenance: str


def classify_service_code(code: str | None) -> ServiceCodeClassification:
    cleaned = code.strip().upper() if code and code.strip() else None
    if cleaned is None:
        status = "MISSING"
    elif not (len(cleaned) == 5 and cleaned.isdigit()):
        status = "UNSUPPORTED"
    elif cleaned not in SERVICE_CODE_MAPPING:
        status = "UNMAPPED"
    else:
        status = "MAPPED"
    return ServiceCodeClassification(
        code=cleaned,
        category=SERVICE_CODE_MAPPING.get(cleaned, "UNKNOWN") if cleaned else "UNKNOWN",
        status=status,
        taxonomy_version=TAXONOMY_VERSION,
        provenance=TAXONOMY_SOURCE if status != "MAPPED" else f"{TAXONOMY_VERSION}:{cleaned}",
    )
