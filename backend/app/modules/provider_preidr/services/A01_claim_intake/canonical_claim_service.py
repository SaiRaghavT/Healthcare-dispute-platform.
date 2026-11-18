"""Hospital/EHR import → A01 receipt → registration → database-only A02.

FHIR normalization/validation and A02 calculators are reused. Dispute creation and
external-system connections are deliberately outside these operations. A caller
must authorize the exact provider tenant before invoking any method here.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import validate_claim_business_rules
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import build_reference_directory
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references
from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import detect_duplicate_candidates
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_intake_service import determine_intake_status
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_persistence import persist_claim_intake
from backend.app.modules.provider_preidr.schemas.api import NormalizedClaimResponse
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


def _validate(db, payload, source_system, provider_id):
    from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_deployment import ensure_configuration
    ensure_configuration()
    if not source_system.strip():
        raise ValueError("The external source system is required.")
    normalized = normalize_fhir_claim(payload, source_system.strip(), strict_r4=True)
    business = validate_claim_business_rules(normalized)
    references = validate_claim_references(normalized, build_reference_directory(db, normalized))
    # Never assign an unresolved or different provider's claim to this tenant.
    if references.provider_organization_id != provider_id:
        raise ValueError("The source provider must resolve to the authorized provider organization.")
    return normalized, business, references


def _duplicates(db, normalized, provider_id, exclude_intake_id=None):
    statement = select(ClaimIntake).where(ClaimIntake.provider_organization_id == provider_id)
    if exclude_intake_id is not None:
        statement = statement.where(ClaimIntake.intake_id != exclude_intake_id)
    existing = []
    for intake in db.scalars(statement).all():
        # An attempted replay/duplicate must not poison the pending original.
        if intake.intake_status in {"DUPLICATE_REVIEW", "REJECTED", "RETURNED_FOR_CORRECTION"}:
            continue
        # Registered receipts remain in this set, making duplicate checks work
        # before and after canonical registration without scanning other tenants.
        proof = (intake.validation_result or {}).get("_a01_source")
        if proof:
            from backend.app.modules.provider_preidr.schemas.claim import NormalizedClaim
            original = _original_source(intake)
            existing.append(NormalizedClaim.model_validate({**proof["normalized_claim"], "raw_source": original}))
        else:
            existing.append(normalize_fhir_claim(intake.raw_source, intake.source_system))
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


def import_external_claim(db, *, provider_id, user_id, source_system, payload, request=None, original_body=None,
                          auto_register=False):
    normalized, business, references = _validate(db, payload, source_system, provider_id)
    if auto_register or normalized.provenance.import_profile == "R4_A01_V1":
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
                # Return the original receipt; do not manufacture another blocker.
                return previous
    duplicates = _duplicates(db, normalized, provider_id)
    status = determine_intake_status(business, references, duplicates)
    if original_body is not None:
        captured = parse_original_request(original_body)
        if captured.get("source_system", "").strip() != source_system.strip() or source_digest(captured["claim"]) != source_digest(payload):
            raise ValueError("Captured source does not match import")
        normalized.provenance.original_request_sha256 = hashlib.sha256(original_body).hexdigest()
    normalized.provenance.received_at = datetime.now(timezone.utc)
    try:
        intake = persist_claim_intake(
            db, normalized, references,
            {"business_validation": business.model_dump(mode="json"),
             "reference_validation": references.model_dump(mode="json"),
             "_a01_source": {
                 "original_request": original_body.decode("utf-8") if original_body is not None else None,
                 "original_request_sha256": normalized.provenance.original_request_sha256,
                 "original_claim_json": lossless_json(payload),
                 "source_payload_sha256": source_digest(payload),
                 "normalized_claim": normalized.model_dump(mode="json", exclude={"raw_source"}),
             }},
            duplicates.model_dump(mode="json"), status, commit=False,
            preserve_source=True,
        )
        record_business_audit_event(
            db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A01_CLAIM_IMPORTED, resource_type=Resource.STAGED_CLAIM,
            resource_id=intake.intake_id, request_id=None, outcome=Outcome.SUCCESS,
            metadata={"source_type": "STAGED"}, request=request,
        )
        if auto_register and status == "PENDING_REVIEW":
            _persist_registration(
                db, intake=intake, provider_id=provider_id, user_id=user_id,
                normalized=normalized, references=references, original=payload,
                request=request, automatic=True,
            )
        db.commit()
        return intake
    except Exception:
        db.rollback()
        raise


def register_canonical_claim(db, *, intake_id, provider_id, user_id, request=None, comments=None, expected_previous_claim_id=None):
    """Register a reviewed revision or pending legacy receipt without creating a dispute."""
    try:
        _lock_provider_intake(db, provider_id)
        intake = db.scalar(select(ClaimIntake).where(
            ClaimIntake.intake_id == intake_id,
            ClaimIntake.provider_organization_id == provider_id,
        ).with_for_update())
        if intake is None:
            raise LookupError("Claim intake not found.")
        existing = db.scalar(select(CanonicalClaim).where(CanonicalClaim.intake_id == intake_id))
        if existing is not None:
            if expected_previous_claim_id is not None and existing.supersedes_canonical_claim_id != expected_previous_claim_id:
                raise RegistrationConflict("Revision replay does not match its original predecessor")
            return existing
        required_status = "DUPLICATE_REVIEW" if expected_previous_claim_id else "PENDING_REVIEW"
        if intake.intake_status != required_status or intake.linked_dispute_claim_id is not None:
            raise RegistrationConflict("Only a pending, unlinked intake can be registered.")
        previous = None
        if expected_previous_claim_id is not None:
            previous = db.scalar(select(CanonicalClaim).where(
                CanonicalClaim.provider_organization_id == provider_id,
                CanonicalClaim.source_system == intake.source_system,
                CanonicalClaim.source_claim_id == intake.source_claim_id,
            ).order_by(CanonicalClaim.registration_version.desc()).limit(1))
            if previous is None or previous.canonical_claim_id != expected_previous_claim_id:
                raise RegistrationConflict("The expected previous registration is stale or belongs to another source")
        original = _original_source(intake)
        normalized, business, references = _validate(db, original, intake.source_system, provider_id)
        proof = (intake.validation_result or {}).get("_a01_source")
        if proof:
            # Revalidation cannot silently change the reviewed mapping/policy.
            reviewed = dict(proof["normalized_claim"])
            fresh = normalized.model_dump(mode="json", exclude={"raw_source"})
            reviewed.pop("provenance", None)
            fresh.pop("provenance", None)
            if reviewed != fresh:
                raise RegistrationConflict("Mapping changed since intake; renewed review is required")
            for key in ("schema_version", "mapper_version", "policy_version", "declared_fhir_release"):
                if proof["normalized_claim"]["provenance"].get(key) != normalized.provenance.model_dump().get(key):
                    raise RegistrationConflict("Source mapping policy changed; renewed review is required")
            from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import SourceProvenance
            normalized.provenance = SourceProvenance.model_validate(proof["normalized_claim"]["provenance"])
        duplicates = _duplicates(db, normalized, provider_id, intake_id)
        if previous is not None:
            if normalized.provenance.resource_version is None or normalized.provenance.resource_version == previous.resource_version:
                raise RegistrationConflict("A revision requires a distinct explicit source resource version")
            if not duplicates.candidates or any(c.match_type != "RESOURCE_REVISION" or c.existing_claim_id != normalized.source_claim_id for c in duplicates.candidates):
                raise RegistrationConflict("Unresolved conflicts cannot be approved as a resource revision")
        if business.errors or references.errors or (duplicates.is_duplicate and previous is None):
            raise RegistrationConflict("Validation and duplicate review must pass before registration.")
        canonical = _persist_registration(
            db, intake=intake, provider_id=provider_id, user_id=user_id,
            normalized=normalized, references=references, original=original,
            request=request, comments=comments, previous=previous,
        )
        db.commit()
        return canonical
    except IntegrityError:
        db.rollback()
        raise RegistrationConflict("This external claim is already registered for this provider.") from None
    except Exception:
        db.rollback()
        raise


def _persist_registration(db, *, intake, provider_id, user_id, normalized, references,
                          original, request, comments=None, previous=None, automatic=False):
    """Persist a validated registration under the caller's provider transaction."""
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
    with db.begin_nested():
        db.add(canonical)
        intake.intake_status = "APPROVED"
        db.flush()
        record_business_audit_event(
            db, user_id=user_id, organization_id=provider_id,
            event_type=Event.A01_CLAIM_REGISTERED, resource_type=Resource.CANONICAL_CLAIM,
            resource_id=canonical.canonical_claim_id, request_id=None,
            outcome=Outcome.SUCCESS,
            metadata={"canonical_claim_id": canonical.canonical_claim_id,
                      **({"automatic_registration": True} if automatic else {})},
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


def resolve_duplicate_review(db, *, intake_id, provider_id, user_id, decision, reason, request=None):
    """Resolve review explicitly; never overwrite a registration or auto-merge."""
    if decision not in {"REJECT", "RETURN_FOR_CORRECTION"} or not reason.strip():
        raise ValueError("An explicit supported decision and review reason are required")
    try:
        _lock_provider_intake(db, provider_id)
        intake = db.scalar(select(ClaimIntake).where(ClaimIntake.intake_id == intake_id,
            ClaimIntake.provider_organization_id == provider_id).with_for_update())
        if intake is None:
            raise LookupError("Claim intake not found")
        if intake.intake_status != "DUPLICATE_REVIEW":
            raise RegistrationConflict("Only duplicate-review receipts can use this decision")
        intake.intake_status = "REJECTED" if decision == "REJECT" else "RETURNED_FOR_CORRECTION"
        validation = dict(intake.validation_result or {})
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
