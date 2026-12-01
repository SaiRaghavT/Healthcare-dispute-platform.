"""Read-only source snapshots and explicit mappings; no external API calls."""
from copy import deepcopy
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...qpa_schemas import QPAValidationOutput
from ..py08_deadline_compliance.schemas import DeadlineAssessmentRequest
from ..py11_batching.schemas import BatchAssessmentRequest
from .fact_normalizer import normalize_observations
from .fact_schemas import (
    EVENT_PATHS, FactObservation, FactProvenance, PreparationIssue, PreparationScope, SourceAdapterResult,
)


def _validated(model, value):
    return model.model_validate(deepcopy(value.model_dump(mode="python") if isinstance(value, BaseModel) else value))


def _failure(source, scope, status, message):
    return SourceAdapterResult(source=source, scope=scope, status=status, errors=[
        PreparationIssue(code=f"{source}_{status}", source=source, message=message),
    ])


def _observation(scope, path, value, source, reference, *, availability="available",
                 refs=(), observed_at=None, reason=None, details=None):
    return FactObservation(
        scope=scope, fact_path=path, raw_value=value, availability=availability, reason=reason,
        provenance=FactProvenance(source_system=source, source_reference=reference,
                                  observed_at=observed_at, evidence=[{"evidence_id": r} for r in refs],
                                  details=details or {}),
    )


def adapt_observations(scope, observations) -> SourceAdapterResult:
    """Validate supplied observations without asserting external verification."""
    scope = _validated(PreparationScope, scope)
    normalized = normalize_observations(observations)
    if normalized.errors:
        return SourceAdapterResult(source="caller", scope=scope, status="malformed", errors=normalized.errors)
    items = [item.original for item in normalized.observations]
    if any(not item.fits(scope) for item in items):
        return _failure("caller", scope, "scope_mismatch", "Caller observations do not match requested scope.")
    return SourceAdapterResult(source="caller", scope=scope, observations=items)


def read_dispute_snapshot(session: Session, scope: PreparationScope) -> SourceAdapterResult:
    """Use an injected session without flush, commit, rollback, or connection creation."""
    scope = _validated(PreparationScope, scope)
    try:
        identifier = UUID(scope.dispute_id)
    except ValueError:
        return _failure("dispute_db", scope, "malformed", "Database dispute lookup requires a UUID.")
    # Import lazily: pure preparation does not import Settings or create an engine.
    from ...models import Dispute
    try:
        with session.no_autoflush:
            row = session.execute(select(
                Dispute.id, Dispute.claim_number, Dispute.service_date, Dispute.provider,
                Dispute.payer, Dispute.source_system, Dispute.demo_data,
            ).where(Dispute.id == identifier)).mappings().one_or_none()
    except PermissionError:
        return _failure("dispute_db", scope, "access_denied", "Dispute source denied access.")
    except SQLAlchemyError as exc:
        original = getattr(exc, "orig", None)
        code = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
        status = "access_denied" if code == "42501" else "unavailable"
        return _failure("dispute_db", scope, status, "Dispute database query could not complete.")
    except (AttributeError, TypeError, ValueError):
        return _failure("dispute_db", scope, "malformed", "Dispute source returned a malformed query response.")
    if row is None:
        return _failure("dispute_db", scope, "not_found", "No dispute record was found.")
    try:
        if str(row["id"]) != scope.dispute_id or row["claim_number"] != scope.claim_number:
            return _failure("dispute_db", scope, "identity_mismatch", "Dispute record identity does not match requested scope.")
        items = []
        for path, column in (("other.dispute_id", "id"), ("other.claim_number", "claim_number"),
                             ("provider.name", "provider"), ("payer.name", "payer")):
            value = row[column]
            if column == "id":
                value = str(value)
            items.append(_observation(scope, path, value, "dispute_db",
                                      f"pre_idr_payer.disputes/{identifier}/{column}",
                                      availability="missing" if value is None else "available",
                                      details={"source_system": row["source_system"], "demo_data": row["demo_data"]}))
        # A header date cannot be asserted to describe a selected claim line.
        if scope.line_item_id is None:
            value = row["service_date"]
            items.append(_observation(scope, "service.service_date", value, "dispute_db",
                                      f"pre_idr_payer.disputes/{identifier}/service_date",
                                      availability="missing" if value is None else "available"))
        normalized = normalize_observations(items)
        if normalized.errors:
            raise ValueError("invalid snapshot")
        return SourceAdapterResult(source="dispute_db", scope=scope, observations=items)
    except (KeyError, TypeError, ValueError, ValidationError):
        return _failure("dispute_db", scope, "malformed", "Dispute snapshot failed validation.")


def read_canonical_dispute_snapshot(session: Session, scope: PreparationScope, *, claim_id) -> SourceAdapterResult:
    """Explicit canonical adapter; never fall back to or duplicate legacy disputes."""
    from ...py07_canonical_repository import read_canonical_snapshot
    return read_canonical_snapshot(session, scope, claim_id=claim_id)


