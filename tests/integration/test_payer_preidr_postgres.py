import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from psycopg2 import Error as PsycopgError
from starlette.requests import Request

from backend.app.core import authorization
from backend.app.core.authorization import (
    AuthenticatedActor,
    Role,
    get_current_actor,
)
from backend.app.core.database import get_db_connection
from backend.app.main import app
from backend.app.modules.payer_preidr.agents.similar_dispute_agent import (
    similar_dispute_agent,
)
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.repositories import (
    dispute_repository,
    workflow_repository,
)


_RUN_POSTGRES_TESTS = os.getenv("RUN_PAYER_PREIDR_POSTGRES_TESTS") == "1"
pytestmark = pytest.mark.skipif(
    not _RUN_POSTGRES_TESTS,
    reason="Set RUN_PAYER_PREIDR_POSTGRES_TESTS=1 to run against healthcare_dispute_db.",
)


def _assert_target_database() -> None:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            database_name = cursor.fetchone()[0]
        if database_name != "healthcare_dispute_db":
            raise AssertionError(
                "PostgreSQL integration tests are restricted to healthcare_dispute_db."
            )
    finally:
        connection.close()


@pytest.fixture
def postgres_organizations() -> Iterator[dict[str, Any]]:
    _assert_target_database()
    organization_ids = [uuid4(), uuid4(), uuid4()]
    organization_names = [
        f"PAYER_PREIDR_IT_{organization_id.hex}"
        for organization_id in organization_ids
    ]

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                for organization_id, organization_name in zip(
                    organization_ids,
                    organization_names,
                    strict=True,
                ):
                    cursor.execute(
                        """
                        INSERT INTO organizations (id, name, active)
                        VALUES (%s, %s, TRUE)
                        """,
                        (organization_id, organization_name),
                    )
    finally:
        connection.close()

    test_scope = {
        "first": str(organization_ids[0]),
        "second": str(organization_ids[1]),
        "third": str(organization_ids[2]),
        "ids": organization_ids,
        "names": organization_names,
        "dispute_rows": [],
        "workflow_rows": [],
        "membership_rows": [],
        "idempotency_keys": [],
    }
    try:
        yield test_scope
    finally:
        # These fresh, uniquely named test tenants contain only records created by
        # this fixture; existing organizations and their records are never targeted.
        connection = get_db_connection()
        try:
            with connection:
                with connection.cursor() as cursor:
                    for organization_id, idempotency_hash in test_scope[
                        "idempotency_keys"
                    ]:
                        cursor.execute(
                            """
                            SELECT id FROM workflow_executions
                            WHERE organization_id = %s AND idempotency_key = %s
                            """,
                            (organization_id, idempotency_hash),
                        )
                        row = cursor.fetchone()
                        if row and (str(row[0]), organization_id) not in test_scope[
                            "workflow_rows"
                        ]:
                            test_scope["workflow_rows"].append(
                                (str(row[0]), organization_id)
                            )
                    for workflow_id, organization_id in test_scope["workflow_rows"]:
                        cursor.execute(
                            """
                            SELECT id FROM disputes
                            WHERE workflow_execution_id = %s
                              AND organization_id = %s
                            """,
                            (workflow_id, organization_id),
                        )
                        row = cursor.fetchone()
                        if row and (row[0], organization_id) not in test_scope[
                            "dispute_rows"
                        ]:
                            test_scope["dispute_rows"].append(
                                (row[0], organization_id)
                            )
                    for dispute_id, organization_id in test_scope["dispute_rows"]:
                        cursor.execute(
                            "DELETE FROM disputes WHERE id = %s AND organization_id = %s",
                            (dispute_id, organization_id),
                        )
                    for workflow_id, organization_id in test_scope["workflow_rows"]:
                        cursor.execute(
                            "DELETE FROM workflow_executions WHERE id = %s AND organization_id = %s",
                            (workflow_id, organization_id),
                        )
                    for issuer, subject, organization_id in test_scope[
                        "membership_rows"
                    ]:
                        cursor.execute(
                            """
                            DELETE FROM organization_memberships
                            WHERE issuer = %s AND subject = %s AND organization_id = %s
                            """,
                            (issuer, subject, organization_id),
                        )
                    for organization_id, organization_name in zip(
                        organization_ids,
                        organization_names,
                        strict=True,
                    ):
                        cursor.execute(
                            """
                            DELETE FROM organizations
                            WHERE id = %s AND name = %s
                            """,
                            (organization_id, organization_name),
                        )
        finally:
            connection.close()


