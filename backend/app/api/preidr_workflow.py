import hashlib
import base64
import json
import logging
import re
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    get_current_actor,
    require_permission,
)
from backend.app.modules.payer_preidr.services.reviewer_lifecycle_service import (
    ALLOWED_TRANSITIONS,
    InvalidReviewTransitionError,
    ReviewActionType,
    ReviewLifecycleState,
    UnauthorizedReviewActionError,
    apply_review_action,
    initialize_review_lifecycle,
)
from backend.app.modules.payer_preidr.graph.preidr_workflow_graph import (
    preidr_workflow_graph,
)
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.document_upload_service import (
    DocumentUploadError,
    MAX_TOTAL_UPLOAD_SIZE,
    MAX_WORKFLOW_DOCUMENTS,
    validate_uploaded_document,
)
from backend.app.modules.payer_preidr.services.intake_service import validate_intake
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    json_dumps_with_decimals,
)
from backend.app.modules.payer_preidr.services.workflow_failure_service import (
    is_retryable_failure,
)
from backend.app.modules.payer_preidr.services.workflow_business_status import (
    derive_business_status,
)


MAX_INTAKE_JSON_SIZE = 64 * 1024
MAX_COMMUNICATION_DRAFT_SIZE = 64 * 1024
_SAFE_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_AGENTS = PAYER_PREIDR_AGENT_IDS
_MAX_FIELD_LENGTHS = {
    "claimId": 128,
    "provider": 256,
    "member": 256,
    "assignedUser": 128,
    "reason": 4096,
}
logger = logging.getLogger(__name__)


class WorkflowError(BaseModel):
    agent: str
    code: str
    message: str
    retryable: bool = False
    failure_category: Literal[
        "TRANSIENT_INFRASTRUCTURE",
        "DATABASE_CONNECTION",
        "TIMEOUT",
        "PERMISSION_DENIED",
        "MISSING_FILE",
        "INTEGRITY_ERROR",
        "INVALID_INPUT",
        "BUSINESS_RULE",
        "PERMANENT_PROCESSING",
    ] | None = None


class WorkflowData(BaseModel):
    dispute: dict[str, Any] | None = None
    duplicate_check_status: str | None = None
    duplicate_check_review_required: bool | None = None
    document_result: dict[str, Any] | None = None
    document_results: list[dict[str, Any]] | None = None
    reconciliation_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    qpa_validation_result: dict[str, Any] | None = None
    payment_validation_result: dict[str, Any] | None = None
    eligibility_pathway_result: dict[str, Any] | None = None
    deadline_compliance_result: dict[str, Any] | None = None
    evidence_readiness_result: dict[str, Any] | None = None
    communication_quality_result: dict[str, Any] | None = None
    batching_result: dict[str, Any] | None = None
    financial_exposure_result: dict[str, Any] | None = None
    dispute_triage_result: dict[str, Any] | None = None
    similar_dispute_result: dict[str, Any] | None = None
    negotiation_strategy_result: dict[str, Any] | None = None
    idr_readiness_result: dict[str, Any] | None = None
    review_lifecycle: dict[str, Any] | None = None


class WorkflowResponse(BaseModel):
    success: bool
    execution_success: bool
    business_status: Literal["PASSED", "REVIEW_REQUIRED", "INCOMPLETE", "FAILED"]
    workflow_id: str
    workflow_status: Literal[
        "PENDING", "RUNNING", "COMPLETED", "PARTIAL", "FAILED"
    ]
    agent_status: dict[str, Literal["PENDING", "COMPLETED", "FAILED", "SKIPPED"]]
    errors: list[WorkflowError]
    data: WorkflowData


router = APIRouter(
    prefix="/api/payer-preidr/workflows",
    tags=["Payer Pre-IDR Workflow"],
)