def adapt_py05(scope, output, *, source_dispute_id: str) -> SourceAdapterResult:
    """PY-05 has no dispute ID: the caller must supply an explicit association."""
    scope = _validated(PreparationScope, scope)
    try:
        result = _validated(QPAValidationOutput, output)
    except (ValidationError, TypeError, ValueError):
        return _failure("py05", scope, "malformed", "PY-05 output failed validation.")
    if source_dispute_id != scope.dispute_id or result.claim_number != scope.claim_number:
        return _failure("py05", scope, "identity_mismatch", "PY-05 association or claim identity does not match.")
    if scope.line_item_id is not None:
        return _failure("py05", scope, "scope_mismatch", "Claim-level PY-05 output cannot establish line-specific QPA scope.")
    if any(not ref.strip() for ref in result.evidence_refs):
        return _failure("py05", scope, "malformed", "PY-05 evidence references must be nonblank identifiers.")
    return SourceAdapterResult(source="py05", scope=scope, qpa_context=result,
                               evidence_references=result.evidence_refs)


def adapt_py08(scope, supplied, *, source_claim_number: str) -> SourceAdapterResult:
    """Map supplied events, not calculated deadlines or implied negotiation dates."""
    scope = _validated(PreparationScope, scope)
    try:
        request = _validated(DeadlineAssessmentRequest, supplied)
    except (ValidationError, TypeError, ValueError):
        return _failure("py08", scope, "malformed", "PY-08 event input failed validation.")
    if request.dispute_id != scope.dispute_id or source_claim_number != scope.claim_number:
        return _failure("py08", scope, "identity_mismatch", "PY-08 dispute or claim association does not match.")
    if scope.line_item_id is not None:
        return _failure("py08", scope, "scope_mismatch", "PY-08 envelope does not identify an individual claim line.")
    items = []
    try:
        for index, event in enumerate(request.events):
            path = EVENT_PATHS.get(event.event_type.value)
            if path is None or event.availability.value == "invalid":
                raise ValueError("unmappable event")
            reference = event.source_reference or f"PY-08/{request.assessment_id}/events/{index}"
            details = event.model_dump(mode="python")
            if event.event_date is not None and event.event_timestamp is not None:
                timestamp = event.event_timestamp
                if event.timezone_name:
                    timestamp = timestamp.astimezone(ZoneInfo(event.timezone_name))
                if event.event_date != timestamp.date():
                    raise ValueError("event date and timestamp disagree")
            if event.event_date is not None or event.event_timestamp is None:
                items.append(_observation(scope, path, event.event_date, "py08", reference,
                                          availability=event.availability.value, refs=event.evidence_references,
                                          observed_at=event.observed_at, reason=event.validation_message, details=details))
            if event.event_timestamp is not None:
                items.append(_observation(scope, path.removesuffix("_date") + "_timestamp",
                                          event.event_timestamp, "py08", reference,
                                          refs=event.evidence_references, observed_at=event.observed_at, details=details))
        checked = normalize_observations(items)
        if checked.errors:
            raise ValueError("invalid event mapping")
    except (ValidationError, ValueError, TypeError):
        return _failure("py08", scope, "malformed", "PY-08 events could not be mapped without semantic assumptions.")
    return SourceAdapterResult(source="py08", scope=scope, observations=items)


def adapt_py11(scope, supplied) -> SourceAdapterResult:
    """Map one explicitly scoped line; do not collapse different service lines."""
    scope = _validated(PreparationScope, scope)
    try:
        request = _validated(BatchAssessmentRequest, supplied)
    except (ValidationError, TypeError, ValueError):
        return _failure("py11", scope, "malformed", "PY-11 line input failed validation.")
    if request.dispute_id != scope.dispute_id:
        return _failure("py11", scope, "identity_mismatch", "PY-11 dispute identity does not match.")
    ids = [line.line_item_id for line in request.line_items]
    if len(ids) != len(set(ids)) or scope.line_item_id is None or scope.line_item_id not in ids:
        return _failure("py11", scope, "scope_mismatch", "PY-11 requires a unique, explicitly selected line.")
    line = next(line for line in request.line_items if line.line_item_id == scope.line_item_id)
    if line.claim_reference.availability != "available" or line.claim_reference.value != scope.claim_number:
        return _failure("py11", scope, "identity_mismatch", "Selected line lacks a matching claim reference.")
    mapping = {
        "encounter_id": "other.encounter_id", "service_code": "service.service_code",
        "provider_id": "provider.provider_id", "service_date": "service.service_date",
        "claim_reference": "other.claim_number",
    }
    try:
        items = [_observation(scope, "other.line_item_id", line.line_item_id,
                              "py11", f"PY-11/{request.assessment_id}/{line.line_item_id}")]
        for name, path in mapping.items():
            fact = getattr(line, name)
            items.append(_observation(scope, path, fact.value, "py11",
                                      fact.source_reference or f"PY-11/{request.assessment_id}/{line.line_item_id}/{name}",
                                      availability=fact.availability.value, refs=fact.evidence_references,
                                      observed_at=fact.observed_at, reason=fact.explanation,
                                      details={"line_provenance": line.provenance,
                                               "line_source_references": line.source_references}))
        if normalize_observations(items).errors:
            raise ValueError("invalid line mapping")
    except (ValidationError, ValueError, TypeError):
        return _failure("py11", scope, "malformed", "Selected PY-11 line facts failed validation.")
    return SourceAdapterResult(source="py11", scope=scope, observations=items,
                               evidence_references=line.source_references)
