"""Real A06 routes and PostgreSQL repositories on an explicitly disposable target."""

from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import import_module
import hashlib
import json
import os
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend.app.core import database, human_auth
from backend.app.modules.provider_preidr.services.A08_document_processing import repository
from tests.support.a06_db_bootstrap import HEAD, assert_catalog
from tests.support.postgres_isolation import create_verified_test_engine

a06 = import_module("backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.router")
PREFIX = "/api/v1/provider-preidr"
PATH = f"{PREFIX}/deadline-intelligence"


@pytest.fixture(scope="module")
def engine():
    if not os.getenv("PROVIDER_PREIDR_TEST_DATABASE_URL_A06"):
        pytest.skip("A06 PostgreSQL blocked: no explicitly approved PROVIDER_PREIDR_TEST_DATABASE_URL_A06")
    guarded = create_verified_test_engine("a06")
    try:
        with guarded.connect() as conn:
            assert_catalog(conn, HEAD)
        yield guarded
    finally:
        guarded.dispose()


def seed_tenant(conn, *, seed_claim=True):
    ids = {key: uuid4() for key in ("org", "user", "role", "claim", "intake", "dispute", "document")}
    ids["label"] = str(ids["org"])
    ids["sha"] = hashlib.sha256(f"synthetic evidence {ids['label']}".encode()).hexdigest()
    ids["metadata"] = json.dumps({"claim_id": str(ids["claim"])})
    ids["claim_data"] = json.dumps({"lines": [{"line_number": 1}]})
    for statement in (
        "INSERT INTO public.organization (organization_id, organization_name, organization_type) VALUES (:org, :label, 'PROVIDER')",
        """INSERT INTO public.app_user (user_id, email, email_normalized, full_name, display_name)
           VALUES (:user, :label || '@example.invalid', :label || '@example.invalid', 'Synthetic reviewer', 'Synthetic reviewer')""",
        "INSERT INTO public.role (role_id, role_name, organization_type) VALUES (:role, :label, 'PROVIDER')",
        """INSERT INTO public.user_organization (user_id, organization_id, role_id, organization_type)
           VALUES (:user, :org, :role, 'PROVIDER')""",
        """INSERT INTO public.claim_intake (intake_id, source_system, source_claim_id, provider_organization_id)
           VALUES (:intake, 'A06_SYNTHETIC', :label, :org)""",
        """INSERT INTO public.canonical_claim (canonical_claim_id, intake_id, provider_organization_id,
           registered_by_user_id, source_system, source_claim_id, source_payload_sha256, normalized_claim)
           VALUES (:claim, :intake, :org, :user, 'A06_SYNTHETIC', :label, :sha, CAST(:claim_data AS jsonb))""",
        """INSERT INTO public.dispute_case (dispute_id, organization_id, dispute_reference, dispute_type,
           workflow_side, title, organization_type)
           VALUES (:dispute, :org, :label, 'SINGLE', 'PROVIDER', 'Synthetic dispute', 'PROVIDER')""",
        "INSERT INTO public.dispute_party (dispute_id, organization_id) VALUES (:dispute, :org)",
        """INSERT INTO public.document (document_id, organization_id, dispute_id, uploaded_by, document_type,
           document_name, storage_uri, content_sha256, mime_type, visibility, metadata)
           VALUES (:document, :org, :dispute, :user, 'REMITTANCE', 'Synthetic evidence', :label, :sha,
                   'application/pdf', 'ORGANIZATION_PRIVATE', CAST(:metadata AS jsonb))""",
        """INSERT INTO public.document_version (document_id, version_number, storage_uri, content_sha256,
           file_size_bytes, mime_type, metadata, uploaded_by_user_id)
           VALUES (:document, 1, :label, :sha, 100, 'application/pdf', CAST(:metadata AS jsonb), :user)""",
    ):
        if seed_claim or not statement.startswith(("INSERT INTO public.claim_intake", "INSERT INTO public.canonical_claim")):
            conn.execute(text(statement), ids)
    return ids


