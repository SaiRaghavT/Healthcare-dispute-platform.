"""Pure, versioned A01 policies; no database, network or environment access."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import re
from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import NormalizedConcept


@dataclass(frozen=True)
class SelectionPolicy:
    identifier_systems: tuple[str, ...] = ()
    service_systems: tuple[str, ...] = (
        "http://www.ama-assn.org/go/cpt", "http://www.cms.gov/Medicare/Coding/HCPCSReleaseCodeSets",
        "https://www.cms.gov/Medicare/Coding/HCPCSReleaseCodeSets",
    )
    type_systems: tuple[str, ...] = ("http://terminology.hl7.org/CodeSystem/claim-type",)
    modifier_systems: tuple[str, ...] = ("http://www.ama-assn.org/go/cpt",)
    version: str = "a01-r4-v1"
    declared_fhir_release: str | None = None


# Server-owned connector configuration only. Never populated from claim contents.
CONNECTOR_POLICIES: dict[str, SelectionPolicy] = {}
# Principal UUID -> permitted connector namespaces. Deployment-owned, never read
# from request JSON. Human import users also require an explicit source binding.
AUTHORIZED_IMPORT_SOURCES: dict[str, frozenset[str]] = {}


def source_is_authorized(user_id, source_system, provider_id=None):
    from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import (
        configured_sources, ensure_configuration,
    )
    ensure_configuration()
    namespace = source_system.strip()
    if namespace not in AUTHORIZED_IMPORT_SOURCES.get(str(user_id), frozenset()):
        return False
    return provider_id is None or configured_sources().get(namespace) == provider_id


def parse_created(value):
    if value is None:
        return None, None, None
    if not isinstance(value, str):
        raise ValueError("created must be a FHIR dateTime string")
    if re.fullmatch(r"[0-9]{4}", value):
        date(int(value), 1, 1)
        return "year", None, None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        date.fromisoformat(value + "-01")
        return "month", None, None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return "day", date.fromisoformat(value), None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        raise ValueError("created timestamp requires seconds and a timezone offset")
    if value[17:19] == "60":
        raise ValueError("FHIR leap-second timestamps are not supported by this import profile")
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if abs(instant.utcoffset().total_seconds()) > 14 * 3600:
        raise ValueError("created timezone offset exceeds 14 hours")
    return "timestamp", instant.date(), instant


def select_concept(raw, systems):
    if raw is None:
        return None
    # These are internal outputs, never source assertions. In particular an
    # unsupported coding must not inherit a caller's SELECTED state.
    source = deepcopy(raw)
    source.pop("selected", None)
    source.pop("selection_status", None)
    result = NormalizedConcept.model_validate(source)
    candidates = [c for c in result.coding if c.system in systems and c.code and c.code.strip()]
    if candidates:
        rank = min(systems.index(c.system) for c in candidates)
        best = [c for c in candidates if systems.index(c.system) == rank]
        identities = {(c.system, c.version, c.code) for c in best}
        if len(identities) == 1:
            # Selection identity is independent of array order and display wording.
            result.selected = sorted(best, key=lambda c: (c.display or "", str(c.user_selected)))[0]
            result.selection_status = "SELECTED"
        else:
            result.selection_status = "AMBIGUOUS"
    return result


def select_identifier(identifiers, systems):
    uses = {"official": 0, "usual": 1, "secondary": 2, "temp": 3, "old": 4, None: 5}
    candidates = [i for i in identifiers if i.system in systems and i.value and i.value.strip()]
    if not candidates:
        return None, "UNSELECTED", "No eligible configured identifier namespace"
    rank = min((systems.index(i.system), uses.get(i.use, 6)) for i in candidates)
    best = [i for i in candidates if (systems.index(i.system), uses.get(i.use, 6)) == rank]
    if len({(i.system, i.value) for i in best}) != 1:
        return None, "AMBIGUOUS", "Distinct equally ranked business identifiers"
    return best[0], "SELECTED", "Configured namespace and identifier-use precedence"


def lossless_json(value):
    """Canonical object key order, exact Decimal numbers, no non-finite JSON."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite JSON number")
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + lossless_json(value[k]) for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(lossless_json(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def source_digest(value):
    return hashlib.sha256(lossless_json(value).encode()).hexdigest()


def parse_original_request(body):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON object key")
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError("Non-finite JSON number")
    envelope = json.loads(body, parse_float=Decimal, parse_constant=invalid_constant, object_pairs_hook=unique)
    if not isinstance(envelope, dict) or not isinstance(envelope.get("claim"), dict):
        raise ValueError("Expected a claim import envelope")
    return envelope


def capture_source_evidence(normalized, body):
    from datetime import timezone
    envelope = parse_original_request(body)
    if envelope.get("source_system", "").strip() != normalized.source_system or source_digest(envelope["claim"]) != source_digest(normalized.raw_source):
        raise ValueError("Original request does not match the normalized source")
    normalized.provenance.original_request_sha256 = hashlib.sha256(body).hexdigest()
    normalized.provenance.received_at = datetime.now(timezone.utc)
    return {"original_request": body.decode("utf-8"),
            "original_request_sha256": normalized.provenance.original_request_sha256,
            "original_claim_json": lossless_json(envelope["claim"]),
            "source_payload_sha256": source_digest(envelope["claim"]),
            "normalized_claim": normalized.model_dump(mode="json", exclude={"raw_source"})}


def validate_r4_profile(payload):
    """Strict independent-import profile. Legacy routes retain their profile."""
    issues = []
    def issue(code, path):
        issues.append({"code": code, "field": path, "message": code.replace("_", " ").lower()})
    for name in ("status", "type", "use", "patient", "created", "provider", "priority", "insurance"):
        if name not in payload:
            issue("MISSING_REQUIRED_R4_FIELD", name)
    if not re.fullmatch(r"[A-Za-z0-9\-.]{1,64}", payload.get("id", "")):
        issue("INVALID_FHIR_RESOURCE_ID", "id")
    if payload.get("status") != "active":
        issue("CLAIM_STATUS_NOT_REGISTRABLE", "status")
    if payload.get("use") != "claim":
        issue("CLAIM_USE_NOT_REGISTRABLE", "use")
    if len(payload.get("item", [])) > 1000:
        issue("TOO_MANY_SERVICE_LINES", "item")
    insurance = payload.get("insurance") or []
    if sum(i.get("focal") is True for i in insurance) != 1:
        issue("EXACTLY_ONE_FOCAL_INSURANCE_REQUIRED", "insurance")
    def walk(node, path=""):
        if isinstance(node, dict):
            if "selected" in node or "selection_status" in node:
                issue("SOURCE_CONTAINS_DERIVED_SELECTION", path)
            if node.get("modifierExtension"):
                issue("UNSUPPORTED_MODIFIER_EXTENSION", path + "/modifierExtension")
            if "detail" in node or "subDetail" in node:
                issue("UNSUPPORTED_GROUPED_SERVICE_LINES", path)
            for key, value in node.items():
                child = path + "/" + key
                if value is None:
                    issue("EXPLICIT_NULL_ELEMENT", child)
                elif value == [] or value == {} or (isinstance(value, str) and not value.strip()):
                    issue("EMPTY_SUPPLIED_ELEMENT", child)
                walk(value, child)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, path + "/" + str(index))
    walk(payload)
    return issues
