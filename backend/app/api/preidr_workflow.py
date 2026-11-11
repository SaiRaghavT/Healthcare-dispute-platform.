import hashlib
import json
import logging
import re
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.graph.preidr_workflow_graph import (
    preidr_workflow_graph,
)
from backend.app.modules.payer_preidr.repositories import workflow_repository
from backend.app.modules.payer_preidr.services.document_extraction_service import MAX_FILE_SIZE
from backend.app.modules.payer_preidr.services.document_upload_service import (
    DocumentUploadError,
    validate_uploaded_document,
)
from backend.app.modules.payer_preidr.services.intake_service import validate_intake


MAX_INTAKE_JSON_SIZE = 64 * 1024
_SAFE_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_AGENTS = ("PY-01", "PY-02", "PY-03", "PY-04", "PY-06")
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


class WorkflowData(BaseModel):
    dispute: dict[str, Any] | None = None
    document_result: dict[str, Any] | None = None
    reconciliation_result: dict[str, Any] | None = None
    validation_result: dict[str, Any] | None = None
    payment_validation_result: dict[str, Any] | None = None


class WorkflowResponse(BaseModel):
    success: bool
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
    agent_status = dict(
        state.get("agent_status", {agent: "PENDING" for agent in _AGENTS})
    )
    for agent in _AGENTS:
        agent_status.setdefault(
            agent,
            "SKIPPED" if result_status in ("COMPLETED", "PARTIAL", "FAILED") else "PENDING",
        )
    return {
        "success": result_status == "COMPLETED",
        "workflow_id": workflow_id,
        "workflow_status": result_status,
        "agent_status": agent_status,
        "errors": state.get("errors", []),
        "data": {
            key: state.get(key)
            for key in (
                "dispute",
                "document_result",
                "reconciliation_result",
                "validation_result",
                "payment_validation_result",
            )
        },
    }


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
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Run or safely resume the durable four-agent workflow."""
    try:
        if len(dispute.encode("utf-8")) > MAX_INTAKE_JSON_SIZE:
            raise HTTPException(status_code=413, detail="Dispute intake payload is too large.")
        try:
            intake_payload = json.loads(dispute, parse_constant=_reject_nonfinite_json)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="dispute must be a valid JSON object.") from exc
        if not isinstance(intake_payload, dict) or any(
            not isinstance(value, (str, int, float, bool, type(None)))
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
        if not file.filename or not file.filename.strip():
            raise HTTPException(status_code=400, detail="Uploaded filename is required.")
        content = await file.read(MAX_FILE_SIZE + 1)
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="Document exceeds the 10 MB size limit.")
        try:
            extension = validate_uploaded_document(file.filename, content)
        except DocumentUploadError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None

        payload_bytes = json.dumps(
            intake_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        request_hash = hashlib.sha256(
            payload_bytes + b"\0" + extension.encode("ascii") + b"\0" + content
        ).hexdigest()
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
                document_extension=extension,
                document_content=content,
                organization_id=str(actor.organization_id),
                trace_id=trace,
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

        saved = record["workflow_state"]
        statuses = dict(saved.get("agent_status", {agent: "PENDING" for agent in _AGENTS}))
        for agent in _AGENTS:
            statuses.setdefault(agent, "PENDING")
        errors = list(record["error_details"] or [])
        retryable_agents = {
            error.get("agent")
            for error in errors
            if error.get("retryable") and error.get("agent")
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
                    "filename": f"document{record['document_extension']}",
                    "content": record["document_content"],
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
