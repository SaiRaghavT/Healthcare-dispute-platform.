"""PY-05 review snapshots and human actions, separate from QPA assessment status."""

import hashlib
import json
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictStr, StringConstraints, field_validator, model_validator

from .document_ingestion.qpa_result_assembly_schemas import QPAResultAssembly
from .qpa_schemas import QPAValidationInput


Identifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]


class QPAReviewStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    NEEDS_MORE_INFORMATION = "NEEDS_MORE_INFORMATION"


class QPAReviewDisposition(StrEnum):
    REVIEWED = "REVIEWED"
    NEEDS_MORE_INFORMATION = "NEEDS_MORE_INFORMATION"


class QPAReviewSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)


class QPAReviewEvent(QPAReviewSchema):
    """An explicitly supplied human action; no identity or timestamp defaults."""

    assessment_id: Identifier
    assessment_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    reviewer_id: Identifier
    occurred_at: AwareDatetime
    status: QPAReviewStatus
    disposition: QPAReviewDisposition | None = None
    notes: StrictStr | None = None
    rationale: StrictStr = Field(min_length=1)
    evidence_refs: tuple[Identifier, ...] = ()

    @field_validator("rationale")
    @classmethod
    def rationale_must_not_be_blank(cls, value):
        if not value.strip():
            raise ValueError("review rationale must not be blank")
        return value

    @model_validator(mode="after")
    def disposition_matches_action(self):
        expected = {
            QPAReviewStatus.IN_REVIEW: None,
            QPAReviewStatus.COMPLETED: QPAReviewDisposition.REVIEWED,
            QPAReviewStatus.NEEDS_MORE_INFORMATION: QPAReviewDisposition.NEEDS_MORE_INFORMATION,
        }
        if self.status not in expected or self.disposition != expected[self.status]:
            raise ValueError("review disposition must match the human action")
        return self


def review_snapshot_payload(assessment_id, processing_id, claim_number, assessment, qpa_input):
    return {
        "assessment_id": assessment_id,
        "processing_id": processing_id,
        "claim_number": claim_number,
        "assessment": assessment.model_dump(mode="json"),
        "qpa_input": qpa_input.model_dump(mode="json") if qpa_input is not None else None,
    }


def review_snapshot_digest(payload):
    """Consistency checksum, not a signature or proof of document authenticity."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _evidence_references(payload):
    references = set()

    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get("document_id"), str):
                references.add(value["document_id"])
            references.update(ref for ref in value.get("evidence_refs", []) if isinstance(ref, str))
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(payload)
    return references


class QPAHumanReviewPackage(QPAReviewSchema):
    """Serializable snapshot and append-only history; persistence is caller-owned."""

    assessment_id: Identifier
    processing_id: Identifier | None = None
    claim_number: Identifier | None = None
    assessment: QPAResultAssembly
    qpa_input: QPAValidationInput | None = None
    assessment_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: QPAReviewStatus
    history: tuple[QPAReviewEvent, ...] = ()
    review_scope: Literal["human_disposition_only"] = "human_disposition_only"

    @model_validator(mode="after")
    def snapshot_and_history_are_consistent(self):
        claims = [self.claim_number]
        if self.qpa_input is not None:
            claims.append(self.qpa_input.claim.claim_number)
        if self.assessment.qpa_validation is not None:
            claims.append(self.assessment.qpa_validation.claim_number)
        claims = [claim for claim in claims if claim and claim.strip()]
        if len(set(claims)) > 1 or (claims and self.claim_number != claims[0]):
            raise ValueError("review package claim must match supplied PY-05 context")
        payload = review_snapshot_payload(
            self.assessment_id, self.processing_id, self.claim_number, self.assessment, self.qpa_input
        )
        if self.assessment_digest != review_snapshot_digest(payload):
            raise ValueError("review assessment snapshot checksum mismatch")
        references = _evidence_references(payload)
        state = QPAReviewStatus.PENDING if self.assessment.human_review_required else QPAReviewStatus.NOT_REQUIRED
        transitions = {
            QPAReviewStatus.PENDING: {QPAReviewStatus.IN_REVIEW},
            QPAReviewStatus.IN_REVIEW: {QPAReviewStatus.COMPLETED, QPAReviewStatus.NEEDS_MORE_INFORMATION},
            QPAReviewStatus.NEEDS_MORE_INFORMATION: {QPAReviewStatus.IN_REVIEW},
            QPAReviewStatus.COMPLETED: set(),
            QPAReviewStatus.NOT_REQUIRED: set(),
        }
        previous_time = None
        active_reviewer = None
        for event in self.history:
            QPAReviewEvent.model_validate(event.model_dump(mode="python"))
            if event.assessment_id != self.assessment_id or event.assessment_digest != self.assessment_digest:
                raise ValueError("review event must reference this assessment snapshot")
            if event.status not in transitions[state]:
                raise ValueError(f"invalid review transition: {state} -> {event.status}")
            if previous_time is not None and event.occurred_at < previous_time:
                raise ValueError("review timestamps must be chronological")
            if not set(event.evidence_refs).issubset(references):
                raise ValueError("review evidence references must exist in the supplied snapshot")
            if event.status == QPAReviewStatus.IN_REVIEW:
                active_reviewer = event.reviewer_id
            elif event.reviewer_id != active_reviewer:
                raise ValueError("review disposition must be recorded by the active reviewer")
            previous_time = event.occurred_at
            state = event.status
        if self.status != state:
            raise ValueError("review status must match the recorded history and Stage 6 indicator")
        return self