@pytest.fixture
def harness(engine, monkeypatch, request):
    # Evidence reflection uses a separate connection, so fixtures must be visible there.
    # Keep these UUID-isolated records in the approved disposable target for review.
    with engine.begin() as conn:
        pilot = getattr(request, "param", "") == "registered-pilot"
        owner = seed_tenant(conn, seed_claim=not pilot)
        outsider = None if pilot else seed_tenant(conn)

    def fail_application_connection(*args, **kwargs):
        raise AssertionError("A06 integration attempted to resolve the application database")

    monkeypatch.setattr(database, "get_database_url", fail_application_connection)
    original = repository.DocumentRepository

    def make_repository():
        return original(engine_provider=lambda: engine)

    monkeypatch.setattr(repository, "DocumentRepository", make_repository)
    monkeypatch.setattr(a06, "DocumentRepository", make_repository)
    app = FastAPI()
    app.include_router(a06.router, prefix=PREFIX)

    def test_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[database.get_db] = test_db

    @contextmanager
    def client_for(tenant):
        def principal():
            return human_auth.AuthPrincipal(
                user_id=tenant["user"], email="synthetic@example.invalid", display_name="Synthetic reviewer",
                roles=frozenset({"PROVIDER"}), permissions=frozenset({"claim:import", "claim:view", "analysis:execute", "analysis:view"}), is_active=True,
                created_at=datetime.now(timezone.utc), last_login_at=None, token_family_id=uuid4(),
            )

        # Replace token authentication only. Membership, claim authorization,
        # permission enforcement, routes, repositories and SQL are real.
        app.dependency_overrides[human_auth.get_current_principal] = principal
        with TestClient(app) as client:
            yield client

    return owner, outsider, client_for


def payload(owner, **changes):
    return {
        "claim_id": str(owner["claim"]), "organization_id": str(owner["org"]),
        "dispute_id": str(owner["dispute"]), "remittance_date": "2026-11-02",
        "receipt_evidence_ref": "synthetic", "as_of_date": "2026-11-20",
        "include_llm_narrative": False, **changes,
    }


def event(owner, **changes):
    return {
        "event_type": "INITIAL_PAYMENT_RECEIVED", "event_date": "2026-11-02",
        "dispute_id": str(owner["dispute"]), "document_id": str(owner["document"]),
        "document_version": 1, "document_sha256": owner["sha"], "source_reference": "synthetic remittance",
        **changes,
    }


def test_persistence_history_replay_and_immutability(engine, harness):
    owner, outsider, client_for = harness
    events_path = f"{PATH}/claims/{owner['claim']}/events"
    history_path = f"{PATH}/claims/{owner['claim']}/assessments"
    evidence_path = f"{PATH}/claims/{owner['claim']}/evidence?dispute_id={owner['dispute']}"
    save_path = f"{PATH}/assessments?require_reviewed_receipt=true"
    with client_for(owner) as client:
        receipt = client.post(events_path, json=event(owner))
        assert receipt.status_code == 200, receipt.text
        assert client.post(events_path, json=event(owner)).status_code == 409
        reviewed = client.get(evidence_path)
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["facts"]["remittance_date"]["event_id"] == receipt.json()["event_id"]
        assert client.post(save_path, json=payload(owner)).status_code == 422
        verified_payload = payload(owner, receipt_evidence_ref=receipt.json()["event_id"])
        first_response = client.post(save_path, json=verified_payload)
        assert first_response.status_code == 200, first_response.text
        first = first_response.json()
        replay = client.post(save_path, json=verified_payload)
        assert replay.status_code == 200 and replay.json() == first
        second_response = client.post(f"{PATH}/assessments", json=payload(owner, as_of_date="2026-11-21"))
        assert second_response.status_code == 200, second_response.text
        second = second_response.json()
        assert second["assessment_id"] != first["assessment_id"]
        assert client.get(history_path).json() == [second, first]
    with client_for(outsider) as client:
        assert client.get(history_path).status_code == 404
        assert client.get(evidence_path).status_code == 404
        assert client.post(events_path, json=event(owner)).status_code == 404

    milestone = first["result"]["milestones"][0]
    evidence = milestone["trigger_evidence"]
    assert evidence["event_id"] == receipt.json()["event_id"]
    assert evidence["document_id"] == str(owner["document"])
    assert evidence["document_sha256"] == owner["sha"]
    assert evidence["reviewer_id"] == str(owner["user"])
    assert evidence["source_reference"] == "synthetic remittance"
    assert evidence["scope_key"] == str(owner["dispute"])
    assert milestone["applied_rule"]["version"]
    assert milestone["applied_rule"]["source_url"]
    assert milestone["applied_rule"]["rule_id"] in first["result"]["applicable_rule_ids"]
    assert milestone["calculation_trace"]["include_trigger_day"] is True
    for field in ("due_date", "applied_rule", "trigger_evidence", "calculation_trace"):
        assert second["result"]["milestones"][0][field] == milestone[field]

    with engine.connect() as conn:
        observed = conn.execute(text("""
            SELECT document_id, document_version, document_sha256, recorded_by, source_reference
            FROM public.a06_deadline_event WHERE canonical_claim_id = :claim
        """), owner).one()
        assert tuple(observed) == (owner["document"], 1, owner["sha"], owner["user"], "synthetic remittance")
        rows = conn.execute(text("""
            SELECT inputs, result, recorded_by FROM public.a06_deadline_assessment
            WHERE canonical_claim_id = :claim ORDER BY created_at
        """), owner).all()
        assert len(rows) == 2
        assert rows[0].result == first["result"]
        assert rows[0].recorded_by == owner["user"]
        rule = rows[0].inputs["applied_milestones"][0]
        assert rule["applied_rule"] == milestone["applied_rule"]
        assert rule["trigger_evidence"] == evidence
        assert rule["calculation_trace"] == milestone["calculation_trace"]

    for table, id_column, identifier in (
        ("a06_deadline_assessment", "assessment_id", first["assessment_id"]),
        ("a06_deadline_event", "event_id", receipt.json()["event_id"]),
    ):
        with engine.begin() as conn:
            for mutation in (f"UPDATE public.{table} SET recorded_by = recorded_by", f"DELETE FROM public.{table}"):
                with pytest.raises(DBAPIError, match="immutable"), conn.begin_nested():
                    conn.execute(text(f"{mutation} WHERE {id_column} = :id"), {"id": identifier})
            assert conn.execute(text(f"SELECT EXISTS(SELECT 1 FROM public.{table} WHERE {id_column} = :id)"),
                                {"id": identifier}).scalar_one()


