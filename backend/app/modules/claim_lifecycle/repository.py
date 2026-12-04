import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from psycopg2.extras import Json

from backend.app.core.database import get_db_connection
from backend.app.core.workflow_crypto import decrypt_workflow_value, encrypt_workflow_value


def _json_default(value):
    if isinstance(value, (Decimal, date, datetime, UUID)):
        return str(value)
    raise TypeError(f"Unsupported claim workflow value: {type(value).__name__}")


def _encoded(value: dict) -> bytes:
    return json.dumps(value, default=_json_default, separators=(",", ":")).encode("utf-8")


def _json(value):
    return Json(value, dumps=lambda item: json.dumps(item, default=_json_default))


def create_claim(claim: dict, organization_id: str, actor: str) -> tuple[str, str]:
    claim_id, workflow_id = uuid4(), uuid4()
    statuses = {"CL-01": "PENDING", "CL-02": "PENDING", "CL-03": "PENDING"}
    state = {
        "claim_id": str(claim_id),
        "workflow_id": str(workflow_id),
        "organization_id": organization_id,
        "claim": claim,
        "agent_status": statuses,
        "current_stage": "CL-01",
        "errors": [],
    }
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO claims
                       (id, organization_id, claim_number, provider_name, provider_npi,
                        member_id, service_date, claim_type, status, total_billed,
                        payload, submitted_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'SUBMITTED',%s,%s,%s)""",
                    (claim_id, UUID(organization_id), claim["claim_number"], claim["provider_name"],
                     claim["provider_npi"], claim["member_id"], claim["service_date"],
                     claim["claim_type"], sum((Decimal(line["billed_amount"]) for line in claim["lines"]), Decimal("0")),
                     Json(claim, dumps=lambda value: json.dumps(value, default=_json_default)), actor),
                )
                cursor.execute(
                    """INSERT INTO claim_workflow_executions
                       (id, claim_id, organization_id, current_stage, overall_status,
                        agent_status, workflow_state)
                       VALUES (%s,%s,%s,'CL-01','RUNNING',%s,%s)""",
                    (workflow_id, claim_id, UUID(organization_id), _json(statuses), encrypt_workflow_value(_encoded(state))),
                )
                cursor.execute(
                    """INSERT INTO claim_lifecycle_events
                       (claim_id, organization_id, agent_id, from_status, to_status,
                        actor_subject, event_data)
                       VALUES (%s,%s,'CL-01',NULL,'SUBMITTED',%s,'{}'::jsonb)""",
                    (claim_id, UUID(organization_id), actor),
                )
        return str(claim_id), str(workflow_id)
    finally:
        connection.close()


def load_execution(claim_id: str, organization_id: str) -> dict[str, Any] | None:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT c.id, c.payload, c.status, c.claim_number,
                          w.id, w.agent_status, w.workflow_state, w.overall_status
                   FROM claims c JOIN claim_workflow_executions w ON w.claim_id=c.id
                   WHERE c.id=%s AND c.organization_id=%s AND w.organization_id=%s""",
                (UUID(claim_id), UUID(organization_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        state = json.loads(decrypt_workflow_value(bytes(row[6])).decode("utf-8"))
        state["claim_id"] = str(row[0])
        state["workflow_id"] = str(row[4])
        state["claim"] = row[1]
        state["claim_status"] = row[2]
        state["claim_number"] = row[3]
        state["agent_status"] = row[5]
        state["workflow_status"] = row[7]
        return state
    finally:
        connection.close()


def persist_step(state: dict, actor: str, *, overall_status: str = "RUNNING") -> None:
    agent = state.get("last_agent")
    claim_id = UUID(state["claim_id"])
    organization_id = UUID(state["organization_id"])
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                if agent == "CL-01":
                    valid = state["claim_intake_result"]["status"] == "VALIDATED"
                    if valid:
                        cursor.execute("UPDATE claims SET status='VALIDATED', updated_at=CURRENT_TIMESTAMP WHERE id=%s AND organization_id=%s AND status='SUBMITTED'", (claim_id, organization_id))
                    cursor.execute("INSERT INTO claim_lifecycle_events (claim_id,organization_id,agent_id,from_status,to_status,actor_subject,event_data) VALUES (%s,%s,'CL-01','SUBMITTED',%s,%s,%s) ON CONFLICT (claim_id,agent_id,to_status) DO NOTHING", (claim_id, organization_id, "VALIDATED" if valid else "VALIDATION_FAILED", actor, _json(state["claim_intake_result"])))
                elif agent == "CL-02":
                    result = state["adjudication_result"]
                    valid = result["status"] == "ADJUDICATED"
                    if valid:
                        cursor.execute("""INSERT INTO claim_adjudications (id,claim_id,organization_id,decisions,total_allowed,member_responsibility,payer_amount,reviewer_note,actor_subject)
                                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (claim_id) DO NOTHING""",
                                       (uuid4(), claim_id, organization_id, Json(result["line_decisions"], dumps=lambda value: json.dumps(value, default=_json_default)), result["total_allowed"], result["member_responsibility"], result["payer_amount"], result.get("reviewer_note"), actor))
                        cursor.execute("UPDATE claims SET status='ADJUDICATED', updated_at=CURRENT_TIMESTAMP WHERE id=%s AND organization_id=%s AND status='VALIDATED'", (claim_id, organization_id))
                    cursor.execute("INSERT INTO claim_lifecycle_events (claim_id,organization_id,agent_id,from_status,to_status,actor_subject,event_data) VALUES (%s,%s,'CL-02','VALIDATED',%s,%s,%s) ON CONFLICT (claim_id,agent_id,to_status) DO NOTHING", (claim_id, organization_id, "ADJUDICATED" if valid else "ADJUDICATION_FAILED", actor, _json(result)))
                elif agent == "CL-03":
                    result = state["payment_result"]
                    cursor.execute("SELECT id FROM claim_adjudications WHERE claim_id=%s AND organization_id=%s", (claim_id, organization_id))
                    adjudication_id = cursor.fetchone()[0]
                    payment_id = uuid4()
                    cursor.execute("""INSERT INTO simulated_claim_payments (id,claim_id,organization_id,adjudication_id,simulation_reference,amount,status,actor_subject)
                                    VALUES (%s,%s,%s,%s,%s,%s,'SIMULATED',%s) ON CONFLICT (claim_id) DO NOTHING RETURNING id""",
                                   (payment_id, claim_id, organization_id, adjudication_id, result["payment_reference"], result["payment_amount"], actor))
                    inserted = cursor.fetchone()
                    if inserted:
                        payment_id = inserted[0]
                    else:
                        cursor.execute("SELECT id FROM simulated_claim_payments WHERE claim_id=%s AND organization_id=%s", (claim_id, organization_id))
                        payment_id = cursor.fetchone()[0]
                    cursor.execute("UPDATE claims SET status='PAYMENT_PROCESSED', updated_at=CURRENT_TIMESTAMP WHERE id=%s AND organization_id=%s AND status='ADJUDICATED'", (claim_id, organization_id))
                    cursor.execute("INSERT INTO claim_lifecycle_events (claim_id,organization_id,agent_id,from_status,to_status,actor_subject,event_data) VALUES (%s,%s,'CL-03','ADJUDICATED','PAYMENT_PROCESSED',%s,%s) ON CONFLICT (claim_id,agent_id,to_status) DO NOTHING", (claim_id, organization_id, actor, _json({"status": "SIMULATED", "amount": result["payment_amount"]})))
                    cursor.execute("INSERT INTO claim_remittances (id,claim_id,organization_id,payment_id,format,payload) VALUES (%s,%s,%s,%s,'SIMULATED_835_SUMMARY',%s) ON CONFLICT (claim_id) DO NOTHING", (uuid4(), claim_id, organization_id, payment_id, _json(result["remittance"])))
                    cursor.execute("UPDATE claims SET status='REMITTANCE_GENERATED', updated_at=CURRENT_TIMESTAMP WHERE id=%s AND organization_id=%s AND status='PAYMENT_PROCESSED'", (claim_id, organization_id))
                    cursor.execute("INSERT INTO claim_lifecycle_events (claim_id,organization_id,agent_id,from_status,to_status,actor_subject,event_data) VALUES (%s,%s,'CL-03','ADJUDICATED','REMITTANCE_GENERATED',%s,%s) ON CONFLICT (claim_id,agent_id,to_status) DO NOTHING", (claim_id, organization_id, actor, _json(result)))
                cursor.execute("""UPDATE claim_workflow_executions
                                  SET current_stage=%s, overall_status=%s, agent_status=%s,
                                      workflow_state=%s, version=version+1,
                                      updated_at=CURRENT_TIMESTAMP
                                  WHERE claim_id=%s AND organization_id=%s""",
                               (state.get("current_stage", "FINALIZE"), overall_status,
                                _json(state["agent_status"]), encrypt_workflow_value(_encoded(state)),
                                claim_id, organization_id))
    finally:
        connection.close()


def save_workflow_state(state: dict, overall_status: str) -> None:
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("""UPDATE claim_workflow_executions
                                  SET current_stage=%s, overall_status=%s, agent_status=%s,
                                      workflow_state=%s, version=version+1,
                                      updated_at=CURRENT_TIMESTAMP
                                  WHERE claim_id=%s AND organization_id=%s""",
                               (state.get("current_stage", "FINALIZE"), overall_status,
                                _json(state["agent_status"]), encrypt_workflow_value(_encoded(state)),
                                UUID(state["claim_id"]), UUID(state["organization_id"])))
    finally:
        connection.close()


def list_claims(organization_id: str, *, limit: int = 100, offset: int = 0) -> list[dict]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("""SELECT c.id,c.claim_number,c.provider_name,c.provider_npi,c.member_id,
                              c.service_date,c.claim_type,c.status,c.total_billed,c.created_at,
                              w.agent_status,ca.total_allowed,p.amount,d.id
                              FROM claims c
                              JOIN claim_workflow_executions w ON w.claim_id=c.id AND w.organization_id=c.organization_id
                              LEFT JOIN claim_adjudications ca ON ca.claim_id=c.id AND ca.organization_id=c.organization_id
                              LEFT JOIN simulated_claim_payments p ON p.claim_id=c.id AND p.organization_id=c.organization_id
                              LEFT JOIN LATERAL (
                                  SELECT id FROM disputes d
                                  WHERE d.claim_record_id=c.id AND d.organization_id=c.organization_id
                                  ORDER BY d.created_at DESC LIMIT 1
                              ) d ON TRUE
                              WHERE c.organization_id=%s
                              ORDER BY c.created_at DESC,c.id LIMIT %s OFFSET %s""",
                           (UUID(organization_id), limit, offset))
            return [{"id":str(r[0]),"claim_number":r[1],"provider_name":r[2],"provider_npi":r[3],
                     "member_id":r[4],"service_date":r[5].isoformat(),"claim_type":r[6],"status":r[7],
                     "total_billed":f"{r[8]:.2f}","created_at":r[9].isoformat(),"agent_status":r[10],
                     "allowed_amount":f"{r[11]:.2f}" if r[11] is not None else None,
                     "paid_amount":f"{r[12]:.2f}" if r[12] is not None else None,
                     "dispute_id":r[13]} for r in cursor.fetchall()]
    finally:
        connection.close()


def get_claim(claim_id: str, organization_id: str) -> dict | None:
    state = load_execution(claim_id, organization_id)
    if state is None:
        return None
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("""SELECT d.id FROM disputes d WHERE d.claim_record_id=%s AND d.organization_id=%s
                              ORDER BY d.created_at DESC LIMIT 1""", (UUID(claim_id), UUID(organization_id)))
            row = cursor.fetchone()
            state["dispute_id"] = row[0] if row else None
            cursor.execute("""SELECT agent_id,from_status,to_status,actor_subject,event_data,created_at
                              FROM claim_lifecycle_events WHERE claim_id=%s AND organization_id=%s
                              ORDER BY created_at,id""", (UUID(claim_id), UUID(organization_id)))
            state["audit_events"] = [
                {"agent_id": r[0], "from_status": r[1], "to_status": r[2],
                 "actor": r[3], "data": r[4], "created_at": r[5].isoformat()}
                for r in cursor.fetchall()
            ]
        return state
    finally:
        connection.close()


def mark_dispute_initiated(claim_id: str, organization_id: str, dispute_id: str, actor: str) -> None:
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("UPDATE claims SET updated_at=CURRENT_TIMESTAMP WHERE id=%s AND organization_id=%s", (UUID(claim_id), UUID(organization_id)))
                if cursor.rowcount != 1:
                    raise ValueError("Claim not found.")
                cursor.execute("INSERT INTO claim_lifecycle_events (claim_id,organization_id,agent_id,from_status,to_status,actor_subject,event_data) VALUES (%s,%s,'PROVIDER',%s,'DISPUTE_INITIATED',%s,%s) ON CONFLICT (claim_id,agent_id,to_status) DO NOTHING", (UUID(claim_id), UUID(organization_id), "REMITTANCE_GENERATED", actor, _json({"dispute_id": dispute_id})))
    finally:
        connection.close()


def mark_provider_agreed(claim_id: str, organization_id: str, actor: str, notes: str = "") -> None:
    """Record provider agreement with payer payment and close the claim without CRM handover."""
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE claims
                    SET status = 'CLOSED_AGREED',
                        provider_decision = 'AGREED',
                        provider_decision_at = CURRENT_TIMESTAMP,
                        provider_decision_by = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s AND status = 'REMITTANCE_GENERATED'
                    """,
                    (actor, UUID(claim_id), UUID(organization_id)),
                )
                if cursor.rowcount != 1:
                    raise ValueError("Claim not found or not in REMITTANCE_GENERATED status.")
                cursor.execute(
                    """
                    INSERT INTO claim_lifecycle_events
                        (claim_id, organization_id, agent_id, from_status, to_status, actor_subject, event_data)
                    VALUES (%s, %s, 'PROVIDER', 'REMITTANCE_GENERATED', 'CLOSED_AGREED', %s, %s)
                    ON CONFLICT (claim_id, agent_id, to_status) DO NOTHING
                    """,
                    (
                        UUID(claim_id),
                        UUID(organization_id),
                        actor,
                        _json({"decision": "AGREED", "notes": notes.strip()}),
                    ),
                )
    finally:
        connection.close()


def list_financial_records(table: str, organization_id: str, *, limit: int = 100, offset: int = 0) -> list[dict]:
    if table not in {"simulated_claim_payments", "claim_remittances"}:
        raise ValueError("Unsupported financial record table.")
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            if table == "simulated_claim_payments":
                cursor.execute("""SELECT p.id,p.claim_id,c.claim_number,p.amount,p.status,p.simulation_reference,p.created_at
                                  FROM simulated_claim_payments p JOIN claims c ON c.id=p.claim_id AND c.organization_id=p.organization_id
                                  WHERE p.organization_id=%s ORDER BY p.created_at DESC,p.id LIMIT %s OFFSET %s""",
                               (UUID(organization_id), limit, offset))
                return [{"id":str(r[0]),"claim_id":str(r[1]),"claim_number":r[2],"amount":f"{r[3]:.2f}","status":r[4],"reference":r[5],"created_at":r[6].isoformat()} for r in cursor.fetchall()]
            cursor.execute("""SELECT r.id,r.claim_id,c.claim_number,r.payment_id,r.payload,r.created_at
                              FROM claim_remittances r JOIN claims c ON c.id=r.claim_id AND c.organization_id=r.organization_id
                              WHERE r.organization_id=%s ORDER BY r.created_at DESC,r.id LIMIT %s OFFSET %s""",
                           (UUID(organization_id), limit, offset))
            return [{"id":str(r[0]),"claim_id":str(r[1]),"claim_number":r[2],"payment_id":str(r[3]),"remittance":r[4],"created_at":r[5].isoformat()} for r in cursor.fetchall()]
    finally:
        connection.close()