def _synthetic_dispute(suffix: str) -> dict[str, Any]:
    service_date = date(2026, 10, 15)
    timestamp = datetime.now(timezone.utc).isoformat()
    return {
        "id": f"PD-PGTEST-{suffix}",
        "claimId": f"CLM-PGTEST-{suffix}",
        "provider": "Payer Pre-IDR Synthetic Provider",
        "member": "Payer Pre-IDR Synthetic Member",
        "serviceDate": service_date.isoformat(),
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "assignedUser": "PYIDR_INTEGRATION_TEST",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
        "adjustments": "0.00",
        "memberResponsibility": "0.00",
        "reason": "Synthetic payment discrepancy for PostgreSQL integration testing",
        "currentStage": "Pre-IDR Review",
        "status": "Pending",
        "priority": "Medium",
        "claimType": "Professional",
        "pos": "11",
        "claimReviewComplete": False,
        "claim": {
            "claimType": "Professional",
            "serviceDate": service_date.isoformat(),
            "placeOfService": "11",
            "billedAmount": "1500.00",
            "allowedAmount": "1200.00",
            "paidAmount": "1000.00",
            "adjustments": "0.00",
            "memberResponsibility": "0.00",
            "diagnosisCodes": ["J18.9"],
            "procedureCodes": ["99213"],
        },
        "auditHistory": [
            {
                "date": date.today().isoformat(),
                "timestamp": timestamp,
                "action": "Synthetic PostgreSQL integration test",
                "user": "PYIDR_INTEGRATION_TEST",
            }
        ],
    }