def test_evidence_and_regulatory_rejections(harness):
    owner, outsider, client_for = harness
    route = f"{PATH}/claims/{owner['claim']}/events"
    with client_for(owner) as client:
        assert client.post(route, json=event(owner, document_id=str(outsider["document"]))).status_code == 422
        assert client.post(route, json=event(owner, document_sha256="0" * 64)).status_code == 422
        assert client.post(route, json=event(owner, dispute_id=str(outsider["dispute"]))).status_code == 403
        assert client.post(route, json=event(owner, event_date=None)).status_code == 422
        assert client.post(route, json=event(owner)).status_code == 200
        assert client.post(route, json=event(
            owner, event_type="OPEN_NEGOTIATION_NOTICE_SENT", event_date="2026-11-10",
        )).status_code == 200

        disputed = client.post(f"{PATH}/evaluate", json=payload(owner, dispute_type="BATCHED"))
        assert disputed.status_code == 200, disputed.text
        assert disputed.json()["batching_timing_window"]["status"] == "UNRESOLVED"
        forged = client.post(f"{PATH}/evaluate", json=payload(owner, gateway_regulatory_context={
            "open_negotiation_portal_announced": True, "open_negotiation_announcement_date": "2026-08-03",
        }))
        assert forged.status_code == 200, forged.text
        assert "RULE-ON-PERIOD-LEGACY" in forged.json()["applicable_rule_ids"]
        assert "RULE-ON-PERIOD-GATEWAY-2026" not in forged.json()["applicable_rule_ids"]
        historical = client.post(f"{PATH}/evaluate", json=payload(
            owner, dispute_id=None, remittance_date="2021-12-01", as_of_date="2022-01-03",
        ))
        assert historical.status_code == 200 and historical.json()["assessment_status"] == "UNRESOLVED"
        override = client.post(f"{PATH}/evaluate", json=payload(owner, approved_deadline_override={
            "stage": "OPEN_NEGOTIATION_INITIATION", "due_date": "2026-12-31", "evidence_ref": "unreviewed",
        }))
        assert override.status_code == 422


def test_catalog_has_a06_foreign_keys_and_unique_constraints(engine):
    inspector = inspect(engine)
    for table, unique in (
        ("a06_deadline_event", "uq_a06_event_scope"),
        ("a06_deadline_assessment", "uq_a06_assessment_input"),
    ):
        assert unique in {item["name"] for item in inspector.get_unique_constraints(table, schema="public")}
        targets = {item["referred_table"] for item in inspector.get_foreign_keys(table, schema="public")}
        assert {"canonical_claim", "app_user"} <= targets