def _workflow_response(
    workflow_id: str,
    state: dict[str, Any],
    status: str | None = None,
) -> dict[str, Any]:
    result_status = status or state.get("workflow_status", "RUNNING")
    business_status = state.get("business_status") or derive_business_status(state)
    agent_status = dict(
        state.get("agent_status", {agent: "PENDING" for agent in _AGENTS})
    )
    for agent in _AGENTS:
        agent_status.setdefault(
            agent,
            "SKIPPED" if result_status in ("COMPLETED", "PARTIAL", "FAILED") else "PENDING",
        )
    def encode_decimals(value: Any) -> Any:
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, dict):
            return {key: encode_decimals(item) for key, item in value.items()}
        if isinstance(value, list):
            return [encode_decimals(item) for item in value]
        if isinstance(value, tuple):
            return [encode_decimals(item) for item in value]
        return value

    return encode_decimals({
        "success": result_status == "COMPLETED" and business_status == "PASSED",
        "execution_success": result_status == "COMPLETED",
        "business_status": business_status,
        "workflow_id": workflow_id,
        "workflow_status": result_status,
        "agent_status": agent_status,
        "errors": state.get("errors", []),
        "data": {
            key: state.get(key)
            for key in (
                "dispute",
                "duplicate_check_status",
                "duplicate_check_review_required",
                "document_result",
                "document_results",
                "reconciliation_result",
                "validation_result",
                "qpa_validation_result",
                "payment_validation_result",
                "eligibility_pathway_result",
                "deadline_compliance_result",
                "evidence_readiness_result",
                "communication_quality_result",
                "batching_result",
                "financial_exposure_result",
                "dispute_triage_result",
                "similar_dispute_result",
                "negotiation_strategy_result",
                "idr_readiness_result",
                "review_lifecycle",
            )
        },
    })


def _status_payload(record: dict[str, Any]) -> dict[str, Any]:
    agent_status = dict(record["agent_status"])
    terminal = record["workflow_status"] in ("COMPLETED", "PARTIAL", "FAILED")
    for agent in _AGENTS:
        agent_status.setdefault(agent, "SKIPPED" if terminal else "PENDING")
    return {
        "workflow_id": record["workflow_id"],
        "dispute_id": record["dispute_id"],
        "current_stage": record["current_stage"],
        "workflow_status": record["workflow_status"],
        "agent_status": agent_status,
        "started_at": record["started_at"],
        "completed_at": record["completed_at"],
        "errors": record["errors"],
        "retry_count": record["retry_count"],
        "recovery_status": record["recovery_status"],
        "trace_id": record["trace_id"],
        "created_at": record["created_at"],
        "updated_at": record["updated_at"],
    }


def _reject_nonfinite_json(value: str):
    raise ValueError(f"Invalid JSON numeric constant: {value}")


