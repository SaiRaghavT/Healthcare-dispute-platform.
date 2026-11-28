"""Hospital/EHR import → A01 receipt → registration → database-only A02.

FHIR normalization/validation and A02 calculators are reused. Dispute creation and
external-system connections are deliberately outside these operations. A caller
must authorize the exact provider tenant before invoking any method here.
"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, text

from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import validate_claim_business_rules
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_reference_directory, build_saved_intake_reference_directory,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references
from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import detect_duplicate_candidates
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_intake_service import determine_intake_status
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import persist_claim_intake
from backend.app.modules.provider_preidr.schemas.api import NormalizedClaimResponse
from backend.app.modules.provider_preidr.schemas.validation import BusinessValidationResult, ReferenceIssue
from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import source_digest, parse_original_request, lossless_json
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    record_business_audit_event, BusinessAuditEventType as Event,
    BusinessAuditResourceType as Resource, BusinessAuditOutcome as Outcome,
)

def __getattr__(name):
    """Resolve legacy analysis imports without loading the A02 agent during intake."""
    if name in {"RemittanceRequired", "analyze_registered_claim", "compute_canonical_analysis"}:
        from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service

        return getattr(canonical_analysis_service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class RegistrationConflict(ValueError):
    pass


def payload_digest(payload):
    return source_digest(payload)


def _validate(db, payload, source_system, provider_id, *, strict_r4=True):
    from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import ensure_configuration
    ensure_configuration()
    if not source_system.strip():
        raise ValueError("The external source system is required.")
    normalized = normalize_fhir_claim(payload, source_system.strip(), strict_r4=strict_r4)
    business = validate_claim_business_rules(normalized)
    references = validate_claim_references(normalized, build_reference_directory(db, normalized))
    # Never assign an unresolved or different provider's claim to this tenant.
    if references.provider_organization_id not in (None, provider_id):
        raise ValueError("The source provider must resolve to the authorized provider organization.")
    return normalized, business, references


def _is_generated_metro_export(payload, source_system):
    metadata = payload.get("sourceMetadata") if isinstance(payload, dict) else None
    return (
        source_system == "METRO_HOSPITAL_BILLING"
        and isinstance(metadata, dict)
        and metadata.get("sourceSystem") == source_system
        and metadata.get("recordGeneration") == "generated_test_dataset"
    )


def _normalize_saved_intake(payload, source_system, *, strict_r4=False):
    """Map the generated Metro billing export at the saved-source boundary."""
    if strict_r4 or not _is_generated_metro_export(payload, source_system):
        return normalize_fhir_claim(payload, source_system, strict_r4=strict_r4)

    mapped = deepcopy(payload)
    claim_type = mapped.get("type")
    if isinstance(claim_type, str) and claim_type in {"INSTITUTIONAL", "PROFESSIONAL"}:
        mapped["type"] = {"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/claim-type",
            "code": claim_type.lower(),
        }]}
    items = mapped.get("item")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            if type(item.get("quantity")) in (int, float, Decimal):
                item["quantity"] = {"value": item["quantity"]}
            for source, target in (("unitPrice", "unitPrice"), ("netAmount", "net")):
                amount = item.get(source)
                if type(amount) in (int, float, Decimal) and (source == target or target not in item):
                    item[target] = {"value": amount}
                    if "currency" in item:
                        item[target]["currency"] = item["currency"]
            if "productOrService" not in item and "serviceCode" in item:
                coding = {"code": item["serviceCode"]}
                if "serviceCodeSystem" in item:
                    coding["system"] = item["serviceCodeSystem"]
                if "description" in item:
                    coding["display"] = item["description"]
                item["productOrService"] = {"coding": [coding]}
            if "serviceDate" in item and "servicedPeriod" not in item:
                item.setdefault("servicedDate", item["serviceDate"])
    normalized = normalize_fhir_claim(mapped, source_system)
    return normalized.model_copy(update={"raw_source": deepcopy(payload)})


def _duplicates(db, normalized, provider_id, exclude_intake_id=None, *, preview_warnings=None):
    statement = select(ClaimIntake).where(ClaimIntake.provider_organization_id == provider_id)
    if exclude_intake_id is not None:
        statement = statement.where(ClaimIntake.intake_id != exclude_intake_id)
    existing = []
    unreadable_receipts = 0
    for intake in db.scalars(statement).all():
        # An attempted replay/duplicate must not poison the pending original.
        if intake.intake_status in {"DUPLICATE_REVIEW", "REJECTED", "RETURNED_FOR_CORRECTION"}:
            continue
        # Registered receipts remain in this set, making duplicate checks work
        # before and after canonical registration without scanning other tenants.
        proof = (intake.validation_result or {}).get("_a01_source")
        try:
            if proof:
                from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
                original = _original_source(intake)
                existing.append(NormalizedClaim.model_validate({**proof["normalized_claim"], "raw_source": original}))
            else:
                existing.append(_normalize_saved_intake(intake.raw_source, intake.source_system))
        except ValidationError:
            if preview_warnings is None:
                raise
            unreadable_receipts += 1
    if unreadable_receipts:
        preview_warnings.append(ReferenceIssue(
            code="DUPLICATE_CHECK_INCOMPLETE",
            field="duplicate_detection",
            message=f"{unreadable_receipts} existing receipts could not be compared because their source format is invalid.",
        ))
    return detect_duplicate_candidates(normalized, existing)


def _original_source(intake):
    proof = (intake.validation_result or {}).get("_a01_source")
    if not proof:
        return intake.raw_source
    body = proof.get("original_request")
    if body is not None:
        if hashlib.sha256(body.encode("utf-8")).hexdigest() != proof["original_request_sha256"]:
            raise RegistrationConflict("Original request integrity check failed")
        envelope = parse_original_request(body)
        if envelope.get("source_system", "").strip() != intake.source_system:
            raise RegistrationConflict("Original source namespace mismatch")
        original = envelope["claim"]
    else:
        original = json.loads(proof["original_claim_json"], parse_float=Decimal)
    if source_digest(original) != proof["source_payload_sha256"]:
        raise RegistrationConflict("Original claim integrity check failed")
    return original


def preview_intake_validation(db, *, intake_id, provider_id):
    """Evaluate the stored source with A01 without importing or updating it."""
    intake = _load_intake(db, intake_id, provider_id)
    result, _ = _evaluate_saved_intake(db, intake, provider_id)
    return result


def _load_intake(db, intake_id, provider_id, *, lock=False):
    statement = select(ClaimIntake).where(
        ClaimIntake.intake_id == intake_id,
        ClaimIntake.provider_organization_id == provider_id,
    )
    intake = db.scalar(statement.with_for_update() if lock else statement)
    if intake is None:
        raise LookupError("Claim intake not found.")
    return intake


def _evaluate_saved_intake(db, intake, provider_id):
    from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import ensure_configuration

    payload = _original_source(intake)
    if not isinstance(payload, dict):
        raise RegistrationConflict("The original claim source is unavailable.")
    ensure_configuration()
    proof = (intake.validation_result or {}).get("_a01_source") or {}
    provenance = (proof.get("normalized_claim") or {}).get("provenance") or {}
    strict_r4 = provenance.get("import_profile") == "R4_A01_V1"
    result = {
        "intake_id": intake.intake_id,
        "intake_status": intake.intake_status,
        "validation_profile": "R4_A01_V1" if strict_r4 else "legacy-compatible",
    }
    try:
        normalized = _normalize_saved_intake(payload, intake.source_system, strict_r4=strict_r4)
    except ValidationError as exc:
        errors = [
            ReferenceIssue(
                code="MISSING_REQUIRED_FIELD" if issue["type"] == "missing" else "INVALID_SOURCE_FORMAT",
                field=".".join(map(str, issue["loc"])) or "claim",
                message="Required field is missing." if issue["type"] == "missing" else issue["msg"],
            )
            for issue in exc.errors(include_url=False, include_context=False, include_input=False)
        ]
        return {
            **result, "validation_status": "VALIDATION_FAILED",
            "business_validation": BusinessValidationResult(is_valid=False, errors=errors),
        }, None

    business = validate_claim_business_rules(normalized)
    directory = (
        build_saved_intake_reference_directory(db, normalized, intake)
        if not strict_r4 and _is_generated_metro_export(payload, intake.source_system)
        else build_reference_directory(db, normalized)
    )
    references = validate_claim_references(normalized, directory)
    if references.provider_organization_id not in (None, provider_id):
        raise RegistrationConflict("The claim source resolves to a different provider organization.")
    duplicates = _duplicates(
        db, normalized, provider_id, exclude_intake_id=intake.intake_id, preview_warnings=business.warnings,
    )
    return {
        **result,
        "validation_status": determine_intake_status(business, references, duplicates),
        "business_validation": business,
        "reference_validation": references,
        "duplicate_detection": duplicates,
        "normalized_claim": NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})),
    }, normalized


def review_state(intake):
    is_exception = intake.intake_status in {"VALIDATION_FAILED", "REFERENCE_FAILED", "DUPLICATE_REVIEW"}
    return {
        "can_validate": (is_exception or intake.intake_status in {"RECEIVED", "PENDING_REVIEW"})
        and intake.linked_dispute_claim_id is None,
        "is_exception": is_exception,
    }


def validation_findings(business, references=None):
    errors = [*business.errors, *(references.errors if references else [])]
    required = [issue for issue in errors if issue.code.startswith("MISSING_") or issue.code.endswith("_REQUIRED")]
    formats = [issue for issue in errors if issue not in required and issue.code.startswith("INVALID_")]
    return {
        "required": required, "format": formats,
        "other": [issue for issue in errors if issue not in required and issue not in formats],
        "warnings": [*business.warnings, *(references.warnings if references else [])],
    }


def _duplicate_check_incomplete(business):
    return any(issue.code == "DUPLICATE_CHECK_INCOMPLETE" for issue in business.warnings)


def _validation_fingerprint(intake, result):
    if result["validation_status"] != "PENDING_REVIEW" or _duplicate_check_incomplete(result["business_validation"]):
        return None
    return payload_digest({
        "source": payload_digest(_original_source(intake)),
        "claim": result["normalized_claim"].model_dump(mode="json"),
        "references": result["reference_validation"].model_dump(mode="json"),
    })


def validate_and_save_intake(db, *, intake_id, provider_id, user_id):
    """Persist A01 findings under provider lock; automatically canonicalize when clean."""
    try:
        _lock_provider_intake(db, provider_id)
        intake = _load_intake(db, intake_id, provider_id, lock=True)
        if not review_state(intake)["can_validate"]:
            raise RegistrationConflict("This receipt cannot be revalidated in its current review state.")
        result, normalized = _evaluate_saved_intake(db, intake, provider_id)
        existing = db.scalar(select(CanonicalClaim).where(
            CanonicalClaim.intake_id == intake_id, CanonicalClaim.provider_organization_id == provider_id,
        ))
        if existing is not None:
            raise RegistrationConflict("This receipt has already completed A01 processing.")
        data = dict(intake.validation_result or {})
        workflow = dict(data.get("_a01_workflow") or {})
        workflow.pop("review", None)
        fingerprint = _validation_fingerprint(intake, result)
        workflow["validation_fingerprint"] = fingerprint
        workflow["validation_history"] = [
            *workflow.get("validation_history", []),
            {"status": result["validation_status"], "fingerprint": fingerprint,
             "actor": str(user_id), "evaluated_at": datetime.now(timezone.utc).isoformat()},
        ]
        workflow["validation_profile"] = result["validation_profile"]
        for key in ("business_validation", "reference_validation", "normalized_claim"):
            value = result.get(key)
            data[key] = value.model_dump(mode="json") if value is not None else None
        data["_a01_workflow"] = workflow
        intake.validation_result = data
        duplicates = result.get("duplicate_detection")
        intake.duplicate_result = duplicates.model_dump(mode="json") if duplicates is not None else None

        if fingerprint:
            canonical = _persist_registration(
                db, intake=intake, provider_id=provider_id, user_id=user_id,
                normalized=normalized, references=result["reference_validation"],
                original=_original_source(intake), request=None,
            )
            result["canonical_claim_id"] = canonical.canonical_claim_id
            result["validation_status"] = "APPROVED"
            intake.intake_status = "APPROVED"
        else:
            if result["validation_status"] == "PENDING_REVIEW":
                result["validation_status"] = "DUPLICATE_REVIEW"
            intake.intake_status = result["validation_status"]
        workflow["validation_history"][-1]["status"] = result["validation_status"]
        intake.validation_result = {**(intake.validation_result or {}), "_a01_workflow": workflow}
        result["intake_status"] = intake.intake_status

        result.update(review=review_state(intake))
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def import_external_claim(db, *, provider_id, user_id, source_system, payload, request=None,
                          original_body=None, strict_r4=True):
    normalized, business, references = (
        _validate(db, payload, source_system, provider_id) if strict_r4
        else _validate(db, payload, source_system, provider_id, strict_r4=False)
    )
    _lock_provider_intake(db, provider_id)
    same_source = db.scalars(select(ClaimIntake).where(
        ClaimIntake.provider_organization_id == provider_id,
        ClaimIntake.source_system == source_system.strip(),
        ClaimIntake.source_claim_id == normalized.source_claim_id,
    ).order_by(ClaimIntake.claim_received_date, ClaimIntake.intake_id)).all()
    for previous in same_source:
        if previous.source_system != source_system.strip() or previous.source_claim_id != normalized.source_claim_id:
            continue
        if source_digest(_original_source(previous)) == source_digest(payload):
            return previous
    duplicates = _duplicates(db, normalized, provider_id, preview_warnings=business.warnings)
    status = determine_intake_status(business, references, duplicates)
    if original_body is not None:
        captured = parse_original_request(original_body)
        if captured.get("source_system", "").strip() != source_system.strip() or source_digest(captured["claim"]) != source_digest(payload):
            raise ValueError("Captured source does not match import")
        normalized.provenance.original_request_sha256 = hashlib.sha256(original_body).hexdigest()
    normalized.provenance.received_at = datetime.now(timezone.utc)
    if status == "PENDING_REVIEW":
        status = ("DUPLICATE_REVIEW" if _duplicate_check_incomplete(business) else "APPROVED")
    try:
        intake = persist_claim_intake(
            db, normalized, references if references.provider_organization_id is not None else
            references.model_copy(update={"provider_organization_id": provider_id}),
            {"business_validation": business.model_dump(mode="json"),
             "reference_validation": references.model_dump(mode="json"),
             "normalized_claim": NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})).model_dump(mode="json"),
             "_a01_workflow": {"validation_profile": normalized.provenance.import_profile,
                 "validation_history": [{"status": status, "actor": str(user_id),
                     "evaluated_at": datetime.now(timezone.utc).isoformat()}]},
             "_a01_source": {
                 "original_request": original_body.decode("utf-8") if original_body is not None else None,
                 "original_request_sha256": normalized.provenance.original_request_sha256,
                 "original_claim_json": lossless_json(payload),
                 "source_payload_sha256": source_digest(payload),
                 "normalized_claim": normalized.model_dump(mode="json", exclude={"raw_source"}),
             }},
            duplicates.model_dump(mode="json"),
            status,
            commit=False,
            preserve_source=True,
        )
        record_business_audit_event(
            db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A01_CLAIM_IMPORTED, resource_type=Resource.STAGED_CLAIM,
            resource_id=intake.intake_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"source_type": "STAGED"}, request=request,
        )
        if status == "APPROVED":
            _persist_registration(
                db, intake=intake, provider_id=provider_id, user_id=user_id,
                normalized=normalized, references=references, original=payload,
                request=request,
            )
        db.commit()
        return intake
    except Exception:
        db.rollback()
        raise


def _persist_registration(db, *, intake, provider_id, user_id, normalized, references,
                          original, request, comments=None, previous=None):
    """Persist a validated registration under the caller's provider transaction."""
    proof = (intake.validation_result or {}).get("_a01_source")
    if proof:
        from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import SourceProvenance

        captured = dict(proof["normalized_claim"])
        fresh = normalized.model_dump(mode="json", exclude={"raw_source"})
        provenance = captured.pop("provenance")
        current = fresh.pop("provenance")
        if captured != fresh or any(
            provenance.get(key) != current.get(key)
            for key in ("schema_version", "mapper_version", "policy_version", "declared_fhir_release")
        ):
            raise RegistrationConflict("The saved source mapping has changed. Submit a corrected source for review.")
        normalized = normalized.model_copy(update={"provenance": SourceProvenance.model_validate(provenance)})
    canonical = CanonicalClaim(
        canonical_claim_id=uuid4(), intake_id=intake.intake_id,
        provider_organization_id=provider_id, registered_by_user_id=user_id,
        source_system=normalized.source_system, source_claim_id=normalized.source_claim_id,
        source_payload_sha256=payload_digest(original),
        registration_comment=(comments.strip() or None) if comments else None,
        normalized_claim={
            **NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})).model_dump(mode="json"),
            "provider_organization_id": str(provider_id),
            "payer_organization_id": str(references.payer_organization_id) if references.payer_organization_id else None,
            "patient_id": str(references.patient_id) if references.patient_id else None,
        },
        registration_version=previous.registration_version + 1 if previous is not None else 1,
        supersedes_canonical_claim_id=previous.canonical_claim_id if previous is not None else None,
    )
    from contextlib import nullcontext
    nested = db.begin_nested() if hasattr(db, "begin_nested") else nullcontext()
    if not hasattr(nested, "__enter__"):
        nested = nullcontext()
    with nested:
        data = dict(intake.validation_result or {})
        if not data.get("_a01_source"):
            target = getattr(intake, "target_dispute_id", None)
            data["_a01_source"] = {
                "original_claim_json": lossless_json(original),
                "source_payload_sha256": source_digest(original),
                "normalized_claim": normalized.model_dump(mode="json", exclude={"raw_source"}),
            }
            if target is not None:
                data["_a01_workflow"] = {**(data.get("_a01_workflow") or {}), "target_dispute_id": str(target)}
            intake.validation_result = data
        db.add(canonical)
        intake.intake_status = "APPROVED"
        db.flush()
        record_business_audit_event(
            db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A01_CLAIM_REGISTERED, resource_type=Resource.CANONICAL_CLAIM,
            resource_id=canonical.canonical_claim_id, request_id=None,
            outcome=Outcome.SUCCESS,
            metadata={"canonical_claim_id": canonical.canonical_claim_id,
                      "automatic_registration": previous is None},
            request=request,
        )
    return canonical