def _create_execution(
    organization_id: str,
    idempotency_key: str | None = None,
    test_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    proposed_id = str(uuid4())
    result = workflow_repository.create_or_get_execution(
        execution_id=proposed_id,
        idempotency_key=idempotency_key or f"pgtest:{uuid4().hex}",
        request_hash=uuid4().hex,
        intake_payload={"claimId": f"CLM-PGTEST-{uuid4().hex}"},
        document_extension=".txt",
        document_content=b"Synthetic PostgreSQL integration document.",
        organization_id=organization_id,
    )
    if test_scope is not None and result["created"]:
        test_scope["workflow_rows"].append((result["id"], organization_id))
    return result


def _save_synthetic_dispute(
    dispute: dict[str, Any],
    organization_id: str,
    test_scope: dict[str, Any],
) -> None:
    dispute_repository.save_dispute(dispute, organization_id)
    test_scope["dispute_rows"].append((dispute["id"], organization_id))


def test_postgres_end_to_end_persists_all_eight_agent_results(
    postgres_organizations,
):
    organization_id = postgres_organizations["first"]
    historical = _synthetic_dispute(uuid4().hex)
    _save_synthetic_dispute(historical, organization_id, postgres_organizations)
    idempotency_key = f"pgtest:{uuid4().hex}"
    postgres_organizations["idempotency_keys"].append(
        (
            organization_id,
            hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest(),
        )
    )

    actor = AuthenticatedActor(
        issuer="https://payer-preidr-integration.invalid",
        subject="PYIDR_INTEGRATION_TEST",
        organization_id=postgres_organizations["ids"][0],
        role=Role.PAYER_ADMINISTRATOR,
    )
    original_actor = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor
    document = (
        Path(__file__).resolve().parents[1] / "fixtures" / "integration_eob.txt"
    ).read_bytes()
    intake = {
        "claimId": "CLM-INT-1001",
        "provider": "Integration Test Provider",
        "member": "Integration Test Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "assignedUser": "PYIDR_INTEGRATION_TEST",
        "amount": "500.00",
        "reason": "Payment discrepancy",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
    }
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps(intake),
                    "generate_communication_draft": "true",
                    "communication_template": "INTERNAL_REVIEWER_SUMMARY",
                },
                files=[
                    ("file", ("integration_eob.txt", document, "text/plain")),
                    ("files", ("integration_eob_copy.txt", document, "text/plain")),
                ],
                headers={"Idempotency-Key": idempotency_key},
            )
            assert response.status_code == 201, response.text
            workflow_id = response.json()["workflow_id"]
            postgres_organizations["workflow_rows"].append(
                (workflow_id, organization_id)
            )
            result_response = client.get(
                f"/api/payer-preidr/workflows/{workflow_id}/result"
            )
            foreign_actor = AuthenticatedActor(
                issuer=actor.issuer,
                subject=actor.subject,
                organization_id=postgres_organizations["ids"][1],
                role=Role.PAYER_ADMINISTRATOR,
            )
            app.dependency_overrides[get_current_actor] = lambda: foreign_actor
            foreign_result_response = client.get(
                f"/api/payer-preidr/workflows/{workflow_id}/result"
            )
            app.dependency_overrides[get_current_actor] = lambda: actor
    finally:
        if original_actor is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original_actor

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["execution_success"] is True
    assert set(body["agent_status"]) == set(PAYER_PREIDR_AGENT_IDS)
    assert set(body["agent_status"].values()) == {"COMPLETED"}
    assert len(body["data"]["document_results"]) == 2
    assert body["data"]["payment_validation_result"]["agent_id"] == "PY-06"
    assert body["data"]["evidence_readiness_result"]["agent_id"] == "PY-09"
    assert (
        body["data"]["communication_quality_result"]["human_review_required"]
        is True
    )
    assert body["data"]["similar_dispute_result"]["agent_id"] == "PY-14"
    assert result_response.status_code == 200
    assert result_response.json()["workflow_status"] == "COMPLETED"
    assert result_response.json()["data"]["communication_quality_result"][
        "human_review_required"
    ] is True
    assert foreign_result_response.status_code == 404

    record = workflow_repository.get_execution(workflow_id, organization_id)
    assert record is not None
    assert record["document_content"] == document
    assert set(record["workflow_state"]["agent_status"]) == set(PAYER_PREIDR_AGENT_IDS)
    assert {
        "document_result",
        "document_results",
        "reconciliation_result",
        "validation_result",
        "payment_validation_result",
        "evidence_readiness_result",
        "communication_quality_result",
        "similar_dispute_result",
    }.issubset(record["workflow_state"])
    assert record["workflow_state"]["communication_quality_result"][
        "human_review_required"
    ] is True

    recovered_dispute = dispute_repository.find_dispute_by_workflow_execution_id(
        workflow_id,
        organization_id,
    )
    if recovered_dispute is not None:
        postgres_organizations["dispute_rows"].append(
            (recovered_dispute["id"], organization_id)
        )
    assert recovered_dispute is not None
    assert recovered_dispute["claimId"] == intake["claimId"]
    assert recovered_dispute["auditHistory"][0]["user"] == "PYIDR_INTEGRATION_TEST"

    history = workflow_repository.get_execution_history(workflow_id, organization_id)
    stages = [event["stage"] for event in history]
    assert stages[0] == "STARTED"
    assert stages[-1] == "FINALIZE"
    assert [stage for stage in stages if stage in PAYER_PREIDR_AGENT_IDS] == list(
        PAYER_PREIDR_AGENT_IDS
    )