@router.post("/run", response_model=WorkflowResponse)
async def run_preidr_workflow(
    request: Request,
    http_response: Response,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_EXECUTE)),
    dispute: str = Form(..., description="JSON object containing PY-01 intake fields"),
    file: UploadFile = File(...),
    files: list[UploadFile] | None = File(
        default=None,
        description="Additional documents for the same dispute, up to 10 documents total",
    ),
    communication_draft: str | None = Form(
        default=None,
        description="Optional communication draft for PY-10 quality review",
    ),
    generate_communication_draft: bool = Form(
        default=False,
        description="Generate a deterministic draft for human review",
    ),
    communication_template: Literal[
        "GENERAL_REVIEW",
        "MISSING_INFORMATION",
        "SUPPORTING_DOCUMENTATION",
        "CLAIM_PAYMENT_DISCREPANCY",
        "EVIDENCE_CLARIFICATION",
        "DISPUTE_STATUS",
        "INTERNAL_REVIEWER_SUMMARY",
    ] = Form(
        default="GENERAL_REVIEW",
        description="Template to use if a PY-10 draft is requested",
    ),
    qpa_input: str | None = Form(
        default=None,
        description="Optional JSON object containing PY-05 QPA inputs and methodology",
    ),
    eligibility_input: str | None = Form(
        default=None,
        description="Optional JSON object containing PY-07 coverage/jurisdiction context",
    ),
    eligibility_rules: str | None = Form(
        default=None,
        description="Optional JSON object containing versioned PY-07 eligibility rules",
    ),
    deadline_input: str | None = Form(
        default=None,
        description="Optional JSON object containing PY-08 trigger dates, recorded events, or timezone",
    ),
    deadline_rules: str | None = Form(
        default=None,
        description="Optional JSON object containing versioned PY-08 deadline rules",
    ),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Run or safely resume the durable payer Pre-IDR workflow."""
    try:
        if len(dispute.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
            raise HTTPException(status_code=413, detail="Dispute intake payload is too large.")
        if (
            communication_draft is not None
            and len(communication_draft.encode("utf-8"))
            > MAX_COMMUNICATION_DRAFT_SIZE
        ):
            raise HTTPException(
                status_code=413,
                detail="Communication draft is too large.",
            )
        parsed_qpa_input: dict[str, Any] | None = None
        if qpa_input is not None:
            if len(qpa_input.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
                raise HTTPException(status_code=413, detail="QPA input payload is too large.")
            try:
                loaded_qpa = json.loads(
                    qpa_input,
                    parse_float=Decimal,
                    parse_constant=_reject_nonfinite_json,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=400, detail="qpa_input must be a valid JSON object.") from exc
            if not isinstance(loaded_qpa, dict):
                raise HTTPException(status_code=400, detail="qpa_input must be a JSON object.")
            parsed_qpa_input = loaded_qpa
        parsed_elig_input: dict[str, Any] | None = None
        if eligibility_input is not None:
            if len(eligibility_input.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
                raise HTTPException(status_code=413, detail="Eligibility input payload is too large.")
            try:
                loaded_elig = json.loads(
                    eligibility_input,
                    parse_float=Decimal,
                    parse_constant=_reject_nonfinite_json,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=400, detail="eligibility_input must be a valid JSON object.") from exc
            if not isinstance(loaded_elig, dict):
                raise HTTPException(status_code=400, detail="eligibility_input must be a JSON object.")
            parsed_elig_input = loaded_elig
        parsed_elig_rules: dict[str, Any] | None = None
        if eligibility_rules is not None:
            if len(eligibility_rules.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
                raise HTTPException(status_code=413, detail="Eligibility rules payload is too large.")
            try:
                loaded_rules = json.loads(
                    eligibility_rules,
                    parse_float=Decimal,
                    parse_constant=_reject_nonfinite_json,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=400, detail="eligibility_rules must be a valid JSON object.") from exc
            if not isinstance(loaded_rules, dict):
                raise HTTPException(status_code=400, detail="eligibility_rules must be a JSON object.")
            parsed_elig_rules = loaded_rules
        parsed_deadline_input: dict[str, Any] | None = None
        if deadline_input is not None:
            if len(deadline_input.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
                raise HTTPException(status_code=413, detail="Deadline input payload is too large.")
            try:
                loaded_dl_in = json.loads(
                    deadline_input,
                    parse_float=Decimal,
                    parse_constant=_reject_nonfinite_json,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=400, detail="deadline_input must be a valid JSON object.") from exc
            if not isinstance(loaded_dl_in, dict):
                raise HTTPException(status_code=400, detail="deadline_input must be a JSON object.")
            parsed_deadline_input = loaded_dl_in
        parsed_deadline_rules: dict[str, Any] | None = None
        if deadline_rules is not None:
            if len(deadline_rules.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
                raise HTTPException(status_code=413, detail="Deadline rules payload is too large.")
            try:
                loaded_dl_rules = json.loads(
                    deadline_rules,
                    parse_float=Decimal,
                    parse_constant=_reject_nonfinite_json,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise HTTPException(status_code=400, detail="deadline_rules must be a valid JSON object.") from exc
            if not isinstance(loaded_dl_rules, dict):
                raise HTTPException(status_code=400, detail="deadline_rules must be a JSON object.")
            parsed_deadline_rules = loaded_dl_rules
        try:
            intake_payload = json.loads(
                dispute,
                parse_float=Decimal,
                parse_constant=_reject_nonfinite_json,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="dispute must be a valid JSON object.") from exc
        if not isinstance(intake_payload, dict) or any(
            not isinstance(value, (str, int, float, Decimal, bool, type(None)))
            for value in intake_payload.values()
        ):
            raise HTTPException(status_code=400, detail="dispute must be a JSON object with scalar fields.")
        if any(
            len(key) > 128
            or (
                isinstance(value, str)
                and len(value) > _MAX_FIELD_LENGTHS.get(key, 4096)
            )
            for key, value in intake_payload.items()
        ):
            raise HTTPException(status_code=400, detail="A dispute intake field exceeds its allowed length.")
        validation_errors = validate_intake(intake_payload)
        if validation_errors:
            raise HTTPException(
                status_code=400,
                detail={"message": "Dispute intake validation failed.", "validation_errors": validation_errors},
            )
        if any(
            isinstance(value, Decimal) and not value.is_finite()
            for value in intake_payload.values()
        ):
            raise HTTPException(
                status_code=400,
                detail="Dispute numeric fields must contain finite values.",
            )
        upload_files = [file, *(files or [])]
        if len(upload_files) > MAX_WORKFLOW_DOCUMENTS:
            raise HTTPException(
                status_code=400,
                detail="A workflow may contain at most 10 documents.",
            )
        uploaded_documents: list[dict[str, Any]] = []
        total_size = 0
        first_document_by_digest: dict[str, str] = {}
        for upload in upload_files:
            if not upload.filename or not upload.filename.strip():
                raise HTTPException(status_code=400, detail="Uploaded filename is required.")
            remaining_size = MAX_TOTAL_UPLOAD_SIZE - total_size
            content = await upload.read(remaining_size + 1)
            total_size += len(content)
            if total_size > MAX_TOTAL_UPLOAD_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail="Combined documents exceed the 10 MB size limit.",
                )
            try:
                extension = validate_uploaded_document(upload.filename, content)
            except DocumentUploadError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
            document_id = str(uuid4())
            digest = hashlib.sha256(
                extension.encode("ascii") + b"\0" + content
            ).hexdigest()
            duplicate_of = first_document_by_digest.get(digest)
            if duplicate_of is None:
                first_document_by_digest[digest] = document_id
            uploaded_documents.append(
                {
                    "document_id": document_id,
                    "filename": upload.filename,
                    "extension": extension,
                    "content": content,
                    "upload_sha256": digest,
                    "duplicate_of": duplicate_of,
                }
            )

        payload_bytes = json_dumps_with_decimals(
            intake_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        request_material = payload_bytes
        for document in uploaded_documents:
            request_material += (
                b"\0document\0"
                + document["filename"].encode("utf-8")
                + b"\0"
                + document["extension"].encode("ascii")
                + b"\0"
                + document["content"]
            )
        if communication_draft is not None:
            request_material += (
                b"\0communication_draft\0"
                + communication_draft.encode("utf-8")
            )
        if generate_communication_draft:
            request_material += b"\0generate_communication_draft\0true"
        request_material += (
            b"\0communication_template\0"
            + communication_template.encode("ascii")
        )
        if parsed_qpa_input is not None:
            request_material += (
                b"\0qpa_input\0"
                + json_dumps_with_decimals(
                    parsed_qpa_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            )
        if parsed_elig_input is not None:
            request_material += (
                b"\0eligibility_input\0"
                + json_dumps_with_decimals(
                    parsed_elig_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            )
        if parsed_elig_rules is not None:
            request_material += (
                b"\0eligibility_rules\0"
                + json_dumps_with_decimals(
                    parsed_elig_rules, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            )
        if parsed_deadline_input is not None:
            request_material += (
                b"\0deadline_input\0"
                + json_dumps_with_decimals(
                    parsed_deadline_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            )
        if parsed_deadline_rules is not None:
            request_material += (
                b"\0deadline_rules\0"
                + json_dumps_with_decimals(
                    parsed_deadline_rules, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            )
        request_hash = hashlib.sha256(request_material).hexdigest()
        key = (
            idempotency_key
            if idempotency_key is not None
            else f"auto:{request_hash}"
        )
        if not _SAFE_KEY.fullmatch(key):
            raise HTTPException(status_code=400, detail="Idempotency-Key has an invalid format.")
        trace = request.state.trace_id
        proposed_id = str(uuid4())

        try:
            record = workflow_repository.create_or_get_execution(
                execution_id=proposed_id,
                idempotency_key=key,
                request_hash=request_hash,
                intake_payload=intake_payload,
                document_extension=uploaded_documents[0]["extension"],
                document_content=uploaded_documents[0]["content"],
                organization_id=str(actor.organization_id),
                trace_id=trace,
                communication_draft=communication_draft,
                generate_communication_draft=generate_communication_draft,
                communication_template=communication_template,
                audit_actor=actor.subject,
                document_filename=uploaded_documents[0]["filename"],
                document_id=uploaded_documents[0]["document_id"],
                upload_sha256=uploaded_documents[0]["upload_sha256"],
                uploaded_documents=uploaded_documents[1:],
            )
            workflow_id = record["id"]
            execution_created = record["created"]
            claim = workflow_repository.claim_execution(
                workflow_id,
                str(actor.organization_id),
            )
        except workflow_repository.IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (PsycopgError, RuntimeError, ValueError) as persistence_error:
            logger.warning(
                "Workflow persistence unavailable trace_id=%s error_type=%s",
                trace,
                type(persistence_error).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail="Workflow persistence is temporarily unavailable.",
            ) from None

        if claim["state"] == "COMPLETED":
            try:
                completed = workflow_repository.get_execution(
                    workflow_id,
                    str(actor.organization_id),
                )
            except (PsycopgError, RuntimeError, ValueError) as state_error:
                logger.warning(
                    "Workflow state load failed workflow_id=%s trace_id=%s error_type=%s",
                    workflow_id,
                    trace,
                    type(state_error).__name__,
                )
                raise HTTPException(
                    status_code=503,
                    detail="Completed workflow result is temporarily unavailable.",
                ) from None
            if completed is None:
                raise HTTPException(status_code=503, detail="Completed workflow result is unavailable.")
            http_response.status_code = 200
            return _workflow_response(workflow_id, completed["workflow_state"], "COMPLETED")
        if claim["state"] == "RUNNING":
            try:
                status_record = workflow_repository.get_execution_status(
                    workflow_id,
                    str(actor.organization_id),
                )
            except (PsycopgError, RuntimeError, ValueError):
                raise HTTPException(status_code=503, detail="Workflow status is temporarily unavailable.") from None
            http_response.status_code = 202
            return _workflow_response(workflow_id, status_record or {}, "RUNNING")
        if claim["state"] == "BLOCKED":
            try:
                status_record = workflow_repository.get_execution_status(
                    workflow_id,
                    str(actor.organization_id),
                )
            except (PsycopgError, RuntimeError, ValueError):
                raise HTTPException(status_code=503, detail="Workflow status is temporarily unavailable.") from None
            http_response.status_code = 409
            return _workflow_response(workflow_id, status_record or {}, "FAILED")
        if claim["state"] != "CLAIMED":
            raise HTTPException(status_code=503, detail="Workflow execution could not be claimed.")

        try:
            record = workflow_repository.get_execution(
                workflow_id,
                str(actor.organization_id),
            )
            if record is None:
                raise RuntimeError("Claimed workflow execution was not found.")
            if record.get("trace_id"):
                trace = record["trace_id"]
        except (PsycopgError, RuntimeError, ValueError):
            raise HTTPException(
                status_code=503,
                detail="Workflow execution could not be loaded.",
            ) from None

        saved = dict(record["workflow_state"])
        saved.setdefault("document_filename", uploaded_documents[0]["filename"])
        saved.setdefault("document_id", uploaded_documents[0]["document_id"])
        saved.setdefault("upload_sha256", uploaded_documents[0]["upload_sha256"])
        saved.setdefault(
            "uploaded_documents",
            [
                {
                    **{
                        key: value
                        for key, value in document.items()
                        if key != "content"
                    },
                    "content_base64": base64.b64encode(
                        document["content"]
                    ).decode("ascii"),
                }
                for document in uploaded_documents[1:]
            ],
        )
        statuses = dict(saved.get("agent_status", {agent: "PENDING" for agent in _AGENTS}))
        for agent in _AGENTS:
            statuses.setdefault(agent, "PENDING")
        errors = list(record["error_details"] or [])
        retryable_agents = {
            error.get("agent")
            for error in errors
            if is_retryable_failure(error)
            and error.get("agent")
        }
        for agent in _AGENTS:
            if statuses.get(agent) in ("FAILED", "SKIPPED") and (
                statuses.get(agent) == "SKIPPED" or agent in retryable_agents
            ):
                statuses[agent] = "PENDING"
        errors = [error for error in errors if error.get("agent") not in retryable_agents]

        try:
            result = await preidr_workflow_graph.ainvoke(
                {
                    **saved,
                    "workflow_id": workflow_id,
                    "organization_id": str(actor.organization_id),
                    "lease_token": claim["lease_token"],
                    "trace_id": trace,
                    "intake_payload": record["intake_payload"],
                    "filename": saved.get("document_filename")
                    or f"document{record['document_extension']}",
                    "content": record["document_content"],
                    "communication_draft": communication_draft,
                    "generate_communication_draft": generate_communication_draft,
                    "communication_template": communication_template,
                    **({"qpa_input": parsed_qpa_input} if parsed_qpa_input is not None else {}),
                    **({"eligibility_input": parsed_elig_input} if parsed_elig_input is not None else {}),
                    **({"eligibility_rules": parsed_elig_rules} if parsed_elig_rules is not None else {}),
                    **({"deadline_input": parsed_deadline_input} if parsed_deadline_input is not None else {}),
                    **({"deadline_rules": parsed_deadline_rules} if parsed_deadline_rules is not None else {}),
                    "agent_status": statuses,
                    "errors": errors,
                }
            )
        except Exception as workflow_error:
            logger.error(
                "Workflow execution interrupted workflow_id=%s trace_id=%s error_type=%s",
                workflow_id,
                trace,
                type(workflow_error).__name__,
            )
            latest = None
            safe_state = {
                **saved,
                "agent_status": statuses,
                "errors": [
                    *errors,
                    {
                        "agent": "WORKFLOW",
                        "code": "WORKFLOW_INTERRUPTED",
                        "message": "Workflow execution was interrupted and may be resumed.",
                        "retryable": True,
                        "failure_category": "TRANSIENT_INFRASTRUCTURE",
                    },
                ],
            }
            try:
                latest = workflow_repository.get_execution(
                    workflow_id,
                    str(actor.organization_id),
                )
                if latest:
                    safe_state = {
                        **latest["workflow_state"],
                        "agent_status": latest["agent_status"],
                        "errors": [
                            *(latest["error_details"] or []),
                            {
                                "agent": "WORKFLOW",
                                "code": "WORKFLOW_INTERRUPTED",
                                "message": "Workflow execution was interrupted and may be resumed.",
                                "retryable": True,
                                "failure_category": "TRANSIENT_INFRASTRUCTURE",
                            },
                        ],
                    }
                workflow_repository.checkpoint(
                    workflow_id,
                    str(actor.organization_id),
                    claim["lease_token"],
                    latest["current_stage"] if latest else record["current_stage"],
                    safe_state["agent_status"],
                    safe_state["errors"],
                    safe_state,
                    "FAILED",
                    latest["dispute_id"] if latest else record["dispute_id"],
                )
            except Exception as checkpoint_error:
                logger.error(
                    "Workflow failure checkpoint failed workflow_id=%s trace_id=%s error_type=%s",
                    workflow_id,
                    trace,
                    type(checkpoint_error).__name__,
                )
            raise HTTPException(
                status_code=503,
                detail="Workflow execution was interrupted and may be resumed using the same idempotency key.",
            ) from None

        status = result["workflow_status"]
        http_response.status_code = {
            "COMPLETED": 201 if execution_created else 200,
            "PARTIAL": 207,
            "FAILED": 409
            if any(error.get("code") == "DUPLICATE_DISPUTE" for error in result.get("errors", []))
            else 400
            if any(error.get("code") == "INVALID_INTAKE" for error in result.get("errors", []))
            else 503
            if any(error.get("code") == "DATABASE_UNAVAILABLE" for error in result.get("errors", []))
            else 500,
        }[status]
        return _workflow_response(workflow_id, result)
    finally:
        await file.close()
        for upload in files or []:
            await upload.close()


@router.get("/{workflow_id}")
async def get_workflow_status(
    workflow_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
):
    try:
        record = workflow_repository.get_execution_status(
            str(workflow_id),
            str(actor.organization_id),
        )
    except (PsycopgError, RuntimeError, ValueError) as status_error:
        logger.warning(
            "Workflow status unavailable error_type=%s",
            type(status_error).__name__,
        )
        raise HTTPException(status_code=503, detail="Workflow status is temporarily unavailable.") from None
    if record is None:
        raise HTTPException(status_code=404, detail="Workflow execution was not found.")
    return _status_payload(record)


@router.get("/{workflow_id}/result", response_model=WorkflowResponse)
async def get_workflow_result(
    workflow_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
):
    """Return persisted agent outputs without exposing intake or document blobs."""
    try:
        record = workflow_repository.get_execution_result(
            str(workflow_id),
            str(actor.organization_id),
        )
    except (PsycopgError, RuntimeError, ValueError) as result_error:
        logger.warning(
            "Workflow result unavailable error_type=%s",
            type(result_error).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="Workflow result is temporarily unavailable.",
        ) from None
    if record is None:
        raise HTTPException(status_code=404, detail="Workflow execution was not found.")

    state = dict(record["workflow_state"])
    state["agent_status"] = record["agent_status"]
    state["errors"] = record["errors"]
    return _workflow_response(
        str(workflow_id),
        state,
        record["workflow_status"],
    )


@router.get("/{workflow_id}/history")
async def get_workflow_history(
    workflow_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
):
    try:
        workflow_id = str(workflow_id)
        organization_id = str(actor.organization_id)
        record = workflow_repository.get_execution_status(workflow_id, organization_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Workflow execution was not found.")
        return {
            "workflow_id": workflow_id,
            "history": workflow_repository.get_execution_history(workflow_id, organization_id),
        }
    except HTTPException:
        raise
    except (PsycopgError, RuntimeError, ValueError) as history_error:
        logger.warning(
            "Workflow history unavailable error_type=%s",
            type(history_error).__name__,
        )
        raise HTTPException(status_code=503, detail="Workflow history is temporarily unavailable.") from None


class ReviewActionRequest(BaseModel):
    action: Literal["APPROVE", "REJECT", "REQUEST_CHANGES", "RESUBMIT", "RESOLVE"]
    reason: str = Field(min_length=3, max_length=2000)
    reviewer_notes: str | None = None


class ReviewLifecycleResponse(BaseModel):
    workflow_id: str
    status: str
    current_reviewer: str | None
    last_action: str | None
    last_action_timestamp: str | None
    last_decision_reason: str | None
    human_approved: bool
    approval_timestamp: str | None
    history: list[dict[str, Any]]
    allowed_actions: list[str]


@router.get("/{workflow_id}/review", response_model=ReviewLifecycleResponse)
async def get_workflow_review_status(
    workflow_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
):
    """Retrieve the current reviewer lifecycle status and decision history for a workflow."""
    try:
        record = workflow_repository.get_execution(
            str(workflow_id),
            str(actor.organization_id),
        )
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("Workflow review lookup failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Workflow review status is temporarily unavailable.") from None

    if record is None:
        raise HTTPException(status_code=404, detail="Workflow execution was not found.")

    lifecycle = initialize_review_lifecycle(record["workflow_state"])
    allowed_actions = list(ALLOWED_TRANSITIONS.get(lifecycle.status, {}).keys())

    return {
        "workflow_id": str(workflow_id),
        "status": lifecycle.status.value,
        "current_reviewer": lifecycle.current_reviewer,
        "last_action": lifecycle.last_action,
        "last_action_timestamp": lifecycle.last_action_timestamp,
        "last_decision_reason": lifecycle.last_decision_reason,
        "human_approved": lifecycle.human_approved,
        "approval_timestamp": lifecycle.approval_timestamp,
        "history": [entry.model_dump(mode="python") for entry in lifecycle.history],
        "allowed_actions": allowed_actions,
    }


@router.post("/{workflow_id}/review", response_model=ReviewLifecycleResponse)
async def submit_workflow_review(
    workflow_id: UUID,
    payload: ReviewActionRequest,
    actor: AuthenticatedActor = Depends(get_current_actor),
):
    """Record an authorized reviewer decision and transition the workflow lifecycle."""
    try:
        updated_lifecycle = apply_review_action(
            workflow_id=str(workflow_id),
            organization_id=str(actor.organization_id),
            actor=actor,
            action=payload.action,
            reason=payload.reason,
            reviewer_notes=payload.reviewer_notes,
        )
        allowed_actions = list(ALLOWED_TRANSITIONS.get(updated_lifecycle.status, {}).keys())
        return {
            "workflow_id": str(workflow_id),
            "status": updated_lifecycle.status.value,
            "current_reviewer": updated_lifecycle.current_reviewer,
            "last_action": updated_lifecycle.last_action,
            "last_action_timestamp": updated_lifecycle.last_action_timestamp,
            "last_decision_reason": updated_lifecycle.last_decision_reason,
            "human_approved": updated_lifecycle.human_approved,
            "approval_timestamp": updated_lifecycle.approval_timestamp,
            "history": [entry.model_dump(mode="python") for entry in updated_lifecycle.history],
            "allowed_actions": allowed_actions,
        }
    except UnauthorizedReviewActionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except InvalidReviewTransitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PsycopgError, RuntimeError) as exc:
        logger.warning("Workflow review persistence failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Review decision could not be recorded.") from None