def run_registered_claim_browser(app, claim, event_id, email, password):
    from pathlib import Path
    import socket
    import subprocess
    from threading import Thread

    import uvicorn

    portal = Path(__file__).resolve().parents[3] / "apps" / "provider-portal"
    browser_env = os.environ.copy()
    for key in list(browser_env):
        if "DATABASE_URL" in key.upper() or key.upper() in {"PGPASSWORD", "A06_EPHEMERAL_OWNER_SECRET", "AUTH_JWT_SECRET"}:
            browser_env.pop(key)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        browser_env.update(
            VITE_BACKEND_TARGET=f"http://127.0.0.1:{listener.getsockname()[1]}",
            A06_LIVE_CLAIM_REFERENCE=claim["external_claim_id"],
            A06_LIVE_CLAIM_ID=claim["canonical_claim_id"],
            A06_LIVE_EVENT_ID=event_id,
            A06_LIVE_EMAIL=email,
            A06_LIVE_PASSWORD=password,
        )
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            completed = subprocess.run(
                ["node", "e2e/a06-registered-pilot.mjs"], cwd=portal, env=browser_env,
                capture_output=True, encoding="utf-8", errors="replace", timeout=100,
            )
            assert completed.returncode == 0, completed.stdout + completed.stderr
            assert "Live A06 browser pilot passed" in completed.stdout, completed.stdout
        finally:
            server.should_exit = True
            thread.join(timeout=10)


