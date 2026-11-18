"""Prepare PY-05 review snapshots and record caller-authorized human actions."""

from pydantic import TypeAdapter

from ..document_ingestion.qpa_result_assembly_schemas import QPAResultAssembly
from ..qpa_human_review_schemas import (
    Identifier,
    QPAHumanReviewPackage,
    QPAReviewEvent,
    QPAReviewStatus,
    review_snapshot_digest,
    review_snapshot_payload,
)
from ..qpa_schemas import QPAValidationInput


def prepare_qpa_review(
    assessment: QPAResultAssembly,
    *,
    assessment_id: str,
    processing_id: str | None = None,
    claim_number: str | None = None,
    qpa_input: QPAValidationInput | None = None,
) -> QPAHumanReviewPackage:
    """Copy Stage 6 indicators verbatim, without generating a human decision.

    Caller-supplied original input retains observations that core output alone
    cannot reconstruct. Caller also owns assessment/processing identifiers.
    """
    if not isinstance(assessment, QPAResultAssembly):
        raise TypeError("assessment must be a QPAResultAssembly")
    if qpa_input is not None and not isinstance(qpa_input, QPAValidationInput):
        raise TypeError("qpa_input must be a QPAValidationInput or None")
    assessment = assessment.model_copy(deep=True)
    qpa_input = qpa_input.model_copy(deep=True) if qpa_input is not None else None
    if claim_number is None:
        if qpa_input is not None:
            claim_number = qpa_input.claim.claim_number
        elif assessment.qpa_validation is not None:
            claim_number = assessment.qpa_validation.claim_number or None
    # Normalize identifiers through the same contract before checksumming.
    identifier = TypeAdapter(Identifier)
    assessment_id = identifier.validate_python(assessment_id)
    processing_id = identifier.validate_python(processing_id) if processing_id is not None else None
    claim_number = identifier.validate_python(claim_number) if claim_number is not None else None
    payload = review_snapshot_payload(assessment_id, processing_id, claim_number, assessment, qpa_input)
    return QPAHumanReviewPackage(
        assessment_id=assessment_id,
        processing_id=processing_id,
        claim_number=claim_number,
        assessment=assessment,
        qpa_input=qpa_input,
        assessment_digest=review_snapshot_digest(payload),
        status=QPAReviewStatus.PENDING if assessment.human_review_required else QPAReviewStatus.NOT_REQUIRED,
    )


def record_qpa_review_event(
    package: QPAHumanReviewPackage,
    event: QPAReviewEvent,
    *,
    authenticated_subject: str,
    authorized_reviewer_ids: frozenset[str],
) -> QPAHumanReviewPackage:
    """Append one authorized action, leaving the prior package/assessment intact.

    The trusted caller obtains the subject from authentication and the allowlist
    from its access policy. These arguments are not request-body authorization.
    No repository reviewer-role provider or persistent review store exists yet.
    """
    if not isinstance(package, QPAHumanReviewPackage) or not isinstance(event, QPAReviewEvent):
        raise TypeError("package and event must be typed PY-05 review models")
    if not isinstance(authorized_reviewer_ids, (set, frozenset)) or any(
        not isinstance(item, str) or not item.strip() for item in authorized_reviewer_ids
    ):
        raise TypeError("authorized_reviewer_ids must be a set of nonblank reviewer identifiers")
    # Revalidate human action fields, including models altered with model_copy.
    event = QPAReviewEvent.model_validate(event.model_dump(mode="python"))
    if (
        not isinstance(authenticated_subject, str)
        or not authenticated_subject.strip()
        or authenticated_subject != event.reviewer_id
        or event.reviewer_id not in authorized_reviewer_ids
    ):
        raise PermissionError("authenticated subject is not authorized to record this reviewer action")
    QPAHumanReviewPackage.model_validate(package)  # Includes snapshot/history integrity checks.
    data = {name: getattr(package, name) for name in QPAHumanReviewPackage.model_fields}
    data.update(status=event.status, history=(*package.history, event))
    return QPAHumanReviewPackage.model_validate(data).model_copy(deep=True)