def _lock_provider_intake(db, provider_id):
    """Serialize A01 duplicate decisions/registration across one provider tenant."""
    isolation = db.execute(text("SELECT current_setting('transaction_isolation')")).scalar_one()
    if isinstance(isolation, str) and isolation.lower() != "read committed":
        raise RegistrationConflict("A01 duplicate serialization requires READ COMMITTED")
    key = int.from_bytes(hashlib.sha256(f"a01-intake:{provider_id}".encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def link_registered_claim_to_dispute(db, *, canonical_claim_id, provider_id, dispute_id, user_id, reason, request=None):
    """Explicit later human decision; ordinary registration/A02/A03 never call it.

    Reuse the existing intake composite foreign key and append-only approval
    history. No independent claim or analysis snapshot is rewritten.
    """
    from types import SimpleNamespace
    from uuid import UUID
    from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.dispute_claim_persistence import persist_dispute_claim, validate_provider_dispute
    try:
        if not reason.strip():
            raise RegistrationConflict("An explicit human linkage reason is required")
        canonical = db.scalar(select(CanonicalClaim).where(CanonicalClaim.canonical_claim_id == canonical_claim_id,
            CanonicalClaim.provider_organization_id == provider_id))
        if canonical is None:
            raise LookupError("Registered claim not found")
        intake = db.scalar(select(ClaimIntake).where(ClaimIntake.intake_id == canonical.intake_id,
            ClaimIntake.provider_organization_id == provider_id).with_for_update())
        if intake is None or intake.intake_status not in ("APPROVED", "REGISTERED"):
            raise RegistrationConflict("Only a registered canonical claim can be linked")
        data = canonical.normalized_claim
        references = SimpleNamespace(provider_organization_id=provider_id,
            payer_organization_id=UUID(data["payer_organization_id"]), patient_id=UUID(data["patient_id"]))
        dispute = validate_provider_dispute(db, dispute_id, references)
        if dispute["opposing_organization_id"] != references.payer_organization_id:
            raise RegistrationConflict("The dispute must explicitly identify this claim's payer")
        if intake.linked_dispute_claim_id is not None:
            if intake.linked_dispute_id != dispute_id:
                raise RegistrationConflict("A claim cannot silently be relinked to another dispute")
            return {"canonical_claim_id": canonical_claim_id, "dispute_id": dispute_id,
                "dispute_claim_id": intake.linked_dispute_claim_id, "idempotent": True}
        proof = (intake.validation_result or {}).get("_a01_source")
        if not proof:
            raise RegistrationConflict("Original registered source provenance is required")
        normalized = NormalizedClaim.model_validate({**proof["normalized_claim"], "raw_source": _original_source(intake)})
        expected = {**NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})).model_dump(mode="json"),
            "provider_organization_id": str(provider_id), "payer_organization_id": str(references.payer_organization_id),
            "patient_id": str(references.patient_id)}
        if expected != data:
            raise RegistrationConflict("The registered claim and source proof do not match")
        legacy_id = persist_dispute_claim(db, dispute_id, normalized, references)
        intake.linked_dispute_id = dispute_id
        intake.linked_dispute_claim_id = legacy_id
        record_business_audit_event(db, user_id=user_id, organization_id=provider_id,
            event_type=Event.CANONICAL_CLAIM_DISPUTE_LINKED, resource_type=Resource.CANONICAL_CLAIM,
            resource_id=canonical_claim_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"dispute_id": dispute_id, "dispute_claim_id": legacy_id}, request=request)
        db.commit()
        return {"canonical_claim_id": canonical_claim_id, "dispute_id": dispute_id,
            "dispute_claim_id": legacy_id, "idempotent": False}
    except Exception:
        db.rollback()
        raise