@pytest.mark.parametrize("harness", ["registered-pilot"], indirect=True)
def test_one_registered_claim_from_intake_to_deadline_history(engine, harness, monkeypatch, tmp_path):
    from uuid import UUID

    from backend.app.modules.provider_preidr.agents.a01_claim_intake.r4_policy import lossless_json
    from backend.app.modules.provider_preidr.api.a02_claim_analysis import router as analysis_router
    from backend.app.modules.provider_preidr.api.canonical_claims import association_router, router as claims_router
    from backend.app.modules.provider_preidr.models import CanonicalClaim
    from tests.support.independent_workflow import add_synthetic_adjudication
    from tests.unit.provider_preidr.test_a01_fhir_r4 import fixture as claim_fixture
    from tests.unit.provider_preidr.test_a01_release_fixes import deployment_document

    owner, _, client_for = harness
    config, _ = deployment_document()
    connector = config["connectors"][0]
    connector["provider_organization_id"] = str(owner["org"])
    connector["principal_ids"] = [str(owner["user"])]
    connector["source_system"] = "SYNTHETIC_PILOT_" + uuid4().hex[:12]
    with engine.begin() as conn:
        conn.execute(text("UPDATE public.role SET role_name='PROVIDER_ADMIN' WHERE role_id=:role"), owner)
        for ref in connector["references"]:
            if ref.get("organization_type") == "PROVIDER":
                ref["internal_id"] = str(owner["org"])
            elif ref.get("organization_type") == "PAYER":
                conn.execute(text("""
                    INSERT INTO public.organization(organization_id, organization_name, organization_type)
                    VALUES (:id, 'Synthetic pilot payer', 'PAYER')
                """), {"id": ref["internal_id"]})
                conn.execute(text("""
                    UPDATE public.dispute_case SET opposing_organization_id=:payer WHERE dispute_id=:dispute
                """), {"payer": ref["internal_id"], "dispute": owner["dispute"]})
            elif ref["reference"].startswith("Patient/"):
                conn.execute(text("""
                    INSERT INTO public.patient(patient_id, external_patient_id)
                    VALUES (:id, :id_text)
                """), {"id": ref["internal_id"], "id_text": ref["internal_id"]})
    source_config = tmp_path / "pilot-source.json"
    source_config.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("PROVIDER_PREIDR_A01_CONFIG", str(source_config))

    with client_for(owner) as client:
        client.app.include_router(claims_router)
        client.app.include_router(association_router)
        client.app.include_router(analysis_router)
        org_path = f"{PREFIX}/organizations/{owner['org']}"
        body = lossless_json({"source_system": connector["source_system"], "claim": claim_fixture()})
        imported = client.post(
            f"{org_path}/claim-submissions", params={"source_system": connector["source_system"]},
            content=body, headers={"Content-Type": "application/json"},
        )
        assert imported.status_code == 201, imported.text
        registration = imported.json()
        assert registration["intake_status"] == "APPROVED", registration
        owner["claim"] = UUID(registration["canonical_claim_id"])
        owner["intake"] = UUID(registration["intake_id"])
        registered = client.get(f"{PREFIX}/registered-claims", params={"search": claim_fixture()["id"]})
        assert registered.status_code == 200, registered.text
        assert [item["canonical_claim_id"] for item in registered.json()["items"]] == [str(owner["claim"])]
        metadata = json.dumps({"claim_id": str(owner["claim"])})
        with Session(engine) as db:
            for table in ("document", "document_version"):
                db.execute(text(f"UPDATE public.{table} SET metadata=CAST(:metadata AS jsonb) WHERE document_id=:document"),
                           {"metadata": metadata, "document": owner["document"]})
            adjudication_id = add_synthetic_adjudication(db, db.get(CanonicalClaim, owner["claim"]))
            db.commit()

        claim_path = f"{org_path}/canonical-claims/{owner['claim']}"
        associated = client.post(f"{claim_path}/remittance-associations",
                                 json={"adjudication_record_id": str(adjudication_id)})
        assert associated.status_code == 200, associated.text
        analysis = client.post(f"{claim_path}/analysis")
        assert analysis.status_code == 200, analysis.text
        assert analysis.json()["financial"]["paid_amount_effective"] == "100.00"

        linked = client.post(f"{claim_path}/dispute-link", json={
            "dispute_id": str(owner["dispute"]), "reason": "Synthetic pilot claim and payer match",
        })
        assert linked.status_code == 200, linked.text
        claim_list = client.get(f"{PREFIX}/registered-claims", params={"search": claim_fixture()["id"]})
        assert claim_list.status_code == 200, claim_list.text
        assert claim_list.json()["items"][0]["linked_dispute_id"] == str(owner["dispute"])

        event_path = f"{PATH}/claims/{owner['claim']}/events"
        receipt = client.post(event_path, json=event(owner))
        assert receipt.status_code == 200, receipt.text
        request = payload(owner, receipt_evidence_ref=receipt.json()["event_id"])
        preview = client.post(f"{PATH}/evaluate?require_reviewed_receipt=true", json=request)
        assert preview.status_code == 200, preview.text
        saved = client.post(f"{PATH}/assessments?require_reviewed_receipt=true", json=request)
        assert saved.status_code == 200, saved.text
        saved_result = saved.json()["result"]
        preview_result = preview.json()
        assert saved_result["evaluated_at"] and preview_result["evaluated_at"]
        assert {k: v for k, v in saved_result.items() if k != "evaluated_at"} == {
            k: v for k, v in preview_result.items() if k != "evaluated_at"
        }
        reopened = client.get(f"{PATH}/claims/{owner['claim']}/assessments")
        assert reopened.status_code == 200, reopened.text
        assert reopened.json() == [saved.json()]
        if os.getenv("PROVIDER_PREIDR_A06_RUN_BROWSER") == "1":
            from secrets import token_urlsafe
            from backend.app.modules.provider_preidr.api.auth import router as auth_router

            monkeypatch.setenv("AUTH_JWT_SECRET", token_urlsafe(40))
            monkeypatch.setenv("AUTH_COOKIE_SECURE", "0")
            monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "lax")
            email = f"{owner['label']}@example.invalid"
            password = "Pilot!7" + token_urlsafe(24)
            with engine.begin() as conn:
                conn.execute(text("UPDATE public.app_user SET password_hash=:hash WHERE user_id=:user"),
                             {"hash": human_auth.hash_password(password), "user": owner["user"]})
                conn.execute(text("""
                    INSERT INTO public.app_user_role (user_id, role_id)
                    SELECT :user, role_id FROM public.app_role WHERE code='PROVIDER'
                """), owner)
            client.app.include_router(auth_router)
            principal_override = client.app.dependency_overrides.pop(human_auth.get_current_principal)
            try:
                run_registered_claim_browser(
                    client.app, claim_list.json()["items"][0], receipt.json()["event_id"], email, password,
                )
            finally:
                client.app.dependency_overrides[human_auth.get_current_principal] = principal_override
            history = client.get(f"{PATH}/claims/{owner['claim']}/assessments")
            assert history.status_code == 200, history.text
            assert any(item == saved.json() for item in history.json())