def test_postgres_tenant_scoping_and_historical_dispute_retrieval(
    postgres_organizations,
):
    first_tenant = postgres_organizations["first"]
    second_tenant = postgres_organizations["second"]
    third_tenant = postgres_organizations["third"]
    first_dispute = _synthetic_dispute(uuid4().hex)
    second_dispute = _synthetic_dispute(uuid4().hex)
    foreign_dispute = _synthetic_dispute(uuid4().hex)
    foreign_history_one = _synthetic_dispute(uuid4().hex)
    foreign_history_two = _synthetic_dispute(uuid4().hex)
    single_record_tenant_dispute = _synthetic_dispute(uuid4().hex)
    first_dispute["claim"] = {"diagnosisCodes": []}
    for dispute, tenant_id in (
        (first_dispute, first_tenant),
        (second_dispute, first_tenant),
        (foreign_dispute, second_tenant),
        (foreign_history_one, second_tenant),
        (foreign_history_two, second_tenant),
        (single_record_tenant_dispute, third_tenant),
    ):
        _save_synthetic_dispute(dispute, tenant_id, postgres_organizations)

    historical = dispute_repository.find_historical_disputes(
        first_dispute["id"],
        first_tenant,
    )
    assert {item["id"] for item in historical} == {second_dispute["id"]}
    multiple_historical = dispute_repository.find_historical_disputes(
        foreign_dispute["id"],
        second_tenant,
    )
    assert {item["id"] for item in multiple_historical} == {
        foreign_history_one["id"],
        foreign_history_two["id"],
    }
    assert (
        dispute_repository.find_historical_disputes(
            single_record_tenant_dispute["id"],
            third_tenant,
        )
        == []
    )

    def analyze_similar(
        dispute: dict[str, Any],
        tenant_id: str,
    ) -> dict[str, Any]:
        return similar_dispute_agent.analyze(
            {
                "dispute": dispute,
                "reconciliation_result": {
                    "status": "RECONCILED",
                    "comparisons": {},
                },
                "validation_result": {"status": "VALID", "issues": []},
                "payment_validation_result": {"status": "PASSED"},
                "evidence_readiness_result": {"readiness_status": "READY"},
                "communication_quality_result": {},
            },
            organization_id=tenant_id,
        )

    similar = analyze_similar(first_dispute, first_tenant)
    assert similar["status"] == "MATCHES_FOUND"
    assert [item["dispute_id"] for item in similar["similar_disputes"]] == [
        second_dispute["id"]
    ]
    multiple_similar = analyze_similar(foreign_dispute, second_tenant)
    assert {
        item["dispute_id"] for item in multiple_similar["similar_disputes"]
    } == {foreign_history_one["id"], foreign_history_two["id"]}
    no_similar = analyze_similar(single_record_tenant_dispute, third_tenant)
    assert no_similar["status"] == "INSUFFICIENT_DATA"

    foreign_identity = {
        "claimId": foreign_dispute["claimId"],
        "provider": foreign_dispute["provider"],
        "member": foreign_dispute["member"],
        "serviceDate": foreign_dispute["serviceDate"],
    }
    assert dispute_repository.find_existing_disputes(
        foreign_identity,
        first_tenant,
    ) == []
    assert [
        item["id"]
        for item in dispute_repository.find_existing_disputes(
            foreign_identity,
            second_tenant,
        )
    ] == [foreign_dispute["id"]]

    execution = _create_execution(first_tenant, test_scope=postgres_organizations)
    assert workflow_repository.get_execution(execution["id"], second_tenant) is None
    assert workflow_repository.get_execution_status(execution["id"], second_tenant) is None
    assert workflow_repository.get_execution_history(execution["id"], second_tenant) == []