def resolve_duplicate_review(db, *, intake_id, provider_id, user_id, decision, reason, request=None,
                             expected_previous_claim_id=None):
    """Resolve review explicitly; never overwrite a registration or auto-merge."""
    if decision not in {"REJECT", "RETURN_FOR_CORRECTION", "ACCEPT_REVISION"} or not reason.strip():
        raise ValueError("An explicit supported decision and review reason are required")
    if (decision == "ACCEPT_REVISION") != (expected_previous_claim_id is not None):
        raise RegistrationConflict("Revision review requires the exact previous canonical claim ID.")
    try:
        _lock_provider_intake(db, provider_id)
        intake = db.scalar(select(ClaimIntake).where(ClaimIntake.intake_id == intake_id,
            ClaimIntake.provider_organization_id == provider_id).with_for_update())
        if intake is None:
            raise LookupError("Claim intake not found")
        if not review_state(intake)["is_exception"] or intake.linked_dispute_claim_id:
            raise RegistrationConflict("Only unlinked exception receipts can use this decision.")
        if decision == "ACCEPT_REVISION":
            if intake.intake_status != "DUPLICATE_REVIEW":
                raise RegistrationConflict("Only a duplicate-review receipt can be accepted as a revision.")
            previous = db.scalar(select(CanonicalClaim).where(
                CanonicalClaim.provider_organization_id == provider_id,
                CanonicalClaim.source_system == intake.source_system,
                CanonicalClaim.source_claim_id == intake.source_claim_id,
            ).order_by(CanonicalClaim.registration_version.desc()).limit(1))
            if previous is None or previous.canonical_claim_id != expected_previous_claim_id:
                raise RegistrationConflict("The expected previous claim is stale or belongs to another source.")
            original = _original_source(intake)
            result, normalized = _evaluate_saved_intake(db, intake, provider_id)
            duplicates = result.get("duplicate_detection")
            if (
                result["validation_status"] != "DUPLICATE_REVIEW"
                or _duplicate_check_incomplete(result["business_validation"])
                or not normalized.provenance.resource_version
                or normalized.provenance.resource_version == previous.resource_version
                or not duplicates.candidates
                or any(candidate.match_type != "RESOURCE_REVISION" or
                       candidate.existing_claim_id != normalized.source_claim_id for candidate in duplicates.candidates)
            ):
                raise RegistrationConflict("Only a validated source revision without other duplicate conflicts can be accepted.")
            _persist_registration(db, intake=intake, provider_id=provider_id, user_id=user_id,
                                  normalized=normalized, references=result["reference_validation"],
                                  original=original, request=request, comments=reason, previous=previous)
        else:
            intake.intake_status = "REJECTED" if decision == "REJECT" else "RETURNED_FOR_CORRECTION"
        validation = dict(intake.validation_result or {})
        if decision == "ACCEPT_REVISION":
            for key in ("business_validation", "reference_validation", "normalized_claim"):
                validation[key] = result[key].model_dump(mode="json")
            intake.duplicate_result = duplicates.model_dump(mode="json")
            workflow = dict(validation.get("_a01_workflow") or {})
            workflow["validation_profile"] = result["validation_profile"]
            workflow["validation_history"] = [
                *workflow.get("validation_history", []),
                {"status": "APPROVED", "actor": str(user_id), "evaluated_at": datetime.now(timezone.utc).isoformat()},
            ]
            validation["_a01_workflow"] = workflow
        validation["_a01_duplicate_review"] = {"decision": decision, "reason": reason.strip(),
            "reviewer_id": str(user_id), "reviewed_at": datetime.now(timezone.utc).isoformat()}
        intake.validation_result = validation
        record_business_audit_event(db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A01_CLAIM_APPROVAL_DECIDED, resource_type=Resource.STAGED_CLAIM,
            resource_id=intake_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"source_type": "STAGED", "decision": intake.intake_status}, request=request)
        db.commit()
        return intake
    except Exception:
        db.rollback()
        raise