def test_postgres_authorization_uses_tenant_membership(
    postgres_organizations,
    monkeypatch,
):
    issuer = "https://payer-preidr-integration.invalid"
    subject = "PYIDR_INTEGRATION_TEST"
    first_organization = postgres_organizations["ids"][0]
    second_organization = postgres_organizations["ids"][1]

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO organization_memberships (
                        issuer, subject, organization_id, role, active
                    )
                    VALUES (%s, %s, %s, 'DISPUTE_ANALYST', TRUE),
                           (%s, %s, %s, 'REVIEWER', FALSE)
                    """,
                    (
                        issuer,
                        subject,
                        first_organization,
                        issuer,
                        subject,
                        second_organization,
                    ),
                )
                postgres_organizations["membership_rows"].extend(
                    (
                        (issuer, subject, first_organization),
                        (issuer, subject, second_organization),
                    )
                )
    finally:
        connection.close()

    monkeypatch.setattr(
        authorization,
        "_oidc_configuration",
        lambda: (issuer, "payer-preidr-integration", "https://keys.invalid"),
    )
    def decode_synthetic_token(
        token: str,
        configured_issuer: str,
        audience: str,
        jwks_url: str,
    ) -> dict[str, str]:
        assert token == "synthetic-test-token"
        assert audience == "payer-preidr-integration"
        assert jwks_url == "https://keys.invalid"
        return {"iss": configured_issuer, "sub": subject}

    monkeypatch.setattr(authorization, "_decode_bearer_token", decode_synthetic_token)
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="synthetic-test-token",
    )

    def request_for(organization_id: UUID) -> Request:
        return Request(
            {
                "type": "http",
                "headers": [
                    (b"x-organization-id", str(organization_id).encode("ascii"))
                ],
            }
        )

    actor = authorization.get_current_actor(
        request_for(first_organization),
        credentials,
    )
    assert actor.organization_id == first_organization
    assert actor.subject == subject

    with pytest.raises(HTTPException) as raised:
        authorization.get_current_actor(
            request_for(second_organization),
            credentials,
        )
    assert raised.value.status_code == 403
    with pytest.raises(HTTPException) as raised:
        authorization.get_current_actor(
            request_for(postgres_organizations["ids"][2]),
            credentials,
        )
    assert raised.value.status_code == 403


def test_postgres_idempotency_checkpoint_and_recovery_round_trip(
    postgres_organizations,
):
    organization_id = postgres_organizations["first"]
    execution_id = str(uuid4())
    key = f"pgtest:{uuid4().hex}"
    request_hash = uuid4().hex
    args = (
        execution_id,
        key,
        request_hash,
        {"claimId": f"CLM-PGTEST-{uuid4().hex}"},
        ".txt",
        b"Synthetic checkpoint document.",
    )
    first = workflow_repository.create_or_get_execution(
        *args,
        organization_id=organization_id,
    )
    postgres_organizations["idempotency_keys"].append(
        (
            organization_id,
            hashlib.sha256(key.encode("utf-8")).hexdigest(),
        )
    )
    if first["created"]:
        postgres_organizations["workflow_rows"].append(
            (first["id"], organization_id)
        )
    repeated = workflow_repository.create_or_get_execution(
        str(uuid4()),
        key,
        request_hash,
        args[3],
        args[4],
        args[5],
        organization_id=organization_id,
    )
    assert first["created"] is True
    assert repeated == {
        "id": first["id"],
        "request_hash": request_hash,
        "created": False,
    }
    with pytest.raises(workflow_repository.IdempotencyConflict):
        workflow_repository.create_or_get_execution(
            str(uuid4()),
            key,
            uuid4().hex,
            args[3],
            args[4],
            args[5],
            organization_id=organization_id,
        )

    claim = workflow_repository.claim_execution(first["id"], organization_id)
    assert claim["state"] == "CLAIMED"
    state = {
        "duplicate_check_status": "INDETERMINATE",
        "duplicate_check_review_required": True,
        "document_result": {"status": "FIELDS_EXTRACTED"},
        "reconciliation_result": {"status": "REVIEW_REQUIRED"},
        "validation_result": {"status": "REVIEW_REQUIRED"},
        "payment_validation_result": {"agent_id": "PY-06"},
        "evidence_readiness_result": {"agent_id": "PY-09"},
        "communication_quality_result": {
            "agent_id": "PY-10",
            "human_review_required": True,
        },
        "similar_dispute_result": {"agent_id": "PY-14"},
        "last_duration_ms": 1,
    }
    statuses = {agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS}
    workflow_repository.checkpoint(
        first["id"],
        organization_id,
        claim["lease_token"],
        "PY-09",
        statuses,
        [],
        state,
    )
    saved = workflow_repository.get_execution(first["id"], organization_id)
    assert saved is not None
    assert saved["workflow_state"]["duplicate_check_status"] == "INDETERMINATE"
    assert saved["workflow_state"]["duplicate_check_review_required"] is True
    assert saved["workflow_state"]["communication_quality_result"][
        "human_review_required"
    ] is True

    statuses["PY-10"] = "FAILED"
    errors = [
        {
            "agent": "PY-10",
            "code": "DATABASE_UNAVAILABLE",
            "retryable": True,
            "failure_category": "DATABASE_CONNECTION",
        }
    ]
    workflow_repository.checkpoint(
        first["id"],
        organization_id,
        claim["lease_token"],
        "PY-10",
        statuses,
        errors,
        state,
        overall_status="PARTIAL",
    )
    recovery = workflow_repository.claim_execution(first["id"], organization_id)
    assert recovery["state"] == "CLAIMED"
    recovering_record = workflow_repository.get_execution(first["id"], organization_id)
    assert recovering_record is not None
    assert recovering_record["recovery_status"] == "RECOVERING"
    assert recovering_record["workflow_state"]["duplicate_check_review_required"] is True

    workflow_repository.checkpoint(
        first["id"],
        organization_id,
        recovery["lease_token"],
        "FINALIZE",
        {agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        [],
        state,
        overall_status="COMPLETED",
    )
    completed = workflow_repository.get_execution(first["id"], organization_id)
    assert completed is not None
    assert completed["overall_status"] == "COMPLETED"
    assert completed["recovery_status"] == "RECOVERED"
    assert workflow_repository.claim_execution(first["id"], organization_id) == {
        "state": "COMPLETED"
    }
    assert any(
        event["stage"] == "RECOVERY"
        for event in workflow_repository.get_execution_history(
            first["id"],
            organization_id,
        )
    )


def test_postgres_expired_lease_recovers_after_process_restart(
    postgres_organizations,
):
    organization_id = postgres_organizations["first"]
    execution = _create_execution(
        organization_id,
        test_scope=postgres_organizations,
    )
    claim = workflow_repository.claim_execution(execution["id"], organization_id)
    assert claim["state"] == "CLAIMED"

    completed_agents = {
        "PY-01",
        "PY-02",
        "PY-03",
        "PY-04",
        "PY-06",
        "PY-09",
    }
    statuses = {
        agent: "COMPLETED" if agent in completed_agents else "PENDING"
        for agent in PAYER_PREIDR_AGENT_IDS
    }
    state = {
        "agent_status": statuses,
        "errors": [],
        "duplicate_check_status": "INDETERMINATE",
        "duplicate_check_review_required": True,
        "dispute": {"id": f"PD-PGTEST-{uuid4().hex}"},
        "document_result": {"status": "FIELDS_EXTRACTED"},
        "reconciliation_result": {"status": "RECONCILED"},
        "validation_result": {"status": "VALID"},
        "payment_validation_result": {"agent_id": "PY-06"},
        "evidence_readiness_result": {"agent_id": "PY-09"},
        "last_duration_ms": 1,
    }
    workflow_repository.checkpoint(
        execution["id"],
        organization_id,
        claim["lease_token"],
        "PY-09",
        statuses,
        [],
        state,
    )

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE workflow_executions
                    SET lease_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second'
                    WHERE id = %s AND organization_id = %s
                      AND lease_token = %s
                    """,
                    (
                        execution["id"],
                        postgres_organizations["ids"][0],
                        claim["lease_token"],
                    ),
                )
                assert cursor.rowcount == 1
    finally:
        connection.close()

    restart_script = """
import json
import sys
from backend.app.core.database import close_db_pool
from backend.app.modules.payer_preidr.repositories import workflow_repository

execution_id, organization_id = sys.argv[1:3]
record = workflow_repository.get_execution(execution_id, organization_id)
if record is None:
    raise RuntimeError("Persisted workflow was not found after restart.")
claim = workflow_repository.claim_execution(execution_id, organization_id)
if claim.get("state") != "CLAIMED":
    raise RuntimeError("Expired execution lease was not reclaimed.")
statuses = dict(record["agent_status"])
statuses["PY-10"] = "FAILED"
errors = [{
    "agent": "PY-10",
    "code": "DATABASE_UNAVAILABLE",
    "retryable": True,
    "failure_category": "DATABASE_CONNECTION",
}]
state = dict(record["workflow_state"])
state["agent_status"] = statuses
state["errors"] = errors
workflow_repository.checkpoint(
    execution_id,
    organization_id,
    claim["lease_token"],
    "PY-10",
    statuses,
    errors,
    state,
    overall_status="PARTIAL",
)
persisted = workflow_repository.get_execution(execution_id, organization_id)
if persisted is None:
    raise RuntimeError("Recovered workflow was not persisted.")
print("PG_RESTART_RESULT=" + json.dumps({
    "claim_state": claim["state"],
    "recovery_status": persisted["recovery_status"],
    "duplicate_check_review_required":
        persisted["workflow_state"]["duplicate_check_review_required"],
    "completed_agent_results": [
        key for key in (
            "document_result",
            "reconciliation_result",
            "validation_result",
            "payment_validation_result",
            "evidence_readiness_result",
        )
        if key in persisted["workflow_state"]
    ],
}))
close_db_pool()
"""
    restarted = subprocess.run(
        [
            sys.executable,
            "-c",
            restart_script,
            execution["id"],
            organization_id,
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )
    assert restarted.returncode == 0, restarted.stderr
    result_line = next(
        line
        for line in restarted.stdout.splitlines()
        if line.startswith("PG_RESTART_RESULT=")
    )
    restart_result = json.loads(result_line.removeprefix("PG_RESTART_RESULT="))
    assert restart_result["claim_state"] == "CLAIMED"
    assert restart_result["recovery_status"] == "RECOVERING"
    assert restart_result["duplicate_check_review_required"] is True
    assert len(restart_result["completed_agent_results"]) == 5

    partial = workflow_repository.get_execution(execution["id"], organization_id)
    assert partial is not None
    assert partial["overall_status"] == "PARTIAL"
    assert partial["workflow_state"]["document_result"]["status"] == "FIELDS_EXTRACTED"
    assert partial["agent_status"]["PY-10"] == "FAILED"

    retry = workflow_repository.claim_execution(execution["id"], organization_id)
    assert retry["state"] == "CLAIMED"
    workflow_repository.checkpoint(
        execution["id"],
        organization_id,
        retry["lease_token"],
        "FINALIZE",
        {agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        [],
        partial["workflow_state"],
        overall_status="COMPLETED",
    )
    completed = workflow_repository.get_execution(execution["id"], organization_id)
    assert completed is not None
    assert completed["recovery_status"] == "RECOVERED"
    assert workflow_repository.claim_execution(execution["id"], organization_id) == {
        "state": "COMPLETED"
    }


def test_postgres_dispute_and_audit_writes_roll_back_together(
    postgres_organizations,
):
    organization_id = postgres_organizations["first"]
    dispute = _synthetic_dispute(uuid4().hex)
    dispute["auditHistory"][0]["date"] = "not-a-date"

    with pytest.raises(PsycopgError):
        dispute_repository.save_dispute(dispute, organization_id)

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*)
                FROM disputes
                WHERE id = %s AND organization_id = %s
                """,
                (dispute["id"], postgres_organizations["ids"][0]),
            )
            assert cursor.fetchone()[0] == 0
    finally:
        connection.close()
